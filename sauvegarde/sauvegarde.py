#!/usr/bin/env python3
"""Sauvegarde de Bouée — outil lancé par `docker compose run --rm sauvegarde`.

Pourquoi un conteneur plutôt qu'un script sur l'hôte :
  - tout est déclaré dans le compose (image, montages, ressources), donc il n'y
    a ni `age` à installer sur le NAS ni Python à maintenir ;
  - le service est sous `profiles:`, il ne démarre donc jamais avec le `up` ;
  - il n'a AUCUN accès réseau et le volume de Bouée est monté en lecture seule.

Pourquoi il ne s'agit pas d'arrêter Bouée : l'API `sqlite3.backup()` produit un
instantané cohérent même pendant les écritures. Arrêter le service ne protégerait
de rien et couperait le S.A.V. quelques secondes.

Entrées (montages) :
  /data/bouee.db      la base, en LECTURE SEULE      (obligatoire)
  /cle.pub            la clé publique age (une ligne) (obligatoire)
  /sortie             le dossier de réception          (obligatoire)

Sortie : /sortie/bouee-<date>.db.age, puis rotation.
"""
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SOURCE = Path(os.environ.get("BOUEE_DB", "/data/bouee.db"))
CLE_PUB = Path(os.environ.get("BOUEE_AGE_PUB_FILE", "/cle.pub"))
SORTIE = Path(os.environ.get("BOUEE_SORTIE", "/sortie"))
GARDER = int(os.environ.get("BOUEE_GARDER", "14"))
AGE = os.environ.get("AGE_BIN", "age")


def log(msg):
    print(msg, flush=True)


def main():
    if not SOURCE.exists():
        log(f"ERREUR : base introuvable ({SOURCE})")
        return 1
    if not CLE_PUB.exists():
        log(f"ERREUR : clé publique introuvable ({CLE_PUB})")
        return 1
    pub = CLE_PUB.read_text(encoding="utf-8").strip().split()[0].lower()
    if not pub.startswith("age1") or len(pub) != 62:
        log(f"ERREUR : clé publique invalide ({len(pub)} caractères, 62 attendus)")
        return 1

    SORTIE.mkdir(parents=True, exist_ok=True)
    travail = Path(tempfile.mkdtemp(prefix="bouee-sauvegarde-"))
    try:
        # La base est en WAL : ouvrir un WAL en lecture seule échoue
        # (« attempt to write a readonly database »). On copie les trois
        # fichiers puis on interroge la copie — même méthode que l'exporteur.
        log("Copie de la base…")
        for suffixe in ("", "-wal", "-shm"):
            f = Path(str(SOURCE) + suffixe)
            if f.exists():
                shutil.copy2(f, travail / (SOURCE.name + suffixe))
        copie = travail / SOURCE.name

        # Instantané cohérent, même si l'application écrit.
        instantane = travail / "instantane.db"
        src = sqlite3.connect(str(copie))
        dst = sqlite3.connect(str(instantane))
        src.backup(dst)
        dst.close()
        src.close()

        # Vérification AVANT de chiffrer : une archive dont on ne sait rien
        # n'est pas une sauvegarde.
        con = sqlite3.connect(str(instantane))
        etat = con.execute("PRAGMA integrity_check").fetchone()[0]
        version = con.execute("PRAGMA user_version").fetchone()[0]
        tables = {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        table_fils = "conversations" if "conversations" in tables else "threads"
        fils = con.execute(f"SELECT COUNT(*) FROM {table_fils}").fetchone()[0]
        messages = con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        con.close()
        if etat != "ok":
            log(f"ERREUR : intégrité KO ({etat})")
            return 1
        log(f"  integrite ok · schema v{version} · {fils} conversation(s) · {messages} message(s)")

        # Chiffrement.
        nom = "bouee-" + time.strftime("%Y-%m-%d_%H%M%S") + ".db.age"
        archive = SORTIE / nom
        log("Chiffrement…")
        r = subprocess.run([AGE, "-r", pub, "-o", str(archive), str(instantane)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            log(f"ERREUR : chiffrement impossible — {r.stderr.strip()}")
            return 1
        log(f"Archive : {nom} ({archive.stat().st_size // 1024} Ko)")
        hote = os.environ.get("BOUEE_SORTIE_HOTE", "").rstrip("/")
        log(f"  → {hote}/{nom}" if hote else f"  → {archive} (vu du conteneur)")

        # Rotation : on ne garde que les N plus récentes.
        if GARDER > 0:
            archives = sorted(SORTIE.glob("bouee-*.db.age"),
                              key=lambda p: p.stat().st_mtime, reverse=True)
            for vieille in archives[GARDER:]:
                log(f"Rotation : suppression de {vieille.name}")
                vieille.unlink()
    finally:
        shutil.rmtree(travail, ignore_errors=True)

    log("Terminé.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
