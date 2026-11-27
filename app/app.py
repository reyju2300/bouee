#!/usr/bin/env python3
"""Bouée — fil de support privé entre utilisateurs et S.A.V.

Trois notions, trois rôles distincts :
  * une BOÎTE est un guichet et définit QUI LIT (un ou plusieurs groupes Authelia) ;
  * une CONVERSATION est un sujet, ouvert par un utilisateur dans une boîte ;
  * une ÉTIQUETTE qualifie la nature du message (médiathèque, accès, parc…), pour
    trier et compter sans changer le routage.

Identité : fournie par Authelia via Traefik (Remote-User / Remote-Groups /
Remote-Email). Aucun compte, aucun mot de passe côté Bouée.

Agent machine : un jeton par agent, créé dans les paramètres ; seule son
empreinte SHA-256 est conservée en base. Un appel portant
`Authorization: Bearer <jeton>` est traité comme cet agent, avec SES boîtes
et SES étiquettes. `BOUEE_TOKEN` reste accepté pour compatibilité et vaut
« toutes les boîtes ».
"""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

DB_PATH = os.environ.get("BOUEE_DB", "/data/bouee.db")
# Le défaut se déduit de l'emplacement du fichier, pas d'un chemin de conteneur :
# hors conteneur, `/app/static/index.html` n'existe pas et l'application démarre
# puis répond « page absente » (404) sur toutes les pages, alors que l'API
# fonctionne — mesuré le 2026-11-26 en installation vierge.
STATIC_INDEX = os.environ.get("BOUEE_INDEX") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "static", "index.html")
AGENT_GROUPS = {g.strip() for g in os.environ.get("SAV_GROUPS", "sav").split(",") if g.strip()}
# Titre affiché : le nom du service chez celui qui l'installe. Défaut neutre.
TITRE = os.environ.get("BOUEE_TITRE") or "Bouée"

# Mode démonstration : accès sans proxy, pour essayer l'application en local.
# Il ne s'applique QUE si la requête n'apporte aucune identité — un proxy qui
# en fournit une garde la main. Ne jamais l'activer sur une instance exposée.
DEMO = os.environ.get("BOUEE_DEMO", "").strip().lower() in ("1", "true", "oui", "yes")

# Boîtes : `id|libellé|groupe1,groupe2` séparées par `;`.
# Une boîte est lue par les membres de ses groupes ; tout utilisateur authentifié
# peut y écrire, c'est le guichet qu'on choisit, pas un privilège.
BOXES_RAW = os.environ.get("BOUEE_BOXES") or "sav|Le S.A.V.|sav,admins"

# Étiquettes : `id|libellé` séparées par `;`. Liste fermée — un champ libre ne se
# compte pas et ne se filtre pas.
# `or` et non le defaut de get() : le compose injecte la variable VIDE quand elle
# n'est pas definie dans .env, et `os.environ.get(nom, defaut)` renverrait "" —
# le defaut ne s'appliquerait jamais. Mesure le 2026-11-26 : une seule etiquette
# « Autre » dans l'interface pour cette raison exacte.
TOPICS_RAW = os.environ.get("BOUEE_TOPICS") or (
    # Neutres à dessein : ce fichier est distribué, il ne doit pas nommer les
    # services d'une installation particulière. Les bases existantes gardent
    # les libellés qu'elles ont déjà ; ceux-ci ne servent qu'à amorcer.
    "connexion|Connexion / comptes;medias|Médias (films, séries);photos|Photos;"
    "fichiers|Fichiers et documents;lecture|Lecture (livres, BD);maison|Maison connectée;"
    "reseau|Réseau / VPN;applications|Applications web;site|Site public;autre|Autre / je ne sais pas"
)

# Noms d'en-têtes configurables : le défaut (Remote-*) est celui d'Authelia,
# d'authentik et d'oauth2-proxy.
# SMTP pour les notifications par mail. Le mot de passe vient de l'environnement
# (secrets.env), jamais de la base : c'est un secret, pas un réglage d'usage.
# Niveau de journalisation : `normal` (défaut) garde les événements métier et
# les erreurs mais tait les lectures de polling — le front interroge deux fois
# toutes les 4 s par onglet, soit plus de 40 000 lignes par jour qui noient tout
# le reste. `debug` dit tout, `quiet` ne garde que les erreurs.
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

# ---------- langues ---------------------------------------------------------
# La liste vient du compose (`BOUEE_LANGUES`, séparée par des virgules). La
# première est celle de repli : elle sert quand la préférence d'un utilisateur
# n'est plus proposée. Une langue inconnue est ignorée au démarrage plutôt que
# de faire tomber le conteneur.
LANGUES = tuple(
    dict.fromkeys(l.strip().lower()
                  for l in (os.environ.get("BOUEE_LANGUES") or "en").split(",")
                  if l.strip().lower() in ("fr", "de", "it", "en"))
) or ("en",)
LANGUE_REPLI = LANGUES[0]
_DICOS = {}


def dictionnaire(langue):
    """Charge `static/i18n/<langue>.json`, une fois par processus.

    Une langue absente retombe sur le repli, puis sur un dictionnaire vide : une
    page sans traduction reste lisible, elle n'affiche simplement pas ses clés.
    """
    if langue in _DICOS:
        return _DICOS[langue]
    # Les dictionnaires suivent l'index, mais ils sont livrés avec le code : si
    # `BOUEE_INDEX` désigne une page ailleurs (démonstration, page de test), on
    # cherche aussi à côté du script plutôt que de renvoyer un dictionnaire vide
    # — ce qui afficherait la clé française en guise de traduction.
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
    """Traduit une clé. Une clé absente renvoie son propre nom : le trou se voit
    au lieu de passer inaperçu."""
    texte = dictionnaire(langue).get(cle) or cle
    for nom, valeur in vars.items():
        texte = texte.replace("{" + nom + "}", str(valeur))
    return texte


def _traduire_erreur(message, langue):
    """Traduit un message d'erreur du serveur.

    Certains sont construits par concaténation (« boîte inconnue : nas ») : on
    cherche alors la plus longue clé qui en est le préfixe, et on traduit ce
    préfixe en gardant la fin telle quelle.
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
    """Normalise un code de langue. « de-CH » et « fr_CA » sont ramenés à « de »
    et « fr » ; une langue non proposée renvoie None."""
    base = (valeur or "").strip().lower().replace("_", "-").split("-")[0]
    return base if base in LANGUES else None
RATE_PER_MIN = 30
SAV_LABEL = "Le S.A.V."
_OWNER = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_rate = {}


def _secret(name, default=""):
    """Variable ou fichier. Convention du parc : les secrets vivent dans un
    fichier 600 monté par Docker secret, jamais dans .env ni dans le compose."""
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


# ---------- configuration déclarative --------------------------------------
def _parse_boxes(raw):
    """`id|libellé|groupe1,groupe2` → liste de dicts. Ignore les entrées invalides."""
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
    """`id|libellé` → liste de dicts ; l'ordre est celui de l'interface."""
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
    """Étiquettes dans l'ordre d'affichage — la base fait foi depuis la v5."""
    return [{"id": r["id"], "label": r["label"]}
            for r in conn.execute("SELECT id, label FROM topics ORDER BY position, id")]


def ids_topics(conn):
    """Identifiants valides, pour refuser une étiquette inconnue à l'écriture."""
    return {r["id"] for r in conn.execute("SELECT id FROM topics")}


