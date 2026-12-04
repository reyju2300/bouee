# Installing Bouée

Bouée is an application **behind an authentication proxy**. It handles no password and no session:
it reads the identity the proxy passes in headers. That is what makes the separation reliable — and
it is the one thing to understand before starting.

**English** · [Français](INSTALL.fr.md) · [Deutsch](INSTALL.de.md) · [Italiano](INSTALL.it.md)

---

## 1. What you need

- Docker with Compose.
- An **authentication proxy** in front of the application: Authelia, authentik, oauth2-proxy,
  Keycloak, Traefik + ForwardAuth… any of them, as long as it sets a header with the user name.
- A hostname and, if access comes from outside, a certificate.

Nothing else: no database to install, no package manager, no specific network.

## 2. Try it in two minutes

No proxy, no account, with sample data:

```bash
docker run --rm -p 8000:8000 -e BOUEE_DEMO=1 -v bouee-demo:/data ghcr.io/reyju2300/bouee:latest
```

Open <http://localhost:8000>. You land straight in the interface, as the support team.

> **Demo mode disables authentication.** It only affects requests that carry no identity: if a proxy
> provides one, it is used normally. Never enable it on an instance reachable from the internet.

## 3. Normal installation

```bash
git clone <repository> bouee && cd bouee
cp .env.example .env
```

Edit `.env` — the three variables that matter:

```ini
BOUEE_HOST=assistance.mydomain.tld       # the public address
BOUEE_TLS_MAIN=mydomain.tld              # certificate domain (wildcard)
BOUEE_TLS_SANS=*.mydomain.tld
SAV_GROUPS=sav,admins                    # who sees EVERY thread
```

Then:

```bash
docker compose up -d
```

The images come from `ghcr.io/reyju2300`. To build from source instead — to read and audit the
code, or on a platform without a published image:

```bash
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

The application listens on port **8000, unpublished**. It is reachable only through the proxy, on a
dedicated Docker network.

## 4. Variables

All are read at start-up. Only `BOUEE_ROOT`, `BOUEE_HOST` and `SAV_GROUPS` are mandatory.

| Variable | Default | Role |
|---|---|---|
| `BOUEE_ROOT` | — | stack path on the host (build context and `data/` volume) |
| `BOUEE_HOST` | — | public name, used in the router rule |
| `SAV_GROUPS` | `sav` | groups that see every box, comma-separated |
| `BOUEE_DB` | `/data/bouee.db` | SQLite file (created and migrated automatically) |
| `PORT` | `8000` | internal listening port |
| `BOUEE_HDR_USER` | `Remote-User` | header carrying the identifier |
| `BOUEE_HDR_GROUPS` | `Remote-Groups` | header carrying the groups |
| `BOUEE_HDR_NAME` | `Remote-Name` | header carrying the display name |
| `BOUEE_HDR_EMAIL` | `Remote-Email` | header carrying the address (stored, unused) |
| `BOUEE_BOXES` | `sav\|Le S.A.V.\|sav,admins` | boxes: `id\|label\|groups`, separated by `;` |
| `BOUEE_TOPICS` | French set | starting labels: `id\|label`, separated by `;` |
| `BOUEE_LANGUES` | `en` | offered languages, comma-separated; the first is the fallback (`fr,de,it,en`) |
| `BOUEE_ACCUSE_DELAI_S` | `5` | seconds added to the acknowledgement's date, so the person sees their own message first (0 = immediate, 300 maximum) |
| `BOUEE_TITRE` | `Bouée` | title shown in pages |
| `BOUEE_DASHBOARD_URL` | empty | dashboard you came from (back button of `/notifs`) |
| `BOUEE_HOST_PUBLIC` | `BOUEE_HOST` | base of links sent in notifications |
| `BOUEE_TLS_MAIN` / `BOUEE_TLS_SANS` | — | certificate domain and its aliases |
| `BOUEE_NET` / `OBS_NET` | `edge_bouee` / `obs_net` | Docker network names |
| `BOUEE_DEMO` | empty | `1` = access without authentication (see § 2) |

**`BOUEE_TOPICS` only seeds a new database.** Afterwards, labels are managed in `/config`, reserved
for the support team — add, rename, delete, and **import a JSON file**.

Import accepts three shapes, and never overwrites anything:

```json
["Printer", "NAS"]
```

```json
[{"id": "domotique", "label": "Home automation"}]
```

```json
{"etiquettes": ["Printer", "NAS"]}
```

Labels whose label or identifier already exists are **ignored**, never renamed: importing a file
cannot modify a label in use. 40 labels maximum, 2 characters minimum per label.

An **Export** button produces the same format, directly reimportable: it is the safest template,
since it comes from the real list. A sample is versioned in `exemples/etiquettes.json` (in the
repository), and the format is described in the README.

This is how you share a label set between two installations, or version your own in a repository.
The counter shown next to each label gives two distinct figures — `2 cases · 12 messages` — so you
know what a deletion would remove.

## 5. Behind Authelia

This is the reference case. Authelia in `forwardAuth` mode answers with four headers that the proxy
copies onto the request: `Remote-User`, `Remote-Groups`, `Remote-Name`, `Remote-Email`.

Two things to watch:

- **Strip incoming headers before setting them.** A malicious client sending its own `Remote-User`
  must not be believed. A middleware that removes `Remote-*` must run **before** authentication
  (Traefik: `strip-remote-headers`).
- **Block everything unauthenticated**, including `/health` if the instance is exposed. `/health`
  returns only `ok` and reads no data, but it reveals that the service exists.

For another provider, only the header names change:

```ini
# authentik
BOUEE_HDR_USER=X-authentik-username
BOUEE_HDR_GROUPS=X-authentik-groups
BOUEE_HDR_NAME=X-authentik-name
BOUEE_HDR_EMAIL=X-authentik-email

