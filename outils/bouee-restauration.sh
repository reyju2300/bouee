#!/bin/bash
# Restauration d'une sauvegarde chiffrée de Bouée.
#
#   ./bouee-restauration.sh <archive.db.age> [--vers /chemin/bouee.db]
#
# Sans `--vers`, le script se contente de VÉRIFIER : il déchiffre dans un
# dossier temporaire, contrôle l'intégrité, le schéma et les comptes, puis
# jette. C'est le geste à faire régulièrement — une sauvegarde jamais rouverte
# est une sauvegarde dont on ignore tout.
#
# Avec `--vers`, il installe le fichier déchiffré à la place indiquée. Arrêter
# l'application avant : SQLite n'aime pas qu'on remplace sa base sous ses pieds.
#
# La clé privée n'est PAS sur le NAS : elle est fournie par BOUEE_AGE_KEY
# (chemin d'un fichier) ou par l'option -i d'age via AGE_IDENTITE.
set -euo pipefail

ARCHIVE="${1:-}"
CIBLE=""
if [ "${2:-}" = "--vers" ]; then CIBLE="${3:-}"; fi
if [ -z "$ARCHIVE" ] || [ ! -f "$ARCHIVE" ]; then
    echo "Usage : $0 <archive.db.age> [--vers /chemin/bouee.db]" >&2
    exit 1
fi

RACINE="$(cd "$(dirname "$0")/.." && pwd)"
if [ -z "${AGE_BIN:-}" ]; then
    if [ -x "$RACINE/bin/age" ]; then AGE_BIN="$RACINE/bin/age"; else AGE_BIN="age"; fi
fi
IDENT="${BOUEE_AGE_KEY:-${AGE_IDENTITE:-}}"
if [ -z "$IDENT" ] || [ ! -f "$IDENT" ]; then
    echo "ERREUR : clé privée age introuvable." >&2
    echo "  Définir BOUEE_AGE_KEY=/chemin/vers/cle.txt (fichier produit par age-keygen)." >&2
    echo "  La clé ne doit pas résider sur le NAS : la sortir du coffre au moment de restaurer." >&2
    exit 1
fi
if ! command -v "$AGE_BIN" >/dev/null 2>&1; then
    echo "ERREUR : $AGE_BIN introuvable (définir AGE_BIN=/chemin/vers/age)." >&2
    exit 1
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "Déchiffrement…"
if ! "$AGE_BIN" -d -i "$IDENT" -o "$TMP/bouee.db" "$ARCHIVE" 2>"$TMP/err"; then
    echo "ERREUR : déchiffrement impossible." >&2
    sed 's/^/  /' "$TMP/err" >&2
    exit 1
fi

echo "Vérification…"
python3 - "$TMP/bouee.db" <<'PY'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
etat = con.execute("PRAGMA integrity_check").fetchone()[0]
version = con.execute("PRAGMA user_version").fetchone()[0]
# Une sauvegarde d'avant la v2 porte `threads` au lieu de `conversations` :
# c'est un cas normal (l'application migre au démarrage), pas une archive
# corrompue. On compte ce qui existe.
tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
table_fils = "conversations" if "conversations" in tables else "threads"
conversations = con.execute("SELECT COUNT(*) FROM " + table_fils).fetchone()[0]
messages = con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
con.close()
if etat != "ok":
    sys.exit(f"  integrite KO : {etat}")
print(f"  integrite ok · schema v{version} · {conversations} conversation(s) · {messages} message(s)")
PY

if [ -z "$CIBLE" ]; then
    echo "Vérification réussie. Rien n'a été installé (pas de --vers)."
    exit 0
fi

if [ -e "$CIBLE" ]; then
    HORO="$(date +%Y%m%d-%H%M%S)"
    cp -a "$CIBLE" "$CIBLE.avant-restauration-$HORO"
    echo "Ancienne base conservée : $CIBLE.avant-restauration-$HORO"
fi
cp "$TMP/bouee.db" "$CIBLE"
# La base appartient à l'uid du conteneur (10001) : sans ce chown, l'application
# démarre puis échoue à la première écriture.
if [ "$(id -u)" = "0" ]; then
    chown 10001:10001 "$CIBLE" 2>/dev/null || true
fi
echo "Base installée : $CIBLE"
echo "Redémarrer l'application, puis vérifier /health."