def ids_topics_db():
    """Même chose quand aucune transaction n'est ouverte : plusieurs handlers
    valident l'étiquette avant d'écrire, donc avant leur `with tx()`."""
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
    """Transaction explicite : commit si tout passe, rollback sinon, fermeture
    systématique. Le suivi implicite de sqlite3 n'est pas fiable ici — une
    écriture validée seulement dans la connexion courante est un fil perdu."""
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


# ---------- réglages modifiables par le S.A.V. ------------------------------
# Valeurs par défaut ; la table `settings` les surcharge. Un réglage se relit à
# chaque usage (pas de cache) : une modification dans la page de configuration
# prend effet au message suivant, sans redémarrage.
REGLAGES = {
    "accuse_actif": ("1", "Envoyer un accusé de réception à l'ouverture d'un cas"),

    "accuse_delai_s": (
        "5",
        "Délai avant l'apparition de l'accusé (secondes) — un accusé instantané se lit "
        "comme un écho, pas comme un message reçu",
    ),
    "cloture_auto_jours": ("0", "Clôture automatique après N jours d'inactivité (0 = jamais)"),

    # Notifications par mail. Désactivées par défaut : rien ne sort du NAS tant
    # que quelqu'un ne l'a pas demandé, et le mode simulation est actif en plus.
    "mail_actif": ("0", "Prévenir l'utilisateur par mail quand le S.A.V. répond"),
    "mail_contenu": ("resume", "Contenu du mail : resume (générique + lien) ou complet (texte réel)"),
    "mail_quand": ("tout", "Quand prévenir : tout, premiere_cloture, jamais"),
    "mail_simulation": ("1", "Mode simulation : écrire le mail dans le journal sans l'envoyer"),
    # Textes des mails. Personnalisables : « Le S.A.V. » n'a de sens que sur une
    # installation donnée, et chaque parc veut sa signature. Variables : {sujet}
    # et {lien} (l'URL directe de la conversation).
}

# ---------- textes personnalisables ----------------------------------------
# Un texte par langue proposée. Vide = le texte intégré de cette langue, lu dans
# le dictionnaire i18n : personne n'a à écrire quoi que ce soit pour que ça
# fonctionne, et celui qui personnalise assume sa langue (il écrit pour tous).
TEXTES_PERSONNALISABLES = {
    "accuse_texte": "Texte de l'accusé de réception",
    "cloture_texte": "Message envoyé à l'utilisateur à la clôture",
    "mail_texte_reponse": "Introduction quand le S.A.V. répond ({sujet}, {lien})",
    "mail_texte_cloture": "Introduction du mail de clôture",
    "mail_texte_resume": "Phrase du résumé (contenu = resume)",
    "mail_signature": "Signature ajoutée au bas du mail",
}

# Le texte intégré, en français — c'est la clé du dictionnaire. La traduction
# vient de `tr()`.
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
    """Texte d'un message, dans cette langue.

    Le texte écrit par l'administrateur pour cette langue s'il existe ; sinon le
    texte intégré, traduit. C'est ce qui rend la personnalisation facultative
    sans jamais laisser un message vide.
    """
    valeur = (cfg.get(f"{cle}_{langue}") or "").strip()
    if not valeur and langue != LANGUE_REPLI:
        # Une langue non renseignée retombe sur celle de repli : mieux vaut un
        # message dans une autre langue qu'aucun message.
        valeur = (cfg.get(f"{cle}_{LANGUE_REPLI}") or "").strip()
    if valeur:
        return valeur
    return tr(TEXTES_DEFAUT.get(cle, ""), langue)


def langue_de_user(conn, user):
    """Langue enregistrée d'un utilisateur, sans requête HTTP donc sans cookie.
    Sert quand on écrit à quelqu'un d'autre : le mail de réponse, la clôture
    automatique d'un cas appartenant à un tiers."""
    try:
        r = conn.execute("SELECT langue FROM preferences WHERE user=?", (user,)).fetchone()
        if r and r["langue"] in LANGUES:
            return r["langue"]
    except Exception:
        pass
    return LANGUE_REPLI


def _gabarit(modele, sujet, lien):
    """Remplace les variables d'un texte de réglage. Un texte vide reste vide :
    on n'impose jamais de phrase à quelqu'un qui n'en a pas écrit."""
    return (modele or "").replace("{sujet}", sujet).replace("{lien}", lien)


def _lien_conversation(conv_id):
    hote = (os.environ.get("BOUEE_HOST_PUBLIC") or os.environ.get("BOUEE_HOST") or "").strip()
    return f"https://{hote}/?conv={conv_id}" if hote else ""


def envoyer_mail(destinataire, sujet, corps):
    """Envoie un message par SMTP. Ne lève jamais : retourne (ok, motif).

    `smtplib` et `email` sont dans la bibliothèque standard — aucune dépendance
    ajoutée à l'image, ce qui est la propriété qui rend Bouée distribuable."""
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
    """Corps du mail, construit depuis les réglages et dans la langue du
    destinataire. Isolé pour être testable sans SMTP."""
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
    # Le lien en pied n'est ajouté que si le texte RÉELLEMENT utilisé ne le
    # contient pas déjà. Regarder tous les textes confondus supprimait le lien
    # dès que {lien} apparaissait dans un modèle inutilisé — vu par test_v13.
    if lien and "{lien}" not in (modele or ""):
        corps += tr("Lire la conversation : {lien}", langue, lien=lien) + "\n"
    return corps


