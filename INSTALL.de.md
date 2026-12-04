# Bouée installieren

Bouée ist eine Anwendung **hinter einem Authentifizierungs-Proxy**. Sie verwaltet weder Passwort
noch Sitzung: sie liest die Identität, die der Proxy in Kopfzeilen übermittelt. Das macht die
Trennung verlässlich — und es ist das Einzige, was man vor dem Anfang verstehen muss.

[English](INSTALL.md) · [Français](INSTALL.fr.md) · **Deutsch** · [Italiano](INSTALL.it.md)

> Übersetzung des Referenzdokuments. **Maßgeblich ist die englische Fassung
> ([INSTALL.md](INSTALL.md))** — bei Abweichungen beschreibt sie das tatsächliche Verhalten.

---

## 1. Was man braucht

- Docker mit Compose.
- Einen **Authentifizierungs-Proxy** vor der Anwendung: Authelia, authentik, oauth2-proxy, Keycloak,
  Traefik + ForwardAuth… irgendeinen, solange er eine Kopfzeile mit dem Benutzernamen setzt.
- Einen Hostnamen und, bei Zugriff von außen, ein Zertifikat.

Sonst nichts: keine Datenbank zu installieren, kein Paketmanager, kein besonderes Netz.

## 2. In zwei Minuten ausprobieren

Ohne Proxy, ohne Konto, mit Beispieldaten:

```bash
docker run --rm -p 8000:8000 -e BOUEE_DEMO=1 -v bouee-demo:/data ghcr.io/reyju2300/bouee:latest
```

<http://localhost:8000> öffnen. Man landet direkt in der Oberfläche, als Support-Team.

> **Der Demo-Modus schaltet die Authentifizierung ab.** Er betrifft nur Anfragen ohne Identität:
> liefert ein Proxy eine, wird sie normal verwendet. Niemals auf einer aus dem Internet erreichbaren
> Instanz aktivieren.

## 3. Normale Installation

```bash
git clone <repository> bouee && cd bouee
cp .env.example .env
```

`.env` bearbeiten — die drei Variablen, die zählen:

```ini
BOUEE_HOST=assistance.meinedomain.tld    # die öffentliche Adresse
BOUEE_TLS_MAIN=meinedomain.tld           # Zertifikatsdomain (Wildcard)
BOUEE_TLS_SANS=*.meinedomain.tld
SAV_GROUPS=sav,admins                    # wer ALLE Fäden sieht
```

Dann:

```bash
docker compose up -d
```

Die Images stammen von `ghcr.io/reyju2300`. Um stattdessen aus dem Quelltext zu bauen — um den Code
zu lesen und zu prüfen, oder auf einer Plattform ohne veröffentlichtes Image:

