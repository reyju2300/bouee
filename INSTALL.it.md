# Installare Bouée

Bouée è un'applicazione **dietro un proxy di autenticazione**. Non gestisce né password né sessione:
legge l'identità che il proxy gli trasmette nelle intestazioni. È ciò che rende affidabile la
separazione — ed è l'unica cosa da capire prima di cominciare.

[English](INSTALL.md) · [Français](INSTALL.fr.md) · [Deutsch](INSTALL.de.md) · **Italiano**

> Traduzione del documento di riferimento. **Fa fede la versione inglese ([INSTALL.md](INSTALL.md))**:
> in caso di divergenza, è quella che descrive il comportamento reale.

---

## 1. Cosa serve

- Docker con Compose.
- Un **proxy di autenticazione** davanti all'applicazione: Authelia, authentik, oauth2-proxy,
  Keycloak, Traefik + ForwardAuth… uno qualsiasi, purché imposti un'intestazione con il nome
  dell'utente.
- Un nome host e, se l'accesso è dall'esterno, un certificato.

Nient'altro: nessun database da installare, nessun gestore di pacchetti, nessuna rete particolare.

## 2. Provare in due minuti

Senza proxy, senza account, con dati di esempio:

```bash
docker run --rm -p 8000:8000 -e BOUEE_DEMO=1 -v bouee-demo:/data ghcr.io/reyju2300/bouee:latest
```

Aprire <http://localhost:8000>. Si arriva direttamente nell'interfaccia, come team di supporto.

> **La modalità demo disattiva l'autenticazione.** Riguarda solo le richieste che non portano alcuna
> identità: se un proxy ne fornisce una, viene usata normalmente. Non attivarla mai su un'istanza
> raggiungibile da Internet.

## 3. Installazione normale

```bash
git clone <repository> bouee && cd bouee
cp .env.example .env
```

Modificare `.env` — le tre variabili che contano:

```ini
BOUEE_HOST=assistenza.miodominio.tld     # l'indirizzo pubblico
BOUEE_TLS_MAIN=miodominio.tld            # dominio del certificato (wildcard)
BOUEE_TLS_SANS=*.miodominio.tld
SAV_GROUPS=sav,admins                    # chi vede TUTTI i fili
```

Poi:

```bash
docker compose up -d
```

Le immagini provengono da `ghcr.io/reyju2300`. Per compilare dai sorgenti invece — per leggere e
controllare il codice, o su una piattaforma senza immagine pubblicata:

