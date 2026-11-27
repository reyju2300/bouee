#!/usr/bin/env python3
"""Bouée backup tool — run with `docker compose run --rm sauvegarde`.

Why a container rather than a host script:
  - everything is declared in the compose file (image, mounts, resources), so
    there is no `age` to install on the NAS and no Python to maintain;
  - the service sits under `profiles:`, so it never starts with a `up`;
  - it has NO network access at all, and Bouée's volume is mounted read-only.

Why Bouée is not stopped: the `sqlite3.backup()` API produces a consistent
snapshot even while writes are happening. Stopping the service would protect
nothing and cut the support line for a few seconds.

Inputs (mounts):
  /data/bouee.db      the database, READ ONLY        (mandatory)
  /cle.pub            the age public key (one line)  (mandatory)
  /sortie             the destination folder         (mandatory)

Output: /sortie/bouee-<date>.db.age, then rotation.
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
        log(f"ERROR: database not found ({SOURCE})")
        return 1
    if not CLE_PUB.exists():
        log(f"ERROR: public key not found ({CLE_PUB})")
        return 1
    pub = CLE_PUB.read_text(encoding="utf-8").strip().split()[0].lower()
    if not pub.startswith("age1") or len(pub) != 62:
        log(f"ERROR: invalid public key ({len(pub)} characters, 62 expected)")
        return 1

    SORTIE.mkdir(parents=True, exist_ok=True)
    travail = Path(tempfile.mkdtemp(prefix="bouee-sauvegarde-"))
    try:
        # The database runs in WAL: opening a WAL read-only fails
        # ("attempt to write a readonly database"). The three files are copied,
        # then the copy is queried — same method as the exporter.
        log("Copying the database…")
        for suffixe in ("", "-wal", "-shm"):
            f = Path(str(SOURCE) + suffixe)
            if f.exists():
                shutil.copy2(f, travail / (SOURCE.name + suffixe))
        copie = travail / SOURCE.name

        # Consistent snapshot, even while the application writes.
        instantane = travail / "instantane.db"
        src = sqlite3.connect(str(copie))
        dst = sqlite3.connect(str(instantane))
        src.backup(dst)
        dst.close()
        src.close()

        # Check BEFORE encrypting: an archive you know nothing about is not a
        # backup.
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
            log(f"ERROR: integrity failed ({etat})")
            return 1
        log(f"  integrity ok · schema v{version} · {fils} conversation(s) · {messages} message(s)")

        # Encryption.
        nom = "bouee-" + time.strftime("%Y-%m-%d_%H%M%S") + ".db.age"
        archive = SORTIE / nom
        log("Encrypting…")
        r = subprocess.run([AGE, "-r", pub, "-o", str(archive), str(instantane)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            log(f"ERROR: encryption failed — {r.stderr.strip()}")
            return 1
        log(f"Archive: {nom} ({archive.stat().st_size // 1024} KiB)")
        # The NAS share applies an ACL that puts files back to 0777 despite the
        # umask: a manual chmod would be undone on the next run. The mode is set
        # here, at creation time.
        try:
            archive.chmod(0o644)
        except OSError as e:   # an exotic ACL must not make the backup fail
            log(f"  (archive mode left unchanged: {e})")
        hote = os.environ.get("BOUEE_SORTIE_HOTE", "").rstrip("/")
        log(f"  → {hote}/{nom}" if hote else f"  → {archive} (as seen from the container)")

        # Rotation: only the N most recent are kept.
        if GARDER > 0:
            archives = sorted(SORTIE.glob("bouee-*.db.age"),
                              key=lambda p: p.stat().st_mtime, reverse=True)
            for vieille in archives[GARDER:]:
                log(f"Rotation: removing {vieille.name}")
                vieille.unlink()
    finally:
        shutil.rmtree(travail, ignore_errors=True)

    log("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