# oauth2-proxy
BOUEE_HDR_USER=X-Forwarded-User
BOUEE_HDR_GROUPS=X-Forwarded-Groups
BOUEE_HDR_NAME=X-Forwarded-User
BOUEE_HDR_EMAIL=X-Forwarded-Email

# Keycloak
BOUEE_HDR_USER=X-Forwarded-User
BOUEE_HDR_GROUPS=X-Forwarded-Groups
BOUEE_HDR_NAME=X-Forwarded-Preferred-Username
BOUEE_HDR_EMAIL=X-Forwarded-Email
```

## 6. Secrets

No secret is needed for basic operation: identity comes from the proxy. If you later add a machine
token (an agent), do **not** put it in `.env`: that file is readable by scripts and copied into
backups. Use a Docker secret mounted on `/run/secrets/…` and a variable holding the file path.

## 7. Backing up and restoring

Everything lives in `data/bouee.db`, in WAL mode. The exception is attached photos: their bytes
live in `data/pieces/`, outside the database, and are archived separately
(`bouee-<date>.pieces.tar.age`). The backup is **encrypted with age**: only the
public key stays on the server, the private key lives in a vault, off the NAS. That is the only
arrangement that also covers the "the NAS disappears" scenario — otherwise the key burns with the
backup.

### 7.1 Create your key (once, off the NAS)

On your workstation, not on the server:

```bash
age-keygen -o bouee-key.txt        # prints "Public key: age1…"
```

- The **public key** (`age1…`) goes into `bouee-age.pub`, at the root of the stack. It is **not** a
  secret: it encrypts, so it can be published. No need to make it a secret variable or a Docker
  secret — and above all no need to put the private key there, which has no business on that
  machine.
- The **private key** (`bouee-key.txt`) goes into your password manager. It must never live on the
  NAS, nor in a repository, nor in a backup.

`age` must be available: `sudo apt install age` (Debian/Ubuntu), `pacman -S age` (Arch), or the
static binary placed in `bin/age` and `bin/age-keygen` — the scripts look in `bin/` first, then in
`PATH`. The binaries are not versioned: they weigh 8 MB and are re-downloaded from
<https://github.com/FiloSottile/age/releases>.

### 7.2 Backing up

Two paths, your choice. **Through the container** (recommended: everything is declared in the
compose file, nothing to install on the host):

```bash
docker compose run --rm sauvegarde
```

The service carries `profiles: ["outils"]`, so a `docker compose up -d` never starts it. It has
**no network**, a read-only filesystem, and the database volume is mounted read-only. `BOUEE_SORTIE`
is the destination folder, `BOUEE_GARDER` the number of archives kept.

What it does: a **consistent SQLite snapshot without stopping the service** (SQLite's backup API is
consistent even during writes), an integrity and message-count check **before** encrypting, then
archiving and rotation.

**No need to stop Bouée.** Stopping protects nothing and cuts the support line for the duration. It
keeps the last 14 archives (`BOUEE_GARDER` to change that).

Overridable: `BOUEE_SAUVE_DIR` (destination), `BOUEE_AGE_PUB`, `AGE_BIN`, `BOUEE_ROOT`.

### 7.3 Verify — the step people forget

Do it **from your workstation**, not from the NAS: the private key has no reason to travel down to
the server.

```bash
scp user@server:/path/to/backups/bouee-2026-11-26_2030.db.age .
./outils/bouee-verifier-archive.sh bouee-2026-11-26_2030.db.age
```

The script decrypts into a temporary folder, checks integrity, schema and row counts, then discards
the plaintext.

If `scp` answers `No such file or directory` while the file exists on arrival, the server refuses
SFTP — common on NAS devices, where access is compartmentalised. The SSH tunnel works:

```bash
ssh user@server "cat /path/to/backups/bouee-2026-11-26_2030.db.age" > bouee-2026-11-26_2030.db.age
```

The key is looked up in `$BOUEE_AGE_KEY`, otherwise in `~/.config/bouee/age.key`.

**Do it regularly**: a backup never reopened is a backup you know nothing about, and an encrypted
archive whose key is lost is only discovered at the worst moment.

### 7.3 bis Verify without moving the key: the server case

If you prefer to do everything in place, `bouee-restauration.sh <archive>` (without `--vers`)
decrypts and checks, but it requires `BOUEE_AGE_KEY`: copy the key onto the NAS for the duration,
then delete it. Local verification above avoids that transit.

### 7.4 Restoring

```bash
docker compose stop bouee
./outils/bouee-restauration.sh /path/bouee-2026-11-26_2030.db.age --vers data/bouee.db
docker compose start bouee
```

The old database is kept as `bouee.db.avant-restauration-<timestamp>`, **with its `-wal` and `-shm`
files if they existed**, and those are removed before installing: without that, a leftover `-wal`
replays the old database over the new one, and the restore appears to succeed without restoring
anything.

The script restores ownership (uid 10001): without it, the application starts then fails on the
first write. Check `/health` afterwards.

The schema is versioned (`PRAGMA user_version`) and migrated automatically at start-up: restoring an
old database is the normal path, not an exception.

### 7.5 Restoring the photos

The photo archive is restored separately, into its own folder — never over the database:

```bash
docker compose stop bouee
./outils/bouee-restauration.sh /path/bouee-2026-11-26_2030.pieces.tar.age --vers-pieces data/pieces
docker compose start bouee
```

The script recognises the `.pieces.tar.age` suffix, **refuses any path outside `pieces/`**, and
restores ownership (uid 10001). Restoring the database alone stays valid: the threads come back,
and a photo whose file is missing answers 404 — the thread stays readable.

## 8. Updating

```bash
docker compose pull
docker compose up -d
```

Migrations apply themselves. **Back up first**, and keep the previous image tag (the compose file
carries it): that is your rollback.

## 9. Connecting an agent

An agent — n8n, a script, a local model, Claude Code — can answer conversations in place of the
support team. **One token per agent**, created in **Settings → Agents**. It is shown once: only its
SHA-256 hash is stored, so it cannot be displayed again. Lost, you create another.

### What the token limits

| Field | Effect |
|---|---|
| `boxes` | the boxes the agent may **see** — empty = all |
| `topics` | the labels it **handles** — empty = all |
| `can_close` | allows closing a case |

An agent can neither create, list, nor revoke other tokens: those are actions of the human support
team. Revocation cuts access immediately, without a restart.

### The loop

```
1. GET  /api/unanswered                    → what is waiting for a reply
2. GET  /api/conversations/<id>/messages   → read the thread
3. POST /api/conversations/<id>/messages   → reply  {"body": "..."}
```

```bash
curl -s -H "Authorization: Bearer ***" https://bouee.example.tld/api/unanswered
```

```bash
curl -s -X POST -H "Authorization: Bearer ***" -H "Content-Type: application/json" -d '{"body": "Looking into it."}' https://bouee.example.tld/api/conversations/12/messages
```

**Polling, no webhook**: the agent asks at its own pace. Bouée has no URL to know, and the agent can
be switched off without consequence — that is what makes the connection identical from n8n, a bash
cron job or a local model.

`BOUEE_TOKEN` (environment variable) is now a **bootstrap token**: accepted only while no named
token exists, which is what lets a fresh installation be driven before anyone has opened Settings. As
soon as one token is created there, the variable is refused — `401`, no restart needed — and the
start-up log says so. A token revoked in Settings therefore stays revoked, even if the same value sits
in the environment.

## 10. E-mail notifications

Warn the user when the support team replies. **Disabled by default**, and simulation mode is on top
of it: nothing leaves the NAS until someone explicitly asks for it.

**Who receives what is a personal choice.** The switch below decides whether mail leaves the
instance at all; each person then decides, in Settings, whether it reaches them — an empty choice
follows the instance. The support team has the same setting, and is only summoned for the boxes it
reads.

A team member receives one mail per case and per burst of unread replies: never one per message, and
never for a case they have just answered themselves — writing counts as reading.

| Setting (`/config`) | Values |
|---|---|
| E-mail notifications | enabled / disabled |
| Content | `summary` (generic + link) / `full` (actual message text) |
| When | `all` (once per burst of unread replies) · `first and closure` · `never` |
| Simulation mode | writes to the log, sends nothing |
| "The support team replies" text | customisable, `{sujet}` and `{lien}` variables |
| "Conversation closed" text | same |
| Summary text | same |
| Signature | appended at the bottom of the mail, empty by default |

The four texts are meaningless until you adapt them: "The support team" only has content on a given
installation. Replacing them is the first thing to do after enabling notifications. The subject
follows `BOUEE_TITRE` — `[Bouée]`, `[Home Support]`, depending on the name given to the instance.

Server side, in `.env`: `BOUEE_SMTP_HOST`, `BOUEE_SMTP_PORT`, `BOUEE_SMTP_USER`, `BOUEE_SMTP_FROM`.
The **password** goes into `secrets.env`, next to the compose file — injected by `env_file`, it
appears neither in `.env` nor in the database. `secrets.env` may stay empty: the compose file still
starts, and sending is disabled by default.

```
# secrets.env
BOUEE_SMTP_PASSWORD=...
```

Mail leaves from `BOUEE_SMTP_FROM`, with the subject prefixed `[Bouée]`. **One mail per burst of
unread replies**, never twice for the same message (`notifications.message_id` is unique). A mail is
a summons, not a transcript: if the user has not yet read the previous reply, nothing is sent again
— three messages written in a row produce a single mail. Closure, on the other hand, always
notifies. If the user has no address, nothing is sent and the event is logged — the reply is stored
regardless.

**In "full" content, the message text leaves the NAS in clear** (and transits through the SMTP
server). That is a choice; it is recalled in the interface, above the checkbox.

## 11. Embedding in a dashboard

Three URLs serve any dashboard (Dashy, Homepage, a personal page), with no logic of their own:

| URL | Content |
|---|---|
| `/embed/banner` | active announcements, with "Got it" |
| `/embed/bell` | a 44 × 44 badge with the number of items to read |
| `/notifs` | the page the bell opens |
| `/api/notifs` | the same data as JSON |

Two precautions if you display them in an `<iframe>`:

- **`X-Frame-Options`**: embedded views must be served by a chain that does not forbid framing,
  otherwise the page stays blank with no server error.
- **An iframe captures clicks in its area, even empty.** Do not place it over clickable elements.

## 11 bis. Monitoring (optional)

Bouée can publish Prometheus metrics. It is **optional**: a normal installation does not need it, and
nothing starts unless asked.

The `exporter` service carries `profiles: ["supervision"]`, so an ordinary `docker compose up -d`
ignores it. To enable it:

1. create a network Prometheus shares with Bouée — `obs_net` by default:
   `docker network create obs_net` (or point `OBS_NET` at an existing network);
2. uncomment `COMPOSE_PROFILES=supervision` in `.env`, or pass
   `docker compose --profile supervision up -d`.

The exporter listens on port **9101**, in Prometheus text format, at
`bouee-exporter:9101/metrics`. It does not talk to the application: it reads `data/bouee.db`
**read-only** (it copies the file, it never writes to it), and no port is published on the host.

Useful metrics, all prefixed `bouee_`: `threads_total` (open cases),
`conversations_total{box,status}`, `unanswered_threads`, `oldest_unanswered_seconds` (age of the
longest wait), `messages_total{role}`, `messages_auto_total` (opening acknowledgements and
automatic closures — what `role="sav"` counts without saying so), `messages_last_hour`,
`messages_by_topic`, `notifications_total{mode}` (mails traced, `reel` or `simulation`),
`last_notification_seconds` (age of the last traced mail; the series is **absent** when no mail has
ever been traced), `database_bytes`. Plus a separate gauge, `bouee_exporter_up`, which is 0 when the
exporter can no longer read the database: that is what distinguishes "Bouée is mute" from "the
exporter is mute", which `up == 0` would not see.

Example Prometheus scrape config:

```yaml
  - job_name: bouee
    static_configs:
      - targets: ["bouee-exporter:9101"]
```

## 12. Troubleshooting

| Symptom | Likely cause |
|---|---|
| Every page answers `404 {"error": "page absente"}` | static files not found: check that `static/` sits next to `app.py`, or set `BOUEE_INDEX` |
| `401 {"error": "non authentifié"}` everywhere | the proxy is not setting the headers, or the names do not match (`BOUEE_HDR_*`) |
| The interface renders but everything fails | identity reaches the pages but not `/api/*`: check that the proxy covers every path |
| A user sees someone else's threads | `SAV_GROUPS` too broad: it contains a group that account belongs to |
| The container stops with `read_only` | a write outside `/data` or `/tmp`; `PYTHONDONTWRITEBYTECODE=1` is mandatory |
| "Port already in use" at start-up | an older instance is still running: `docker ps`, or `ss -ltnp` if you run outside Docker |

## 13. What Bouée does not do

- No password, no account, no 2FA: that is the proxy's job.
- No **inbound** mail: you cannot open a case by writing to an address. Mail goes out, it does not
  come in.
- No database encryption: messages sit in clear text inside the SQLite file, and photos in clear
  text in `data/pieces/`.
- No direct channel between two users: everything goes through a box.

These choices are documented rather than worked around — adding them would change the security
model, not just an option.