def notifier_mail(conv_id, message_id, role, auto, texte, evenement="reponse"):
    """Prévient l'utilisateur par mail, selon les réglages.

    Appelée APRÈS l'écriture du message et hors transaction : un SMTP lent ne
    doit pas tenir la base, et un échec d'envoi ne doit pas empêcher la réponse
    d'exister. L'anti-doublon est porté par `UNIQUE(message_id)`."""
    try:
        with tx() as conn:
            cfg = reglages(conn)
            if cfg.get("mail_actif") != "1" or cfg.get("mail_quand") == "jamais":
                return
            if role == "user":
                return
            if auto and evenement != "cloture":
                return          # l'accusé est déjà dans l'application : inutile par mail
            conv = conn.execute("SELECT * FROM conversations WHERE id=?",
                                (conv_id,)).fetchone()
            if not conv:
                return
            if cfg.get("mail_quand") == "premiere_cloture" and evenement != "cloture":
                # « premiere_cloture » = la première réponse, puis la clôture.
                n = conn.execute(
                    "SELECT COUNT(*) FROM messages WHERE conv_id=? AND role IN ('sav','agent')"
                    " AND auto=0", (conv_id,)).fetchone()[0]
                if n != 1:
                    return
            dest = (conv["email"] or "").strip()
            if not dest:
                log("normal", f"[mail] aucune adresse pour {conv['owner']!r} — rien envoyé")
                return
            # Langue du destinataire : sa préférence enregistrée. C'est ici que
            # la table `preferences` gagne sa place — la requête vient du
            # navigateur de celui qui répond, pas de celui qui reçoit.
            langue = langue_de_user(conn, conv["owner"])
            sujet_conv = conv["subject"] or tr("votre conversation", langue)
            # Une clôture n'est pas une réponse : le libellé doit le dire, sinon
            # l'utilisateur cherche un message qui n'existe pas.
            action = tr("Clôture de" if evenement == "cloture" else "Réponse à", langue)
            sujet = f"[{TITRE}] {action} « {sujet_conv} »"[:120]
            simulation = cfg.get("mail_simulation") == "1"
            cur = conn.execute(
                "INSERT OR IGNORE INTO notifications"
                "(conv_id, message_id, destinataire, sujet, mode, sent_at)"
                " VALUES(?,?,?,?,?,?)",
                (conv_id, message_id, dest, sujet,
                 "simulation" if simulation else "reel", int(time.time())))
            if not cur.rowcount:
                return          # déjà notifié pour ce message

        corps = corps_mail(cfg, sujet_conv, texte, evenement,
                          _lien_conversation(conv_id), langue)
        if simulation:
            log("normal", f"[mail simulé] → {dest} · {sujet}")
            return
        ok, motif = envoyer_mail(dest, sujet, corps)
        if not ok:
            log("erreur", f"[mail] échec vers {dest} : {motif}")
    except Exception as e:      # une notification ne casse jamais une réponse
        log("erreur", f"[mail] erreur inattendue : {type(e).__name__}: {e}")


def reglages(conn):
    """Tous les réglages, valeurs par défaut comprises."""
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


def cloturer_inactives(conn, jours, cfg=None):
    """Ferme les conversations inactives depuis `jours` — mais JAMAIS une
    conversation dont le dernier message non automatique vient de l'utilisateur :
    ce serait effacer une demande restée sans réponse, exactement ce que le
    produit sert à ne pas perdre. Retourne le nombre de conversations fermées.

    La clôture laisse un dernier message à l'utilisateur (`auto=1`), pour qu'il
    sache que l'issue est close plutôt que de la découvrir en ne pouvant plus
    écrire. Le délai est en JOURS : à l'échelle d'un S.A.V. familial, l'heure
    est une unité fausse, et une config en heures invite à se tromper d'un
    facteur 24."""
    if jours <= 0:
        return 0
    seuil = int(time.time()) - jours * 86400
    ids = [r["id"] for r in conn.execute(
        """
        SELECT c.id FROM conversations c
        WHERE c.status='open' AND c.updated_at < ?
          AND c.id NOT IN (
            SELECT c2.id FROM conversations c2
            JOIN messages m ON m.id = (SELECT MAX(id) FROM messages
                                       WHERE conv_id=c2.id AND auto=0)
            WHERE m.role='user'
          )
        """, (seuil,)).fetchall()]
    if not ids:
        return 0
    now = int(time.time())
    for i in ids:
        conn.execute("UPDATE conversations SET status='closed' WHERE id=?", (i,))
        # Chaque cas a son propriétaire, donc sa langue : le message de clôture
        # est écrit dans celle de la personne concernée, pas dans celle de
        # l'administrateur qui a réglé le délai.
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
    """Fil de fond : vérifie le réglage et ferme ce qui doit l'être.

    Pourquoi un fil et non une tâche au moment de la lecture : les métriques et
    les alertes doivent voir l'état réel, sinon une conversation fermée la nuit
    resterait comptée « ouverte » jusqu'au prochain passage d'un utilisateur."""
    while True:
        try:
            with tx() as conn:
                cfg = reglages(conn)
                jours = int(cfg.get("cloture_auto_jours") or 0)
                n = cloturer_inactives(conn, jours, cfg)
                if n:
                    log("normal", f"clôture automatique : {n} conversation(s) fermée(s) après {jours} j")
        except Exception as e:      # une erreur de fond ne doit pas tuer le fil
            log("erreur", f"clôture automatique en erreur : {type(e).__name__}: {e}")
        time.sleep(900)             # toutes les 15 minutes


def init_db():
    """Crée le schéma v2. Une base v1 (threads/messages par owner) est reprise
    en une conversation par fil, dans la première boîte : la copie coûte trois
    requêtes, et les essais existants ne sont pas à jeter par principe.

    L'ordre compte : les tables v1 sont renommées AVANT `executescript`, sinon
    `CREATE TABLE IF NOT EXISTS messages` laisse l'ancienne en place et l'index
    sur `conv_id` échoue (`no such column`)."""
    with tx() as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        v1 = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='threads'"
        ).fetchone()
        reprise = bool(v1) and version < 2 and "owner" in {
            r["name"] for r in conn.execute("PRAGMA table_info(threads)")
        }
        if reprise:
            conn.execute("ALTER TABLE threads RENAME TO threads_v1")
            conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='messages'"
            ).fetchone() and conn.execute("ALTER TABLE messages RENAME TO messages_v1")
        conn.executescript(SCHEMA_V2)
        _seed_boxes(conn)
        # v5 : les étiquettes quittent le YAML pour la base. Ce sont des
        # paramètres d'usage — on en ajoute une le jour où on branche un
        # appareil, sans reconstruire le conteneur. `BOUEE_TOPICS` ne sert plus
        # qu'à amorcer une base neuve.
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

        # v6 : jetons d'agent. Le jeton en clair n'est JAMAIS stocké — seule son
        # empreinte SHA-256 l'est, comme pour une clé d'API. Une copie de la base
        # ne permet donc pas de s'authentifier.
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

        # v6 aussi : le rôle machine portait un nom propre dans la première
        # version, celui de l'agent installé à l'origine. Un logiciel publié ne
        # peut pas dépendre du nom d'un agent particulier : la valeur historique
        # est conservée dans le SQL ci-dessous (des bases l'ont encore), mais
        # tout ce qui est écrit ici s'appelle désormais « agent ».
        # SQLite ne modifie pas une contrainte CHECK en place : la table est
        # reconstruite et la valeur renommée.
        sql_messages = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='messages'"
        ).fetchone()
        # La condition porte sur le SCHÉMA, pas sur une valeur : toute base dont
        # la contrainte n'admet pas encore `agent` est reconstruite, quel que
        # soit le nom que portait le rôle machine. Aucun nom propre en dur.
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
        # v3 : colonne `auto` (accusés) sur une base qui existe déjà. ALTER n'a
        # pas de `IF NOT EXISTS`, donc on interroge le schéma réel.
        cols_notif = {r["name"] for r in conn.execute("PRAGMA table_info(notifications)")}
        if cols_notif and "sujet" not in cols_notif:
            conn.execute("ALTER TABLE notifications ADD COLUMN sujet TEXT NOT NULL DEFAULT ''")
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(messages)")}
        if "auto" not in cols:
            conn.execute("ALTER TABLE messages ADD COLUMN auto INTEGER NOT NULL DEFAULT 0")
        for cle, (val, _) in REGLAGES.items():
            conn.execute("INSERT OR IGNORE INTO settings(key, value, updated_at) VALUES(?,?,?)",
                         (cle, val, int(time.time())))
        # Le délai de clôture est passé des heures aux jours : une valeur déjà
        # réglée est convertie (arrondi supérieur) puis l'ancienne clé disparaît,
        # pour qu'un réglage existant ne soit pas silencieusement perdu.
        ancien = conn.execute(
            "SELECT value FROM settings WHERE key='cloture_auto_heures'").fetchone()
        if ancien and str(ancien["value"]).strip().isdigit() and int(ancien["value"]) > 0:
            jours = (int(ancien["value"]) + 23) // 24
            conn.execute("UPDATE settings SET value=? WHERE key='cloture_auto_jours' AND value='0'",
                         (str(jours),))
        conn.execute("DELETE FROM settings WHERE key='cloture_auto_heures'")
        # Un réglage resté à l'ANCIENNE valeur par défaut suit la nouvelle : sinon
        # un texte soigné n'arriverait jamais chez quelqu'un qui n'a rien
        # personnalisé. Une valeur modifiée par l'utilisateur n'est pas touchée.
        # Les six textes sont désormais rangés PAR LANGUE (`accuse_texte_fr`…).
        # Les anciennes clés monolingues sont retirées, pas recopiées : leur
        # contenu était un défaut, et le laisser passer pour une personnalisation
        # figerait une langue que l'administrateur n'a jamais choisie.
        conn.execute("""DELETE FROM settings WHERE key IN (
            'accuse_texte', 'cloture_texte', 'mail_texte_reponse',
            'mail_texte_cloture', 'mail_texte_resume', 'mail_signature')""")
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
        # Langue choisie par chaque utilisateur. Cette table existe parce qu'un
        # mail est écrit depuis le navigateur de celui qui répond : sans
        # préférence enregistrée, le serveur ne peut pas savoir dans quelle
        # langue écrire au destinataire.
        conn.execute("""CREATE TABLE IF NOT EXISTS preferences (
            user       TEXT PRIMARY KEY,
            langue     TEXT NOT NULL,
            updated_at INTEGER NOT NULL
        )""")
        conn.execute("PRAGMA user_version=7")