```bash
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

L'applicazione ascolta sulla porta **8000, non pubblicata**. È raggiungibile solo dal proxy, su una
rete Docker dedicata.

## 4. Variabili

Tutte vengono lette all'avvio. Solo `BOUEE_ROOT`, `BOUEE_HOST` e `SAV_GROUPS` sono obbligatorie.

| Variabile | Predefinito | Ruolo |
|---|---|---|
| `BOUEE_ROOT` | — | percorso dello stack sull'host (contesto di build e volume `data/`) |
| `BOUEE_HOST` | — | nome pubblico, usato nella regola del router |
| `SAV_GROUPS` | `sav` | gruppi che vedono tutte le caselle, separati da virgole |
| `BOUEE_DB` | `/data/bouee.db` | file SQLite (creato e migrato automaticamente) |
| `PORT` | `8000` | porta di ascolto interna |
| `BOUEE_HDR_USER` | `Remote-User` | intestazione con l'identificativo |
| `BOUEE_HDR_GROUPS` | `Remote-Groups` | intestazione con i gruppi |
| `BOUEE_HDR_NAME` | `Remote-Name` | intestazione con il nome visualizzato |
| `BOUEE_HDR_EMAIL` | `Remote-Email` | intestazione con l'indirizzo (memorizzato, non usato) |
| `BOUEE_BOXES` | `sav\|Le S.A.V.\|sav,admins` | caselle: `id\|etichetta\|gruppi`, separate da `;` |
| `BOUEE_TOPICS` | insieme francese | etichette iniziali: `id\|etichetta`, separate da `;` |
| `BOUEE_LANGUES` | `en` | lingue offerte, separate da virgole; la prima è il ripiego (`fr,de,it,en`) |
| `BOUEE_ACCUSE_DELAI_S` | `5` | secondi aggiunti alla data della conferma, così la persona vede prima il proprio messaggio (0 = immediato, 300 al massimo) |
| `BOUEE_TITRE` | `Bouée` | titolo mostrato nelle pagine |
| `BOUEE_DASHBOARD_URL` | vuoto | dashboard da cui si arriva (pulsante indietro di `/notifs`) |
| `BOUEE_HOST_PUBLIC` | `BOUEE_HOST` | base dei link inviati nelle notifiche |
| `BOUEE_TLS_MAIN` / `BOUEE_TLS_SANS` | — | dominio del certificato e i suoi alias |
| `BOUEE_NET` / `OBS_NET` | `edge_bouee` / `obs_net` | nomi delle reti Docker |
| `BOUEE_DEMO` | vuoto | `1` = accesso senza autenticazione (vedi § 2) |

**`BOUEE_TOPICS` serve solo ad avviare un database nuovo.** Poi le etichette si gestiscono in
`/config`, riservato al team di supporto — aggiunta, rinomina, eliminazione e **import di un file
JSON**.

L'import accetta tre forme e non sovrascrive mai nulla:

```json
["Stampante", "NAS"]
```

```json
[{"id": "domotique", "label": "Domotica"}]
```

```json
{"etiquettes": ["Stampante", "NAS"]}
```

Le etichette la cui etichetta o il cui identificativo esiste già vengono **ignorate**, mai rinominate:
importare un file non può modificare un'etichetta in uso. Massimo 40 etichette, minimo 2 caratteri per
etichetta.

Un pulsante **Export** produce lo stesso formato, direttamente reimportabile: è il modello più sicuro,
perché viene dalla lista reale. Un esempio è versionato in `exemples/etiquettes.json` (nel repository),
e il formato è descritto nel README.

È il modo per condividere un insieme di etichette fra due installazioni, o versionare il proprio in un
repository. Il contatore mostrato accanto a ogni etichetta dà due cifre distinte —
`2 casi · 12 messaggi` — per sapere cosa toglierebbe un'eliminazione.

## 5. Dietro Authelia

È il caso di riferimento. Authelia in `forwardAuth` risponde con quattro intestazioni che il proxy
copia sulla richiesta: `Remote-User`, `Remote-Groups`, `Remote-Name`, `Remote-Email`.

Due punti di attenzione:

- **Rimuovere le intestazioni in ingresso prima di impostarle.** Un client malintenzionato che invia
  il proprio `Remote-User` non deve essere creduto. Un middleware che elimina i `Remote-*` deve
  passare **prima** dell'autenticazione (Traefik: `strip-remote-headers`).
- **Bloccare tutto ciò che non è autenticato**, compreso `/health` se l'istanza è esposta. `/health`
  restituisce solo `ok` e non legge dati, ma rivela l'esistenza del servizio.

Per un altro fornitore cambiano solo i nomi delle intestazioni:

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

## 6. Segreti

Nessun segreto è necessario al funzionamento di base: l'identità viene dal proxy. Se in seguito si
aggiunge un token macchina (un agente), **non** metterlo in `.env`: quel file è leggibile dagli script
e copiato nei backup. Usare un segreto Docker montato su `/run/secrets/…` e una variabile che ne indica
il percorso.

## 7. Salvare e ripristinare

Tutto sta in `data/bouee.db`, in modalità WAL. L'eccezione sono le foto allegate: i loro byte stanno
in `data/pieces/`, fuori dal database, e vengono archiviati a parte
(`bouee-<date>.pieces.tar.age`). Il backup è **cifrato con age**: solo la chiave pubblica
resta sul server, la chiave privata vive in una cassaforte, fuori dal NAS. È l'unica disposizione che
copre anche lo scenario «il NAS sparisce» — altrimenti la chiave brucia con il backup.

### 7.1 Creare la chiave (una volta, fuori dal NAS)

Sulla propria postazione, non sul server:

```bash
age-keygen -o bouee-key.txt        # mostra «Public key: age1…»
```

- La **chiave pubblica** (`age1…`) va in `bouee-age.pub`, alla radice dello stack. **Non** è un
  segreto: serve a cifrare, si può pubblicare. Inutile farne una variabile segreta o un segreto
  Docker — e soprattutto inutile metterci la chiave privata, che non ha nulla a che fare con quella
  macchina.
- La **chiave privata** (`bouee-key.txt`) va nel gestore di password. Non deve mai risiedere sul NAS,
  né in un repository, né in un backup.

`age` deve essere disponibile: `sudo apt install age` (Debian/Ubuntu), `pacman -S age` (Arch), oppure
il binario statico messo in `bin/age` e `bin/age-keygen` — gli script cercano prima in `bin/`, poi nel
`PATH`. I binari non sono versionati: pesano 8 MB e si riscaricano da
<https://github.com/FiloSottile/age/releases>.

### 7.2 Salvare

Due vie, a scelta. **Tramite il container** (consigliato: tutto è dichiarato nel compose, niente da
installare sull'host):

```bash
docker compose run --rm sauvegarde
```

Il servizio porta `profiles: ["outils"]`, quindi un `docker compose up -d` non lo avvia mai. Non ha
**nessuna rete**, il file system è in sola lettura e il volume del database è montato in sola lettura.
`BOUEE_SORTIE` indica la cartella di destinazione, `BOUEE_GARDER` il numero di archivi conservati.

Cosa fa: un'**istantanea SQLite coerente senza fermare il servizio** (l'API di backup di SQLite è
coerente anche durante le scritture), un controllo di integrità e del numero di messaggi **prima** di
cifrare, poi archiviazione e rotazione.

**Non serve fermare Bouée.** Fermarla non proteggerebbe nulla e interromperebbe il supporto per la
durata dell'operazione. Conserva gli ultimi 14 archivi (`BOUEE_GARDER` per cambiare).

Sovrascrivibili: `BOUEE_SAUVE_DIR` (destinazione), `BOUEE_AGE_PUB`, `AGE_BIN`, `BOUEE_ROOT`.

### 7.3 Verificare — il gesto che si dimentica

Da fare **dalla propria postazione**, non dal NAS: la chiave privata non ha motivo di scendere sul
server.

```bash
scp utente@server:/percorso/dei/backup/bouee-2026-11-26_2030.db.age .
./outils/bouee-verifier-archive.sh bouee-2026-11-26_2030.db.age
```

Lo script decifra in una cartella temporanea, controlla integrità, schema e conteggi, poi getta il
testo in chiaro.

Se `scp` risponde `No such file or directory` mentre il file esiste all'arrivo, è il server che
rifiuta SFTP — frequente sui NAS, dove l'accesso è compartimentato. Il tunnel SSH passa:

```bash
ssh utente@server "cat /percorso/dei/backup/bouee-2026-11-26_2030.db.age" > bouee-2026-11-26_2030.db.age
```

La chiave viene cercata in `$BOUEE_AGE_KEY`, altrimenti in `~/.config/bouee/age.key`.

**Farlo regolarmente**: un backup mai riaperto è un backup di cui non si sa nulla, e un archivio
cifrato la cui chiave è perduta si scopre nel momento peggiore.

### 7.3 bis Verificare senza spostare la chiave: il caso del server

Se si preferisce fare tutto sul posto, `bouee-restauration.sh <archivio>` (senza `--vers`) decifra e
controlla, ma richiede `BOUEE_AGE_KEY`: copiare la chiave sul NAS per la durata dell'operazione, poi
eliminarla. La verifica locale sopra evita quel transito.

### 7.4 Ripristinare

```bash
docker compose stop bouee
./outils/bouee-restauration.sh /percorso/bouee-2026-11-26_2030.db.age --vers data/bouee.db
docker compose start bouee
```

Il vecchio database viene conservato come `bouee.db.avant-restauration-<data-ora>`, **con i suoi file
`-wal` e `-shm` se esistevano**, e questi vengono rimossi prima dell'installazione: senza questo, un
`-wal` residuo riapplica il vecchio database sopra quello nuovo, e il ripristino sembra riuscire senza
ripristinare nulla.

Lo script ristabilisce il proprietario (uid 10001): senza, l'applicazione parte e fallisce alla prima
scrittura. Controllare poi `/health`.

Lo schema è versionato (`PRAGMA user_version`) e migrato automaticamente all'avvio: ripristinare un
vecchio database è il percorso normale, non un'eccezione.

### 7.5 Ripristinare le foto

L'archivio delle foto si ripristina separatamente, nella propria cartella — mai sopra il database:

```bash
docker compose stop bouee
./outils/bouee-restauration.sh /percorso/bouee-2026-11-26_2030.pieces.tar.age --vers-pieces data/pieces
docker compose start bouee
```

Lo script riconosce il suffisso `.pieces.tar.age`, **rifiuta qualsiasi percorso fuori da `pieces/`**
e ripristina il proprietario (uid 10001). Ripristinare solo il database resta valido: le
conversazioni tornano, e una foto senza file risponde 404 — la conversazione resta leggibile.

## 8. Aggiornare

```bash
docker compose pull
docker compose up -d
```

Le migrazioni si applicano da sole. **Salvare prima**, e conservare il tag dell'immagine precedente
(il compose lo porta): è il ritorno indietro.

## 9. Collegare un agente

Un agente — n8n, uno script, un modello locale, Claude Code — può rispondere alle conversazioni al
posto del team di supporto. **Un token per agente**, creato in **Impostazioni → Agenti**. Viene
mostrato una sola volta: se ne conserva solo l'impronta SHA-256, quindi non può essere rimostrato.
Perso, se ne crea un altro.

### Cosa limita il token

| Campo | Effetto |
|---|---|
| `boxes` | le caselle che l'agente può **vedere** — vuoto = tutte |
| `topics` | le etichette che **tratta** — vuoto = tutte |
| `can_close` | autorizza la chiusura di un caso |

Un agente non può creare, elencare né revocare altri token: sono azioni del team di supporto umano. La
revoca interrompe l'accesso subito, senza riavvio.

### Il ciclo

```
1. GET  /api/unanswered                    → cosa attende una risposta
2. GET  /api/conversations/<id>/messages   → leggere il filo
3. POST /api/conversations/<id>/messages   → rispondere  {"body": "..."}
```

```bash
curl -s -H "Authorization: Bearer ***" https://bouee.example.tld/api/unanswered
```

```bash
curl -s -X POST -H "Authorization: Bearer ***" -H "Content-Type: application/json" -d '{"body": "Ci sto guardando."}' https://bouee.example.tld/api/conversations/12/messages
```

**Polling, nessun webhook**: l'agente interroga al proprio ritmo. Bouée non ha alcun URL da conoscere,
e l'agente può essere spento senza conseguenze — è ciò che rende il collegamento identico da n8n, da un
cron bash o da un modello locale.

`BOUEE_TOKEN` (variabile d'ambiente) è ora un **token di avviamento**: accettato solo finché non
esiste alcun token con un nome, il che permette di pilotare un'installazione nuova prima che qualcuno
abbia aperto Impostazioni. Appena lì si crea un token, la variabile viene rifiutata — `401`, senza
riavvio — e il registro di avvio lo dice. Un token revocato in Impostazioni resta quindi revocato,
anche se lo stesso valore è nell'ambiente.

## 10. Notifiche per e-mail

Avvisare l'utente quando il team di supporto risponde. **Disattivato per impostazione predefinita**, e
la modalità simulazione è in più: nulla esce dal NAS finché qualcuno non lo chiede esplicitamente.

**Chi riceve cosa è una scelta personale.** L'interruttore qui sotto decide se la posta lascia
l'istanza; poi ognuno decide in Impostazioni se gli arriva — una scelta vuota segue l'istanza. Il team
di supporto ha la stessa impostazione, ed è convocato solo per le caselle che legge.

Un membro del team riceve una mail per caso e per gruppo di risposte non lette: mai una per messaggio,
e mai per un caso a cui ha appena risposto — scrivere vale leggere.

| Impostazione (`/config`) | Valori |
|---|---|
| Notifiche per e-mail | attive / disattivate |
| Contenuto | `riassunto` (generico + link) / `completo` (testo reale del messaggio) |
| Quando | `tutto` (una volta per gruppo di risposte non lette) · `prima e chiusura` · `mai` |
| Modalità simulazione | scrive nel log, non invia nulla |
| Testo «il team di supporto risponde» | personalizzabile, variabili `{sujet}` e `{lien}` |
| Testo «conversazione chiusa» | idem |
| Testo del riassunto | idem |
| Firma | aggiunta in fondo alla mail, vuota per impostazione predefinita |

I quattro testi sono privi di senso finché non li si adatta: «il team di supporto» ha contenuto solo
su una data installazione. Sostituirli è la prima cosa da fare dopo aver attivato le notifiche.
L'oggetto segue `BOUEE_TITRE` — `[Bouée]`, `[Assistenza Casa]`, secondo il nome dato all'istanza.

Lato server, in `.env`: `BOUEE_SMTP_HOST`, `BOUEE_SMTP_PORT`, `BOUEE_SMTP_USER`, `BOUEE_SMTP_FROM`. La
**password** va in `secrets.env`, accanto al compose — iniettata da `env_file`, non compare né in `.env`
né nel database. Il file `secrets.env` può restare vuoto: il compose parte lo stesso, e l'invio è
disattivato per impostazione predefinita.

```
# secrets.env
BOUEE_SMTP_PASSWORD=...
```

La mail parte da `BOUEE_SMTP_FROM`, con l'oggetto preceduto da `[Bouée]`. **Una mail per gruppo di
risposte non lette**, mai due volte per lo stesso messaggio (`notifications.message_id` è unico). Una
mail è una convocazione, non un verbale: se l'utente non ha ancora letto la risposta precedente, non
parte nulla di nuovo — tre messaggi scritti di fila producono una sola mail. La chiusura, invece,
notifica sempre. Se l'utente non ha un indirizzo, nulla viene inviato e l'evento è registrato nel log —
la risposta viene comunque salvata.

**Con contenuto «completo», il testo del messaggio lascia il NAS in chiaro** (e transita dal server
SMTP). È una scelta; viene ricordata nell'interfaccia, sopra la casella.

## 11. Integrare in una dashboard

Tre URL servono qualsiasi dashboard (Dashy, Homepage, una pagina personale), senza logica propria:

| URL | Contenuto |
|---|---|
| `/embed/banner` | gli annunci attivi, con «Ho capito» |
| `/embed/bell` | un pallino 44 × 44 con il numero di elementi da leggere |
| `/notifs` | la pagina che apre il campanello |
| `/api/notifs` | gli stessi dati in JSON |

Due precauzioni se le si mostra in un `<iframe>`:

- **`X-Frame-Options`**: le viste incorporate devono essere servite da una catena che non vieta il
  framing, altrimenti la pagina resta bianca senza errore del server.
- **Un iframe cattura i clic nella sua area, anche vuota.** Non metterlo sopra elementi cliccabili.

## 11 bis. Supervisione (opzionale)

Bouée può pubblicare metriche Prometheus. È **opzionale**: un'installazione normale non ne ha bisogno, e
nulla parte senza che lo si chieda.

Il servizio `exporter` porta `profiles: ["supervision"]`, quindi un `docker compose up -d` ordinario lo
ignora. Per attivarlo:

1. creare una rete che Prometheus condivide con Bouée — per impostazione predefinita `obs_net`:
   `docker network create obs_net` (o indicare una rete esistente in `OBS_NET`);
2. togliere il commento a `COMPOSE_PROFILES=supervision` in `.env`, oppure passare
   `docker compose --profile supervision up -d`.

L'esportatore ascolta sulla porta **9101**, in testo Prometheus, all'indirizzo
`bouee-exporter:9101/metrics`. Non parla all'applicazione: legge `data/bouee.db` **in sola lettura**
(ne copia il file, non vi scrive mai), e nessuna porta è pubblicata sull'host.

Metriche utili, tutte con prefisso `bouee_`: `threads_total` (fili aperti),
`conversations_total{box,status}`, `unanswered_threads`, `oldest_unanswered_seconds` (l'anzianità
dell'attesa più lunga), `messages_total{role}`, `messages_auto_total` (conferme di apertura e
chiusure automatiche — ciò che `role="sav"` conta senza dirlo), `messages_last_hour`,
`messages_by_topic`, `notifications_total{mode}` (mail tracciate, `reel` o `simulation`),
`last_notification_seconds` (età dell'ultima mail tracciata; la serie è **assente** quando nessuna
mail è mai stata tracciata), `database_bytes`. Più un indicatore separato, `bouee_exporter_up`, che
vale 0 quando l'esportatore non riesce più a leggere il database: è quello che distingue «Bouée
muta» da «esportatore muto», che `up == 0` non vedrebbe.

Esempio di configurazione Prometheus:

```yaml
  - job_name: bouee
    static_configs:
      - targets: ["bouee-exporter:9101"]
