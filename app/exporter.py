#!/usr/bin/env python3
"""Exporteur Prometheus pour Bouée — fil de support privé.

Rôle unique : lire la base de Bouée et publier des compteurs sur `obs_net`,
pour que Prometheus les attrape par nom de conteneur. Il ne parle pas à
l'application, ne publie aucun port et n'accepte aucune identité : c'est un
lecteur de fichier qui parle Prometheus, rien d'autre.

Pourquoi une copie de la base : elle est en mode WAL et appartient à l'uid du
conteneur Bouée (10001). Ouvrir un WAL en lecture seule échoue
(`attempt to write a readonly database`) et demanderait des droits d'écriture
sur `data/`, qu'on ne veut pas donner. On copie db + wal + shm dans /tmp, on
interroge la copie, on jette : quelques dizaines de Ko par lecture.

L'isolation de Bouée est préservée : cet exporteur n'est PAS sur `edge_bouee`,
il ne peut donc pas joindre l'application. Il ne lit qu'un fichier monté en
lecture seule.

Schéma v2 : `conversations` (un sujet, dans une boîte) et `messages`
(rattachés à `conv_id`). Les noms de métriques existants sont conservés pour
ne pas casser le tableau de bord ni les règles d'alerte ; `bouee_threads_total`
compte désormais les conversations OUVERTES.
"""
import os
import shutil
import sqlite3
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = os.environ.get("BOUEE_DB", "/data/bouee.db")
PORT = int(os.environ.get("PORT", "9101"))

# Une seule lecture par intervalle, quel que soit le nombre de scrapes : deux
# Prometheus (ou un scrape manuel) ne doivent pas multiplier les copies.
_CACHE = {"at": 0.0, "text": None}
CACHE_S = 10

# Sans réponse = conversation OUVERTE dont le dernier message vient de l'utilisateur.
SANS_REPONSE = """
    SELECT c.id, c.box, c.topic, m.created_at
    FROM conversations c
    JOIN messages m ON m.id = (SELECT MAX(id) FROM messages
                                WHERE conv_id = c.id AND auto = 0)
    WHERE m.role = 'user' AND c.status = 'open'
"""


def lire():
    """Interroge une copie de la base. Lève si la base est absente ou illisible."""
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
        "etiquettes": par_etiquette,
        "derniere_heure": derniere_heure,
        "non_repondus": len(non_repondus),
        "attente": attente,
        "taille": os.path.getsize(DB) if os.path.exists(DB) else 0,
    }


def _label(v):
    """Échappe une valeur d'étiquette Prometheus."""
    return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def rendre(m, erreur=None):
    lignes = [
        "# HELP bouee_threads_total Conversations ouvertes, toutes boites confondues",
        "# TYPE bouee_threads_total gauge",
        f"bouee_threads_total {m.get('ouvertes', 0)}",
        "# HELP bouee_conversations_total Conversations par boite et par etat",
        "# TYPE bouee_conversations_total gauge",
    ]
    for r in m.get("etats", []):
        lignes.append(f'bouee_conversations_total{{box="{_label(r["box"])}",'
                      f'status="{_label(r["status"])}"}} {r["n"]}')
    lignes += [
        "# HELP bouee_messages_total Messages en base, par role de l'auteur",
        "# TYPE bouee_messages_total counter",
        f'bouee_messages_total{{role="user"}} {m.get("user", 0)}',
        f'bouee_messages_total{{role="sav"}} {m.get("sav", 0)}',
        f'bouee_messages_total{{role="agent"}} {m.get("agent", 0)}',
        "# HELP bouee_messages_by_topic Messages par etiquette",
        "# TYPE bouee_messages_by_topic gauge",
    ]
    for etiquette, n in sorted(m.get("etiquettes", {}).items()):
        lignes.append(f'bouee_messages_by_topic{{topic="{_label(etiquette)}"}} {n}')
    lignes += [
        "# HELP bouee_messages_last_hour Messages recus sur la derniere heure",
        "# TYPE bouee_messages_last_hour gauge",
        f"bouee_messages_last_hour {m.get('derniere_heure', 0)}",
        "# HELP bouee_unanswered_threads Conversations ouvertes dont le dernier message vient de l'utilisateur",
        "# TYPE bouee_unanswered_threads gauge",
        f"bouee_unanswered_threads {m.get('non_repondus', 0)}",
        "# HELP bouee_oldest_unanswered_seconds Attente de la plus vieille conversation sans reponse",
        "# TYPE bouee_oldest_unanswered_seconds gauge",
        f"bouee_oldest_unanswered_seconds {m.get('attente', 0)}",
        "# HELP bouee_database_bytes Taille du fichier de base",
        "# TYPE bouee_database_bytes gauge",
        f"bouee_database_bytes {m.get('taille', 0)}",
        "# HELP bouee_exporter_up 1 si la derniere lecture de la base a reussi",
        "# TYPE bouee_exporter_up gauge",
        f"bouee_exporter_up {0 if erreur else 1}",
    ]
    if erreur:
        # Une erreur ne casse pas le scrape : Prometheus garde les series
        # precedentes et `bouee_exporter_up` dit ce qui se passe.
        lignes.append(f'# erreur="{erreur[:120]}"')
    return "\n".join(lignes) + "\n"


def corps():
    now = time.time()
    if _CACHE["text"] and now - _CACHE["at"] < CACHE_S:
        return _CACHE["text"]
    try:
        texte = rendre(lire())
    except Exception as e:  # base absente, schema inattendu, copie impossible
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

    def log_message(self, *a):  # pas de bruit dans les journaux du conteneur
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
