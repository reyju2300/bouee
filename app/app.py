#!/usr/bin/env python3
"""Bouée — private support thread between users and the support team.

Three notions, three distinct roles:
  * a BOX is a counter and defines WHO READS (one or more Authelia groups);
  * a CONVERSATION is a subject, opened by a user in a box;
  * a LABEL qualifies the nature of the message (media library, access, fleet...), to
    sort and count without changing routing.

Identity: provided by Authelia through Traefik (Remote-User / Remote-Groups /
Remote-Email). No account, no password on the Bouée side.

Machine agent: one token per agent, created in the settings; only its
SHA-256 fingerprint is kept in the database. A call carrying
`Authorization: Bearer *** is handled as that agent, with ITS boxes
and ITS labels. `BOUEE_TOKEN` is still accepted for compatibility and means
"all the boxes".
"""
import hashlib
import json
import os
import re
import secrets
import socket
import sqlite3
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

DB_PATH = os.environ.get("BOUEE_DB", "/data/bouee.db")
# The default is deduced from the location of the file, not from a container path:
# outside a container, `/app/static/index.html` does not exist and the application starts
# then answers `page absente` (404) on every page, while the API
# works — measured on 2026-11-26 on a fresh install.
STATIC_INDEX = os.environ.get("BOUEE_INDEX") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "static", "index.html")
AGENT_GROUPS = {g.strip() for g in os.environ.get("SAV_GROUPS", "sav").split(",") if g.strip()}
# Displayed title: the name of the service at the person installing it. Neutral default.
TITRE = os.environ.get("BOUEE_TITRE") or "Bouée"

# Demonstration mode: access without a proxy, to try the application locally.
# It applies ONLY if the request brings no identity — a proxy that
# provides one keeps control. Never enable it on an exposed instance.
DEMO = os.environ.get("BOUEE_DEMO", "").strip().lower() in ("1", "true", "oui", "yes")

# Trusted proxy(ies): ONLY those may designate the user through
# a header. The name is resolved by the Docker DNS, and resolved again as soon as a
# comparison fails (a recreated container changes IP). Value "-" or empty:
# no header is trusted, only a token authenticates.
PROXYS_DE_CONFIANCE = os.environ.get("BOUEE_PROXYS") or "traefik"
# Port dedicated to machine agents: no header is trusted there. 0 = no listening.
try:
    PORT_AGENT = int(os.environ.get("BOUEE_PORT_AGENT") or 8001)
except ValueError:
    PORT_AGENT = 0

# Boxes: `id|label|group1,group2` separated by `;`.
# A box is read by the members of its groups; every authenticated user
# may write into it, it is the counter one chooses, not a privilege.
BOXES_RAW = os.environ.get("BOUEE_BOXES") or "sav|Le S.A.V.|sav,admins"

# Labels: `id|label` separated by `;`. Closed list — a free field is neither
# counted nor filtered.
# `or` and not the default of get(): the compose injects the variable EMPTY when it
# is not defined in .env, and `os.environ.get(nom, defaut)` would return "" —
# the default would never apply. Measured on 2026-11-26: a single label
# `Autre` in the interface for this exact reason.
TOPICS_RAW = os.environ.get("BOUEE_TOPICS") or (
    # Neutral on purpose: this file is distributed, it must not name the
    # services of a particular installation. Existing databases keep
    # the labels they already have; these only serve to seed.
    "connexion|Connexion / comptes;medias|Médias (films, séries);photos|Photos;"
    "fichiers|Fichiers et documents;lecture|Lecture (livres, BD);maison|Maison connectée;"
    "reseau|Réseau / VPN;applications|Applications web;site|Site public;autre|Autre / je ne sais pas"
)

# Configurable header names: the default (Remote-*) is the one of Authelia,
# of authentik and of oauth2-proxy.
# SMTP for the mail notifications. The password comes from the environment
# (secrets.env), never from the database: it is a secret, not a usage setting.
# Logging level: `normal` (default) keeps the business events and
# the errors but silences the polling reads — the front polls twice
# every 4 s per tab, that is more than 40 000 lines per day that drown
# everything else. `debug` says everything, `quiet` keeps only the errors.
_SEUIL = {"quiet": 0, "normal": 1, "debug": 2}
_RANG = {"erreur": 0, "normal": 1, "debug": 2}
NIVEAU_LOG = (os.environ.get("BOUEE_LOG") or "normal").strip().lower()
if NIVEAU_LOG not in _SEUIL:
    NIVEAU_LOG = "normal"


def log(niveau, message):
    if _RANG[niveau] <= _SEUIL[NIVEAU_LOG]:
        print(message, flush=True)


SMTP_HOST = os.environ.get("BOUEE_SMTP_HOST") or ""
try:
    SMTP_PORT = int(os.environ.get("BOUEE_SMTP_PORT") or 587)
except ValueError:
    SMTP_PORT = 587
SMTP_USER = os.environ.get("BOUEE_SMTP_USER") or ""
SMTP_PASS = os.environ.get("BOUEE_SMTP_PASSWORD") or ""
SMTP_FROM = os.environ.get("BOUEE_SMTP_FROM") or SMTP_USER

HDR_USER = os.environ.get("BOUEE_HDR_USER", "Remote-User")
HDR_GROUPS = os.environ.get("BOUEE_HDR_GROUPS", "Remote-Groups")
HDR_NAME = os.environ.get("BOUEE_HDR_NAME", "Remote-Name")
HDR_EMAIL = os.environ.get("BOUEE_HDR_EMAIL", "Remote-Email")

MAX_MSG = 4000
MAX_SUJET = 120
MAX_BODY = 16384
# One photo per message. The browser downscales before sending (canvas,
# long edge 1600 px): a phone photo weighs 3 to 5 MB and would be refused by
# the 5 MB `body-limit` of Traefik. No resizing on the server side — that
# would require Pillow, and Bouée has no dependency.
MAX_PHOTO = 4 * 1024 * 1024
# The bytes live next to the database, on the volume that is already
# writable: the container is `read_only`, /data is its only opening.
PIECES_DIR = os.environ.get("BOUEE_PIECES") or os.path.join(
    os.path.dirname(os.path.abspath(DB_PATH)), "pieces")

# ---------- languages -------------------------------------------------------
# The list comes from the compose (`BOUEE_LANGUES`, comma separated). The
# first one is the fallback: it serves when the preference of a user
# is no longer offered. An unknown language is ignored at startup rather than
# bringing the container down.
LANGUES = tuple(
    dict.fromkeys(l.strip().lower()
                  for l in (os.environ.get("BOUEE_LANGUES") or "en").split(",")
                  if l.strip().lower() in ("fr", "de", "it", "en"))
) or ("en",)
LANGUE_REPLI = LANGUES[0]
_DICOS = {}