```

## 12. Diagnostica

| Sintomo | Causa probabile |
|---|---|
| Ogni pagina risponde `404 {"error": "page absente"}` | file statici non trovati: verificare che `static/` sia accanto a `app.py`, o definire `BOUEE_INDEX` |
| `401 {"error": "non authentifié"}` ovunque | il proxy non imposta le intestazioni, o i nomi non corrispondono (`BOUEE_HDR_*`) |
| L'interfaccia si mostra ma tutto fallisce | l'identità arriva alle pagine ma non a `/api/*`: verificare che il proxy copra tutti i percorsi |
| Un utente vede i fili di un altro | `SAV_GROUPS` troppo ampio: contiene un gruppo di cui quell'account fa parte |
| Il container si ferma con `read_only` | una scrittura fuori da `/data` o `/tmp`; `PYTHONDONTWRITEBYTECODE=1` è indispensabile |
| «Porta già in uso» all'avvio | un'istanza precedente è ancora in esecuzione: `docker ps`, o `ss -ltnp` fuori da Docker |

## 13. Cosa Bouée non fa

- Nessuna password, nessun account, nessun 2FA: è il lavoro del proxy.
- Nessuna mail **in entrata**: un caso non nasce scrivendo a un indirizzo. Le mail escono, non entrano.
- Nessuna cifratura del database: i messaggi sono in chiaro nel file SQLite, e le foto in chiaro
  in `data/pieces/`.
- Nessun canale diretto fra due utenti: tutto passa da una casella.

Queste scelte sono documentate invece che aggirate — aggiungerle cambierebbe il modello di sicurezza,
non solo un'opzione.
