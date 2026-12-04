#!/usr/bin/env python3
"""Prometheus exporter for Bouée — private support thread.

Single role: read Bouée's database and publish counters on `obs_net`, so that
Prometheus scrapes them by container name. It does not talk to the application,
publishes no port and accepts no identity: it is a file reader that speaks
Prometheus, nothing more.

Why it copies the database: the database runs in WAL mode and belongs to Bouée's
container uid (10001). Opening a WAL read-only fails ("attempt to write a
readonly database") and would require write access on `data/`, which is not
something we want to grant. So db + wal + shm are copied to /tmp, the copy is
queried, the copy is discarded: a few tens of kilobytes per read.

Bouée's isolation is preserved: this exporter is NOT on `edge_bouee`, so it
cannot reach the application. It only reads a file mounted read-only.

Schema v2: `conversations` (one subject, inside a box) and `messages` (attached
to `conv_id`). The existing metric names are kept so the dashboard and the alert
rules do not break; `bouee_threads_total` now counts OPEN conversations.
"""
import os
import shutil
import sqlite3
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = os.environ.get("BOUEE_DB", "/data/bouee.db")
PORT = int(os.environ.get("PORT", "9101"))

# One read per interval, whatever the number of scrapes: two Prometheus
# servers (or a manual scrape) must not multiply the copies.
_CACHE = {"at": 0.0, "text": None}
CACHE_S = 10

# Unanswered = OPEN conversation whose last message comes from the user.
SANS_REPONSE = """
    SELECT c.id, c.box, c.topic, m.created_at
    FROM conversations c
    JOIN messages m ON m.id = (SELECT MAX(id) FROM messages
                                WHERE conv_id = c.id AND auto = 0)
    WHERE m.role = 'user' AND c.status = 'open'
"""


def lire():
    """Query a copy of the database. Raises if it is missing or unreadable."""
    if not os.path.exists(DB):
        raise FileNotFoundError(f"base absente : {DB}")
    tmp = tempfile.mkdtemp(prefix="bouee-exporter-")
    try:
        for suffix in ("", "-wal", "-shm"):
            f = DB + suffix
            if os.path.exists(f):
                shutil.copy2(f, os.path.join(tmp, os.path.basename(DB) + suffix))
        con = sqlite3.connect(os.path.join(tmp, os.path.basename(DB)))
        con.row_factory = sqlite3.Row
        try:
            par_etat = con.execute(
                "SELECT box, status, COUNT(*) AS n FROM conversations GROUP BY box, status"
            ).fetchall()
            ouvertes = sum(r["n"] for r in par_etat if r["status"] == "open")
            par_role = {r["role"]: r["n"] for r in con.execute(
                "SELECT role, COUNT(*) AS n FROM messages GROUP BY role").fetchall()}
            # `auto=1` = accusé d'ouverture et clôture automatique : deux messages
            # écrits par le service, pas par un humain. Sans ce compteur, la série
            # `role="sav"` gonfle l'activité de l'équipe d'autant.
            automatiques = con.execute(
                "SELECT COUNT(*) FROM messages WHERE auto=1").fetchone()[0]
            mails = con.execute(
                "SELECT mode, COUNT(*) AS n, MAX(sent_at) AS dernier"
                "  FROM notifications GROUP BY mode").fetchall()
            par_etiquette = {r["topic"] or "": r["n"] for r in con.execute(
                "SELECT topic, COUNT(*) AS n FROM messages GROUP BY topic").fetchall()}
            derniere_heure = con.execute(
                "SELECT COUNT(*) FROM messages WHERE created_at > ?",
                (int(time.time()) - 3600,),
            ).fetchone()[0]
            non_repondus = con.execute(SANS_REPONSE).fetchall()
        finally:
            con.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    plus_vieux = min((r["created_at"] for r in non_repondus), default=0)
    attente = int(time.time()) - plus_vieux if plus_vieux else 0
    return {
        "etats": [dict(r) for r in par_etat],
        "ouvertes": ouvertes,
        "user": par_role.get("user", 0),
        "sav": par_role.get("sav", 0),
        "agent": par_role.get("agent", 0),
        "automatiques": automatiques,
        "mails": [dict(r) for r in mails],
        "dernier_mail": max((r["dernier"] or 0 for r in mails), default=0),
        "etiquettes": par_etiquette,
        "derniere_heure": derniere_heure,
        "non_repondus": len(non_repondus),
        "attente": attente,
        "taille": os.path.getsize(DB) if os.path.exists(DB) else 0,
    }