# ---------- helpers ---------------------------------------------------------
def booleen(v):
    return str(v).strip().lower() in ("1", "true", "oui", "yes", "on")


def _liste(valeur):
    """Liste ou CSV -> ensemble. Un tableau JSON et une chaîne « a,b » sont
    acceptés indifféremment : l'API reste simple pour n8n comme pour curl."""
    if isinstance(valeur, list):
        return {str(x).strip() for x in valeur if str(x).strip()}
    return {x.strip() for x in str(valeur or "").split(",") if x.strip()}


def _csv(valeur):
    """Liste CSV -> ensemble, ou None quand c'est vide : None signifie « tout ».
    La distinction vide/absent compte : elle décide d'un accès ou d'un filtre."""
    v = {x.strip() for x in (valeur or "").split(",") if x.strip()}
    return v or None


def jeton_agent(jeton):
    """Identité portée par un jeton nommé, ou None. L'empreinte est comparée en
    SQL sur une colonne dédiée : le jeton en clair n'existe nulle part en base."""
    empreinte = hashlib.sha256(jeton.encode("utf-8")).hexdigest()
    with tx() as conn:
        row = conn.execute("SELECT * FROM agent_tokens WHERE hash=?", (empreinte,)).fetchone()
        if not row:
            return None
        maintenant = int(time.time())
        # last_used est écrit au plus une fois par minute : sans cela, chaque
        # requête HTTP ferait une écriture inutile dans la base.
        if not row["last_used"] or maintenant - row["last_used"] > 60:
            conn.execute("UPDATE agent_tokens SET last_used=? WHERE id=?",
                         (maintenant, row["id"]))
        return {"id": row["id"], "name": row["name"],
                "boxes": _csv(row["boxes"]), "topics": _csv(row["topics"]),
                "can_close": bool(row["can_close"])}


class EcriturePerdue(Exception):
    """Le message relu ne correspond pas à ce qui a été écrit : on n'accuse pas
    réception d'un message qu'on ne saurait pas retrouver."""


