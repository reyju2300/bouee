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

Output: /sortie/bouee-<date>.db.age, plus
        /sortie/bouee-<date>.pieces.tar.age when there are photos, then
        rotation of both families.
"""
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

SOURCE = Path(os.environ.get("BOUEE_DB", "/data/bouee.db"))
# The photos live next to the database, on the same read-only volume. They are
# NOT in the database (option A): a BLOB there would be copied by the
# exporter every 15 s. They therefore travel in a second archive, produced
# only when there is at least one.
PIECES = Path(os.environ.get("BOUEE_PIECES_DIR", str(SOURCE.parent / "pieces")))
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

        # One timestamp for both archives: they are restored together, and a
        # shared name says so.
        horodatage = "bouee-" + time.strftime("%Y-%m-%d_%H%M%S")

        # Encryption.
        nom = horodatage + ".db.age"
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

        # ---- photos, in a second archive -----------------------------------
        # Counted and sized BEFORE encrypting, like the database: an archive
        # whose content was never inspected is not a backup.
        if PIECES.is_dir():
            photos = [p for p in PIECES.rglob("*") if p.is_file()]
            if photos:
                octets = sum(p.stat().st_size for p in photos)
                paquet = travail / "pieces.tar.gz"
                log(f"Photos: {len(photos)} fichier(s), {octets // 1024} KiB")
                with tarfile.open(paquet, "w:gz") as t:
                    # `pieces/` is the arcname: the restore extracts into the
                    # parent folder of the photos, so the tree is identical.
                    t.add(PIECES, arcname="pieces")
                nom_p = horodatage + ".pieces.tar.age"
                archive_p = SORTIE / nom_p
                r = subprocess.run([AGE, "-r", pub, "-o", str(archive_p), str(paquet)],
                                   capture_output=True, text=True)
                if r.returncode != 0:
                    log(f"ERROR: photo encryption failed — {r.stderr.strip()}")
                    return 1
                # A database archive alone, older, would look complete: the
                # missing photo archive is written here.
                log(f"Archive: {nom_p} ({archive_p.stat().st_size // 1024} KiB)")
                try:
                    archive_p.chmod(0o644)
                except OSError as e:
                    log(f"  (archive mode left unchanged: {e})")
                log(f"  → {hote}/{nom_p}" if hote
                    else f"  → {archive_p} (as seen from the container)")
            else:
                log("Photos: none — no photo archive produced")

        # Rotation: only the N most recent are kept, per family.
        if GARDER > 0:
            for motif in ("bouee-*.db.age", "bouee-*.pieces.tar.age"):
                archives = sorted(SORTIE.glob(motif),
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