def _label(v):
    """Escape a Prometheus label value."""
    return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def rendre(m, erreur=None):
    lignes = [
        "# HELP bouee_threads_total Open conversations, all boxes",
        "# TYPE bouee_threads_total gauge",
        f"bouee_threads_total {m.get('ouvertes', 0)}",
        "# HELP bouee_conversations_total Conversations per box and status",
        "# TYPE bouee_conversations_total gauge",
    ]
    for r in m.get("etats", []):
        lignes.append(f'bouee_conversations_total{{box="{_label(r["box"])}",'
                      f'status="{_label(r["status"])}"}} {r["n"]}')
    lignes += [
        "# HELP bouee_messages_total Messages in the database, per author role",
        "# TYPE bouee_messages_total counter",
        f'bouee_messages_total{{role="user"}} {m.get("user", 0)}',
        f'bouee_messages_total{{role="sav"}} {m.get("sav", 0)}',
        f'bouee_messages_total{{role="agent"}} {m.get("agent", 0)}',
        "# HELP bouee_messages_by_topic Messages per label",
        "# TYPE bouee_messages_by_topic gauge",
    ]
    for etiquette, n in sorted(m.get("etiquettes", {}).items()):
        lignes.append(f'bouee_messages_by_topic{{topic="{_label(etiquette)}"}} {n}')
    lignes += [
        "# HELP bouee_messages_last_hour Messages received in the last hour",
        "# TYPE bouee_messages_last_hour gauge",
        f"bouee_messages_last_hour {m.get('derniere_heure', 0)}",
        "# HELP bouee_unanswered_threads Open conversations whose last message comes from the user",
        "# TYPE bouee_unanswered_threads gauge",
        f"bouee_unanswered_threads {m.get('non_repondus', 0)}",
        "# HELP bouee_oldest_unanswered_seconds Wait time of the oldest unanswered conversation",
        "# TYPE bouee_oldest_unanswered_seconds gauge",
        f"bouee_oldest_unanswered_seconds {m.get('attente', 0)}",
        "# HELP bouee_messages_auto_total Automatic messages: opening acknowledgement, automatic closure",
        "# TYPE bouee_messages_auto_total gauge",
        f"bouee_messages_auto_total {m.get('automatiques', 0)}",
        "# HELP bouee_notifications_total Mail notifications recorded, per mode (simulation or real)",
        "# TYPE bouee_notifications_total gauge",
    ]
    for r in m.get("mails", []):
        lignes.append(f'bouee_notifications_total{{mode="{_label(r["mode"])}"}} {r["n"]}')
    lignes += [
        "# HELP bouee_last_notification_seconds Age of the most recent recorded notification",
        "# TYPE bouee_last_notification_seconds gauge",
    ]
    # Aucune ligne quand aucun mail n'a jamais été tracé : la série est absente,
    # ce qui vaut mieux qu'un zéro qui se lirait « à l'instant ».
    if m.get("dernier_mail"):
        lignes.append(f"bouee_last_notification_seconds {int(time.time()) - m['dernier_mail']}")
    lignes += [
        "# HELP bouee_database_bytes Database file size",
        "# TYPE bouee_database_bytes gauge",
        f"bouee_database_bytes {m.get('taille', 0)}",
        "# HELP bouee_exporter_up 1 if the last database read succeeded",
        "# TYPE bouee_exporter_up gauge",
        f"bouee_exporter_up {0 if erreur else 1}",
    ]
    if erreur:
        # An error does not break the scrape: Prometheus keeps the previous
        # series, and `bouee_exporter_up` says what is going on.
        lignes.append(f'# error="{erreur[:120]}"')
    return "\n".join(lignes) + "\n"


def corps():
    now = time.time()
    if _CACHE["text"] and now - _CACHE["at"] < CACHE_S:
        return _CACHE["text"]
    try:
        texte = rendre(lire())
    except Exception as e:  # missing database, unexpected schema, copy failed
        texte = rendre({}, erreur=f"{type(e).__name__}: {e}")
    _CACHE.update(at=now, text=texte)
    return texte


class Handler(BaseHTTPRequestHandler):
    server_version = "bouee-exporter"

    def do_GET(self):
        if self.path.split("?")[0] not in ("/metrics", "/"):
            self.send_error(404)
            return
        raw = corps().encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):  # no noise in the container logs
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
