# Bouée

**English** · [Français](README.fr.md) · [Deutsch](README.de.md) · [Italiano](README.it.md)

A **private** support thread between people and the team helping them.
Everyone opens their own cases, the team sees them all, nobody sees anyone else's thread.

**One container. Zero dependencies. 26 MB of memory.**

Built for small organisations that would rather not install a call-centre suite to answer fifty
people: an association, a small business, a collective, a housing cooperative, a shared homelab
with family and friends.

**English** · [Français](README.fr.md) · [Deutsch](README.de.md) · [Italiano](README.it.md)

---

## The problem it avoids

Established ticketing tools — osTicket, Zammad, FreeScout, GLPI — are designed for call centres.
Two people answering fifty members end up maintaining a web server, a database server, often
several containers, gigabytes of memory, and upgrades to watch.

Bouée starts from the other end: **whoever answers does not need an asset-management tool, they
need to see the requests and answer them.**

## What sets it apart

- **Nothing to install.** Python standard library only: no `pip`, no `npm`, no database server, no
  cache, no message queue. One image and one database file.
- **Separation that is not cosmetic.** Keeping threads apart is not a display rule: it is an SQL
  clause. A user who guesses a URL reads nothing more.
- **Identity comes from elsewhere.** Bouée handles no password, no session, no sign-up: it reads
  the headers set by your authentication proxy (Authelia, authentik, oauth2-proxy, Keycloak). No
  extra directory to maintain.
- **One database file, plus the photos.** `bouee.db` — hot-backup safe, encryptable with `age`:
  public key on the server, private key nowhere on the server. Attached photos live outside the
  database, in `data/pieces/`, and get their own encrypted archive.
- **Four languages**, interface and e-mail: French, German, Italian, English. Each person picks
  theirs in Settings, and receives mail in that language.
- **Each person decides what reaches them.** Their language, whether the team's mail arrives, and
  whether opening a case sends them an acknowledgement. Empty means "as the instance decides".
- **It plugs into what you already run**: embeddable views for a dashboard, an optional Prometheus
  exporter, a token API for an agent.

## In numbers (measured, not estimated)

| | |
|---|---|
| Service code | 2,985 lines, one file, commented |
| Memory at rest | **26 MB** |
| Empty database | **108 KB**, a single SQLite file |
| Python dependencies | **0** (12 imports, all standard library) |
| Languages | 4 (FR, DE, IT, EN) |
| Test assertions | **578** |

## Features

**For the person writing**
- open a case: subject, label, message
- attach a photo — paperclip, paste or drop: resized in the browser, EXIF stripped, 4 MiB
  maximum. Available when opening a case, and when the support team opens one at you
- automatic acknowledgement on opening
- follow their conversations, come back, reply
- find an exchange by search, archives included
- read the team's announcements
- choose their language in Settings; it is remembered and used for their e-mail too
- choose whether the team's mail reaches them, and whether opening a case sends them an
  acknowledgement
- a closed case stays in their list until they have read the closing message — a closure does not
  vanish
- a warning above the message field: never write a password or a key in clear

**For the team answering**
- see every request in their boxes, with how long it has been waiting
- reply, label, close with a final message
- manual closure, or automatic after N days of inactivity
- paginated archives, search across the whole history
- publish an announcement, withdraw it
- one mail per case and per burst of unread replies — never three mails for a conversation that
  was never opened, and only to the people who asked for it and read that box

**For operations**
- container with a **read-only** filesystem, unprivileged uid, no published port
- encrypted hot backup plus a **verified restore** script (integrity, schema and row counts checked
  before installing)
- optional Prometheus exporter, seven useful metrics
- token API for plugging in an agent (n8n, script, model): each token carries its boxes, its labels
  and its right to close — never more
- **an agent says so.** Its replies carry a permanent "AI agent" badge, and a notice on its first
  reply names it. Both are drawn from the role stored in the database, never from the text: the
  agent cannot remove them
- automatic schema migration at start-up

## What it does not do

Better to say it before you install it:

- **no attachments other than photos**: JPEG, PNG and WebP, 4 MiB, resized in the browser; no other
  files, no rich formatting
- **no account, no password**: you need an authentication proxy in front — this is a component, not
  a standalone product
- **no inbound mail**: you cannot open a case by writing to an address; mail goes out, it does not
  come in
- **no SLA, no scheduling, no multiple teams**: one instance, one team
- **no high availability**: one process, one file-based database. A choice, not an oversight
- **the database is unencrypted on disk**: backups are what gets encrypted
- **no mobile app**: the web, responsive

Volume: comfortable with tens to a few hundred people and a support team of one to five. It is not
a call centre — for that, use Zammad.

## Quick start

```bash
cp .env.example .env      # then set BOUEE_HOST and the domain variables
docker compose up -d
```

The application listens on port 8000 **without publishing it**: it expects a proxy in front that
sets the identity headers. See **[INSTALL.md](INSTALL.md)**.

To try it in one command — no proxy, no `.env`, nothing else to configure:

```bash
docker run --rm -p 8000:8000 -e BOUEE_DEMO=1 -v bouee-demo:/data ghcr.io/reyju2300/bouee:latest
```

then <http://localhost:8000>. Demo mode must **never** be enabled on an instance reachable from the
internet: it grants access without authentication.

## Screenshots

![The person's side — their own cases](captures/1-utilisateur.png)
![The support side — one list, every case](captures/2-sav.png)
![Settings, shown in French](captures/3-config-fr.png)
![A photo attached to the thread](captures/4-photo.png)

## Languages

```yaml
BOUEE_LANGUES=fr,de,it,en
```

Order matters: the first language is the fallback. A fresh install starts in English only, and the
language picker stays hidden while a single language is configured. Each person chooses theirs from
Settings; it is stored server-side.

Customisable texts (acknowledgement, closure, mails) exist **per language** in `/config`: leaving a
field empty uses the built-in, already translated text. The settings page is translated as well: labels, help texts and counters.

## Labels

The list is **closed** — that is what makes it countable and filterable — and is edited in
`/config`: add, rename, delete, JSON import/export. Three shapes are accepted on import, and **an
import never renames an existing label**: duplicates are ignored.

The easy path is to start from what you have: **`Export`** produces exactly the format **`Import`**
accepts. A sample is versioned in [`exemples/etiquettes.json`](exemples/etiquettes.json).

## Documentation

- **[INSTALL.md](INSTALL.md)** — installation, variables, reverse proxy, backup, monitoring,
  upgrades.
- **[CHANGELOG.md](CHANGELOG.md)** — what changed, version by version.
- `app/app.py` — the whole service, one file, commented.

## Licence

MIT — see [LICENSE](LICENSE).
