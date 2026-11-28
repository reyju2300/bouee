#!/bin/bash
# Restore an encrypted Bouée backup.
#
#   ./bouee-restauration.sh <archive.db.age> [--vers /path/to/bouee.db]
#   ./bouee-restauration.sh <archive.pieces.tar.age> [--vers-pieces /path/to/pieces]
#
# Without `--vers`, the script only CHECKS: it decrypts into a temporary folder,
# verifies integrity, schema and row counts, then discards. That is the step to
# repeat regularly — a backup never reopened is a backup you know nothing about.
#
# With `--vers`, it installs the decrypted file where told. Stop the application
# first: SQLite does not like having its database swapped under its feet.
#
# The private key is NOT on the NAS: it is provided by BOUEE_AGE_KEY (a file
# path) or by age's -i option through AGE_IDENTITE.
set -euo pipefail

ARCHIVE="${1:-}"
CIBLE=""
CIBLE_PIECES=""
case "${2:-}" in
    --vers) CIBLE="${3:-}" ;;
    --vers-pieces) CIBLE_PIECES="${3:-}" ;;
esac
MODE_PIECES=0
case "$ARCHIVE" in
    *.pieces.tar.age) MODE_PIECES=1 ;;
esac
if [ -z "$ARCHIVE" ] || [ ! -f "$ARCHIVE" ]; then
    echo "Usage: $0 <archive.db.age> [--vers /path/to/bouee.db]" >&2
    echo "       $0 <archive.pieces.tar.age> [--vers-pieces /path/to/pieces]" >&2
    exit 1
fi

RACINE="$(cd "$(dirname "$0")/.." && pwd)"
if [ -z "${AGE_BIN:-}" ]; then
    if [ -x "$RACINE/bin/age" ]; then AGE_BIN="$RACINE/bin/age"; else AGE_BIN="age"; fi
fi
IDENT="${BOUEE_AGE_KEY:-${AGE_IDENTITE:-}}"
if [ -z "$IDENT" ] || [ ! -f "$IDENT" ]; then
    echo "ERROR: age private key not found." >&2
    echo "  Set BOUEE_AGE_KEY=/path/to/key.txt (the file produced by age-keygen)." >&2
    echo "  The key must not live on the NAS: take it out of the vault when restoring." >&2
    exit 1
fi
if ! command -v "$AGE_BIN" >/dev/null 2>&1; then
    echo "ERROR: $AGE_BIN not found (set AGE_BIN=/path/to/age)." >&2
    exit 1
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "Decrypting…"
CIBLE_TMP="$TMP/bouee.db"
[ "$MODE_PIECES" = "1" ] && CIBLE_TMP="$TMP/pieces.tar.gz"
if ! "$AGE_BIN" -d -i "$IDENT" -o "$CIBLE_TMP" "$ARCHIVE" 2>"$TMP/err"; then
    echo "ERROR: decryption failed." >&2
    sed 's/^/  /' "$TMP/err" >&2
    exit 1
fi

# ---- photos -------------------------------------------------------------
# A photo archive is checked and installed on its own: it has no schema, only
# files. It is restored into the folder that CONTAINS `pieces/`, because the
# archive carries that name — the tree is then identical to the original.
if [ "$MODE_PIECES" = "1" ]; then
    python3 - "$CIBLE_TMP" <<'PY'
import sys, tarfile
with tarfile.open(sys.argv[1], "r:gz") as t:
    membres = [m for m in t.getmembers() if m.isfile()]
    octets = sum(m.size for m in membres)
    noms = [m.name for m in membres]
    if not membres:
        sys.exit("  empty archive")
    mauvais = [n for n in noms
               if not n.startswith("pieces/") or ".." in n.split("/")]
    if mauvais:
        sys.exit(f"  refused: {len(mauvais)} path(s) outside `pieces/` — {mauvais[:2]}")
print(f"  {len(membres)} photo(s) · {octets // 1024} KiB · chemins dans `pieces/`")
PY
    if [ -z "$CIBLE_PIECES" ]; then
        echo "Check passed. Nothing was installed (no --vers-pieces)."
        exit 0
    fi
    mkdir -p "$CIBLE_PIECES"
    if [ -n "$(ls -A "$CIBLE_PIECES" 2>/dev/null)" ]; then
        HORO_P="$(date +%Y%m%d-%H%M%S)"
        mv "$CIBLE_PIECES" "$CIBLE_PIECES.avant-restauration-$HORO_P"
        mkdir -p "$CIBLE_PIECES"
        echo "Previous photos kept as: $CIBLE_PIECES.avant-restauration-$HORO_P"
    fi
    tar -xzf "$CIBLE_TMP" -C "$CIBLE_PIECES"
    # The container writes as uid 10001: a folder restored as root would make
    # the first upload fail, exactly like the database without its chown.
    if [ "$(id -u)" = "0" ]; then
        chown -R 10001:10001 "$CIBLE_PIECES" 2>/dev/null || true
    fi
    echo "Photos installed in: $CIBLE_PIECES/pieces"
    echo "Restart the application, then check /health."
    exit 0
fi

echo "Checking…"
python3 - "$TMP/bouee.db" <<'PY'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
etat = con.execute("PRAGMA integrity_check").fetchone()[0]
version = con.execute("PRAGMA user_version").fetchone()[0]
# A backup from before v2 carries `threads` instead of `conversations`: that is
# a normal case (the application migrates at start-up), not a corrupt archive.
# We count whatever exists.
tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
table_fils = "conversations" if "conversations" in tables else "threads"
conversations = con.execute("SELECT COUNT(*) FROM " + table_fils).fetchone()[0]
messages = con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
con.close()
if etat != "ok":
    sys.exit(f"  integrity failed: {etat}")
print(f"  integrity ok · schema v{version} · {conversations} conversation(s) · {messages} message(s)")
PY

if [ -z "$CIBLE" ]; then
    echo "Check passed. Nothing was installed (no --vers)."
    exit 0
fi

if [ -e "$CIBLE" ]; then
    HORO="$(date +%Y%m%d-%H%M%S)"
    cp -a "$CIBLE" "$CIBLE.avant-restauration-$HORO"
    # The database runs in WAL (PRAGMA journal_mode=WAL): recent writes still
    # live in `-wal`, not in the main file. Copying `bouee.db` alone would leave
    # the safety copy short of the day's transactions — and it is precisely
    # after an unclean stop, hence with a `-wal` present, that we restore.
    for SUF in -wal -shm; do
        if [ -e "$CIBLE$SUF" ]; then
            cp -a "$CIBLE$SUF" "$CIBLE.avant-restauration-$HORO$SUF"
        fi
    done
    echo "Previous database kept as: $CIBLE.avant-restauration-$HORO"
fi
# The new file arrives alone: a `-wal`/`-shm` left by the old database would be
# offered to the restored one at its first start-up. They are removed.
rm -f "$CIBLE-wal" "$CIBLE-shm"
cp "$TMP/bouee.db" "$CIBLE"
# The database belongs to the container uid (10001): without this chown the
# application starts and then fails on its first write.
if [ "$(id -u)" = "0" ]; then
    chown 10001:10001 "$CIBLE" 2>/dev/null || true
fi
echo "Database installed: $CIBLE"
echo "Restart the application, then check /health."
