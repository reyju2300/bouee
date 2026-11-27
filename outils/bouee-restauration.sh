#!/bin/bash
# Restore an encrypted Bouée backup.
#
#   ./bouee-restauration.sh <archive.db.age> [--vers /path/to/bouee.db]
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
if [ "${2:-}" = "--vers" ]; then CIBLE="${3:-}"; fi
if [ -z "$ARCHIVE" ] || [ ! -f "$ARCHIVE" ]; then
    echo "Usage: $0 <archive.db.age> [--vers /path/to/bouee.db]" >&2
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
if ! "$AGE_BIN" -d -i "$IDENT" -o "$TMP/bouee.db" "$ARCHIVE" 2>"$TMP/err"; then
    echo "ERROR: decryption failed." >&2
    sed 's/^/  /' "$TMP/err" >&2
    exit 1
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