```bash
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

Die Anwendung hört auf Port **8000, nicht veröffentlicht**. Sie ist nur über den Proxy erreichbar, in
einem eigenen Docker-Netz.

## 4. Variablen

Alle werden beim Start gelesen. Nur `BOUEE_ROOT`, `BOUEE_HOST` und `SAV_GROUPS` sind Pflicht.

| Variable | Standard | Zweck |
|---|---|---|
| `BOUEE_ROOT` | — | Pfad des Stacks auf dem Host (Build-Kontext und `data/`-Volume) |
| `BOUEE_HOST` | — | öffentlicher Name, in der Router-Regel verwendet |
| `SAV_GROUPS` | `sav` | Gruppen, die alle Postfächer sehen, kommagetrennt |
| `BOUEE_DB` | `/data/bouee.db` | SQLite-Datei (automatisch erstellt und migriert) |
| `PORT` | `8000` | interner Listening-Port |
| `BOUEE_HDR_USER` | `Remote-User` | Kopfzeile mit der Kennung |
| `BOUEE_HDR_GROUPS` | `Remote-Groups` | Kopfzeile mit den Gruppen |
| `BOUEE_HDR_NAME` | `Remote-Name` | Kopfzeile mit dem Anzeigenamen |
| `BOUEE_HDR_EMAIL` | `Remote-Email` | Kopfzeile mit der Adresse (gespeichert, ungenutzt) |
| `BOUEE_BOXES` | `sav\|Le S.A.V.\|sav,admins` | Postfächer: `id\|Bezeichnung\|Gruppen`, mit `;` getrennt |
| `BOUEE_TOPICS` | französischer Satz | Startetiketten: `id\|Bezeichnung`, mit `;` getrennt |
| `BOUEE_LANGUES` | `en` | angebotene Sprachen, kommagetrennt; die erste ist der Rückfall (`fr,de,it,en`) |
| `BOUEE_ACCUSE_DELAI_S` | `5` | Sekunden, die dem Datum der Bestätigung hinzugefügt werden, damit die Person zuerst ihre eigene Nachricht sieht (0 = sofort, höchstens 300) |
| `BOUEE_TITRE` | `Bouée` | Titel in den Seiten |
| `BOUEE_DASHBOARD_URL` | leer | Dashboard, von dem man kommt (Zurück-Knopf von `/notifs`) |
| `BOUEE_HOST_PUBLIC` | `BOUEE_HOST` | Basis der Links in Benachrichtigungen |
| `BOUEE_TLS_MAIN` / `BOUEE_TLS_SANS` | — | Zertifikatsdomain und ihre Aliasse |
| `BOUEE_NET` / `OBS_NET` | `edge_bouee` / `obs_net` | Namen der Docker-Netze |
| `BOUEE_DEMO` | leer | `1` = Zugang ohne Authentifizierung (siehe § 2) |

**`BOUEE_TOPICS` dient nur zum Befüllen einer neuen Datenbank.** Danach werden Etiketten in
`/config` verwaltet, dem Support-Team vorbehalten — hinzufügen, umbenennen, löschen und **eine
JSON-Datei importieren**.

Der Import akzeptiert drei Formen und überschreibt nie etwas:

```json
["Drucker", "NAS"]
```

```json
[{"id": "domotique", "label": "Hausautomation"}]
```

```json
{"etiquettes": ["Drucker", "NAS"]}
```

Etiketten, deren Bezeichnung oder Kennung bereits existiert, werden **ignoriert**, nie umbenannt:
ein Import kann kein Etikett im Betrieb verändern. Höchstens 40 Etiketten, mindestens 2 Zeichen pro
Bezeichnung.

Eine Schaltfläche **Export** erzeugt dasselbe Format, direkt wieder importierbar: das ist die
sicherste Vorlage, weil sie aus der echten Liste stammt. Ein Beispiel liegt unter
`exemples/etiquettes.json` (im Repository), und das Format ist im README beschrieben.

So teilt man einen Etikettensatz zwischen zwei Installationen oder versioniert seinen eigenen in
einem Repository. Der Zähler rechts neben jedem Etikett nennt zwei getrennte Zahlen —
`2 Fälle · 12 Nachrichten` — damit man weiss, was ein Löschen entfernen würde.

## 5. Hinter Authelia

Das ist der Referenzfall. Authelia im `forwardAuth`-Modus antwortet mit vier Kopfzeilen, die der
Proxy auf die Anfrage kopiert: `Remote-User`, `Remote-Groups`, `Remote-Name`, `Remote-Email`.

Zwei Punkte zu beachten:

- **Eingehende Kopfzeilen entfernen, bevor man sie setzt.** Ein böswilliger Client, der sein eigenes
  `Remote-User` sendet, darf nicht geglaubt werden. Eine Middleware, die `Remote-*` entfernt, muss
  **vor** der Authentifizierung laufen (Traefik: `strip-remote-headers`).
- **Alles Unauthentifizierte blockieren**, auch `/health`, wenn die Instanz exponiert ist. `/health`
  liefert nur `ok` und liest keine Daten, verrät aber die Existenz des Dienstes.

Bei einem anderen Anbieter ändern sich nur die Kopfzeilennamen:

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

## 6. Geheimnisse

Für den Grundbetrieb ist kein Geheimnis nötig: die Identität kommt vom Proxy. Wenn man später ein
Maschinen-Token (einen Agenten) hinzufügt, gehört es **nicht** in `.env`: diese Datei ist für Skripte
lesbar und wird in Sicherungen kopiert. Stattdessen ein Docker-Secret auf `/run/secrets/…` und eine
Variable, die den Dateipfad nennt.

## 7. Sichern und wiederherstellen

Alles liegt in `data/bouee.db`, im WAL-Modus. Die Ausnahme sind angehängte Fotos: ihre Bytes liegen
in `data/pieces/`, außerhalb der Datenbank, und werden getrennt archiviert
(`bouee-<date>.pieces.tar.age`). Die Sicherung wird **mit age verschlüsselt**: nur der
öffentliche Schlüssel bleibt auf dem Server, der private lebt in einem Tresor, außerhalb des NAS. Das
ist die einzige Anordnung, die auch das Szenario „das NAS verschwindet" abdeckt — sonst verbrennt der
Schlüssel mit der Sicherung.

### 7.1 Schlüssel erzeugen (einmal, außerhalb des NAS)

Auf dem eigenen Rechner, nicht auf dem Server:

```bash
age-keygen -o bouee-key.txt        # zeigt „Public key: age1…"
```

- Der **öffentliche Schlüssel** (`age1…`) kommt in `bouee-age.pub`, an die Wurzel des Stacks. Er ist
  **kein** Geheimnis: er verschlüsselt, man darf ihn veröffentlichen. Keine geheime Variable, kein
  Docker-Secret nötig — und vor allem keinen privaten Schlüssel dort ablegen, der hat auf dieser
  Maschine nichts zu suchen.
- Der **private Schlüssel** (`bouee-key.txt`) kommt in den Passwortmanager. Er darf niemals auf dem
  NAS liegen, noch in einem Repository, noch in einer Sicherung.

`age` muss verfügbar sein: `sudo apt install age` (Debian/Ubuntu), `pacman -S age` (Arch), oder das
statische Binary in `bin/age` und `bin/age-keygen` — die Skripte suchen zuerst in `bin/`, dann im
`PATH`. Die Binaries sind nicht versioniert: sie wiegen 8 MB und werden von
<https://github.com/FiloSottile/age/releases> neu geladen.

### 7.2 Sichern

Zwei Wege, nach Wahl. **Über den Container** (empfohlen: alles steht im Compose-File, nichts auf dem
Host zu installieren):

```bash
docker compose run --rm sauvegarde
```

Der Dienst trägt `profiles: ["outils"]`, ein `docker compose up -d` startet ihn also nie. Er hat
**kein Netz**, ein schreibgeschütztes Dateisystem, und das Datenbank-Volume ist schreibgeschützt
eingebunden. `BOUEE_SORTIE` ist der Zielordner, `BOUEE_GARDER` die Anzahl aufbewahrter Archive.

Was er tut: einen **konsistenten SQLite-Schnappschuss ohne den Dienst zu stoppen** (die
Sicherungs-API von SQLite ist auch während Schreibvorgängen konsistent), eine Prüfung von Integrität
und Nachrichtenzahl **vor** dem Verschlüsseln, dann Archivierung und Rotation.

**Bouée muss nicht gestoppt werden.** Ein Stopp schützt vor nichts und unterbricht den Support für die
Dauer. Es werden die letzten 14 Archive behalten (`BOUEE_GARDER` ändert das).

Überschreibbar: `BOUEE_SAUVE_DIR` (Ziel), `BOUEE_AGE_PUB`, `AGE_BIN`, `BOUEE_ROOT`.

### 7.3 Prüfen — der Schritt, den man vergisst

**Vom eigenen Rechner aus**, nicht vom NAS: der private Schlüssel hat keinen Grund, auf den Server
hinunterzugehen.

```bash
scp benutzer@server:/pfad/zu/sicherungen/bouee-2026-11-26_2030.db.age .
./outils/bouee-verifier-archive.sh bouee-2026-11-26_2030.db.age
```

Das Skript entschlüsselt in einen temporären Ordner, prüft Integrität, Schema und Zeilenzahlen und
verwirft dann den Klartext.

Antwortet `scp` mit `No such file or directory`, obwohl die Datei ankommt, verweigert der Server
SFTP — häufig auf NAS, wo der Zugriff gekapselt ist. Der SSH-Tunnel funktioniert:

```bash
ssh benutzer@server "cat /pfad/zu/sicherungen/bouee-2026-11-26_2030.db.age" > bouee-2026-11-26_2030.db.age
```

Der Schlüssel wird in `$BOUEE_AGE_KEY` gesucht, sonst in `~/.config/bouee/age.key`.

**Regelmäßig tun**: eine nie wieder geöffnete Sicherung ist eine Sicherung, von der man nichts weiß,
und ein verschlüsseltes Archiv mit verlorenem Schlüssel entdeckt man erst im schlimmsten Moment.

### 7.3 bis Prüfen ohne den Schlüssel zu bewegen: der Server-Fall

Wer lieber alles vor Ort erledigt: `bouee-restauration.sh <archiv>` (ohne `--vers`) entschlüsselt und
prüft, verlangt aber `BOUEE_AGE_KEY` — den Schlüssel für die Dauer der Operation aufs NAS kopieren,
danach löschen. Die lokale Prüfung oben vermeidet diesen Transit.

### 7.4 Wiederherstellen

```bash
docker compose stop bouee
./outils/bouee-restauration.sh /pfad/bouee-2026-11-26_2030.db.age --vers data/bouee.db
docker compose start bouee
```

Die alte Datenbank bleibt als `bouee.db.avant-restauration-<Zeitstempel>` erhalten, **samt ihren
`-wal`- und `-shm`-Dateien, falls vorhanden**, und diese werden vor dem Einspielen entfernt: sonst
spielt ein übrig gebliebenes `-wal` die alte Datenbank über die neue, und die Wiederherstellung
scheint zu gelingen, ohne etwas wiederherzustellen.

Das Skript stellt den Eigentümer wieder her (uid 10001): ohne das startet die Anwendung und scheitert
beim ersten Schreiben. Danach `/health` prüfen.

Das Schema ist versioniert (`PRAGMA user_version`) und wird beim Start automatisch migriert: eine
alte Datenbank wiederherstellen ist der normale Weg, keine Ausnahme.

### 7.5 Fotos wiederherstellen

Die Foto-Sicherung wird getrennt wiederhergestellt, in ihren eigenen Ordner — nie über die
Datenbank:

```bash
docker compose stop bouee
./outils/bouee-restauration.sh /pfad/bouee-2026-11-26_2030.pieces.tar.age --vers-pieces data/pieces
docker compose start bouee
```

Das Skript erkennt das Suffix `.pieces.tar.age`, **lehnt jeden Pfad außerhalb von `pieces/` ab** und
stellt den Eigentümer wieder her (uid 10001). Die Datenbank allein wiederherzustellen bleibt gültig:
die Gespräche kommen zurück, und ein Foto ohne Datei antwortet mit 404 — das Gespräch bleibt lesbar.

## 8. Aktualisieren

```bash
docker compose pull
docker compose up -d
```

Migrationen laufen von selbst. **Vorher sichern**, und den Tag des vorherigen Images behalten (das
Compose-File trägt ihn): das ist der Rückweg.

## 9. Einen Agenten anbinden

Ein Agent — n8n, ein Skript, ein lokales Modell, Claude Code — kann Gespräche anstelle des
Support-Teams beantworten. **Ein Token pro Agent**, erstellt unter **Einstellungen → Agenten**. Er
wird einmal angezeigt: nur sein SHA-256-Hash wird gespeichert, er kann also nicht erneut angezeigt
werden. Verloren: man erstellt einen neuen.

### Was das Token begrenzt

| Feld | Wirkung |
|---|---|
| `boxes` | die Postfächer, die der Agent **sehen** darf — leer = alle |
| `topics` | die Etiketten, die er **bearbeitet** — leer = alle |
| `can_close` | erlaubt das Schließen eines Falls |

Ein Agent kann keine anderen Tokens erstellen, auflisten oder widerrufen: das sind Aktionen des
menschlichen Support-Teams. Der Widerruf kappt den Zugang sofort, ohne Neustart.

### Die Schleife

```
1. GET  /api/unanswered                    → was auf Antwort wartet
2. GET  /api/conversations/<id>/messages   → den Faden lesen
3. POST /api/conversations/<id>/messages   → antworten  {"body": "..."}
```

```bash
curl -s -H "Authorization: Bearer ***" https://bouee.example.tld/api/unanswered
```

```bash
curl -s -X POST -H "Authorization: Bearer ***" -H "Content-Type: application/json" -d '{"body": "Ich schaue nach."}' https://bouee.example.tld/api/conversations/12/messages
```

**Polling, kein Webhook**: der Agent fragt in seinem eigenen Rhythmus. Bouée muss keine URL kennen,
und der Agent kann abgeschaltet werden ohne Folgen — das macht die Anbindung identisch aus n8n, einem
Bash-Cronjob oder einem lokalen Modell.

`BOUEE_TOKEN` (Umgebungsvariable) ist jetzt ein **Start-Token**: akzeptiert nur, solange kein
benanntes Token existiert — so lässt sich eine neue Installation steuern, bevor jemand die
Einstellungen geöffnet hat. Sobald dort ein Token erstellt ist, wird die Variable abgelehnt (`401`,
ohne Neustart), und das Startprotokoll sagt es. Ein in den Einstellungen widerrufenes Token bleibt
also widerrufen, auch wenn derselbe Wert in der Umgebung steht.

## 10. E-Mail-Benachrichtigungen

Den Nutzer benachrichtigen, wenn das Support-Team antwortet. **Standardmäßig deaktiviert**, und der
Simulationsmodus kommt obendrauf: nichts verlässt das NAS, bis jemand es ausdrücklich verlangt.

**Wer was erhält, ist eine persönliche Wahl.** Der Schalter unten entscheidet, ob überhaupt Post das
System verlässt; danach entscheidet jede Person in den Einstellungen, ob sie sie erreicht — eine leere
Wahl folgt der Instanz. Das Support-Team hat dieselbe Einstellung und wird nur für die Postfächer
gerufen, die es liest.

Ein Teammitglied erhält eine Mail pro Fall und pro Schub ungelesener Antworten: nie eine pro Nachricht,
und nie für einen Fall, den es gerade selbst beantwortet hat — Schreiben zählt als Lesen.

| Einstellung (`/config`) | Werte |
|---|---|
| E-Mail-Benachrichtigungen | aktiviert / deaktiviert |
| Inhalt | `Zusammenfassung` (generisch + Link) / `vollständig` (echter Nachrichtentext) |
| Wann | `alle` (einmal pro Schub ungelesener Antworten) · `erste und Schluss` · `nie` |
| Simulationsmodus | schreibt ins Log, sendet nichts |
| Text „Das Support-Team antwortet" | anpassbar, Variablen `{sujet}` und `{lien}` |
| Text „Gespräch geschlossen" | ebenso |
| Text der Zusammenfassung | ebenso |
| Signatur | unten an die Mail angehängt, standardmäßig leer |

Die vier Texte sind ohne Anpassung sinnlos: „Das Support-Team" hat nur auf einer bestimmten
Installation Inhalt. Sie zu ersetzen ist das Erste nach dem Aktivieren. Der Betreff folgt
`BOUEE_TITRE` — `[Bouée]`, `[Haus-Support]`, je nach Name der Instanz.

Serverseitig, in `.env`: `BOUEE_SMTP_HOST`, `BOUEE_SMTP_PORT`, `BOUEE_SMTP_USER`, `BOUEE_SMTP_FROM`.
Das **Passwort** kommt in `secrets.env`, neben dem Compose-File — über `env_file` injiziert,
erscheint es weder in `.env` noch in der Datenbank. `secrets.env` darf leer bleiben: das Compose-File
startet trotzdem, und der Versand ist standardmäßig aus.

```
# secrets.env
BOUEE_SMTP_PASSWORD=...
```

Die Mail geht von `BOUEE_SMTP_FROM` aus, mit dem Betreff-Präfix `[Bouée]`. **Eine Mail pro Schub
ungelesener Antworten**, nie zweimal für dieselbe Nachricht (`notifications.message_id` ist eindeutig).
Eine Mail ist eine Aufforderung, kein Protokoll: hat der Nutzer die vorherige Antwort noch nicht
gelesen, wird nichts erneut gesendet — drei hintereinander geschriebene Nachrichten ergeben eine
einzige Mail. Der Schluss benachrichtigt dagegen immer. Hat der Nutzer keine Adresse, wird nichts
gesendet und das Ereignis protokolliert — die Antwort wird unabhängig davon gespeichert.

**Bei Inhalt „vollständig" verlässt der Nachrichtentext das NAS im Klartext** (und läuft über den
SMTP-Server). Das ist eine Entscheidung; sie wird in der Oberfläche über dem Kästchen in Erinnerung
gerufen.

## 11. In ein Dashboard einbetten

Drei URLs bedienen jedes Dashboard (Dashy, Homepage, eine eigene Seite), ohne eigene Logik:

| URL | Inhalt |
|---|---|
| `/embed/banner` | aktive Ankündigungen, mit „Verstanden" |
| `/embed/bell` | ein 44 × 44 großer Punkt mit der Zahl der ungelesenen Elemente |
| `/notifs` | die Seite, die die Glocke öffnet |
| `/api/notifs` | dieselben Daten als JSON |

Zwei Vorsichtsmaßnahmen bei Einbettung in ein `<iframe>`:

- **`X-Frame-Options`**: eingebettete Ansichten müssen von einer Kette ausgeliefert werden, die das
  Framing nicht verbietet, sonst bleibt die Seite leer, ohne Serverfehler.
- **Ein iframe fängt Klicks in seinem Bereich ab, auch leer.** Nicht über klickbare Elemente legen.

## 11 bis. Überwachung (optional)

Bouée kann Prometheus-Metriken veröffentlichen. Das ist **optional**: eine normale Installation
braucht es nicht, und nichts startet, ohne dass man es verlangt.

Der Dienst `exporter` trägt `profiles: ["supervision"]`, ein gewöhnliches `docker compose up -d`
ignoriert ihn also. Zum Aktivieren:

1. ein Netz anlegen, das Prometheus mit Bouée teilt — standardmäßig `obs_net`:
   `docker network create obs_net` (oder in `OBS_NET` ein vorhandenes Netz angeben);
2. `COMPOSE_PROFILES=supervision` in `.env` auskommentieren, oder
   `docker compose --profile supervision up -d` aufrufen.

Der Exporter hört auf Port **9101**, im Prometheus-Textformat, unter
`bouee-exporter:9101/metrics`. Er spricht nicht mit der Anwendung: er liest `data/bouee.db`
**schreibgeschützt** (er kopiert die Datei, er schreibt nie hinein), und auf dem Host wird kein Port
veröffentlicht.

Nützliche Metriken, alle mit Präfix `bouee_`: `threads_total` (offene Fäden),
`conversations_total{box,status}`, `unanswered_threads`, `oldest_unanswered_seconds` (Alter der
längsten Wartezeit), `messages_total{role}`, `messages_auto_total` (Eröffnungsbestätigungen und
automatische Abschlüsse — was `role="sav"` mitzählt, ohne es zu sagen), `messages_last_hour`,
`messages_by_topic`, `notifications_total{mode}` (protokollierte Mails, `reel` oder `simulation`),
`last_notification_seconds` (Alter der letzten protokollierten Mail; die Serie **fehlt**, wenn noch
nie eine Mail protokolliert wurde), `database_bytes`. Dazu eine eigene Anzeige,
`bouee_exporter_up`, die 0 ist, wenn der Exporter die Datenbank nicht mehr lesen kann: sie
unterscheidet „Bouée stumm" von „Exporter stumm", was `up == 0` nicht sehen würde.

Beispiel einer Prometheus-Konfiguration:

```yaml
  - job_name: bouee
    static_configs:
      - targets: ["bouee-exporter:9101"]