def dictionnaire(langue):
    """Loads `static/i18n/<language>.json`, once per process.

    A missing language falls back to the fallback one, then to an empty dictionary: a
    page without translation stays readable, it simply does not display its keys.
    """
    if langue in _DICOS:
        return _DICOS[langue]
    # The dictionaries follow the index, but they are shipped with the code: if
    # `BOUEE_INDEX` points to a page elsewhere (demonstration, test page), one
    # also looks next to the script rather than returning an empty dictionary
    # — which would display the French key as a translation.
    bases = [os.path.dirname(STATIC_INDEX),
             os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")]
    for essai in (langue, LANGUE_REPLI):
        for base in bases:
            try:
                with open(os.path.join(base, "i18n", f"{essai}.json"), encoding="utf-8") as fh:
                    _DICOS[langue] = json.load(fh)
                    return _DICOS[langue]
            except (OSError, ValueError):
                continue
    _DICOS[langue] = {}
    return _DICOS[langue]


def tr(cle, langue, **vars):
    """Translates a key. A missing key returns its own name: the gap shows
    instead of going unnoticed."""
    texte = dictionnaire(langue).get(cle) or cle
    for nom, valeur in vars.items():
        texte = texte.replace("{" + nom + "}", str(valeur))
    return texte


def _traduire_erreur(message, langue):
    """Translates a server error message.

    Some are built by concatenation ("boîte inconnue : nas"): we then look for
    the longest key that is a prefix of it, and translate that prefix while
    keeping the end as is.
    """
    if not langue or langue == "fr":
        return message
    dico = dictionnaire(langue)
    if message in dico:
        return dico[message]
    meilleur = ""
    for cle in dico:
        if len(cle) > len(meilleur) and message.startswith(cle):
            meilleur = cle
    if meilleur:
        return dico[meilleur] + message[len(meilleur):]
    return message


def langue_demandee(valeur):
    """Normalises a language code. "de-CH" and "fr_CA" are reduced to "de"
    and "fr"; a language not offered returns None."""
    base = (valeur or "").strip().lower().replace("_", "-").split("-")[0]
    return base if base in LANGUES else None
_IPS_PROXY = {"at": 0.0, "ips": set()}


def ips_proxy():
    """Addresses of the trusted proxies, refreshed once per minute."""
    maintenant = time.time()
    if maintenant - _IPS_PROXY["at"] < 60:
        return _IPS_PROXY["ips"]
    ips = set()
    for nom in re.split(r"[,;]", PROXYS_DE_CONFIANCE):
        nom = nom.strip()
        if not nom or nom == "-":
            continue
        try:
            for info in socket.getaddrinfo(nom, None):
                ips.add(info[4][0])
        except OSError:
            log("erreur", f"[identité] proxy de confiance introuvable : {nom!r}")
    _IPS_PROXY["ips"] = ips
    _IPS_PROXY["at"] = maintenant
    return ips


RATE_PER_MIN = 30
SAV_LABEL = "Le S.A.V."
_OWNER = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
# user -> timestamps of the last requests, one minute
_rate = {}
RATE_PLAFOND = 512       # beyond this many remembered identities, purge the idle ones


def _purger_rate(now):
    """Forget the identities idle for a whole window.

    The map had no ceiling: one key per identity stayed forever, with
    timestamps no lookup would ever use again. An anonymous caller cannot
    create keys — the identity comes from the proxy — but this code is
    published, and the reader who flags an unbounded map is right.
    """
    for k in [k for k, v in _rate.items() if not v or now - v[-1] >= 60]:
        del _rate[k]
    # Forgetting the idle ones is not enough: a burst of fresh identities would
    # leave the map above its ceiling. Drop the oldest entries until it holds.
    exces = len(_rate) - RATE_PLAFOND
    if exces > 0:
        for k in sorted(_rate, key=lambda c: _rate[c][-1])[:exces]:
            del _rate[k]


def _secret(name, default=""):
    """Variable or file. Fleet convention: secrets live in a 600
    file mounted by Docker secret, never in .env nor in the compose file."""
    direct = os.environ.get(name, "").strip()
    if direct:
        return direct
    path = os.environ.get(f"{name}_FILE", "").strip()
    if not path:
        return default
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return default


BOT_TOKEN = _secret("BOUEE_TOKEN")


# ---------- declarative configuration --------------------------------------
def _parse_boxes(raw):
    """`id|label|group1,group2` -> list of dicts. Invalid entries are ignored."""
    out = []
    for morceau in raw.split(";"):
        parts = [p.strip() for p in morceau.split("|")]
        if len(parts) < 2:
            continue
        bid, label = parts[0], parts[1]
        groupes = parts[2] if len(parts) > 2 else ""
        if not re.match(r"^[a-z0-9-]{1,32}$", bid):
            continue
        out.append({
            "id": bid,
            "label": label[:60] or bid,
            "groups": {g.strip() for g in groupes.split(",") if g.strip()},
        })
    return out or [{"id": "sav", "label": SAV_LABEL, "groups": set(AGENT_GROUPS)}]


def _parse_topics(raw):
    """`id|label` -> list of dicts; the order is the one of the interface."""
    out = []
    for morceau in raw.split(";"):
        parts = [p.strip() for p in morceau.split("|")]
        if len(parts) != 2 or not re.match(r"^[a-z0-9-]{1,32}$", parts[0]):
            continue
        out.append({"id": parts[0], "label": parts[1][:60]})
    return out or [{"id": "autre", "label": "Autre"}]


BOXES = _parse_boxes(BOXES_RAW)
TOPICS = _parse_topics(TOPICS_RAW)
TOPIC_IDS = {t["id"] for t in TOPICS}
BOX_BY_ID = {b["id"]: b for b in BOXES}
DEFAULT_BOX = BOXES[0]["id"]
DEFAULT_TOPIC = TOPICS[0]["id"]


def lire_topics(conn):
    """Labels in display order — the database is authoritative since v5."""
    return [{"id": r["id"], "label": r["label"]}
            for r in conn.execute("SELECT id, label FROM topics ORDER BY position, id")]


def ids_topics(conn):
    """Valid identifiers, to refuse an unknown label on write."""
    return {r["id"] for r in conn.execute("SELECT id FROM topics")}


def ids_topics_db():
    """Same thing when no transaction is open: several handlers
    validate the label before writing, therefore before their `with tx()`."""
    with tx() as conn:
        return ids_topics(conn)


def db():
    conn = sqlite3.connect(DB_PATH, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def tx():
    """Explicit transaction: commit if everything passes, rollback otherwise,
    systematic close. The implicit tracking of sqlite3 is not reliable here — a
    write validated only in the current connection is a lost thread."""
    conn = db()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS boxes (
    id         TEXT PRIMARY KEY,
    label      TEXT NOT NULL,
    groups     TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS conversations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    box             TEXT NOT NULL REFERENCES boxes(id),
    owner           TEXT NOT NULL,
    display_name    TEXT NOT NULL DEFAULT '',
    email           TEXT NOT NULL DEFAULT '',
    subject         TEXT NOT NULL DEFAULT '',
    topic           TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed')),
    created_at      INTEGER NOT NULL,
    updated_at      INTEGER NOT NULL,
    user_read_upto  INTEGER NOT NULL DEFAULT 0,
    agent_read_upto INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    conv_id    INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    author     TEXT NOT NULL,
    role       TEXT NOT NULL CHECK (role IN ('user','sav','agent')),
    auto       INTEGER NOT NULL DEFAULT 0,
    topic      TEXT NOT NULL DEFAULT '',
    body       TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS annonces (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    box        TEXT NOT NULL DEFAULT '',
    title      TEXT NOT NULL,
    body       TEXT NOT NULL,
    author     TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    starts_at  INTEGER NOT NULL,
    ends_at    INTEGER NOT NULL,
    active     INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS annonces_vues (
    annonce_id INTEGER NOT NULL REFERENCES annonces(id) ON DELETE CASCADE,
    owner      TEXT NOT NULL,
    seen_at    INTEGER NOT NULL,
    PRIMARY KEY (annonce_id, owner)
);
CREATE TABLE IF NOT EXISTS agent_tokens (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE,
    hash       TEXT NOT NULL,
    boxes      TEXT NOT NULL DEFAULT '',
    topics     TEXT NOT NULL DEFAULT '',
    can_close  INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    last_used  INTEGER
);
CREATE TABLE IF NOT EXISTS notifications (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    conv_id      INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    message_id   INTEGER NOT NULL UNIQUE,
    destinataire TEXT NOT NULL,
    sujet        TEXT NOT NULL DEFAULT '',
    mode         TEXT NOT NULL DEFAULT '',
    sent_at      INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conv_box       ON conversations(box, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_conv_owner     ON conversations(owner, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_conv  ON messages(conv_id, id);
"""


def _seed_boxes(conn):
    for b in BOXES:
        conn.execute(
            "INSERT INTO boxes(id, label, groups, created_at) VALUES(?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET label=excluded.label, groups=excluded.groups",
            (b["id"], b["label"], ",".join(sorted(b["groups"])), int(time.time())),
        )


# Delay before the acknowledgement appears, in seconds. It is a rhythm of the
# service, not a preference of the reader: an environment variable rather than a
# constant, so that a test or an operator can set it without touching the
# database (0 = immediate). 300 s is the ceiling that `post_config` enforced.
try:
    ACCUSE_DELAI = max(0, min(300, int(os.environ.get("BOUEE_ACCUSE_DELAI_S") or 5)))
except ValueError:
    ACCUSE_DELAI = 5

# ---------- settings editable by the support team ---------------------------
# Default values; the `settings` table overrides them. A setting is re-read on
# every use (no cache): a change in the configuration page
# takes effect on the next message, without a restart.
REGLAGES = {
    # The acknowledgement is no longer an instance setting: each person chooses it
    # in "My preferences" (see `pref_user`). Only its delay stays a deployment
    # constant, `ACCUSE_DELAI`, because it is a rhythm of the service.
    "cloture_auto_jours": ("0", "Clôture automatique après N jours d'inactivité (0 = jamais)"),

    # Mail notifications. Disabled by default: nothing leaves the NAS until
    # someone has asked for it, and the simulation mode is active on top of that.
    "mail_actif": ("0", "Prévenir l'utilisateur par mail quand le S.A.V. répond"),
    "mail_contenu": ("resume", "Contenu du mail : resume (générique + lien) ou complet (texte réel)"),
    "mail_quand": ("tout", "Quand prévenir : tout (une fois par série de réponses non lues), premiere_cloture, jamais"),
    "mail_simulation": ("1", "Mode simulation : écrire le mail dans le journal sans l'envoyer"),
    # Mail texts. Customisable: `Le S.A.V.` only makes sense on a given
    # installation, and every fleet wants its own signature. Variables: {sujet}
    # and {lien} (the direct URL of the conversation).
}

# ---------- customisable texts ----------------------------------------------
# One text per offered language. Empty = the built-in text of that language, read in
# the i18n dictionary: nobody has to write anything for it to
# work, and whoever customises takes on their language (they write for all).
TEXTES_PERSONNALISABLES = {
    "accuse_texte": "Texte de l'accusé de réception",
    "cloture_texte": "Message envoyé à l'utilisateur à la clôture",
    "mail_texte_reponse": "Introduction quand le S.A.V. répond ({sujet}, {lien})",
    "mail_texte_cloture": "Introduction du mail de clôture",
    "mail_texte_resume": "Phrase du résumé (contenu = resume)",
    "mail_signature": "Signature ajoutée au bas du mail",
}

# The built-in text, in French — it is the key of the dictionary. The translation
# comes from `tr()`.
TEXTES_DEFAUT = {
    "accuse_texte": "Message bien reçu. Le S.A.V. a été prévenu et répond sous 24 à 48 h.",
    "cloture_texte": "Cette issue est close. Si le problème revient, ouvrez un nouveau sujet.",
    "mail_texte_reponse": "Le S.A.V. vous a répondu dans « {sujet} » :",
    "mail_texte_cloture": "Votre conversation « {sujet} » est close.",
    "mail_texte_resume": "Un message vous attend dans « {sujet} ».",
    "mail_signature": "",
}

for _cle, _desc in TEXTES_PERSONNALISABLES.items():
    for _langue in LANGUES:
        REGLAGES[f"{_cle}_{_langue}"] = ("", f"{_desc} — {_langue.upper()}")


def texte_reglage(cfg, cle, langue):
    """Text of a message, in this language.

    The text written by the administrator for this language if it exists; otherwise
    the built-in text, translated. That is what makes customisation optional
    without ever leaving a message empty.
    """
    valeur = (cfg.get(f"{cle}_{langue}") or "").strip()
    if not valeur and langue != LANGUE_REPLI:
        # A language left empty falls back on the fallback one: a
        # message in another language is better than no message.
        valeur = (cfg.get(f"{cle}_{LANGUE_REPLI}") or "").strip()
    if valeur:
        return valeur
    return tr(TEXTES_DEFAUT.get(cle, ""), langue)


def langue_de_user(conn, user):
    """Language of a person when writing to them from someone else's request:
    the answer mail, the automatic closure of a case belonging to a third party.

    A thin reading of `pref_user`: one place knows how a preference is stored and
    what an empty value means. Two independent readers of the same table had
    drifted apart once already.
    """
    return pref_user(conn, user)["langue"] or LANGUE_REPLI


def pref_user(conn, user):
    """Recorded preferences of one person: language, mail, acknowledgement.

    Empty strings mean "no choice": the caller falls back on the instance
    setting. One read, used by the mail notifier, the acknowledgement and
    `/api/me` — the three places that must know before answering. A database
    from before v9 has no such columns: the read then returns the defaults
    instead of breaking the request.
    """
    out = {"langue": "", "mail": "", "accuse": "", "email": "", "boxes": "", "agent": ""}
    try:
        r = conn.execute("SELECT langue, mail, accuse, email, boxes, agent FROM preferences"
                         " WHERE user=?",
                         (user,)).fetchone()
        if r:
            for cle in out:
                out[cle] = (r[cle] or "").strip()
    except Exception as e:
        log("erreur", f"lecture des préférences de {user!r} : {type(e).__name__}")
    if out["langue"] not in LANGUES:
        out["langue"] = ""
    for cle in ("mail", "accuse"):
        if out[cle] not in ("oui", "non"):
            out[cle] = ""
    return out


def _memoriser_contact(conn, ident, boites):
    """Keeps the address and the boxes of a person, as Authelia declares them.

    Written only when something changes: `/api/me` is called once per page load,
    so an unconditional write would be a write per visit for nothing. A machine
    token has no address and no boxes of its own: it is skipped.
    """
    if ident.get("bot"):
        return
    email = (ident.get("email") or "").strip()
    boxes = ",".join(sorted(boites))
    agent = "1" if ident.get("agent") else "0"
    actuel = conn.execute("SELECT email, boxes, agent FROM preferences WHERE user=?",
                          (ident["user"],)).fetchone()
    if (actuel and (actuel["email"] or "") == email
            and (actuel["boxes"] or "") == boxes and (actuel["agent"] or "") == agent):
        return
    conn.execute(
        "INSERT INTO preferences(user, langue, mail, accuse, email, boxes, agent, updated_at)"
        " VALUES(?,?,?,?,?,?,?,?)"
        " ON CONFLICT(user) DO UPDATE SET email=excluded.email, boxes=excluded.boxes,"
        " agent=excluded.agent",
        (ident["user"], "", "", "", email, boxes, agent, int(time.time())))


def _gabarit(modele, sujet, lien):
    """Replaces the variables of a settings text. An empty text stays empty:
    we never impose a sentence on someone who has not written one."""
    return (modele or "").replace("{sujet}", sujet).replace("{lien}", lien)


def _lien_conversation(conv_id):
    hote = (os.environ.get("BOUEE_HOST_PUBLIC") or os.environ.get("BOUEE_HOST") or "").strip()
    return f"https://{hote}/?conv={conv_id}" if hote else ""


def envoyer_mail(destinataire, sujet, corps):
    """Sends a message by SMTP. Never raises: returns (ok, reason).

    `smtplib` and `email` are in the standard library — no dependency added
    to the image, which is the property that makes Bouée distributable."""
    if not SMTP_HOST:
        return False, "SMTP non configuré (BOUEE_SMTP_HOST absent)"
    import smtplib
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"] = f"Bouée <{SMTP_FROM}>" if SMTP_FROM else "Bouée"
    m["To"] = destinataire
    m["Subject"] = sujet
    m.set_content(corps)
    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as liaison:
            liaison.starttls()
            if SMTP_USER:
                liaison.login(SMTP_USER, SMTP_PASS)
            liaison.send_message(m)
        return True, ""
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def corps_mail(cfg, sujet_conv, texte, evenement, lien, langue=LANGUE_REPLI):
    """Body of the mail, built from the settings and in the language of the
    recipient. Isolated to be testable without SMTP."""
    if cfg.get("mail_contenu") == "complet":
        cle = "mail_texte_cloture" if evenement == "cloture" else "mail_texte_reponse"
        modele = texte_reglage(cfg, cle, langue)
        corps = (f"{tr('Bonjour,', langue)}\n\n"
                 f"{_gabarit(modele, sujet_conv, lien)}\n\n{texte}\n\n")
    else:
        modele = texte_reglage(cfg, "mail_texte_resume", langue)
        corps = f"{tr('Bonjour,', langue)}\n\n{_gabarit(modele, sujet_conv, lien)}\n\n"
    signature = texte_reglage(cfg, "mail_signature", langue).strip()
    if signature:
        corps += f"{signature}\n\n"
    # The footer link is only added if the text REALLY used does not
    # already contain it. Looking at all texts merged removed the link
    # as soon as {lien} appeared in an unused template — seen by test_v13.
    if lien and "{lien}" not in (modele or ""):
        corps += tr("Lire la conversation : {lien}", langue, lien=lien) + "\n"
    return corps


def _oublier_notification(message_id):
    """Erases the trace of a send that did not take place.

    The line is written BEFORE the send (it is the one carrying the anti-duplicate);
    leaving it in place after a failure made one believe a mail had gone out, and
    `UNIQUE(message_id)` forbade any new attempt."""
    try:
        with tx() as conn:
            conn.execute("DELETE FROM notifications WHERE message_id=?", (message_id,))
    except Exception as e:
        log("erreur", f"[mail] trace non effacée pour {message_id} : {type(e).__name__}")


def _sujet_mail(texte):
    """Subject line of a notification, on one line, bounded.

    A line break made the mail library raise ValueError; the notification row
    being already written, UNIQUE then killed every mail of the conversation, and
    the exception also allowed a forged log line. Neutralised at write time.
    """
    return re.sub(r"[\r\n]+", " ", f"[{TITRE}] {texte}")[:120]


def _tracer(conn, conv_id, message_id, dest, sujet, cfg):
    """Writes the notification row BEFORE sending: it carries the anti-duplicate.

    Returns (inserted, simulation). `inserted` is False when a row already exists
    for this message — the caller then stops, that is the whole rule.
    """
    simulation = cfg.get("mail_simulation") == "1"
    cur = conn.execute(
        "INSERT OR IGNORE INTO notifications"
        "(conv_id, message_id, destinataire, sujet, mode, sent_at)"
        " VALUES(?,?,?,?,?,?)",
        (conv_id, message_id, dest, sujet,
         "simulation" if simulation else "reel", int(time.time())))
    return bool(cur.rowcount), simulation


def _expedier(dest, sujet, corps, simulation, message_id, marque="[mail simulé]"):
    """Sends the mail, or says it in the journal.

    A failure erases the trace: the next event retries instead of believing a
    mail went out. Both audiences share this, not their rules.
    """
    if simulation:
        log("normal", f"{marque} → {dest} · {sujet}")
        return
    ok, motif = envoyer_mail(dest, sujet, corps)
    if not ok:
        log("erreur", f"[mail] échec vers {dest} : {motif}")
        _oublier_notification(message_id)


def notifier_mail(conv_id, message_id, role, auto, texte, evenement="reponse"):
    """Notifies the user by mail, according to the settings.

    Called AFTER the writing of the message and outside a transaction: a slow SMTP
    must not hold the database, and a send failure must not prevent the answer
    from existing. The anti-duplicate is carried by `UNIQUE(message_id)`."""
    try:
        with tx() as conn:
            cfg = reglages(conn)
            if cfg.get("mail_actif") != "1" or cfg.get("mail_quand") == "jamais":
                return
            if role == "user":
                return
            if auto and evenement != "cloture":
                return          # the acknowledgement is already in the application: useless by mail
            conv = conn.execute("SELECT * FROM conversations WHERE id=?",
                                (conv_id,)).fetchone()
            if not conv:
                return
            # A personal refusal wins over the instance setting: whoever asked for
            # no mail gets none, closure included. The instance stays sovereign
            # the other way round — `mail_actif` returned above, so a `oui` never
            # turns the mails back on.
            if pref_user(conn, conv["owner"])["mail"] == "non":
                log("normal", f"[mail] {conv['owner']!r} ne souhaite pas de mail — rien envoyé")
                return
            if cfg.get("mail_quand") == "premiere_cloture" and evenement != "cloture":
                # `premiere_cloture` = the first answer, then the closure.
                n = conn.execute(
                    "SELECT COUNT(*) FROM messages WHERE conv_id=? AND role IN ('sav','agent')"
                    " AND auto=0", (conv_id,)).fetchone()[0]
                if n != 1:
                    return
            # A mail is a SUMMONS, not a report. The support team writes
            # often in several messages, as in a chat: without this guard,
            # three answers in a row produced three mails, whereas the
            # first one was enough to warn. Nothing is therefore sent if a mail has
            # already gone out for a message the user has not read yet —
            # a single summons per series. The closure escapes the rule:
            # it is information of another nature, often the last signal.
            if evenement != "cloture":
                # `Déjà convoqué` = a mail has already gone out for a message that
                # the user has not read yet. The read mark alone does
                # not suffice: if mails were disabled at the time of the
                # previous answer, no summons went out, and the user must
                # be warned now. A failed send erases its line, so
                # a failed attempt will be retried on the next answer.
                # Only the rows addressed to the owner count: the team now has
                # rows of its own in this table, and they would silence the user
                # for a message nobody has read yet (measured 2026-12-02).
                deja = conn.execute(
                    "SELECT 1 FROM notifications WHERE conv_id=? AND message_id>?"
                    " AND destinataire=?",
                    (conv_id, conv["user_read_upto"] or 0,
                     (conv["email"] or "").strip())).fetchone()
                if deja:
                    return
            dest = (conv["email"] or "").strip()
            if not dest:
                log("normal", f"[mail] aucune adresse pour {conv['owner']!r} — rien envoyé")
                return
            # Language of the recipient: their recorded preference. This is where
            # the `preferences` table earns its place — the request comes from the
            # browser of the person answering, not of the one receiving.
            langue = langue_de_user(conn, conv["owner"])
            sujet_conv = conv["subject"] or tr("votre conversation", langue)
            # A closure is not an answer: the label must say so, otherwise
            # the user looks for a message that does not exist.
            action = tr("Clôture de" if evenement == "cloture" else "Réponse à", langue)
            sujet = _sujet_mail(f"{action} « {sujet_conv} »")
            insere, simulation = _tracer(conn, conv_id, message_id, dest, sujet, cfg)
            if not insere:
                return          # already notified for this message

        corps = corps_mail(cfg, sujet_conv, texte, evenement,
                          _lien_conversation(conv_id), langue)
        _expedier(dest, sujet, corps, simulation, message_id)
    except Exception as e:      # a notification never breaks an answer
        log("erreur", f"[mail] erreur inattendue : {type(e).__name__}: {e}")
        _oublier_notification(message_id)


def notifier_mail_async(*args, **kwargs):
    """Sends the notification outside the request thread.

    `envoyer_mail` opens an SMTP connection on every send, with a 15 s timeout.
    As long as it ran in the request thread, the answer waited for the mail
    server — several seconds before the message left the input area
    (measured on 2026-11-27). The database write is already done when we arrive
    here, and the anti-duplicate `UNIQUE(message_id)` forbids any double send.
    The thread is `daemon`: when the container stops, a send in progress is lost,
    as an interrupted synchronous send already was.
    """
    threading.Thread(target=notifier_mail, args=args, kwargs=kwargs,
                     daemon=True, name="mail").start()


def corps_mail_sav(sujet_conv, lien, langue=LANGUE_REPLI):
    """Body of the mail that warns the team.

    Short on purpose: it is a summons to open a case, not a copy of the thread.
    One mail goes to several people at once, so the text is written in the
    fallback language of the instance — a per-person text would need one mail
    per member, and `notifications.message_id` is unique.
    """
    corps = (f"{tr('Bonjour,', langue)}\n\n"
             f"{tr('Un nouveau message attend une réponse dans « {sujet} ».',
                  langue, sujet=sujet_conv)}\n\n")
    if lien:
        corps += tr("Lire la conversation : {lien}", langue, lien=lien) + "\n"
    return corps


def notifier_sav(conv_id, message_id):
    """Warns the support team by mail that a case is waiting.

    One mail per case and per series: as long as nobody has read the case, a new
    message from the user sends no other one. The read mark is shared
    (`agent_read_upto`) — the first one who opens the thread speaks for all.

    Recipients: the members who asked for it (`mail='oui'`) and whose boxes cover
    the case. The box carries the group, the person carries the choice. Their
    address is the one Authelia declared at their last visit.
    """
    try:
        with tx() as conn:
            cfg = reglages(conn)
            if cfg.get("mail_actif") != "1":
                return          # the instance is the master switch, for both sides
            conv = conn.execute("SELECT * FROM conversations WHERE id=?",
                                (conv_id,)).fetchone()
            if not conv or conv["status"] != "open":
                return
            lu = conv["agent_read_upto"] or 0
            if message_id <= lu:
                return          # someone opened the case after this message
            # One summons per case. The owner's own notifications are excluded:
            # they target the same conversation but not the team.
            deja = conn.execute(
                "SELECT 1 FROM notifications WHERE conv_id=? AND message_id>?"
                " AND destinataire<>?", (conv_id, lu, conv["email"] or "")).fetchone()
            if deja:
                return
            dests = []
            # `agent=1` is not decoration: a plain user also reads every box, so
            # their `boxes` would match and they would receive the team's mail.
            for r in conn.execute("SELECT email, boxes FROM preferences"
                                  " WHERE mail='oui' AND email<>'' AND agent='1'").fetchall():
                boites = {b.strip() for b in (r["boxes"] or "").split(",") if b.strip()}
                if conv["box"] in boites and r["email"] not in dests:
                    dests.append(r["email"])
            if not dests:
                return
            listes = ", ".join(dests)
            sujet = _sujet_mail(f"Nouveau message — « {conv['subject'] or 'sans sujet'} »")
            insere, simulation = _tracer(conn, conv_id, message_id, listes, sujet, cfg)
            if not insere:
                return
        corps = corps_mail_sav(conv["subject"] or "", _lien_conversation(conv_id))
        _expedier(listes, sujet, corps, simulation, message_id, marque="[mail simulé S.A.V.]")
    except Exception as e:      # a notification never breaks a message
        log("erreur", f"[mail] erreur inattendue côté S.A.V. : {type(e).__name__}: {e}")
        _oublier_notification(message_id)


def notifier_sav_async(conv_id, message_id):
    """Same reasoning as `notifier_mail_async`: never hold the answer for a
    SMTP server, and never lose the database write if it fails."""
    threading.Thread(target=notifier_sav, args=(conv_id, message_id),
                     daemon=True, name="mail-sav").start()


def reglages(conn):
    """All the settings, default values included."""
    out = {k: v[0] for k, v in REGLAGES.items()}
    for r in conn.execute("SELECT key, value FROM settings").fetchall():
        if r["key"] in out:
            out[r["key"]] = r["value"]
    return out


def ecrire_reglage(conn, cle, valeur):
    conn.execute(
        "INSERT INTO settings(key, value, updated_at) VALUES(?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (cle, str(valeur), int(time.time())),
    )


def cloturer_inactives(conn, jours, cfg=None, boites=None):
    """Closes the conversations inactive for `jours` — but NEVER a
    conversation whose last non-automatic message comes from the user:
    that would erase a request left without answer, exactly what the
    product is meant not to lose. Returns the number of closed conversations.

    The closure leaves a last message to the user (`auto=1`), so that they
    know the case is closed instead of discovering it by no longer being able
    to write. The delay is in DAYS: at the scale of a family support team, the hour
    is a wrong unit, and a config in hours invites a mistake by a
    factor of 24."""
    if jours <= 0:
        return 0
    seuil = int(time.time()) - jours * 86400
    # Restriction to the allowed boxes: without it, a token limited to one box
    # closed the inactive cases of all the others. `boites=None` (the background
    # loop) keeps the instance scope, which is the policy of the deployment.
    filtre = ""
    params = [seuil]
    if boites is not None:
        boites = sorted(boites)
        if not boites:
            return 0
        filtre = " AND c.box IN (" + ",".join("?" * len(boites)) + ")"
        params += boites
    ids = [r["id"] for r in conn.execute(
        """
        SELECT c.id FROM conversations c
        WHERE c.status='open' AND c.updated_at < ?""" + filtre + """
          AND c.id NOT IN (
            SELECT c2.id FROM conversations c2
            JOIN messages m ON m.id = (SELECT MAX(id) FROM messages
                                       WHERE conv_id=c2.id AND auto=0)
            WHERE m.role='user'
          )
        """, tuple(params)).fetchall()]
    if not ids:
        return 0
    now = int(time.time())
    for i in ids:
        conn.execute("UPDATE conversations SET status='closed' WHERE id=?", (i,))
        # Each case has its owner, therefore its language: the closure message
        # is written in the one of the person concerned, not in the one of
        # the administrator who set the delay.
        if cfg:
            prop = conn.execute("SELECT owner FROM conversations WHERE id=?", (i,)).fetchone()
            texte = texte_reglage(cfg, "cloture_texte",
                                  langue_de_user(conn, prop["owner"] if prop else ""))
            if texte:
                conn.execute(
                    "INSERT INTO messages(conv_id, author, role, auto, topic, body, created_at)"
                    " VALUES(?,?,?,?,?,?,?)", (i, "", "sav", 1, "", texte, now))
    return len(ids)


def boucle_cloture():
    """Background thread: checks the setting and closes what must be closed.

    Why a thread and not a task at read time: the metrics and the alerts must
    see the real state, otherwise a conversation closed at night would stay
    counted "open" until the next visit of a user."""
    while True:
        try:
            with tx() as conn:
                cfg = reglages(conn)
                jours = int(cfg.get("cloture_auto_jours") or 0)
                n = cloturer_inactives(conn, jours, cfg)
                if n:
                    log("normal", f"clôture automatique : {n} conversation(s) fermée(s) après {jours} j")
            purger_pieces_orphelines()
        except Exception as e:      # a background error must not kill the thread
            log("erreur", f"clôture automatique en erreur : {type(e).__name__}: {e}")
        time.sleep(900)             # every 15 minutes


def _migrer_v2(conn, reprise):
    """v2: creates the full schema. The v1 tables are renamed BEFORE
    `executescript`, otherwise `CREATE TABLE IF NOT EXISTS messages` leaves
    the old one in place and the index on `conv_id` fails (`no such column`)."""
    if reprise:
        conn.execute("ALTER TABLE threads RENAME TO threads_v1")
        conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='messages'"
        ).fetchone() and conn.execute("ALTER TABLE messages RENAME TO messages_v1")
    conn.executescript(SCHEMA_V2)
    _seed_boxes(conn)


def _migrer_v2_reprise(conn, reprise):
    """v2: a v1 database (threads/messages per owner) is taken over as one
    conversation per thread, in the first box: the copy costs three queries,
    and the existing trials are not to be thrown away on principle.

    Called at this point of the sequence because the statement order must
    stay the one the historical code ran."""
    if reprise:
        for t in conn.execute("SELECT * FROM threads_v1").fetchall():
            cur = conn.execute(
                "INSERT INTO conversations(box, owner, display_name, email, subject, topic,"
                " created_at, updated_at, user_read_upto, agent_read_upto)"
                " VALUES(?,?,?,?,?,?,?,?,?,?)",
                (DEFAULT_BOX, t["owner"], t["display_name"], t["email"],
                 "Première conversation", DEFAULT_TOPIC, t["created_at"], t["created_at"],
                 t["user_read_upto"], t["agent_read_upto"]),
            )
            conn.execute(
                "INSERT INTO messages(conv_id, author, role, topic, body, created_at)"
                " SELECT ?, author, role, ?, body, created_at FROM messages_v1"
                " WHERE owner=? ORDER BY id",
                (cur.lastrowid, DEFAULT_TOPIC, t["owner"]),
            )
        conn.execute("DROP TABLE IF EXISTS messages_v1")
        conn.execute("DROP TABLE threads_v1")


def _migrer_v3(conn):
    """v3: `sujet` on notifications and `auto` on messages, for a database
    that already exists."""
    # v3: `auto` column (acknowledgements) on a database that already exists. ALTER has
    # no `IF NOT EXISTS`, so the real schema is queried.
    cols_notif = {r["name"] for r in conn.execute("PRAGMA table_info(notifications)")}
    if cols_notif and "sujet" not in cols_notif:
        conn.execute("ALTER TABLE notifications ADD COLUMN sujet TEXT NOT NULL DEFAULT ''")
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(messages)")}
    if "auto" not in cols:
        conn.execute("ALTER TABLE messages ADD COLUMN auto INTEGER NOT NULL DEFAULT 0")


def _migrer_v4(conn):
    """v4: default settings, closure delay in days, obsolete texts removed."""
    for cle, (val, _) in REGLAGES.items():
        conn.execute("INSERT OR IGNORE INTO settings(key, value, updated_at) VALUES(?,?,?)",
                     (cle, val, int(time.time())))
    # The closure delay went from hours to days: an already
    # set value is converted (rounded up) then the old key disappears,
    # so that an existing setting is not silently lost.
    ancien = conn.execute(
        "SELECT value FROM settings WHERE key='cloture_auto_heures'").fetchone()
    if ancien and str(ancien["value"]).strip().isdigit() and int(ancien["value"]) > 0:
        jours = (int(ancien["value"]) + 23) // 24
        conn.execute("UPDATE settings SET value=? WHERE key='cloture_auto_jours' AND value='0'",
                     (str(jours),))
    conn.execute("DELETE FROM settings WHERE key='cloture_auto_heures'")
    # A setting left at the OLD default value follows the new one: otherwise
    # a careful text would never reach someone who has customised
    # nothing. A value modified by the user is not touched.
    # The six texts are now stored BY LANGUAGE (`accuse_texte_fr`...).
    # The old monolingual keys are removed, not copied over: their
    # content was a default, and letting it pass for a customisation
    # would freeze a language the administrator never chose.
    conn.execute("""DELETE FROM settings WHERE key IN (
            'accuse_texte', 'cloture_texte', 'mail_texte_reponse',
            'mail_texte_cloture', 'mail_texte_resume', 'mail_signature')""")


def _migrer_v5(conn):
    """v5: topics table, seeded from `BOUEE_TOPICS` on a new database."""
    # v5: the labels leave the YAML for the database. They are
    # usage settings — one is added the day a device is
    # connected, without rebuilding the container. `BOUEE_TOPICS` now only serves
    # to seed a new database.
    conn.executescript("""
            CREATE TABLE IF NOT EXISTS topics (
                id       TEXT PRIMARY KEY,
                label    TEXT NOT NULL,
                position INTEGER NOT NULL
            );
        """)
    if not conn.execute("SELECT COUNT(*) FROM topics").fetchone()[0]:
        for i, t in enumerate(TOPICS):
            conn.execute(
                "INSERT OR IGNORE INTO topics(id, label, position) VALUES(?,?,?)",
                (t["id"], t["label"], i))


def _migrer_v6(conn):
    """v6: agent tokens, then the machine role renamed to `agent`."""
    # v6: agent tokens. The clear token is NEVER stored — only its
    # SHA-256 fingerprint is, as for an API key. A copy of the database
    # therefore does not allow authenticating.
    conn.execute("""
            CREATE TABLE IF NOT EXISTS agent_tokens (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                name       TEXT NOT NULL UNIQUE,
                hash       TEXT NOT NULL,
                boxes      TEXT NOT NULL DEFAULT '',
                topics     TEXT NOT NULL DEFAULT '',
                can_close  INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                last_used  INTEGER
            )
        """)

    # v6 too: the machine role carried a proper name in the first
    # version, the one of the agent installed originally. Published software
    # cannot depend on the name of a particular agent: the historical value
    # is kept in the SQL below (some databases still have it), but
    # everything written here is now called `agent`.
    # SQLite does not modify a CHECK constraint in place: the table is
    # rebuilt and the value renamed.
    sql_messages = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='messages'"
    ).fetchone()
    # The condition bears on the SCHEMA, not on a value: every database whose
    # constraint does not yet accept `agent` is rebuilt, whatever
    # name the machine role carried. No proper name hard-coded.
    if sql_messages and "'agent'" not in (sql_messages["sql"] or ""):
        conn.execute("""
                CREATE TABLE messages_v6 (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    conv_id    INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    author     TEXT NOT NULL,
                    role       TEXT NOT NULL CHECK (role IN ('user','sav','agent')),
                    auto       INTEGER NOT NULL DEFAULT 0,
                    topic      TEXT NOT NULL DEFAULT '',
                    body       TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                )
            """)
        conn.execute("""
                INSERT INTO messages_v6(id, conv_id, author, role, auto, topic, body, created_at)
                SELECT id, conv_id, author,
                       CASE WHEN role IN ('user','sav') THEN role ELSE 'agent' END,
                       auto, topic, body, created_at
                FROM messages
            """)
        conn.execute("DROP TABLE messages")
        conn.execute("ALTER TABLE messages_v6 RENAME TO messages")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conv_id, id)")
        log("normal", "migration v6 : le rôle machine devient « agent »")


def _migrer_v7(conn):
    """v7: per-user language preference."""
    # Language chosen by each user. This table exists because a
    # mail is written from the browser of the person answering: without
    # a recorded preference, the server cannot know in which
    # language to write to the recipient.
    conn.execute("""CREATE TABLE IF NOT EXISTS preferences (
            user       TEXT PRIMARY KEY,
            langue     TEXT NOT NULL,
            updated_at INTEGER NOT NULL
        )""")


def _migrer_v8(conn):
    """v8: a photo attached to a message. The bytes stay on disk.

    Only the reference is in the database. Storing the image in this file would
    make every read of `exporter.py` — a copy of db + wal + shm every 15 s —
    carry megabytes it never looks at.
    """
    conn.execute("""CREATE TABLE IF NOT EXISTS pieces (
            ref        TEXT PRIMARY KEY,
            conv_id    INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            msg_id     INTEGER REFERENCES messages(id) ON DELETE CASCADE,
            mime       TEXT NOT NULL,
            taille     INTEGER NOT NULL,
            created_at INTEGER NOT NULL
        )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pieces_msg ON pieces(msg_id)")


def _migrer_v9(conn):
    """v9: two personal preferences next to the language.

    `''` means "no choice, follow the instance": the mail follows `mail_actif`,
    the acknowledgement is written. A row may carry an empty language — someone
    who only chose their mail — and `pref_user` reads it back as "no
    preference": the empty string is never a language on offer.

    `email` and `boxes` are not preferences: they are what Authelia declares
    about the person, kept here because a mail leaves without a request — at
    sending time there is no proxy to ask who is who, nor which boxes they see.
    """
    # Every migration replays on each start: adding a column twice raises
    # `duplicate column name`, and the application then refuses to boot — the
    # suite caught it on the second launch (test_v25, 2026-12-02).
    colonnes = {r["name"] for r in conn.execute("PRAGMA table_info(preferences)")}
    for nom in ("mail", "accuse", "email", "boxes", "agent"):
        if nom not in colonnes:
            conn.execute(f"ALTER TABLE preferences ADD COLUMN {nom} TEXT NOT NULL DEFAULT ''")


def init_db():
    """Runs the migrations in the historical order, one function per version,
    then stamps the database at v9.

    That order is the order the statements have always run in: the migrations
    replay on an existing database, so it is not to be sorted by version number.
    Adding a migration is one more `_migrer_vN` function and one more call here,
    before the final `PRAGMA user_version`."""
    with tx() as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        v1 = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='threads'"
        ).fetchone()
        reprise = bool(v1) and version < 2 and "owner" in {
            r["name"] for r in conn.execute("PRAGMA table_info(threads)")
        }
        _migrer_v2(conn, reprise)
        _migrer_v5(conn)
        _migrer_v6(conn)
        _migrer_v3(conn)
        _migrer_v4(conn)
        _migrer_v2_reprise(conn, reprise)
        _migrer_v7(conn)
        _migrer_v8(conn)
        _migrer_v9(conn)
        # One-off catch-up, without any schema change: the cases already closed
        # when this rule appeared must not all reappear in the users' current
        # list. Their unread marker is pushed to the last message, once; a flag
        # in `settings` keeps the operation from ever replaying.
        if not conn.execute(
                "SELECT 1 FROM settings WHERE key='clos_rattrapage'").fetchone():
            conn.execute(
                "UPDATE conversations SET user_read_upto=("
                " SELECT COALESCE(MAX(m.id),0) FROM messages m"
                "  WHERE m.conv_id=conversations.id)"
                " WHERE status='closed'")
            conn.execute(
                "INSERT OR REPLACE INTO settings(key, value, updated_at)"
                " VALUES('clos_rattrapage','1',?)", (int(time.time()),))
        conn.execute("PRAGMA user_version=9")


# ---------- helpers ---------------------------------------------------------
def booleen(v):
    return str(v).strip().lower() in ("1", "true", "oui", "yes", "on")


def _liste(valeur):
    """List or CSV -> set. A JSON array and an "a,b" string are
    accepted indifferently: the API stays simple for n8n as for curl."""
    if isinstance(valeur, list):
        return {str(x).strip() for x in valeur if str(x).strip()}
    return {x.strip() for x in str(valeur or "").split(",") if x.strip()}


def _csv(valeur):
    """CSV list -> set, or None when it is empty: None means "everything".
    The empty/absent distinction matters: it decides an access or a filter."""
    v = {x.strip() for x in (valeur or "").split(",") if x.strip()}
    return v or None


EXT_PIECE = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}


def _champ(data, cle, defaut="", maxi=0):
    """One text field of a JSON body: stripped, truncated, defaulted.

    Nine places wrote `str(data.get("x") or "").strip()[:MAX]` by hand. One
    definition means one behaviour — and a default is only a default: a falsy
    value falls back exactly as before.
    """
    valeur = str((data or {}).get(cle) or defaut).strip()
    return valeur[:maxi] if maxi else valeur


def type_image(brut):
    """Real type of an image, read from its magic bytes.

    The `Content-Type` announced by the client is never used: it is written by
    the caller, and a text file renamed `photo.jpg` would pass with it.
    """
    if brut[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if brut[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if brut[:4] == b"RIFF" and brut[8:12] == b"WEBP":
        return "image/webp"
    return None


def chemin_piece(ref, mime):
    """`pieces/<2 first characters>/<ref><ext>`.

    The reference is a random token: the client's file name is never used, so
    no path traversal and no collision. The sub-folder keeps a directory of a
    few thousand entries usable.
    """
    return os.path.join(PIECES_DIR, ref[:2], ref + EXT_PIECE.get(mime, ".jpg"))


def _effacer_piece(ref, mime):
    try:
        os.remove(chemin_piece(ref, mime))
    except OSError:
        pass


def purger_pieces_orphelines(jours=1):
    """Deletes the photos uploaded but never sent.

    Upload and message are two requests: closing the tab in between leaves a
    file nobody will ever see again. It is the only growth of the feature that
    the chat does not control by itself.
    """
    limite = int(time.time()) - jours * 86400
    with tx() as conn:
        rows = conn.execute("SELECT ref, mime FROM pieces WHERE msg_id IS NULL"
                            " AND created_at<?", (limite,)).fetchall()
        for r in rows:
            conn.execute("DELETE FROM pieces WHERE ref=?", (r["ref"],))
    for r in rows:
        _effacer_piece(r["ref"], r["mime"])
    if rows:
        log("normal", f"{len(rows)} photo(s) jamais envoyée(s) supprimée(s)")
    return len(rows)


def jetons_agents_existent():
    """True as soon as one agent token is stored.

    The historical token (`BOUEE_TOKEN`, "all the boxes", revocable from nowhere)
    is a bootstrap for a fresh install. Accepting it next to real tokens makes
    revocation ineffective — and when both carry the same value, revoking the
    named token silently hands over to the wider path instead of cutting access
    (measured on 2026-12-02: revoked token answered 200). Hence: the bootstrap
    only works while the table is empty. A failed read refuses it rather than
    opening a door.
    """
    try:
        with tx() as conn:
            return conn.execute("SELECT 1 FROM agent_tokens LIMIT 1").fetchone() is not None
    except sqlite3.Error:
        return True


def jeton_agent(jeton):
    """Identity carried by a named token, or None. The fingerprint is compared in
    SQL on a dedicated column: the clear token exists nowhere in the database."""
    empreinte = hashlib.sha256(jeton.encode("utf-8")).hexdigest()
    with tx() as conn:
        row = conn.execute("SELECT * FROM agent_tokens WHERE hash=?", (empreinte,)).fetchone()
        if not row:
            return None
        maintenant = int(time.time())
        # last_used is written at most once per minute: without that, every
        # HTTP request would do a useless write in the database.
        if not row["last_used"] or maintenant - row["last_used"] > 60:
            conn.execute("UPDATE agent_tokens SET last_used=? WHERE id=?",
                         (maintenant, row["id"]))
        return {"id": row["id"], "name": row["name"],
                "boxes": _csv(row["boxes"]), "topics": _csv(row["topics"]),
                "can_close": bool(row["can_close"])}


class EcriturePerdue(Exception):
    """The message read back does not match what was written: we do not acknowledge
    receipt of a message we would not be able to find again."""


class Handler(BaseHTTPRequestHandler):
    server_version = "bouee"
    # False on the machine agents listener: header identity is
    # refused there, only a token speaks.
    accepte_entetes = True

    # ---------- tools ----------------------------------------------------
    def _json(self, code, payload):
        # The error messages go in clear to the interface: they are
        # translated here, in a single place, rather than at the forty-five places
        # that produce them. The language is resolved at the start of the request.
        if isinstance(payload, dict) and isinstance(payload.get("error"), str):
            payload = dict(payload, error=_traduire_erreur(payload["error"],
                                                           getattr(self, "_langue", None)))
        raw = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _corps(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY:
            return None
        try:
            return json.loads(self.rfile.read(length).decode("utf-8", "replace"))
        except (ValueError, UnicodeDecodeError):
            return None

    def identity(self):
        auth = self.headers.get("Authorization") or ""
        if auth.startswith("Bearer "):
            jeton = auth[7:].strip()
            nomme = jeton_agent(jeton) if jeton else None
            if nomme:
                return {"user": nomme["name"], "name": nomme["name"], "email": "",
                        "agent": True, "bot": True, "groups": set(AGENT_GROUPS),
                        "boxes": nomme["boxes"], "topics": nomme["topics"],
                        "can_close": nomme["can_close"], "token_id": nomme["id"]}
            # Compatibility: the old single token of the environment variable.
            # It means "all the boxes" and cannot manage other tokens.
            if BOT_TOKEN and secrets.compare_digest(jeton, BOT_TOKEN):
                if jetons_agents_existent():
                    log("normal", "[jeton] jeton historique refusé : des jetons d'agent existent")
                    return None
                name = (self.headers.get("X-Bouee-Actor") or "agent").strip()[:64]
                return {"user": name, "name": name, "email": "", "agent": True,
                        "bot": True, "groups": set(AGENT_GROUPS),
                        "boxes": None, "topics": None, "can_close": True,
                        "token_id": None}
        # Header identity is only trusted if the request comes from a proxy
        # declared. Without this check, any container of the internal network
        # could claim to be `julien` + `sav` — measured on 2026-11-27, the
        # Hermes container shares `bouee_agent` with this application.
        if not self.accepte_entetes:
            return None
        if not (DEMO or self._vient_du_proxy()):
            return None
        user = (self.headers.get(HDR_USER) or "").strip()
        if not user:
            if DEMO:
                return {"user": "demo", "name": "Démonstration", "email": "",
                        "agent": True, "bot": False, "groups": set(AGENT_GROUPS)}
            return None
        groupes = re.split(r"[,;]", self.headers.get(HDR_GROUPS) or "")
        groups = {(g or "").strip() for g in groupes if (g or "").strip()}
        return {
            "user": user,
            "name": (self.headers.get(HDR_NAME) or user).strip(),
            "email": (self.headers.get(HDR_EMAIL) or "").strip(),
            "agent": bool(groups & AGENT_GROUPS),
            "bot": False,
            "groups": groups,
        }

    def _vient_du_proxy(self):
        """True if the request comes from an address declared as a proxy."""
        client = (self.client_address[0] if self.client_address else "").strip()
        if not client:
            return False
        if client in ips_proxy():
            return True
        # Recreated proxy: a re-resolution is forced, once only, before refusing.
        _IPS_PROXY["at"] = 0.0
        return client in ips_proxy()

    def _sav_humain(self, ident):
        """Human support team: neither a plain user, nor a machine token holder.

        Distinction that was missing: a token carries `agent` AND `bot`, so the guard
        "are you support team?" opened the configuration, the announcements and the
        labels to it — measured on 2026-11-27 (21 weak guards against 5 strict).
        """
        return bool(ident and ident.get("agent") and not ident.get("bot"))

    def log_message(self, fmt, *args):
        """Request logging, filtered by level.

        In `normal`, reads are silenced: the front polls twice
        every 4 s per open tab. What remains are the writes (POST, PATCH,
        DELETE) and the error responses — precisely what we want to see.
        """
        seuil = _SEUIL[NIVEAU_LOG]
        if seuil == 0:
            return
        # `log_request` passes ('"GET /x HTTP/1.1"', 404, '-'): the code is the
        # first integer of the arguments, not the first argument (which is the
        # request line). Searching naively in args[0] made the 4xx
        # silent — measured on 2026-11-27.
        # `log_request` calls `log_message` with the code already converted to
        # STRING ('404'), and the request line as first argument. One must
        # therefore attempt the conversion of every argument.
        code = 0
        for argument in args:
            try:
                valeur = int(str(argument)[:3])
            except (ValueError, TypeError):
                continue
            if 100 <= valeur <= 599:
                code = valeur
                break
        if seuil == 1 and self.command not in ("POST", "PATCH", "DELETE") and code < 400:
            return
        print(f"{self.address_string()} — {fmt % args}", flush=True)

    def _limit(self, user):
        now = time.time()
        seen = [t for t in _rate.get(user, []) if now - t < 60]
        if len(seen) >= RATE_PER_MIN:
            _rate[user] = seen
            return False
        seen.append(now)
        _rate[user] = seen
        if len(_rate) > RATE_PLAFOND:
            _purger_rate(now)
        return True

    def _boites_lues(self, ident):
        """Boxes that this identity may read: all of them for an agent whose
        groups cover them, its own conversations otherwise."""
        if not ident["agent"]:
            return set(BOX_BY_ID)
        restreintes = ident.get("boxes")
        if restreintes is not None:
            return {b["id"] for b in BOXES if b["id"] in restreintes}
        return {b["id"] for b in BOXES if b["groups"] & ident["groups"]} or set()

    def _peut_lire(self, ident, conv):
        if conv is None:
            return False
        # A token holder is named after the token: the equality of `owner`
        # made them read the conversations of a namesake, outside their boxes.
        if not ident.get("bot") and conv["owner"] == ident["user"]:
            return True
        return ident["agent"] and conv["box"] in self._boites_lues(ident)

    def _ouverture(self, ident, data):
        """Shared validation of a case opening: box, label, subject, body.

        Returns `(valeurs, None)` or `(None, (code, payload))`. The refusal is
        written by the caller, in one place — the router's rule since the audit of
        2026-11-27: `_json` writes the response and returns None, so a guard
        returning it would let the handler run anyway.
        """
        box = _champ(data, "box", DEFAULT_BOX)
        if box not in BOX_BY_ID:
            return None, (400, {"error": "boîte inconnue"})
        if ident.get("bot") and box not in self._boites_lues(ident):
            return None, (403, {"error": "boîte hors de votre périmètre"})
        topic = _champ(data, "topic", DEFAULT_TOPIC)
        if topic not in ids_topics_db():
            return None, (400, {"error": "étiquette inconnue"})
        sujet = _champ(data, "subject", maxi=MAX_SUJET)
        corps = _champ(data, "body")
        if not corps:
            return None, (400, {"error": "message vide"})
        if len(corps) > MAX_MSG:
            return None, (413, {"error": "message trop long"})
        if not sujet:
            sujet = corps.splitlines()[0][:MAX_SUJET]
        return {"box": box, "topic": topic, "sujet": sujet, "corps": corps}, None

    def _conv(self, conn, conv_id):
        return conn.execute("SELECT * FROM conversations WHERE id=?", (conv_id,)).fetchone()

    # ---------- routes ---------------------------------------------------
    # ---------- routing ---------------------------------------------------
    # One table instead of twenty chained `if`: adding a route is one line, and
    # reading the table shows the whole API at once. Order matters — the first
    # pattern that matches wins, so a literal segment must come before the
    # `None` capture of the same depth (`api/topics/importer` before
    # `api/topics/<id>`).
    #
    # Pattern: tuple of segments, `None` captures one. Guard: policy checked
    # before the handler. Handlers are called as f(self, ident, captures, query);
    # they write their own response and return None, like `_json` — hence the
    # sentinel: `None` cannot mean "no route".
    SANS_ROUTE = object()

    # Pages served without authentication: the reverse proxy has already
    # authenticated the visitor, and a page needs its own JavaScript to fetch
    # the identity. `i18n.js` and `ui.js` are ordinary files of the same
    # volume — without their route they fell into a 404, and the pages stayed
    # in French with their helpers undefined.
    PAGES = {
        "/": "index.html",
        "/config": "config.html",
        "/messages": "messages.html",
        "/notifs": "notifs.html",
        "/i18n.js": "i18n.js",
        "/ui.js": "ui.js",
        # Views meant to be embedded in another dashboard (iframe): no logic of
        # their own, everything comes from /api/notifs, so they behave the same
        # everywhere.
        "/embed/banner": "embed-banner.html",
        "/embed/bell": "embed-bell.html",
    }

    ROUTES = (
        # ---- readings
        ("GET", ("api", "me"),
         lambda s, i, c, q: s.get_me(i), None),
        ("GET", ("api", "config"),
         lambda s, i, c, q: s.get_config(), "sav"),
        ("GET", ("api", "annonces"),
         lambda s, i, c, q: s.list_annonces(i), None),
        ("GET", ("api", "notifs"),
         lambda s, i, c, q: s.list_notifs(i), None),
        ("GET", ("api", "recherche"),
         lambda s, i, c, q: s.rechercher(i, q), None),
        ("GET", ("api", "owners"),
         lambda s, i, c, q: s.list_owners(), "sav"),
        ("GET", ("api", "agents"),
         lambda s, i, c, q: s.list_agents(), "agent_bot"),
        # A photo is a GET on its own reference: the image tag loads it, and
        # the access check is replayed there — the folder is only storage.
        ("GET", ("api", "pieces", None),
         lambda s, i, c, q: s.get_piece(i, c[0]), None),
        ("GET", ("api", "conversations"),
         lambda s, i, c, q: s.list_conversations(i, q), None),
        ("GET", ("api", "unanswered"),
         lambda s, i, c, q: s.list_unanswered(i), "agent"),
        ("GET", ("api", "conversations", None, "messages"),
         lambda s, i, c, q: s.get_messages(i, c[0], q), None),
        # Export is a GET, not a POST: it is a download. The produced file is
        # directly re-importable, so it serves as a format model.
        ("GET", ("api", "topics", "exporter"),
         lambda s, i, c, q: s.export_topics(i), "agent"),
        # ---- writings
        ("POST", ("api", "preferences"),
         lambda s, i, c, q: s.post_preferences(i), None),
        ("POST", ("api", "config"),
         lambda s, i, c, q: s.post_config(i), "sav"),
        # A token carrying `can_close` has this right: it is post_cloture()
        # that requires it, with the scope of its boxes. Refusing it here would
        # make `can_close` have no effect on that token.
        ("POST", ("api", "config", "cloture"),
         lambda s, i, c, q: s.post_cloture(i), "agent"),
        ("POST", ("api", "annonces"),
         lambda s, i, c, q: s.post_annonce(i), "sav"),
        ("POST", ("api", "annonces", None, "vue"),
         lambda s, i, c, q: s.marquer_annonce_vue(i, c[0]), None),
        ("POST", ("api", "annonces", None, "retirer"),
         lambda s, i, c, q: s.retirer_annonce(i, c[0]), "sav"),
        ("POST", ("api", "agents"),
         lambda s, i, c, q: s.creer_agent(i), "agent_bot"),
        ("POST", ("api", "agents", None, "supprimer"),
         lambda s, i, c, q: s.supprimer_agent(i, c[0]), "agent_bot"),
        ("POST", ("api", "agent", "message"),
         lambda s, i, c, q: s.post_agent_message(i), "agent"),
        ("POST", ("api", "conversations"),
         lambda s, i, c, q: s.create_conversation(i), None),
        ("POST", ("api", "conversations", None, "piece"),
         lambda s, i, c, q: s.post_piece(i, c[0]), None),
        ("POST", ("api", "conversations", None, "messages"),
         lambda s, i, c, q: s.post_message(i, c[0]), None),
        # A photo sent while opening a case: it is uploaded to the conversation,
        # then hung on the message that already exists.
        ("POST", ("api", "conversations", None, "messages", None, "piece"),
         lambda s, i, c, q: s.rattacher_piece(i, c[0], c[1]), None),
        ("POST", ("api", "conversations", None, "close"),
         lambda s, i, c, q: s.set_status(i, c[0], "closed"), None),
        # Labels: a usage setting, reserved to the support team. The list stays
        # closed — that is what makes it countable and filterable — but it is
        # edited here now, no longer in the container YAML.
        ("POST", ("api", "topics", "importer"),
         lambda s, i, c, q: s.importer_topics(), "sav"),
        ("POST", ("api", "topics"),
         lambda s, i, c, q: s.creer_topic(), "sav"),
        ("POST", ("api", "topics", None),
         lambda s, i, c, q: s.renommer_topic(c[0]), "sav"),
        ("POST", ("api", "topics", None, "supprimer"),
         lambda s, i, c, q: s.supprimer_topic(c[0]), "sav"),
    )

    def _autorise(self, garde, ident):
        """True when the policy lets the caller through. Pure predicate.

        It must NOT return the response of `_json`: that writes to the socket
        and returns None, so `refus is None` was true for a refusal too — the
        403 was sent and the handler ran anyway (measured 2026-11-27: an
        announcement created by a plain user, while the test's 403 assertion
        stayed green because it only looked at the status code). The 403 is
        written by the caller, in one place.
        """
        if garde is None:
            return True
        if garde == "sav":
            return bool(self._sav_humain(ident))
        if garde == "agent":
            return bool(ident["agent"])
        if garde == "agent_bot":
            return bool(ident["agent"]) and not ident["bot"]
        return True

    def _router(self, verbe, parts, ident, query):
        """Walk ROUTES once; returns SANS_ROUTE when nothing matches."""
        for v, motif, appel, garde in self.ROUTES:
            if v != verbe or len(motif) != len(parts):
                continue
            captures = []
            for m, p in zip(motif, parts):
                if m is None:
                    captures.append(p)
                elif m != p:
                    break
            else:
                if not self._autorise(garde, ident):
                    return self._json(403, {"error": "réservé au S.A.V."})
                return appel(self, ident, captures, query)
        return self.SANS_ROUTE

    def do_GET(self):
        u = urlparse(self.path)
        path = u.path.rstrip("/") or "/"
        query = parse_qs(u.query)

        if path == "/health":
            # A container running with an unreadable database is not in health:
            # the database is queried, not only the process.
            try:
                with tx() as conn:
                    conn.execute("SELECT 1 FROM conversations LIMIT 1").fetchall()
                return self._json(200, {"ok": True, "db": "ok"})
            except Exception as e:
                return self._json(503, {"ok": False, "db": type(e).__name__})

        ident = self.identity()
        self._langue = self.langue(ident)
        page = self.PAGES.get(path)
        if page:
            return self.serve_static(page)
        if ident is None:
            return self._json(401, {"error": "non authentifié"})
        parts = [unquote(p) for p in path.split("/") if p]

        # The language dictionary is a file under `static/i18n/`: its suffix
        # decides, which the segment table below cannot express.
        if len(parts) == 2 and parts[0] == "i18n" and parts[1].endswith((".json", ".js")):
            langue = langue_demandee(parts[1].rsplit(".", 1)[0])
            if not langue:
                return self._json(404, {"error": "langue non proposée"})
            if parts[1].endswith(".js"):
                return self.serve_i18n_js(langue)
            return self.serve_static(f"i18n/{langue}.json")

        reponse = self._router("GET", parts, ident, query)
        if reponse is self.SANS_ROUTE:
            return self._json(404, {"error": "not found"})
        return reponse

    def do_POST(self):
        path = urlparse(self.path).path.rstrip("/")
        ident = self.identity()
        if ident is None:
            return self._json(401, {"error": "non authentifié"})
        self._langue = self.langue(ident)
        parts = [unquote(p) for p in path.split("/") if p]

        reponse = self._router("POST", parts, ident, None)
        if reponse is self.SANS_ROUTE:
            return self._json(404, {"error": "not found"})
        return reponse


    def get_me(self, ident):
        with tx() as conn:
            etiquettes = lire_topics(conn)
            boites = self._boites_lues(ident)
            _memoriser_contact(conn, ident, boites)
            pref = pref_user(conn, ident["user"])
            mail_instance = reglages(conn).get("mail_actif") == "1"
        return self._json(200, {
            "user": ident["user"], "name": ident["name"], "agent": ident["agent"],
            "boxes": [{"id": b["id"], "label": b["label"]} for b in BOXES],
            "topics": etiquettes,
            "titre": TITRE,
            # The language and the list: the selector only appears if the
            # instance offers several. A recorded preference wins over the
            # browser header, which only serves for the first contact.
            "langue": self.langue(ident),
            "langues": list(LANGUES),
            # Personal preferences, and whether the instance allows mails at all:
            # the settings page must be able to explain an inactive box without
            # opening `/api/config`, which stays reserved to the support team.
            "mail": pref["mail"], "accuse": pref["accuse"],
            "mail_instance": mail_instance,
            # The address the identity provider declared. Shown to its owner
            # only: the settings page warns when there is none, because a mail
            # without an address is a box that does nothing.
            "email": pref["email"],
            "lu": sorted(boites),
        })

    def export_topics(self, ident):
        """Label list as a downloadable JSON file, directly re-importable."""
        with tx() as conn:
            etiquettes = [{"id": t["id"], "label": t["label"]}
                          for t in lire_topics(conn)]
        corps = json.dumps({"etiquettes": etiquettes}, ensure_ascii=False,
                           indent=2).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Disposition",
                         'attachment; filename="bouee-etiquettes.json"')
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    # ---------- implementations ------------------------------------------
    def langue(self, ident):
        """Language of reading and writing for this user.

        Order: recorded preference, then the `Accept-Language` of the browser,
        then the fallback language of the instance. The preference comes first
        because it alone survives a change of workstation — and because it is
        the only usable source when writing to someone else.
        """
        # The cookie is set on every language choice. It avoids one SQLite
        # read per request — the front polls twice every 4 s.
        m = re.search(r"(?:^|;\s*)bouee_langue=([a-z]{2})", self.headers.get("Cookie") or "")
        if m and m.group(1) in LANGUES:
            return m.group(1)
        # `bot`, not `agent`: a human of the support team is marked `agent` too,
        # and must be able to read in their language.
        if ident and not ident.get("bot"):
            try:
                with tx() as conn:
                    preferee = pref_user(conn, ident["user"])["langue"]
                if preferee:
                    return preferee
            except Exception as e:
                log("erreur", f"lecture de la préférence de langue : {e}")
        for morceau in (self.headers.get("Accept-Language") or "").split(","):
            trouve = langue_demandee(morceau.split(";")[0])
            if trouve:
                return trouve
        return LANGUE_REPLI

    def post_preferences(self, ident):
        data = self._corps()
        if data is None:
            return self._json(400, {"error": "format invalide"})
        # Only machine tokens are refused. A human of the support team is marked
        # `agent` too: distinguish them on `bot`, otherwise the staff could not
        # choose their language nor their mails.
        if ident.get("bot"):
            return self._json(403, {"error": "réservé aux utilisateurs"})
        choix = {}
        if "langue" in data:
            langue = langue_demandee(data.get("langue"))
            if not langue:
                return self._json(400, {"error": "langue non proposée",
                                        "langues": list(LANGUES)})
            choix["langue"] = langue
        for cle in ("mail", "accuse"):
            if cle in data:
                valeur = str(data.get(cle) or "").strip().lower()
                if valeur not in ("", "oui", "non"):
                    return self._json(400, {"error": "valeur attendue : oui, non, ou vide"})
                choix[cle] = valeur
        if not choix:
            return self._json(400, {"error": "aucune préférence à enregistrer"})
        # Read, merge, write: sending only `mail` must not wipe the language.
        # An empty language is legal in the table — someone who only chose their
        # mail — and `pref_user` reads it back as "no preference".
        with tx() as conn:
            actuel = pref_user(conn, ident["user"])
            actuel.update(choix)
            conn.execute(
                "INSERT INTO preferences(user, langue, mail, accuse, updated_at)"
                " VALUES(?,?,?,?,?)"
                " ON CONFLICT(user) DO UPDATE SET langue=excluded.langue,"
                " mail=excluded.mail, accuse=excluded.accuse,"
                " updated_at=excluded.updated_at",
                (ident["user"], actuel["langue"], actuel["mail"], actuel["accuse"],
                 int(time.time())))
        log("normal", f"préférences de {ident['user']} : {choix}")
        return self._json(200, {"ok": True, **actuel})

    def serve_static(self, nom):
        chemin = os.path.join(os.path.dirname(STATIC_INDEX) or ".", nom)
        try:
            with open(chemin, "rb") as fh:
                raw = fh.read()
        except OSError:
            return self._json(404, {"error": "page absente"})
        # The language dictionary goes through here: the type must follow
        # the extension, otherwise the browser receives JSON labelled `html`.
        # The type follows the extension. A `.js` served as `text/html` is refused by
        # the browser ("MIME type not executable"): the script does not execute,
        # window.i18n stays undefined, and the pages fail.
        cache = "no-store"
        if nom.endswith(".json"):
            type_mime = "application/json"
            # The dictionary only changes with the version. `no-store` forced a
            # download on every page, which made the flash systematic.
            if nom.startswith("i18n/"):
                cache = "public, max-age=300"
        elif nom.endswith(".js"):
            type_mime = "text/javascript"
        elif nom.endswith(".css"):
            type_mime = "text/css"
        else:
            type_mime = "text/html"
            # The page must be translated while it is parsed, not after: the
            # dictionary arrives as a blocking script in the head and the `lang`
            # attribute is right from the first byte. Without this, the page was
            # painted in French and the header buttons changed width when the
            # translation landed (measured 2026-12-01).
            langue = getattr(self, "_langue", None) or LANGUE_REPLI
            if langue != "fr":
                if b'<html lang="fr"' in raw:
                    raw = raw.replace(b'<html lang="fr"',
                                      ('<html lang="%s"' % langue).encode("utf-8"), 1)
                if b"</head>" in raw:
                    balise = ('<script src="/i18n/%s.js"></script>'
                              % langue).encode("utf-8")
                    raw = raw.replace(b"</head>", balise + b"</head>", 1)
        self.send_response(200)
        self.send_header("Content-Type", f"{type_mime}; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(raw)

    def serve_i18n_js(self, langue):
        """Serves the dictionary as a script, so the page can be translated
        before it is painted.

        The JSON route stays: pages tolerate a missing `window.i18n`, and the
        fallback path in `i18n.js` keeps working if this file is not loaded.
        """
        corps = "window.__BOUEE_I18N=%s;\n" % json.dumps(
            {"langue": langue, "dico": dictionnaire(langue)}, ensure_ascii=False)
        # A literal `</` would close the script tag that carries the payload.
        raw = corps.replace("</", "<\\/").encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/javascript; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        # Cacheable: the dictionary is identical for every visitor of a version.
        self.send_header("Cache-Control", "public, max-age=300")
        self.end_headers()
        self.wfile.write(raw)

    def list_conversations(self, ident, query):
        maintenant = int(time.time())      # visibility bound for the deferred messages
        box = (query.get("box") or [""])[0]
        filtre = " AND c.box=?" if box in BOX_BY_ID else ""
        args = [box] if filtre else []
        # Archives: the closed cases, taken out of the current list. Without this
        # separation, the closed ones consumed the `LIMIT 200` quota and could
        # make still open cases invisible — without any message.
        archives = str((query.get("archives") or [""])[0]).lower() in ("1", "true", "oui")
        etat = "closed" if archives else "open"
        # Archive pagination by composite cursor (updated_at, id): two
        # cases closed in the same second must not be skipped nor repeated, which
        # a cursor on the date alone would cause.
        curseur = None
        brut = (query.get("before") or [""])[0]
        if archives and ":" in brut:
            d, _, i = brut.partition(":")
            if d.lstrip("-").isdigit() and i.isdigit():
                curseur = (int(d), int(i))
        plafond = 50 if archives else 200
        borne = ""
        args_borne = []
        if curseur:
            borne = " AND (c.updated_at<? OR (c.updated_at=? AND c.id<?))"
            args_borne = [curseur[0], curseur[0], curseur[1]]
        with tx() as conn:
            if ident["agent"]:
                lues = self._boites_lues(ident)
                if not lues:
                    return self._json(200, {"agent": True, "conversations": [], "archives": 0})
                marques = ",".join("?" * len(lues))
                nb_archives = conn.execute(
                    f"SELECT COUNT(*) FROM conversations c"
                    f" WHERE c.status='closed' AND c.box IN ({marques})",
                    list(lues)).fetchone()[0]
                rows = conn.execute(
                    f"""SELECT c.*, (SELECT COUNT(*) FROM messages m
                                     WHERE m.conv_id=c.id AND m.role='user'
                                       AND m.id>c.agent_read_upto AND m.created_at<=?)
                               AS unread
                        FROM conversations c
                        WHERE c.box IN ({marques}) AND c.status=?{filtre}{borne}
                        ORDER BY c.updated_at DESC, c.id DESC LIMIT {plafond}""",
                    [maintenant] + list(lues) + [etat] + args + args_borne).fetchall()
            else:
                # A closed case stays in the user's current list as long as its
                # closure has not been read; reading it is what moves it to the
                # archives. A case closed while the user was away must not leave
                # the list without a trace. The same condition serves the
                # counter and the query: otherwise "Archives (N)" would announce
                # something else than what the list shows.
                clos_non_lu = (
                    "EXISTS (SELECT 1 FROM messages m WHERE m.conv_id=c.id"
                    " AND m.role!='user' AND m.id>c.user_read_upto"
                    " AND m.created_at<=?)")
                if archives:
                    vue = f"c.status='closed' AND NOT {clos_non_lu}"
                else:
                    vue = f"(c.status='open' OR (c.status='closed' AND {clos_non_lu}))"
                nb_archives = conn.execute(
                    "SELECT COUNT(*) FROM conversations c"
                    f" WHERE c.owner=? AND c.status='closed' AND NOT {clos_non_lu}",
                    (ident["user"], maintenant)).fetchone()[0]
                rows = conn.execute(
                    f"""SELECT c.*, (SELECT COUNT(*) FROM messages m
                                     WHERE m.conv_id=c.id AND m.role!='user'
                                       AND m.id>c.user_read_upto AND m.created_at<=?)
                               AS unread
                        FROM conversations c
                        WHERE c.owner=? AND {vue}{filtre}{borne}
                        ORDER BY c.updated_at DESC, c.id DESC LIMIT {plafond}""",
                    [maintenant, ident["user"], maintenant] + args + args_borne).fetchall()

            sortie = []
            for r in rows:
                last = conn.execute(
                    "SELECT body, author, role, topic, created_at FROM messages"
                    " WHERE conv_id=? AND created_at<=? ORDER BY id DESC LIMIT 1",
                    (r["id"], maintenant)).fetchone()
                apercu = None
                if last:
                    apercu = dict(last)
                    if not ident["agent"] and apercu["role"] != "user":
                        apercu["author"] = SAV_LABEL          # masking on the server side
                    del apercu["role"]
                sortie.append({
                    "id": r["id"], "box": r["box"], "owner": r["owner"],
                    "name": r["display_name"] or r["owner"],
                    "subject": r["subject"], "topic": r["topic"], "status": r["status"],
                    "unread": r["unread"], "created_at": r["created_at"],
                    "updated_at": r["updated_at"], "last": apercu,
                })
        suivant = None
        if archives and len(sortie) == plafond:
            suivant = f"{sortie[-1]['updated_at']}:{sortie[-1]['id']}"
        return self._json(200, {"agent": ident["agent"], "archives": nb_archives,
                                "archives_vue": archives, "suivant": suivant,
                                "conversations": sortie})

    def rechercher(self, ident, query):
        """Full-text search in the subjects and the messages.

        Deliberately without FTS5: the search relies on the SQLite build of
        the image (`python:3.13-alpine`), which is not guaranteed to
        embed it; a missing virtual table would make the migration fail
        at startup. The filter is therefore done in Python on the rows already
        partitioned, which has a second advantage: the comparison ignores
        accents (`unicodedata`), which `LIKE` cannot do.

        Accepted limit: all the visible content is loaded. At the scale of a
        homelab (a few thousand messages) it is immediate; beyond that, an
        FTS5 table with availability detection will be needed.
        """
        import unicodedata

        def plat(t):
            t = unicodedata.normalize("NFKD", t or "")
            return "".join(c for c in t if not unicodedata.combining(c)).lower()

        q = (query.get("q") or [""])[0].strip()
        if len(q) < 2:
            return self._json(200, {"q": q, "conversations": []})
        motif = plat(q)
        with tx() as conn:
            if ident["agent"]:
                lues = self._boites_lues(ident)
                if not lues:
                    return self._json(200, {"q": q, "conversations": []})
                marques = ",".join("?" * len(lues))
                rows = conn.execute(
                    f"""SELECT c.id, c.box, c.owner, c.display_name, c.subject,
                               c.topic, c.status, c.updated_at,
                               m.id AS msg_id, m.body, m.author, m.created_at, m.role
                        FROM conversations c
                        LEFT JOIN messages m ON m.conv_id = c.id
                        WHERE c.box IN ({marques})
                        ORDER BY c.updated_at DESC""",
                    list(lues)).fetchall()
            else:
                rows = conn.execute(
                    """SELECT c.id, c.box, c.owner, c.display_name, c.subject,
                              c.topic, c.status, c.updated_at,
                              m.id AS msg_id, m.body, m.author, m.created_at, m.role
                       FROM conversations c
                       LEFT JOIN messages m ON m.conv_id = c.id
                       WHERE c.owner=?
                       ORDER BY c.updated_at DESC""",
                    (ident["user"],)).fetchall()

        trouves = {}
        for r in rows:
            entree = trouves.get(r["id"])
            if entree is None:
                if motif in plat(r["subject"]):
                    entree = {"id": r["id"], "subject": r["subject"], "topic": r["topic"],
                              "status": r["status"], "updated_at": r["updated_at"],
                              "box": r["box"], "name": r["display_name"] or r["owner"],
                              "extrait": r["subject"], "ou": "sujet"}
                    trouves[r["id"]] = entree
                elif r["msg_id"] is not None and motif in plat(r["body"]):
                    corps = r["body"] or ""
                    plat_corps = plat(corps)
                    pos = plat_corps.find(motif)
                    debut = max(0, pos - 40)
                    extrait = ("…" if debut else "") + corps[debut:debut + 110]
                    entree = {"id": r["id"], "subject": r["subject"], "topic": r["topic"],
                              "status": r["status"], "updated_at": r["updated_at"],
                              "box": r["box"], "name": r["display_name"] or r["owner"],
                              "extrait": extrait, "ou": "message"}
                    trouves[r["id"]] = entree
        sortie = sorted(trouves.values(), key=lambda e: e["updated_at"], reverse=True)
        return self._json(200, {"q": q, "conversations": sortie[:50]})

    def list_unanswered(self, ident):
        lues = self._boites_lues(ident)
        if not lues:
            return self._json(200, {"unanswered": []})
        marques = ",".join("?" * len(lues))
        with tx() as conn:
            rows = conn.execute(
                f"""
                SELECT c.id, c.box, c.owner, c.display_name, c.subject, c.topic,
                       m.author, m.body, m.created_at
                FROM conversations c
                JOIN messages m ON m.id = (SELECT MAX(id) FROM messages
                                            WHERE conv_id = c.id AND auto = 0)
                WHERE m.role = 'user' AND c.status = 'open' AND c.box IN ({marques})
                ORDER BY m.created_at
                """, list(lues)).fetchall()
        # The labels of a token restrict its WORK, not its visibility:
        # it sees the box, but only takes what concerns it. The other
        # conversations stay in the queue of the human support team.
        vues = ident.get("topics")
        lignes = [dict(r) for r in rows]
        if vues is not None:
            lignes = [l for l in lignes if l["topic"] in vues]
        return self._json(200, {"unanswered": lignes})

    def get_messages(self, ident, conv_id, query):
        if not str(conv_id).isdigit():
            return self._json(404, {"error": "not found"})
        conv_id = int(conv_id)
        with tx() as conn:
            conv = self._conv(conn, conv_id)
            if not self._peut_lire(ident, conv):
                return self._json(403, {"error": "conversation privée"})
            # `?after=<id>`: the 4 s beat only carries the messages
            # that arrived since the last displayed one. Without that, a thread of 500
            # messages was transferred again in full 900 times per hour.
            try:
                apres = int((query.get("after") or ["0"])[0] or 0)
            except ValueError:
                apres = 0
            msgs = conn.execute(
                "SELECT m.id, m.author, m.role, m.auto, m.topic, m.body,"
                "       m.created_at, p.ref AS piece"
                "  FROM messages m LEFT JOIN pieces p ON p.msg_id = m.id"
                " WHERE m.conv_id=? AND m.created_at<=? AND m.id>? ORDER BY m.id",
                (conv_id, int(time.time()), apres)).fetchall()
            # The first answer written by an agent token: the interface puts the
            # disclosure line there, once per case ("informed at the latest at the
            # first interaction"). Computed here rather than stored as a flag,
            # so it stays true whatever the order of arrival.
            premier_agent = conn.execute(
                "SELECT MIN(id) FROM messages WHERE conv_id=? AND role='agent'",
                (conv_id,)).fetchone()[0]
            top = msgs[-1]["id"] if msgs else 0
            col = "agent_read_upto" if ident["agent"] else "user_read_upto"
            conn.execute(f"UPDATE conversations SET {col}=? WHERE id=? AND {col}<?",
                         (top, conv_id, top))
        sortie = []
        moi = ident["name"] or ident["user"]
        for m in msgs:
            d = dict(m)
            d["auto"] = bool(d["auto"])
            d["premier_agent"] = bool(premier_agent) and m["id"] == premier_agent
            # `mine` is computed here: comparing names on the browser side breaks as
            # soon as a user changes their display name (measured: `Julien` vs
            # `Julien Rey` and no bubble on the right any more).
            d["mine"] = d["author"] == moi
            # On the user side, every message that does not come from them is signed
            # as the support team: no name, no nickname. The real author stays in the database.
            if not ident["agent"] and d["role"] != "user":
                d["author"] = SAV_LABEL
                d["mine"] = False
            sortie.append(d)
        return self._json(200, {
            "id": conv["id"], "box": conv["box"], "owner": conv["owner"],
            "name": conv["display_name"] or conv["owner"],
            "subject": conv["subject"], "topic": conv["topic"], "status": conv["status"],
            "agent": ident["agent"], "messages": sortie,
        })

    # ---------- configuration (support team only) -------------------------
    def _config_payload(self, conn):
        cfg = reglages(conn)
        jours = int(cfg.get("cloture_auto_jours") or 0)
        # How many cases would the closure close at this instant? Without this figure,
        # the confirmation box asks "continue?" without saying what it applies to.
        cloturables = 0
        if jours > 0:
            cloturables = conn.execute(
                """
                SELECT COUNT(*) FROM conversations c
                WHERE c.status='open' AND c.updated_at < ?
                  AND c.id NOT IN (
                    SELECT c2.id FROM conversations c2
                    JOIN messages m ON m.id = (SELECT MAX(id) FROM messages
                                               WHERE conv_id=c2.id AND auto=0)
                    WHERE m.role='user'
                  )
                """, (int(time.time()) - jours * 86400,)).fetchone()[0]
        stats = {
            "ouvertes": conn.execute(
                "SELECT COUNT(*) FROM conversations WHERE status='open'").fetchone()[0],
            "fermees": conn.execute(
                "SELECT COUNT(*) FROM conversations WHERE status='closed'").fetchone()[0],
            "messages": conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0],
            "cloturables": cloturables,
            "sans_reponse": conn.execute(
                """
                SELECT COUNT(*) FROM conversations c
                JOIN messages m ON m.id = (SELECT MAX(id) FROM messages
                                            WHERE conv_id=c.id AND auto=0)
                WHERE m.role='user' AND c.status='open'
                """).fetchone()[0],
        }
        types = {"mail_actif": "bool", "mail_simulation": "bool",
                 "cloture_auto_jours": "nombre"}
        # Labels are set here since v5: the screen needs the
        # list, and to know how many cases and messages use each of them
        # before offering a deletion.
        cas = dict(conn.execute(
            "SELECT topic, COUNT(*) FROM conversations GROUP BY topic").fetchall())
        messages = dict(conn.execute(
            "SELECT topic, COUNT(*) FROM messages GROUP BY topic").fetchall())
        return {
            "reglages": [{"cle": k, "valeur": cfg[k], "description": REGLAGES[k][1],
                          "type": types.get(k, "texte")} for k in REGLAGES],
            "stats": stats,
            # Two distinct counters: adding them under the label `cas`
            # displayed 14 for a label carried by 2 cases and 12 messages
            # (observed on 2026-11-27).
            # Offered languages and default texts: the configuration page
            # needs them for its tabs and for the greyed-out examples.
            "langues": list(LANGUES),
            # One default per language: the page pre-fills each tab with the
            # text of ITS language, not with the one of the administrator.
            "defauts": {cle: {langue: tr(texte, langue) for langue in LANGUES}
                        for cle, texte in TEXTES_DEFAUT.items()},
            "etiquettes": [dict(t,
                                cas=cas.get(t["id"], 0),
                                messages=messages.get(t["id"], 0),
                                usages=cas.get(t["id"], 0) + messages.get(t["id"], 0))
                           for t in lire_topics(conn)],
        }

    def get_config(self):
        with tx() as conn:
            return self._json(200, self._config_payload(conn))

    def post_config(self, ident):
        data = self._corps()
        if data is None:
            return self._json(400, {"error": "format invalide"})
        valide = {}
        if "cloture_auto_jours" in data:
            try:
                j = int(data["cloture_auto_jours"])
            except (TypeError, ValueError):
                return self._json(400, {"error": "délai invalide"})
            if not 0 <= j <= 365:
                return self._json(400, {"error": "délai attendu entre 0 et 365 jours"})
            valide["cloture_auto_jours"] = str(j)
        if "mail_actif" in data:
            valide["mail_actif"] = "1" if booleen(data["mail_actif"]) else "0"
        if "mail_simulation" in data:
            valide["mail_simulation"] = "1" if booleen(data["mail_simulation"]) else "0"
        if "mail_contenu" in data:
            v = str(data["mail_contenu"]).strip()
            if v not in ("resume", "complet"):
                return self._json(400, {"error": "contenu attendu : resume ou complet"})
            valide["mail_contenu"] = v
        # The six texts, one key per language. The bound depends on where the
        # text is displayed: 500 in the thread, 300 in a mail, 400 for a
        # signature. An empty value is legitimate: it means `built-in
        # text`, translated automatically.
        bornes = {"accuse_texte": 500, "cloture_texte": 500,
                  "mail_texte_reponse": 300, "mail_texte_cloture": 300,
                  "mail_texte_resume": 300, "mail_signature": 400}
        for base, maxi in bornes.items():
            for langue in LANGUES:
                cle = f"{base}_{langue}"
                if cle in data:
                    v = str(data[cle]).strip()
                    if len(v) > maxi:
                        return self._json(400, {"error": f"texte trop long ({maxi} caractères max)"})
                    valide[cle] = v
        if "mail_quand" in data:
            v = str(data["mail_quand"]).strip()
            if v not in ("tout", "premiere_cloture", "jamais"):
                return self._json(400, {"error": "valeur attendue : tout, premiere_cloture ou jamais"})
            valide["mail_quand"] = v
        if not valide:
            return self._json(400, {"error": "aucun réglage fourni"})
        with tx() as conn:
            for k, v in valide.items():
                ecrire_reglage(conn, k, v)
            payload = self._config_payload(conn)
        log("normal", f"configuration mise à jour par {ident['user']} : {valide}")
        return self._json(200, {"ok": True, **payload})

    def post_cloture(self, ident):
        """Applies the closure right away: that is what allows checking the
        setting without waiting 15 minutes nor fabricating false dates.

        Two guards: a token without `can_close` has no such right, and the closure
        only covers the boxes that the caller may read."""
        if ident.get("bot") and not ident.get("can_close"):
            return self._json(403, {"error": "ce jeton n'a pas le droit de clore"})
        with tx() as conn:
            cfg = reglages(conn)
            jours = int(cfg.get("cloture_auto_jours") or 0)
            n = cloturer_inactives(conn, jours, cfg, self._boites_lues(ident)) if jours else 0
        log("normal", f"clôture manuelle demandée par {ident['user']} : {n} fermée(s) à {jours} j")
        return self._json(200, {"ok": True, "fermees": n, "jours": jours})

    # ---------- announcements and support team messages ------------------
    def list_notifs(self, ident):
        """Everything a dashboard needs to know, in one call:
        the unseen announcements and the conversations waiting for a read.
        The URLs are absolute and point to Bouée, so that a click from
        an iframe can navigate the whole window (`target="_top"`)."""
        maintenant = int(time.time())
        with tx() as conn:
            annonces = conn.execute(
                """
                SELECT a.id, a.title, a.body, a.ends_at FROM annonces a
                WHERE a.active=1 AND a.starts_at<=? AND a.ends_at>=?
                  AND NOT EXISTS (SELECT 1 FROM annonces_vues v
                                   WHERE v.annonce_id=a.id AND v.owner=?)
                ORDER BY a.created_at DESC LIMIT 10
                """, (maintenant, maintenant, ident["user"])).fetchall()

            if ident["agent"]:
                lues = sorted(self._boites_lues(ident))
                if lues:
                    marques = ",".join("?" * len(lues))
                    rows = conn.execute(
                        f"""SELECT c.*, (SELECT COUNT(*) FROM messages m
                                        WHERE m.conv_id=c.id AND m.role='user'
                                          AND m.id>c.agent_read_upto AND m.created_at<=?)
                                    AS unread
                            FROM conversations c WHERE c.box IN ({marques})
                            ORDER BY c.updated_at DESC""",
                        [maintenant] + lues).fetchall()
                else:
                    rows = []
            else:
                rows = conn.execute(
                    """SELECT c.*, (SELECT COUNT(*) FROM messages m
                                    WHERE m.conv_id=c.id AND m.role!='user'
                                      AND m.id>c.user_read_upto AND m.created_at<=?) AS unread
                       FROM conversations c WHERE c.owner=? ORDER BY c.updated_at DESC""",
                    (maintenant, ident["user"])).fetchall()
            libelles = {r["id"]: r["label"]
                        for r in conn.execute("SELECT id, label FROM topics")}

        # No fleet value hard-coded: the public name comes from the
        # configuration, otherwise the notification links would point elsewhere.
        hote = (os.environ.get("BOUEE_HOST_PUBLIC") or os.environ.get("BOUEE_HOST")
                or "localhost")
        base = f"https://{hote}/"
        convs = []
        for r in rows:
            if not r["unread"]:
                continue
            convs.append({
                "id": r["id"], "subject": r["subject"] or "(sans objet)",
                "owner": r["display_name"] or r["owner"],
                "box": BOX_BY_ID.get(r["box"], {}).get("label", r["box"]),
                "topic": libelles.get(r["topic"], r["topic"]),
                "unread": r["unread"], "url": f"{base}?conv={r['id']}",
            })
        messages_non_lus = sum(c["unread"] for c in convs)
        return self._json(200, {
            "annonces": [{"id": a["id"], "title": a["title"], "body": a["body"],
                          "ends_at": a["ends_at"]} for a in annonces],
            "non_lus": messages_non_lus,
            # What the bell badge carries: the messages AND the announcements
            # not seen. Otherwise a broadcast announcement is signalled by nothing.
            "total": messages_non_lus + len(annonces),
            "conversations": convs,
            "lien": base,
            # The dashboard one comes from, if it is declared. Bouée stays
            # neutral: without this variable, no back button appears.
            "dashboard": os.environ.get("BOUEE_DASHBOARD_URL") or "",
            "titre": TITRE,
        })

    def list_annonces(self, ident):
        """Current announcements (started, not expired, active), with the "seen" state
        for THIS identity. The author is returned only to the support team: on the
        user side, the announcement is signed by the support team, like the rest."""
        maintenant = int(time.time())
        with tx() as conn:
            rows = conn.execute(
                """
                SELECT a.*, EXISTS(SELECT 1 FROM annonces_vues v
                                    WHERE v.annonce_id=a.id AND v.owner=?) AS vue
                FROM annonces a
                WHERE a.active=1 AND a.starts_at<=? AND a.ends_at>=?
                ORDER BY a.created_at DESC LIMIT 20
                """, (ident["user"], maintenant, maintenant)).fetchall()
        return self._json(200, {"annonces": [{
            "id": r["id"], "title": r["title"], "body": r["body"],
            "author": r["author"] if ident["agent"] else "",
            "created_at": r["created_at"], "ends_at": r["ends_at"], "vue": bool(r["vue"]),
        } for r in rows]})

    def post_annonce(self, ident):
        data = self._corps()
        if data is None:
            return self._json(400, {"error": "format invalide"})
        titre = _champ(data, "title", maxi=MAX_SUJET)
        corps = str(data.get("body") or "").strip()
        if not titre or not corps:
            return self._json(400, {"error": "titre et texte sont nécessaires"})
        if len(corps) > 2000:
            return self._json(400, {"error": "annonce trop longue (2000 caractères max)"})
        try:
            jours = int(data.get("jours") or 7)
        except (TypeError, ValueError):
            return self._json(400, {"error": "durée invalide"})
        if not 1 <= jours <= 365:
            return self._json(400, {"error": "durée attendue entre 1 et 365 jours"})
        now = int(time.time())
        with tx() as conn:
            cur = conn.execute(
                "INSERT INTO annonces(box, title, body, author, created_at, starts_at, ends_at, active)"
                " VALUES(?,?,?,?,?,?,?,1)",
                (str(data.get("box") or ""), titre, corps,
                 ident["name"] or ident["user"], now, now, now + jours * 86400))
        log("normal", f"annonce publiée par {ident['user']} : {titre!r} ({jours} j)")
        return self._json(201, {"ok": True, "id": cur.lastrowid, "jours": jours})

    def marquer_annonce_vue(self, ident, aid):
        if not str(aid).isdigit():
            return self._json(404, {"error": "not found"})
        with tx() as conn:
            if not conn.execute("SELECT 1 FROM annonces WHERE id=?", (int(aid),)).fetchone():
                return self._json(404, {"error": "annonce inconnue"})
            conn.execute("INSERT OR REPLACE INTO annonces_vues(annonce_id, owner, seen_at)"
                         " VALUES(?,?,?)", (int(aid), ident["user"], int(time.time())))
        return self._json(200, {"ok": True})

    def retirer_annonce(self, ident, aid):
        if not str(aid).isdigit():
            return self._json(404, {"error": "not found"})
        with tx() as conn:
            cur = conn.execute("UPDATE annonces SET active=0 WHERE id=? AND active=1", (int(aid),))
        if not cur.rowcount:
            return self._json(404, {"error": "annonce inconnue ou déjà retirée"})
        log("normal", f"annonce {aid} retirée par {ident['user']}")
        return self._json(200, {"ok": True})

    def list_owners(self):
        """Known users, for the recipient selector."""
        with tx() as conn:
            rows = conn.execute(
                "SELECT owner, MAX(display_name) AS nom, COUNT(*) AS n, MAX(updated_at) AS dernier"
                " FROM conversations GROUP BY owner ORDER BY dernier DESC LIMIT 200").fetchall()
        return self._json(200, {"owners": [
            {"owner": r["owner"], "name": r["nom"] or r["owner"], "conversations": r["n"]}
            for r in rows]})

    def post_agent_message(self, ident):
        """The support team opens a subject at a user. The real author is kept
        in the database (visible on the administration side), masked as the support
        team on the user side. No acknowledgement: it is already a support message."""
        data = self._corps()
        if data is None:
            return self._json(400, {"error": "format invalide"})
        owner = _champ(data, "owner")
        if not _OWNER.match(owner):
            return self._json(400, {"error": "destinataire invalide"})
        champs, refus = self._ouverture(ident, data)
        if refus:
            return self._json(*refus)
        box, topic, sujet, corps = (champs["box"], champs["topic"],
                                    champs["sujet"], champs["corps"])

        now = int(time.time())
        with tx() as conn:
            ancien = conn.execute(
                "SELECT display_name, email FROM conversations WHERE owner=?"
                " ORDER BY updated_at DESC LIMIT 1", (owner,)).fetchone()
            nom = (ancien["display_name"] if ancien else "") or owner
            mail = ancien["email"] if ancien else ""
            cur = conn.execute(
                "INSERT INTO conversations(box, owner, display_name, email, subject, topic,"
                " created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (box, owner, nom, mail, sujet, topic, now, now))
            cid = cur.lastrowid
            cur_msg = conn.execute(
                "INSERT INTO messages(conv_id, author, role, auto, topic, body, created_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (cid, ident["name"] or ident["user"], "sav", 0, topic, corps, now))
            # The case now waits for the user: nothing is unread on our side.
            conn.execute("UPDATE conversations SET agent_read_upto=? WHERE id=?",
                         (cur_msg.lastrowid, cid))
        notifier_mail_async(cid, cur_msg.lastrowid, "sav", False, corps)
        log("normal", f"sujet ouvert par {ident['user']} pour {owner} : {sujet!r}")
        return self._json(201, {"ok": True, "id": cid, "msg_id": cur_msg.lastrowid})

    # ---------- labels ---------------------------------------------------
    def importer_topics(self):
        """Imports labels from a JSON.

        Accepted formats: a list of labels, or a list of objects
        `{"id": ..., "label": ...}`, or an object `{"etiquettes": [...]}`.
        The labels already present are **ignored**, never renamed:
        importing a file must not modify what exists.
        """
        data = self._corps()
        if data is None:
            return self._json(400, {"error": "format invalide"})
        brut = data.get("etiquettes") if isinstance(data, dict) else data
        if not isinstance(brut, list):
            return self._json(400, {"error": "attendu : une liste d'étiquettes"})
        if len(brut) > 40:
            return self._json(400, {"error": "40 étiquettes maximum par import"})
        ajoutees, ignorees, invalides = [], [], []
        with tx() as conn:
            place = conn.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 FROM topics").fetchone()[0]
            for entree in brut:
                if isinstance(entree, dict):
                    label = str(entree.get("label") or entree.get("nom") or "").strip()
                else:
                    label = str(entree or "").strip()
                label = label[:60]
                if len(label) < 2:
                    invalides.append(str(entree)[:40])
                    continue
                if conn.execute("SELECT 1 FROM topics WHERE label=?", (label,)).fetchone():
                    ignorees.append(label)
                    continue
                tid = entree.get("id") if isinstance(entree, dict) else None
                tid = (str(tid).strip().lower() if tid else "") or self._slug_topic(label, conn)
                if not re.match(r"^[a-z0-9-]{1,32}$", tid or ""):
                    invalides.append(label)
                    continue
                if conn.execute("SELECT 1 FROM topics WHERE id=?", (tid,)).fetchone():
                    ignorees.append(label)
                    continue
                if conn.execute("SELECT COUNT(*) FROM topics").fetchone()[0] >= 40:
                    invalides.append(label)
                    continue
                conn.execute("INSERT INTO topics(id, label, position) VALUES(?,?,?)",
                             (tid, label, place))
                place += 1
                ajoutees.append({"id": tid, "label": label})
        log("normal", f"import d'étiquettes : {len(ajoutees)} ajoutée(s), "
                      f"{len(ignorees)} ignorée(s), {len(invalides)} invalide(s)")
        return self._json(200, {"ok": True, "ajoutees": ajoutees,
                                "ignorees": ignorees, "invalides": invalides})

    def _slug_topic(self, label, conn):
        import unicodedata
        base = unicodedata.normalize("NFKD", label).encode("ascii", "ignore").decode().lower()
        base = re.sub(r"[^a-z0-9]+", "-", base).strip("-")[:32] or "etiquette"
        pris = {r["id"] for r in conn.execute("SELECT id FROM topics")}
        if base not in pris:
            return base
        for i in range(2, 100):
            if f"{base}-{i}" not in pris:
                return f"{base}-{i}"
        return None

    def creer_topic(self):
        data = self._corps()
        if data is None:
            return self._json(400, {"error": "format invalide"})
        label = _champ(data, "label", maxi=60)
        if len(label) < 2:
            return self._json(400, {"error": "libellé trop court"})
        with tx() as conn:
            if conn.execute("SELECT COUNT(*) FROM topics").fetchone()[0] >= 40:
                return self._json(409, {"error": "trop d'étiquettes (40 maximum)"})
            ident_topic = self._slug_topic(label, conn)
            if ident_topic is None:
                return self._json(409, {"error": "identifiant impossible à dériver"})
            pos = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM topics").fetchone()[0]
            conn.execute("INSERT INTO topics(id, label, position) VALUES(?,?,?)",
                         (ident_topic, label, pos))
        return self._json(201, {"id": ident_topic, "label": label})

    def renommer_topic(self, ident_topic):
        data = self._corps()
        if data is None:
            return self._json(400, {"error": "format invalide"})
        label = _champ(data, "label", maxi=60)
        if len(label) < 2:
            return self._json(400, {"error": "libellé trop court"})
        with tx() as conn:
            if not conn.execute("SELECT 1 FROM topics WHERE id=?", (ident_topic,)).fetchone():
                return self._json(404, {"error": "étiquette inconnue"})
            # The identifier does not move: the conversations already labelled
            # follow the renaming, no reassignment is necessary.
            conn.execute("UPDATE topics SET label=? WHERE id=?", (label, ident_topic))
        return self._json(200, {"id": ident_topic, "label": label})

    def supprimer_topic(self, ident_topic):
        with tx() as conn:
            if not conn.execute("SELECT 1 FROM topics WHERE id=?", (ident_topic,)).fetchone():
                return self._json(404, {"error": "étiquette inconnue"})
            if conn.execute("SELECT COUNT(*) FROM topics").fetchone()[0] <= 1:
                return self._json(409, {"error": "il doit rester au moins une étiquette"})
            usages = conn.execute(
                "SELECT (SELECT COUNT(*) FROM conversations WHERE topic=?)"
                " + (SELECT COUNT(*) FROM messages WHERE topic=?)",
                (ident_topic, ident_topic)).fetchone()[0]
            if usages:
                # Refusal rather than silent reassignment: the history must
                # not change label behind the back of the support team.
                return self._json(409, {"error": f"étiquette utilisée par {usages} élément(s)",
                                        "utilisations": usages})
            conn.execute("DELETE FROM topics WHERE id=?", (ident_topic,))
        return self._json(200, {"ok": True, "id": ident_topic})

    def create_conversation(self, ident):
        if not self._limit(ident["user"]):
            return self._json(429, {"error": "trop de messages, patientez"})
        data = self._corps()
        if data is None:
            return self._json(400, {"error": "format invalide"})
        champs, refus = self._ouverture(ident, data)
        if refus:
            return self._json(*refus)
        box, topic, sujet, body = (champs["box"], champs["topic"],
                                   champs["sujet"], champs["corps"])

        role = "agent" if ident["bot"] else ("sav" if ident["agent"] else "user")
        now = int(time.time())
        accuse = False
        try:
            with tx() as conn:
                cfg = reglages(conn)
                cur = conn.execute(
                    "INSERT INTO conversations(box, owner, display_name, email, subject, topic,"
                    " created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
                    (box, ident["user"], ident["name"], ident["email"], sujet, topic, now, now),
                )
                conv_id = cur.lastrowid
                msg_id = conn.execute(
                    "INSERT INTO messages(conv_id, author, role, topic, body, created_at)"
                    " VALUES(?,?,?,?,?,?)",
                    (conv_id, ident["name"] or ident["user"], role, topic, body, now),
                ).lastrowid

                # Verification required: the message must read back as it was
                # written. It is the only internal proof that counts — the ntfy
                # notification comes from another process and says nothing about the record.
                relu = conn.execute("SELECT body FROM messages WHERE id=?", (msg_id,)).fetchone()
                if relu is None or relu["body"] != body:
                    raise EcriturePerdue(f"message {msg_id} illisible après écriture")

                # Acknowledgement: only at the opening of the case, never afterwards, and
                # only for a user message. It carries `auto=1` so
                # that the `sans réponse` counters do not take it for an
                # answer from the support team.
                if role == "user" and pref_user(conn, ident["user"])["accuse"] != "non":
                    # The acknowledgement is read by the person who has just written: it is their
                    # language, not the one of the administrator.
                    texte_accuse = texte_reglage(cfg, "accuse_texte",
                                                 langue_de_user(conn, ident["user"]))
                    if texte_accuse:
                        # The acknowledgement is written right away (so the write
                        # verification covers it), but dated a few seconds
                        # later: reads filter on created_at, so that
                        # the user sees their message, then the acknowledgement arrives.
                        delai = ACCUSE_DELAI
                        conn.execute(
                            "INSERT INTO messages(conv_id, author, role, auto, topic, body,"
                            " created_at) VALUES(?,?,?,?,?,?,?)",
                            (conv_id, "", "sav", 1, topic, texte_accuse, now + delai),
                        )
                        accuse = True
        except (sqlite3.Error, EcriturePerdue) as e:
            # An honest refusal is preferred to an acknowledgement on a lost message.
            log("normal", f"ouverture de cas refusée : {type(e).__name__}: {e}")
            return self._json(503, {"error": "Service momentanément indisponible, "
                                             "réessayez dans un instant."})
        # The team is warned outside the request, like the user side: a slow
        # SMTP must not hold the answer. Only a request from a user opens a
        # case here — a member of the team opens none.
        if role == "user":
            notifier_sav_async(conv_id, msg_id)
        return self._json(201, {"ok": True, "id": conv_id, "msg_id": msg_id,
                                "accuse": accuse})

    # ---------- photos -----------------------------------------------------
    def post_piece(self, ident, conv_id):
        """Receives one photo as a raw body, not as a multipart form.

        The browser sends the blob produced by the canvas; the server names its
        type from the first bytes. Parsing multipart would add sixty lines and
        accept a file name that nothing needs.
        """
        if not str(conv_id).isdigit():
            return self._json(404, {"error": "not found"})
        conv_id = int(conv_id)
        if not self._limit(ident["user"]):
            return self._json(429, {"error": "trop de messages, patientez"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return self._json(400, {"error": "photo vide"})
        if length > MAX_PHOTO:
            return self._json(413, {"error": "photo trop lourde"})
        # The body is read before the checks: the answer closes the connection
        # (HTTP/1.0), but leaving bytes in the socket is a bad habit to keep.
        brut = self.rfile.read(length)
        with tx() as conn:
            conv = self._conv(conn, conv_id)
            if not self._peut_lire(ident, conv):
                return self._json(403, {"error": "conversation privée"})
            if conv["status"] == "closed" and not ident["agent"]:
                return self._json(409, {"error": "conversation fermée"})
        mime = type_image(brut)
        if mime is None:
            return self._json(415, {"error": "format d'image non reconnu"})
        ref = secrets.token_hex(16)
        chemin = chemin_piece(ref, mime)
        try:
            os.makedirs(os.path.dirname(chemin), exist_ok=True)
            tmp = chemin + ".part"
            with open(tmp, "wb") as fh:
                fh.write(brut)
            os.replace(tmp, chemin)
        except OSError as e:
            log("erreur", f"photo non écrite : {type(e).__name__}: {e}")
            return self._json(503, {"error": "photos indisponibles"})
        try:
            with tx() as conn:
                conn.execute(
                    "INSERT INTO pieces(ref, conv_id, msg_id, mime, taille, created_at)"
                    " VALUES(?,?,NULL,?,?,?)",
                    (ref, conv_id, mime, len(brut), int(time.time())))
        except sqlite3.Error as e:
            # A file without a row is a ghost: it would never be served, never
            # purged, and never counted. Removing it is part of the failure.
            log("erreur", f"photo non enregistrée : {type(e).__name__}: {e}")
            _effacer_piece(ref, mime)
            return self._json(503, {"error": "Service momentanément indisponible, "
                                             "réessayez dans un instant."})
        log("normal", f"photo reçue de {ident['user']} · conversation {conv_id}"
                      f" · {len(brut)} o · {mime}")
        return self._json(201, {"ok": True, "ref": ref, "taille": len(brut)})

    def get_piece(self, ident, ref):
        """Serves one photo, after replaying the access check of its thread."""
        if not re.fullmatch(r"[0-9a-f]{32}", ref or ""):
            return self._json(404, {"error": "not found"})
        with tx() as conn:
            p = conn.execute("SELECT ref, conv_id, mime FROM pieces WHERE ref=?",
                             (ref,)).fetchone()
            if p is None:
                return self._json(404, {"error": "not found"})
            conv = self._conv(conn, int(p["conv_id"]))
            if not self._peut_lire(ident, conv):
                return self._json(403, {"error": "conversation privée"})
        try:
            with open(chemin_piece(p["ref"], p["mime"]), "rb") as fh:
                raw = fh.read()
        except OSError:
            log("erreur", f"photo {ref} absente du disque")
            return self._json(404, {"error": "photo absente"})
        self.send_response(200)
        self.send_header("Content-Type", p["mime"])
        self.send_header("Content-Length", str(len(raw)))
        # `inline`: the browser displays it, it does not download it. No file
        # name from the client, no `filename` that could carry a path.
        self.send_header("Content-Disposition", 'inline; filename="photo"')
        # Private: the photo belongs to one thread. An hour of cache keeps the
        # 4 s beat from re-downloading it, without caching it for a shared
        # workstation days after access was removed.
        self.send_header("Cache-Control", "private, max-age=3600")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(raw)

    def rattacher_piece(self, ident, conv_id, msg_id):
        """Attaches an uploaded photo to a message that already exists.

        Opening a case writes its first message before any photo can be sent:
        the photo route needs a conversation id, so the picture arrived as a
        *second* message and the request was split in two. This route puts it
        back where it belongs, on the message that already carries the text.

        No mail is sent: the first message was already notified, and the
        notification table would refuse a second one for the same message.
        """
        if not (str(conv_id).isdigit() and str(msg_id).isdigit()):
            return self._json(404, {"error": "not found"})
        conv_id, msg_id = int(conv_id), int(msg_id)
        data = self._corps()
        if data is None:
            return self._json(400, {"error": "format invalide"})
        ref = _champ(data, "piece")
        if not re.fullmatch(r"[0-9a-f]{32}", ref):
            return self._json(400, {"error": "photo inconnue"})
        with tx() as conn:
            conv = self._conv(conn, conv_id)
            if not self._peut_lire(ident, conv):
                return self._json(403, {"error": "conversation privée"})
            if conv["status"] == "closed" and not ident["agent"]:
                return self._json(409, {"error": "conversation fermée"})
            msg = conn.execute("SELECT conv_id, auto FROM messages WHERE id=?",
                               (msg_id,)).fetchone()
            if msg is None or int(msg["conv_id"]) != conv_id:
                return self._json(404, {"error": "not found"})
            # The acknowledgement is not a place to hang a photo: it is dated a
            # few seconds in the future and belongs to nobody.
            if msg["auto"]:
                return self._json(400, {"error": "message automatique"})
            p = conn.execute("SELECT conv_id, msg_id FROM pieces WHERE ref=?",
                             (ref,)).fetchone()
            if p is None or int(p["conv_id"]) != conv_id:
                return self._json(400, {"error": "photo inconnue"})
            if p["msg_id"] is not None:
                return self._json(409, {"error": "photo déjà jointe"})
            conn.execute("UPDATE pieces SET msg_id=? WHERE ref=? AND msg_id IS NULL",
                         (msg_id, ref))
            conn.execute("UPDATE conversations SET updated_at=? WHERE id=?",
                         (int(time.time()), conv_id))
        log("normal", f"photo rattachée au message {msg_id} par {ident['user']}")
        return self._json(200, {"ok": True, "msg_id": msg_id})

    def post_message(self, ident, conv_id):
        if not str(conv_id).isdigit():
            return self._json(404, {"error": "not found"})
        conv_id = int(conv_id)
        if not self._limit(ident["user"]):
            return self._json(429, {"error": "trop de messages, patientez"})
        data = self._corps()
        if data is None:
            return self._json(400, {"error": "format invalide"})
        body = _champ(data, "body")
        # A photo alone is a message: the text becomes optional, and the bubble
        # then shows the image without an empty line.
        ref = _champ(data, "piece")
        if ref and not re.fullmatch(r"[0-9a-f]{32}", ref):
            return self._json(400, {"error": "photo inconnue"})
        if not body and not ref:
            return self._json(400, {"error": "message vide"})
        if len(body) > MAX_MSG:
            return self._json(413, {"error": "message trop long"})
        topic = _champ(data, "topic")
        if topic and topic not in ids_topics_db():
            return self._json(400, {"error": "étiquette inconnue"})

        role = "agent" if ident["bot"] else ("sav" if ident["agent"] else "user")
        now = int(time.time())
        with tx() as conn:
            conv = self._conv(conn, conv_id)
            if not self._peut_lire(ident, conv):
                return self._json(403, {"error": "conversation privée"})
            if conv["status"] == "closed" and not ident["agent"]:
                return self._json(409, {"error": "conversation fermée"})
            topic = topic or conv["topic"] or DEFAULT_TOPIC
            auteur = ident["name"] or ident["user"]
            # A piece belongs to one conversation and to one message. Accepting
            # a reference from another thread would let a user post a photo he
            # cannot read; accepting it twice would show it in two bubbles.
            if ref:
                p = conn.execute("SELECT conv_id, msg_id FROM pieces WHERE ref=?",
                                 (ref,)).fetchone()
                if p is None or int(p["conv_id"]) != conv_id:
                    return self._json(400, {"error": "photo inconnue"})
                if p["msg_id"] is not None:
                    return self._json(409, {"error": "photo déjà jointe"})
            # Double send: the field accepts the Enter key, and
            # `requestSubmit()` triggers the form even when the button is
            # disabled. Three quick presses produced three identical
            # messages, therefore three mails (observed on 2026-11-27). The browser
            # lock is not enough — a cached page does not have it. Same text,
            # same author, same conversation, three seconds apart: it is the
            # same gesture, the message already written is returned.
            # Same reasoning for a photo: two clicks on "send" must not attach
            # the same image twice — which is impossible anyway, a piece is
            # attached once — so the guard only applies to text alone.
            deja = None
            if not ref:
                deja = conn.execute(
                    "SELECT id FROM messages WHERE conv_id=? AND author=? AND role=?"
                    " AND body=? AND created_at>=? ORDER BY id DESC LIMIT 1",
                    (conv_id, auteur, role, body, now - 3)).fetchone()
            if deja:
                return self._json(200, {"ok": True, "id": deja["id"], "role": role,
                                        "doublon": True})
            cur = conn.execute(
                "INSERT INTO messages(conv_id, author, role, topic, body, created_at)"
                " VALUES(?,?,?,?,?,?)",
                (conv_id, auteur, role, topic, body, now),
            )
            conn.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, conv_id))
            new_id = cur.lastrowid
            if role != "user":
                # Writing in a thread means having read it: the team's mark moves
                # with its own answer. Without this the case stayed "unread" for
                # the whole team, and the mail summons `notifier_sav` bases on
                # this mark was never sent again (measured 2026-12-02).
                conn.execute("UPDATE conversations SET agent_read_upto=?"
                             " WHERE id=? AND agent_read_upto<?",
                             (new_id, conv_id, new_id))
            if ref:
                conn.execute("UPDATE pieces SET msg_id=? WHERE ref=? AND msg_id IS NULL",
                             (new_id, ref))
        # "Photo" is the same word in the four languages of the instance: the
        # mail describes a message that carries no text.
        notifier_mail_async(conv_id, new_id, role, False, body or "Photo")
        if role == "user":
            notifier_sav_async(conv_id, new_id)
        return self._json(200, {"ok": True, "id": new_id, "role": role})

    # ---------- agent tokens -----------------------------------------------
    def list_agents(self):
        with tx() as conn:
            rows = conn.execute(
                "SELECT id, name, boxes, topics, can_close, created_at, last_used"
                " FROM agent_tokens ORDER BY name").fetchall()
        return self._json(200, {"agents": [{
            "id": r["id"], "name": r["name"],
            "boxes": sorted(_csv(r["boxes"]) or []),
            "topics": sorted(_csv(r["topics"]) or []),
            "can_close": bool(r["can_close"]),
            "created_at": r["created_at"], "last_used": r["last_used"],
        } for r in rows]})

    def creer_agent(self, ident):
        """Creates a token. It is returned IN CLEAR only once: only its
        SHA-256 fingerprint is kept, so it cannot be displayed again."""
        data = self._corps()
        if data is None:
            return self._json(400, {"error": "format invalide"})
        nom = _champ(data, "name", maxi=40)
        if not re.match(r"^[A-Za-z0-9._-]{1,40}$", nom):
            return self._json(400, {"error": "nom invalide (lettres, chiffres, . _ -)"})
        boxes = _liste(data.get("boxes"))
        if not boxes:
            # `_csv("")` returns None, and `_boites_lues` reads None as "all the
            # boxes". An empty list therefore opened everything while displaying `[]`.
            return self._json(400, {"error": "au moins une boîte est requise"})
        inconnues = boxes - set(BOX_BY_ID)
        if inconnues:
            return self._json(400, {"error": "boîte inconnue : " + ", ".join(sorted(inconnues))})
        topics = _liste(data.get("topics"))
        fautives = topics - ids_topics_db()
        if fautives:
            return self._json(400, {"error": "étiquette inconnue : " + ", ".join(sorted(fautives))})
        can_close = 1 if booleen(data.get("can_close")) else 0
        jeton = "bouee_" + secrets.token_hex(24)
        empreinte = hashlib.sha256(jeton.encode("utf-8")).hexdigest()
        try:
            with tx() as conn:
                conn.execute(
                    "INSERT INTO agent_tokens(name, hash, boxes, topics, can_close, created_at)"
                    " VALUES(?,?,?,?,?,?)",
                    (nom, empreinte, ",".join(sorted(boxes)), ",".join(sorted(topics)),
                     can_close, int(time.time())))
        except sqlite3.IntegrityError:
            return self._json(409, {"error": "ce nom est déjà pris"})
        log("normal", f"jeton d'agent créé par {ident['user']} : {nom!r} — boîtes={sorted(boxes) or 'toutes'}, "
              f"étiquettes={sorted(topics) or 'toutes'}, clôture={bool(can_close)}")
        return self._json(201, {"ok": True, "name": nom, "token": jeton,
                                "boxes": sorted(boxes), "topics": sorted(topics),
                                "can_close": bool(can_close)})

    def supprimer_agent(self, ident, agent_id):
        if not str(agent_id).isdigit():
            return self._json(404, {"error": "not found"})
        with tx() as conn:
            ligne = conn.execute("SELECT name FROM agent_tokens WHERE id=?",
                                 (int(agent_id),)).fetchone()
            if not ligne:
                return self._json(404, {"error": "jeton inconnu"})
            conn.execute("DELETE FROM agent_tokens WHERE id=?", (int(agent_id),))
        log("normal", f"jeton d'agent révoqué par {ident['user']} : {ligne['name']!r}")
        return self._json(200, {"ok": True, "revoked": ligne["name"]})

    def set_status(self, ident, conv_id, status):
        """Closes a case. Reopening does not exist: a closed case is
        final, the user opens a new subject if they come back. An automatic
        message tells them the case is closed, so that they do not discover it
        by no longer being able to write."""
        if not str(conv_id).isdigit():
            return self._json(404, {"error": "not found"})
        if status != "closed":
            return self._json(403, {"error": "la réouverture est désactivée — "
                                             "ouvrez un nouveau sujet"})
        conv_id = int(conv_id)
        with tx() as conn:
            conv = self._conv(conn, conv_id)
            if not self._peut_lire(ident, conv):
                return self._json(403, {"error": "conversation privée"})
            if not ident["agent"]:
                return self._json(403, {"error": "réservé au S.A.V."})
            if ident.get("token_id") is not None and not ident.get("can_close"):
                return self._json(403, {"error": "ce jeton n'autorise pas la clôture"})
            if conv["status"] == "closed":
                return self._json(409, {"error": "issue déjà close"})
            cfg = reglages(conn)
            now = int(time.time())
            conn.execute("UPDATE conversations SET status='closed', updated_at=? WHERE id=?",
                         (now, conv_id))
            texte = texte_reglage(cfg, "cloture_texte",
                                  langue_de_user(conn, conv["owner"]))
            id_cloture = None
            if texte:
                cur_cloture = conn.execute(
                    "INSERT INTO messages(conv_id, author, role, auto, topic, body, created_at)"
                    " VALUES(?,?,?,?,?,?,?)", (conv_id, "", "sav", 1, "", texte, now))
                id_cloture = cur_cloture.lastrowid
        if id_cloture:
            notifier_mail_async(conv_id, id_cloture, "sav", True, texte, evenement="cloture")
        return self._json(200, {"ok": True, "status": "closed", "message": bool(texte)})


class HandlerAgent(Handler):
    """Machine agents listener: no identity header is trusted there.

    The `bouee_agent` network is shared with other containers, including an autonomous
    agent. On this port, only the possession of a token identifies.
    """

    accepte_entetes = False


def amorcer_demo():
    """Sample data for the demonstration mode — on an EMPTY database only.

    Two conversations and one announcement, so that the interface has something to
    show from the opening. Never runs if the database already contains a case.
    """
    with tx() as conn:
        if conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]:
            return
        now = int(time.time())
        exemples = [
            ("thalie", "Thalie", "reseau", "Le VPN ne répond plus", "open",
             [("user", "Depuis ce matin, impossible de me connecter au VPN."),
              ("sav", "Je regarde — peux-tu relancer l'application, et me dire si le voyant est vert ?")]),
            ("marie", "Marie", "photos", "Photos de septembre invisibles", "closed",
             [("user", "Mes photos de septembre n'apparaissent plus dans l'application."),
              ("sav", "La réindexation est terminée, elles sont revenues. Je clôture.")]),
        ]
        for owner, nom, topic, sujet, statut, msgs in exemples:
            cur = conn.execute(
                "INSERT INTO conversations(box, owner, display_name, email, subject, topic,"
                " status, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (DEFAULT_BOX, owner, nom, "", sujet, topic, statut, now, now))
            cid = cur.lastrowid
            for i, (role, corps) in enumerate(msgs):
                conn.execute(
                    "INSERT INTO messages(conv_id, author, role, auto, topic, body, created_at)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (cid, nom if role == "user" else "", role, 0, topic, corps, now + i))
        conn.execute(
            "INSERT INTO annonces(box, title, body, author, created_at, starts_at, ends_at, active)"
            " VALUES(?,?,?,?,?,?,?,?)",
            ("", "Maintenance jeudi", "Coupure prévue de 22 h à 23 h.", "Le S.A.V.",
             now, now, now + 3 * 86400, 1))


def servir(port, handler):
    ThreadingHTTPServer(("0.0.0.0", port), handler).serve_forever()


if __name__ == "__main__":
    init_db()
    # A folder that cannot be created must not prevent the chat from starting:
    # only the photos are lost, and the upload says so (503).
    try:
        os.makedirs(PIECES_DIR, exist_ok=True)
        log("normal", f"photos dans {PIECES_DIR}")
    except OSError as e:
        log("erreur", f"dossier des photos indisponible ({PIECES_DIR}) : {e}")
    if DEMO:
        amorcer_demo()
        log("normal", f"*** MODE DÉMONSTRATION : accès sans authentification, titre « {TITRE} » ***")
    threading.Thread(target=boucle_cloture, daemon=True).start()
    port = int(os.environ.get("PORT", "8000"))
    log("normal", f"en-têtes d'identité crus depuis {PROXYS_DE_CONFIANCE!r}"
                  f" — {len(ips_proxy())} adresse(s) résolue(s)")
    if BOT_TOKEN:
        if jetons_agents_existent():
            log("erreur", "BOUEE_TOKEN IGNORÉ : des jetons d'agent existent en base."
                          " Retirez la variable ou révoquez les jetons — un seul régime à la fois.")
        else:
            log("normal", "BOUEE_TOKEN accepté comme jeton d'amorçage : créez un jeton nommé"
                          " dans /config → Agents, il prendra le relais.")
    if PORT_AGENT and PORT_AGENT != port:
        threading.Thread(target=servir, args=(PORT_AGENT, HandlerAgent), daemon=True).start()
        log("normal", f"écoute agents sur :{PORT_AGENT} — jeton obligatoire, en-têtes ignorés")
    servir(port, Handler)