class Handler(BaseHTTPRequestHandler):
    server_version = "bouee"

    # ---------- outils ---------------------------------------------------
    def _json(self, code, payload):
        # Les messages d'erreur partent en clair vers l'interface : ils sont
        # traduits ici, en un seul point, plutôt qu'aux quarante-cinq endroits
        # qui les produisent. La langue est résolue au début de la requête.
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
            # Compatibilité : l'ancien jeton unique de la variable d'environnement.
            # Il vaut « toutes les boîtes » et ne peut pas gérer d'autres jetons.
            if BOT_TOKEN and secrets.compare_digest(jeton, BOT_TOKEN):
                name = (self.headers.get("X-Bouee-Actor") or "agent").strip()[:64]
                return {"user": name, "name": name, "email": "", "agent": True,
                        "bot": True, "groups": set(AGENT_GROUPS),
                        "boxes": None, "topics": None, "can_close": True,
                        "token_id": None}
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

    def log_message(self, fmt, *args):
        """Journalisation des requêtes, filtrée par niveau.

        En `normal`, les lectures sont tues : le front interroge deux fois
        toutes les 4 s par onglet ouvert. Restent les écritures (POST, PATCH,
        DELETE) et les réponses d'erreur — précisément ce qu'on veut voir.
        """
        seuil = _SEUIL[NIVEAU_LOG]
        if seuil == 0:
            return
        # `log_request` passe ('"GET /x HTTP/1.1"', 404, '-') : le code est le
        # premier entier des arguments, pas le premier argument (qui est la
        # ligne de requête). Chercher naïvement dans args[0] rendait les 4xx
        # muets — mesuré le 2026-11-27.
        # `log_request` appelle `log_message` avec le code déjà converti en
        # CHAÎNE ('404'), et la ligne de requête en premier argument. Il faut
        # donc tenter la conversion de chaque argument.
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
        return True

    def _boites_lues(self, ident):
        """Boîtes que cette identité peut lire : toutes pour un agent dont les
        groupes couvrent, ses propres conversations sinon."""
        if not ident["agent"]:
            return set(BOX_BY_ID)
        restreintes = ident.get("boxes")
        if restreintes is not None:
            return {b["id"] for b in BOXES if b["id"] in restreintes}
        return {b["id"] for b in BOXES if b["groups"] & ident["groups"]} or set()

    def _peut_lire(self, ident, conv):
        if conv is None:
            return False
        if conv["owner"] == ident["user"]:
            return True
        return ident["agent"] and conv["box"] in self._boites_lues(ident)

    def _conv(self, conn, conv_id):
        return conn.execute("SELECT * FROM conversations WHERE id=?", (conv_id,)).fetchone()

    # ---------- routes ---------------------------------------------------
    def do_GET(self):
        u = urlparse(self.path)
        path = u.path.rstrip("/") or "/"
        query = parse_qs(u.query)

        if path == "/health":
            # Un conteneur qui tourne avec une base illisible n'est pas en
            # santé : on interroge la base, pas seulement le processus.
            try:
                with tx() as conn:
                    conn.execute("SELECT 1 FROM conversations LIMIT 1").fetchall()
                return self._json(200, {"ok": True, "db": "ok"})
            except Exception as e:
                return self._json(503, {"ok": False, "db": type(e).__name__})

        ident = self.identity()
        self._langue = self.langue(ident)
        if path == "/":
            return self.serve_static("index.html")
        if path == "/config":
            return self.serve_static("config.html")
        if path == "/messages":
            return self.serve_static("messages.html")
        # Le moteur de traduction est un fichier statique ordinaire ; sans cette
        # route il tombait en 404 et les pages restaient en français.
        if path == "/i18n.js":
            return self.serve_static("i18n.js")
        # Vues destinées à être intégrées dans un autre tableau de bord (iframe).
        # Elles ne contiennent aucune logique propre au dashboard : tout vient de
        # /api/notifs, donc elles fonctionnent à l'identique partout.
        if path == "/embed/banner":
            return self.serve_static("embed-banner.html")
        if path == "/embed/bell":
            return self.serve_static("embed-bell.html")
        if path == "/notifs":
            return self.serve_static("notifs.html")
        if ident is None:
            return self._json(401, {"error": "non authentifié"})

        parts = [unquote(p) for p in path.split("/") if p]

        # Dictionnaire de langue, servi tel quel. Il vit sous `static/i18n/`,
        # donc il suit la page dans le même volume — pas de route dédiée à
        # maintenir, et un cache navigateur qui fonctionne.
        if len(parts) == 2 and parts[0] == "i18n" and parts[1].endswith(".json"):
            langue = langue_demandee(parts[1][:-5])
            if not langue:
                return self._json(404, {"error": "langue non proposée"})
            return self.serve_static(f"i18n/{langue}.json")

        if parts == ["api", "me"]:
            with tx() as conn:
                etiquettes = lire_topics(conn)
            return self._json(200, {
                "user": ident["user"], "name": ident["name"], "agent": ident["agent"],
                "boxes": [{"id": b["id"], "label": b["label"]} for b in BOXES],
                "topics": etiquettes,
                "titre": TITRE,
                # La langue et la liste : le sélecteur n'apparaît que si l'instance
                # en propose plusieurs. Une préférence enregistrée l'emporte sur
                # l'en-tête du navigateur, qui ne sert qu'au premier contact.
                "langue": self.langue(ident),
                "langues": list(LANGUES),
                "lu": sorted(self._boites_lues(ident)),
            })

        if parts == ["api", "config"]:
            if not ident["agent"]:
                return self._json(403, {"error": "réservé au S.A.V."})
            return self.get_config()

        if parts == ["api", "annonces"]:
            return self.list_annonces(ident)

        if parts == ["api", "notifs"]:
            return self.list_notifs(ident)

        if parts == ["api", "recherche"]:
            return self.rechercher(ident, query)

        if parts == ["api", "owners"]:
            if not ident["agent"]:
                return self._json(403, {"error": "réservé au S.A.V."})
            return self.list_owners()

        if parts == ["api", "agents"]:
            if not ident["agent"] or ident["bot"]:
                return self._json(403, {"error": "réservé au S.A.V."})
            return self.list_agents()

        if parts == ["api", "conversations"]:
            return self.list_conversations(ident, query)

        if parts == ["api", "unanswered"]:
            if not ident["agent"]:
                return self._json(403, {"error": "réservé au S.A.V."})
            return self.list_unanswered(ident)

        if len(parts) == 4 and parts[:2] == ["api", "conversations"] and parts[3] == "messages":
            return self.get_messages(ident, parts[2], query)

        # Export des étiquettes : GET, et non POST — c'est un téléchargement.
        # Le fichier produit est directement réimportable, il sert de modèle de
        # format à qui veut écrire le sien à la main.
        if parts == ["api", "topics", "exporter"]:
            if not ident["agent"]:
                return self._json(403, {"error": "réservé au S.A.V."})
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
            return

        return self._json(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path.rstrip("/")
        ident = self.identity()
        if ident is None:
            return self._json(401, {"error": "non authentifié"})
        self._langue = self.langue(ident)
        parts = [unquote(p) for p in path.split("/") if p]

        # Préférence de langue : chacun la sienne, à tout moment. Ce n'est pas un
        # réglage d'instance — d'où une route distincte de /api/config, ouverte à
        # tout utilisateur authentifié.
        if parts == ["api", "preferences"]:
            return self.post_preferences(ident)
        if parts == ["api", "config"]:
            if not ident["agent"]:
                return self._json(403, {"error": "réservé au S.A.V."})
            return self.post_config(ident)
        if parts == ["api", "config", "cloture"]:
            if not ident["agent"]:
                return self._json(403, {"error": "réservé au S.A.V."})
            return self.post_cloture(ident)
        if parts == ["api", "annonces"]:
            if not ident["agent"]:
                return self._json(403, {"error": "réservé au S.A.V."})
            return self.post_annonce(ident)
        if len(parts) == 4 and parts[:2] == ["api", "annonces"] and parts[3] == "vue":
            return self.marquer_annonce_vue(ident, parts[2])
        if len(parts) == 4 and parts[:2] == ["api", "annonces"] and parts[3] == "retirer":
            if not ident["agent"]:
                return self._json(403, {"error": "réservé au S.A.V."})
            return self.retirer_annonce(ident, parts[2])
        if parts == ["api", "agents"]:
            if not ident["agent"] or ident["bot"]:
                return self._json(403, {"error": "réservé au S.A.V."})
            return self.creer_agent(ident)
        if len(parts) == 4 and parts[:2] == ["api", "agents"] and parts[3] == "supprimer":
            if not ident["agent"] or ident["bot"]:
                return self._json(403, {"error": "réservé au S.A.V."})
            return self.supprimer_agent(ident, parts[2])
        if parts == ["api", "agent", "message"]:
            if not ident["agent"]:
                return self._json(403, {"error": "réservé au S.A.V."})
            return self.post_agent_message(ident)
        if parts == ["api", "conversations"]:
            return self.create_conversation(ident)
        if len(parts) == 4 and parts[:2] == ["api", "conversations"] and parts[3] == "messages":
            return self.post_message(ident, parts[2])
        if len(parts) == 4 and parts[:2] == ["api", "conversations"] and parts[3] == "close":
            return self.set_status(ident, parts[2], "closed")

        # Étiquettes : paramètre d'usage, réservé au S.A.V. La liste reste
        # fermée (c'est ce qui la rend comptable et filtrable), mais elle
        # s'édite désormais ici et non plus dans le YAML du conteneur.
        if parts == ["api", "topics"]:
            if not ident["agent"]:
                return self._json(403, {"error": "réservé au S.A.V."})
            return self.creer_topic()
        if parts == ["api", "topics", "importer"]:
            if not ident["agent"]:
                return self._json(403, {"error": "réservé au S.A.V."})
            return self.importer_topics()
        if len(parts) == 3 and parts[:2] == ["api", "topics"]:
            if not ident["agent"]:
                return self._json(403, {"error": "réservé au S.A.V."})
            return self.renommer_topic(parts[2])
        if len(parts) == 4 and parts[:2] == ["api", "topics"] and parts[3] == "supprimer":
            if not ident["agent"]:
                return self._json(403, {"error": "réservé au S.A.V."})
            return self.supprimer_topic(parts[2])
        return self._json(404, {"error": "not found"})

    # ---------- implémentations -----------------------------------------
    def langue(self, ident):
        """Langue de lecture et d'écriture pour cet utilisateur.

        Ordre : préférence enregistrée, puis `Accept-Language` du navigateur,
        puis la langue de repli de l'instance. La préférence passe en premier
        parce qu'elle seule survit au changement de poste — et parce que c'est
        la seule source exploitable quand on écrit à quelqu'un d'autre.
        """
        # Le cookie est posé à chaque choix de langue. Il évite une lecture
        # SQLite par requête — le front interroge deux fois toutes les 4 s.
        m = re.search(r"(?:^|;\s*)bouee_langue=([a-z]{2})", self.headers.get("Cookie") or "")
        if m and m.group(1) in LANGUES:
            return m.group(1)
        # `bot`, pas `agent` : un humain du S.A.V. est marqué `agent` lui aussi,
        # et il doit pouvoir lire dans sa langue.
        if ident and not ident.get("bot"):
            try:
                with tx() as conn:
                    r = conn.execute("SELECT langue FROM preferences WHERE user=?",
                                     (ident["user"],)).fetchone()
                if r and r["langue"] in LANGUES:
                    return r["langue"]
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
        langue = langue_demandee(data.get("langue"))
        if not langue:
            return self._json(400, {"error": "langue non proposée",
                                    "langues": list(LANGUES)})
        # Seuls les jetons machine sont refusés. Un humain du S.A.V. est marqué
        # `agent` lui aussi : le distinguer sur `bot`, sinon le personnel ne
        # pourrait pas choisir sa langue.
        if ident.get("bot"):
            return self._json(403, {"error": "réservé aux utilisateurs"})
        with tx() as conn:
            conn.execute(
                "INSERT INTO preferences(user, langue, updated_at) VALUES(?,?,?)"
                " ON CONFLICT(user) DO UPDATE SET langue=excluded.langue,"
                " updated_at=excluded.updated_at",
                (ident["user"], langue, int(time.time())))
        log("normal", f"langue de {ident['user']} : {langue}")
        return self._json(200, {"ok": True, "langue": langue})

    def serve_static(self, nom):
        chemin = os.path.join(os.path.dirname(STATIC_INDEX) or ".", nom)
        try:
            with open(chemin, "rb") as fh:
                raw = fh.read()
        except OSError:
            return self._json(404, {"error": "page absente"})
        # Le dictionnaire de langue passe par ici : le type doit suivre
        # l'extension, sinon le navigateur reçoit du JSON étiqueté « html ».
        # Le type suit l'extension. Un `.js` servi en `text/html` est refusé par
        # le navigateur (« MIME type not executable ») : le script ne s'exécute
        # pas, window.i18n reste indéfini, et les pages tombent en erreur.
        if nom.endswith(".json"):
            type_mime = "application/json"
        elif nom.endswith(".js"):
            type_mime = "text/javascript"
        elif nom.endswith(".css"):
            type_mime = "text/css"
        else:
            type_mime = "text/html"
        self.send_response(200)
        self.send_header("Content-Type", f"{type_mime}; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def list_conversations(self, ident, query):
        maintenant = int(time.time())      # borne de visibilité des messages différés
        box = (query.get("box") or [""])[0]
        filtre = " AND c.box=?" if box in BOX_BY_ID else ""
        args = [box] if filtre else []
        # Archives : les cas clos, sortis de la liste courante. Sans cette
        # séparation, les clos consommaient le quota `LIMIT 200` et pouvaient
        # rendre invisibles des cas encore ouverts — sans aucun message.
        archives = str((query.get("archives") or [""])[0]).lower() in ("1", "true", "oui")
        etat = "closed" if archives else "open"
        # Pagination des archives par curseur composite (updated_at, id) : deux
        # cas clos à la même seconde ne doivent pas être sautés ni répétés, ce
        # qu'un curseur sur la seule date provoquerait.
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
                nb_archives = conn.execute(
                    "SELECT COUNT(*) FROM conversations c"
                    " WHERE c.status='closed' AND c.owner=?",
                    (ident["user"],)).fetchone()[0]
                rows = conn.execute(
                    f"""SELECT c.*, (SELECT COUNT(*) FROM messages m
                                     WHERE m.conv_id=c.id AND m.role!='user'
                                       AND m.id>c.user_read_upto AND m.created_at<=?)
                               AS unread
                        FROM conversations c
                        WHERE c.owner=? AND c.status=?{filtre}{borne}
                        ORDER BY c.updated_at DESC, c.id DESC LIMIT {plafond}""",
                    [maintenant, ident["user"], etat] + args + args_borne).fetchall()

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
                        apercu["author"] = SAV_LABEL          # masquage côté serveur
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
        """Recherche plein texte dans les sujets et les messages.

        Volontairement sans FTS5 : la recherche s'appuie sur le classement
        SQLite de l'image (`python:3.13-alpine`), qui n'est pas garanti de
        l'embarquer ; une table virtuelle absente ferait échouer la migration
        au démarrage. Le filtre est donc fait en Python sur les lignes déjà
        cloisonnées, ce qui a un second avantage : la comparaison ignore les
        accents (`unicodedata`), ce que `LIKE` ne sait pas faire.

        Limite assumée : tout le contenu visible est chargé. À l'échelle d'un
        homelab (quelques milliers de messages) c'est immédiat ; au-delà, il
        faudra une table FTS5 avec détection de disponibilité.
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
        # Les étiquettes d'un jeton restreignent son TRAVAIL, pas sa visibilité :
        # il voit la boîte, mais ne prend que ce qui le concerne. Les autres
        # conversations restent dans la file du S.A.V. humain.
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
            # `?after=<id>` : le battement de 4 s ne transporte que les messages
            # arrivés depuis le dernier affiché. Sans cela, un fil de 500
            # messages était retransféré en entier 900 fois par heure.
            try:
                apres = int((query.get("after") or ["0"])[0] or 0)
            except ValueError:
                apres = 0
            msgs = conn.execute(
                "SELECT id, author, role, auto, topic, body, created_at FROM messages"
                " WHERE conv_id=? AND created_at<=? AND id>? ORDER BY id",
                (conv_id, int(time.time()), apres)).fetchall()
            top = msgs[-1]["id"] if msgs else 0
            col = "agent_read_upto" if ident["agent"] else "user_read_upto"
            conn.execute(f"UPDATE conversations SET {col}=? WHERE id=? AND {col}<?",
                         (top, conv_id, top))
        sortie = []
        moi = ident["name"] or ident["user"]
        for m in msgs:
            d = dict(m)
            d["auto"] = bool(d["auto"])
            # `mine` est calculé ici : comparer des noms côté navigateur casse dès
            # qu'un utilisateur change de nom affiché (mesuré : « Julien » vs
            # « Julien Rey » et plus aucune bulle à droite).
            d["mine"] = d["author"] == moi
            # Côté utilisateur, tout message qui ne vient pas de lui est signé
            # « Le S.A.V. » : ni nom, ni pseudo. Le vrai auteur reste en base.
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

    # ---------- configuration (S.A.V. seulement) -------------------------
    def _config_payload(self, conn):
        cfg = reglages(conn)
        jours = int(cfg.get("cloture_auto_jours") or 0)
        # Combien de cas la clôture fermerait à cet instant ? Sans ce chiffre,
        # la boîte de confirmation demande « continuer ? » sans dire sur quoi.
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
        types = {"accuse_actif": "bool", "mail_actif": "bool",
                 "mail_simulation": "bool", "accuse_delai_s": "nombre",
                 "cloture_auto_jours": "nombre"}
        # Les étiquettes se règlent ici depuis la v5 : l'écran a besoin de la
        # liste, et de savoir combien de cas et de messages utilisent chacune
        # avant de proposer une suppression.
        cas = dict(conn.execute(
            "SELECT topic, COUNT(*) FROM conversations GROUP BY topic").fetchall())
        messages = dict(conn.execute(
            "SELECT topic, COUNT(*) FROM messages GROUP BY topic").fetchall())
        return {
            "reglages": [{"cle": k, "valeur": cfg[k], "description": REGLAGES[k][1],
                          "type": types.get(k, "texte")} for k in REGLAGES],
            "stats": stats,
            # Deux compteurs distincts : les additionner sous le libellé « cas »
            # affichait 14 pour une étiquette portée par 2 cas et 12 messages
            # (constaté le 2026-11-27).
            # Langues proposées et textes par défaut : la page de configuration
            # en a besoin pour ses onglets et pour les exemples grisés.
            "langues": list(LANGUES),
            # Un défaut par langue : la page pré-remplit chaque onglet avec le
            # texte de SA langue, pas avec celui de l'administrateur.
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
        if "accuse_actif" in data:
            valide["accuse_actif"] = "1" if booleen(data["accuse_actif"]) else "0"
        if "accuse_delai_s" in data:
            try:
                d = int(data["accuse_delai_s"])
            except (TypeError, ValueError):
                return self._json(400, {"error": "délai d'accusé invalide"})
            if not 0 <= d <= 300:
                return self._json(400, {"error": "délai d'accusé attendu entre 0 et 300 secondes"})
            valide["accuse_delai_s"] = str(d)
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
        # Les six textes, une clé par langue. La borne dépend de l'endroit où le
        # texte s'affiche : 500 dans le fil, 300 dans un mail, 400 pour une
        # signature. Une valeur vide est légitime : elle signifie « texte
        # intégré », traduit automatiquement.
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
        """Applique la clôture tout de suite : c'est ce qui permet de vérifier le
        réglage sans attendre 15 minutes ni fabriquer de fausses dates."""
        with tx() as conn:
            cfg = reglages(conn)
            jours = int(cfg.get("cloture_auto_jours") or 0)
            n = cloturer_inactives(conn, jours, cfg) if jours else 0
        log("normal", f"clôture manuelle demandée par {ident['user']} : {n} fermée(s) à {jours} j")
        return self._json(200, {"ok": True, "fermees": n, "jours": jours})

    # ---------- annonces et messages du S.A.V. --------------------------
    def list_notifs(self, ident):
        """Tout ce qu'un tableau de bord a besoin de savoir, en un appel :
        les annonces non vues et les conversations qui attendent une lecture.
        Les URL sont absolues et pointent vers Bouée, pour qu'un clic depuis
        une iframe puisse naviguer la fenêtre entière (`target="_top"`)."""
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

        # Aucune valeur du parc en défaut : le nom public vient de la
        # configuration, sinon les liens des notifications pointeraient ailleurs.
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
            # Ce que porte le badge de la cloche : les messages ET les annonces
            # non vues. Sinon une annonce diffusée ne s'annonce par rien.
            "total": messages_non_lus + len(annonces),
            "conversations": convs,
            "lien": base,
            # Le tableau de bord d'où l'on vient, s'il est déclaré. Bouée reste
            # neutre : sans cette variable, aucun bouton de retour n'apparaît.
            "dashboard": os.environ.get("BOUEE_DASHBOARD_URL") or "",
            "titre": TITRE,
        })

    def list_annonces(self, ident):
        """Annonces en cours (démarrées, non expirées, actives), avec l'état « vue »
        pour CETTE identité. L'auteur n'est renvoyé qu'au S.A.V. : côté utilisateur,
        l'annonce est signée « Le S.A.V. », comme le reste."""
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
        titre = str(data.get("title") or "").strip()[:MAX_SUJET]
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
        """Utilisateurs connus, pour le sélecteur de destinataire."""
        with tx() as conn:
            rows = conn.execute(
                "SELECT owner, MAX(display_name) AS nom, COUNT(*) AS n, MAX(updated_at) AS dernier"
                " FROM conversations GROUP BY owner ORDER BY dernier DESC LIMIT 200").fetchall()
        return self._json(200, {"owners": [
            {"owner": r["owner"], "name": r["nom"] or r["owner"], "conversations": r["n"]}
            for r in rows]})

    def post_agent_message(self, ident):
        """Le S.A.V. ouvre un sujet chez un utilisateur. L'auteur réel est conservé
        en base (visible côté administration), masqué en « Le S.A.V. » côté
        utilisateur. Pas d'accusé : c'est déjà un message du S.A.V."""
        data = self._corps()
        if data is None:
            return self._json(400, {"error": "format invalide"})
        owner = str(data.get("owner") or "").strip()
        if not _OWNER.match(owner):
            return self._json(400, {"error": "destinataire invalide"})
        box = str(data.get("box") or DEFAULT_BOX).strip()
        if box not in BOX_BY_ID:
            return self._json(400, {"error": "boîte inconnue"})
        topic = str(data.get("topic") or DEFAULT_TOPIC).strip()
        if topic not in ids_topics_db():
            return self._json(400, {"error": "étiquette inconnue"})
        sujet = str(data.get("subject") or "").strip()[:MAX_SUJET]
        corps = str(data.get("body") or "").strip()
        if not corps:
            return self._json(400, {"error": "message vide"})
        if len(corps) > MAX_MSG:
            return self._json(413, {"error": "message trop long"})
        if not sujet:
            sujet = corps.splitlines()[0][:MAX_SUJET]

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
        notifier_mail(cid, cur_msg.lastrowid, "sav", False, corps)
        log("normal", f"sujet ouvert par {ident['user']} pour {owner} : {sujet!r}")
        return self._json(201, {"ok": True, "id": cid})

    # ---------- étiquettes ------------------------------------------------
    def importer_topics(self):
        """Importe des étiquettes depuis un JSON.

        Formats acceptés : une liste de libellés, ou une liste d'objets
        `{"id": ..., "label": ...}`, ou un objet `{"etiquettes": [...]}`.
        Les étiquettes déjà présentes sont **ignorées**, jamais renommées :
        importer un fichier ne doit pas modifier ce qui existe.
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
        label = str(data.get("label") or "").strip()[:60]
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
        label = str(data.get("label") or "").strip()[:60]
        if len(label) < 2:
            return self._json(400, {"error": "libellé trop court"})
        with tx() as conn:
            if not conn.execute("SELECT 1 FROM topics WHERE id=?", (ident_topic,)).fetchone():
                return self._json(404, {"error": "étiquette inconnue"})
            # L'identifiant ne bouge pas : les conversations déjà étiquetées
            # suivent le renommage, aucune réaffectation n'est nécessaire.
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
                # Refus plutôt que réaffectation silencieuse : l'historique ne
                # doit pas changer d'étiquette dans le dos du S.A.V.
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
        box = str(data.get("box") or DEFAULT_BOX).strip()
        if box not in BOX_BY_ID:
            return self._json(400, {"error": "boîte inconnue"})
        topic = str(data.get("topic") or DEFAULT_TOPIC).strip()
        if topic not in ids_topics_db():
            return self._json(400, {"error": "étiquette inconnue"})
        sujet = str(data.get("subject") or "").strip()[:MAX_SUJET]
        body = str(data.get("body") or "").strip()
        if not body:
            return self._json(400, {"error": "message vide"})
        if len(body) > MAX_MSG:
            return self._json(413, {"error": "message trop long"})
        if not sujet:
            sujet = body.splitlines()[0][:MAX_SUJET]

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

                # Vérification demandée : le message doit se relire tel qu'il a été
                # écrit. C'est la seule preuve interne qui vaille — la notification
                # ntfy part d'un autre processus et ne dit rien de l'enregistrement.
                relu = conn.execute("SELECT body FROM messages WHERE id=?", (msg_id,)).fetchone()
                if relu is None or relu["body"] != body:
                    raise EcriturePerdue(f"message {msg_id} illisible après écriture")

                # Accusé : uniquement à l'ouverture du cas, jamais ensuite, et
                # seulement pour un message d'utilisateur. Il porte `auto=1` pour
                # que les compteurs « sans réponse » ne le prennent pas pour une
                # réponse du S.A.V.
                if role == "user" and booleen(cfg.get("accuse_actif", "1")):
                    # L'accusé est lu par celui qui vient d'écrire : c'est sa
                    # langue, pas celle de l'administrateur.
                    texte_accuse = texte_reglage(cfg, "accuse_texte",
                                                 langue_de_user(conn, ident["user"]))
                    if texte_accuse:
                        # L'accusé est écrit tout de suite (donc la vérification
                        # d'écriture le couvre), mais daté de quelques secondes plus
                        # tard : les lectures filtrent sur created_at, si bien que
                        # l'utilisateur voit son message, puis l'accusé arriver.
                        try:
                            delai = max(0, min(300, int(cfg.get("accuse_delai_s") or 0)))
                        except (TypeError, ValueError):
                            delai = 5
                        conn.execute(
                            "INSERT INTO messages(conv_id, author, role, auto, topic, body,"
                            " created_at) VALUES(?,?,?,?,?,?,?)",
                            (conv_id, "", "sav", 1, topic, texte_accuse, now + delai),
                        )
                        accuse = True
        except (sqlite3.Error, EcriturePerdue) as e:
            # On préfère un refus honnête à un accusé sur un message perdu.
            log("normal", f"ouverture de cas refusée : {type(e).__name__}: {e}")
            return self._json(503, {"error": "Service momentanément indisponible, "
                                             "réessayez dans un instant."})
        return self._json(201, {"ok": True, "id": conv_id, "accuse": accuse})

    def post_message(self, ident, conv_id):
        if not str(conv_id).isdigit():
            return self._json(404, {"error": "not found"})
        conv_id = int(conv_id)
        if not self._limit(ident["user"]):
            return self._json(429, {"error": "trop de messages, patientez"})
        data = self._corps()
        if data is None:
            return self._json(400, {"error": "format invalide"})
        body = str(data.get("body") or "").strip()
        if not body:
            return self._json(400, {"error": "message vide"})
        if len(body) > MAX_MSG:
            return self._json(413, {"error": "message trop long"})
        topic = str(data.get("topic") or "").strip()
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
            cur = conn.execute(
                "INSERT INTO messages(conv_id, author, role, topic, body, created_at)"
                " VALUES(?,?,?,?,?,?)",
                (conv_id, ident["name"] or ident["user"], role, topic, body, now),
            )
            conn.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, conv_id))
            new_id = cur.lastrowid
        notifier_mail(conv_id, new_id, role, False, body)
        return self._json(200, {"ok": True, "id": new_id, "role": role})

    # ---------- jetons d'agent ---------------------------------------------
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
        """Crée un jeton. Il est renvoyé EN CLAIR une seule fois : seule son
        empreinte SHA-256 est conservée, donc il ne peut pas être réaffiché."""
        data = self._corps()
        if data is None:
            return self._json(400, {"error": "format invalide"})
        nom = str(data.get("name") or "").strip()[:40]
        if not re.match(r"^[A-Za-z0-9._-]{1,40}$", nom):
            return self._json(400, {"error": "nom invalide (lettres, chiffres, . _ -)"})
        boxes = _liste(data.get("boxes"))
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
        """Clôture une issue. La réouverture n'existe pas : une issue close est
        définitive, l'utilisateur ouvre un nouveau sujet s'il revient. Un message
        automatique lui dit que l'issue est close, pour qu'il ne le découvre pas
        en ne pouvant plus écrire."""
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
            notifier_mail(conv_id, id_cloture, "sav", True, texte, evenement="cloture")
        return self._json(200, {"ok": True, "status": "closed", "message": bool(texte)})


def amorcer_demo():
    """Jeu d'exemple pour le mode démonstration — sur une base VIDE uniquement.

    Deux conversations et une annonce, pour que l'interface ait quelque chose à
    montrer dès l'ouverture. Ne s'exécute jamais si la base contient déjà un cas.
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


if __name__ == "__main__":
    init_db()
    if DEMO:
        amorcer_demo()
        log("normal", f"*** MODE DÉMONSTRATION : accès sans authentification, titre « {TITRE} » ***")
    threading.Thread(target=boucle_cloture, daemon=True).start()
    port = int(os.environ.get("PORT", "8000"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
