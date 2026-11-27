#!/bin/bash
# Vérification d'une archive chiffrée, SANS la clé privée sur le serveur.
#
#   ./bouee-verifier-archive.sh bouee-2026-11-26_2030.db.age
#
# À lancer sur votre poste, là où vit la clé privée :
#
#   1. sur le serveur : ls /chemin/vers/sauvegardes/
#   2. ici            : scp utilisateur@serveur:/chemin/vers/sauvegardes/bouee-<date>.db.age .
#   3. ici            : ./bouee-verifier-archive.sh bouee-<date>.db.age
#
# Si le serveur refuse SFTP, un tube fait la même chose :
#   ssh utilisateur@serveur "cat /chemin/vers/sauvegardes/bouee-<date>.db.age" > bouee.db.age
#
# La clé est cherchée dans $BOUEE_AGE_KEY, sinon dans ~/.config/bouee/age.key.
# Elle n'est jamais copiée sur le serveur : c'est le point de tout ce dispositif.
set -euo pipefail

ARCHIVE="${1:-}"
if [ -z "$ARCHIVE" ] || [ ! -f "$ARCHIVE" ]; then
    echo "Usage : $0 <archive.db.age>" >&2
    exit 1
fi

CLE="${BOUEE_AGE_KEY:-$HOME/.config/bouee/age.key}"
if [ ! -f "$CLE" ]; then
    echo "ERREUR : clé privée introuvable ($CLE)." >&2
    echo "  La sortir du coffre et la déposer là, ou définir BOUEE_AGE_KEY." >&2
    exit 1
fi

AGE_BIN="${AGE_BIN:-age}"
command -v "$AGE_BIN" >/dev/null 2>&1 || {
    echo "ERREUR : age introuvable. Sur Debian/Ubuntu : sudo apt install age" >&2
    exit 1
}

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "Déchiffrement…"
if ! "$AGE_BIN" -d -i "$CLE" -o "$TMP/bouee.db" "$ARCHIVE" 2>"$TMP/err"; then
    echo "ERREUR : déchiffrement impossible." >&2
    sed 's/^/  /' "$TMP/err" >&2
    echo "  Clé différente de celle qui a chiffré, ou archive altérée." >&2
    exit 1
fi

echo "Vérification…"
python3 - "$TMP/bouee.db" <<'PY'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
etat = con.execute("PRAGMA integrity_check").fetchone()[0]
version = con.execute("PRAGMA user_version").fetchone()[0]
tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
table_fils = "conversations" if "conversations" in tables else "threads"
fils = con.execute("SELECT COUNT(*) FROM " + table_fils).fetchone()[0]
messages = con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
con.close()
if etat != "ok":
    sys.exit(f"  integrite KO : {etat}")
print(f"  integrite ok · schema v{version} · {fils} conversation(s) · {messages} message(s)")
PY

echo "Archive saine. La clé est restée sur ce poste."