```

## 12. Fehlersuche

| Symptom | Wahrscheinliche Ursache |
|---|---|
| Jede Seite antwortet `404 {"error": "page absente"}` | statische Dateien nicht gefunden: prüfen, dass `static/` neben `app.py` liegt, oder `BOUEE_INDEX` setzen |
| Überall `401 {"error": "non authentifié"}` | der Proxy setzt die Kopfzeilen nicht, oder die Namen passen nicht (`BOUEE_HDR_*`) |
| Die Oberfläche erscheint, aber alles schlägt fehl | die Identität erreicht die Seiten, aber nicht `/api/*`: prüfen, dass der Proxy alle Pfade abdeckt |
| Ein Nutzer sieht die Fäden eines anderen | `SAV_GROUPS` zu breit: es enthält eine Gruppe, zu der dieses Konto gehört |
| Der Container stoppt mit `read_only` | ein Schreibvorgang außerhalb `/data` oder `/tmp`; `PYTHONDONTWRITEBYTECODE=1` ist Pflicht |
| „Port bereits belegt" beim Start | eine alte Instanz läuft noch: `docker ps`, oder `ss -ltnp` außerhalb von Docker |

## 13. Was Bouée nicht tut

- Kein Passwort, kein Konto, kein 2FA: das ist Aufgabe des Proxys.
- Keine **eingehende** Mail: ein Fall entsteht nicht durch Schreiben an eine Adresse. Mails gehen
  hinaus, sie kommen nicht herein.
- Keine Verschlüsselung der Datenbank: die Nachrichten liegen im Klartext in der SQLite-Datei, die
  Fotos im Klartext in `data/pieces/`.
- Kein direkter Kanal zwischen zwei Nutzern: alles läuft über ein Postfach.

Diese Entscheidungen werden dokumentiert statt umgangen — sie hinzuzufügen würde das Sicherheitsmodell
ändern, nicht nur eine Option.
