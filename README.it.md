# Bouée

[English](README.md) · [Français](README.fr.md) · [Deutsch](README.de.md) · **Italiano**

Un filo di supporto **privato** tra le persone e il team che le aiuta.
Ognuno apre i propri casi, il team li vede tutti, nessuno vede il filo di un altro.

**Un solo container. Zero dipendenze. 26 MB di memoria.**

Pensato per le piccole organizzazioni che non vogliono installare una suite da call center per
rispondere a cinquanta persone: un'associazione, una piccola impresa, un collettivo, un condominio,
un homelab condiviso con famiglia e amici.


---

## Il problema che evita

Gli strumenti di ticketing affermati — osTicket, Zammad, FreeScout, GLPI — sono progettati per i
call center. Due persone che rispondono a cinquanta soci finiscono per mantenere un server web, un
server di database, spesso più container, gigabyte di memoria e aggiornamenti da sorvegliare.

Bouée parte dall'altro capo: **chi risponde non ha bisogno di uno strumento di gestione
patrimoniale, ha bisogno di vedere le richieste e rispondere.**

## Cosa lo distingue

- **Niente da installare.** Solo la libreria standard di Python: niente `pip`, niente `npm`, nessun
  server di database, nessuna cache, nessuna coda di messaggi. Un'immagine e un file di database.
- **Una separazione che non è cosmetica.** Tenere separati i fili non è una regola di visualizzazione:
  è una clausola SQL. Chi indovina un URL non legge nulla di più.
- **L'identità viene da altrove.** Bouée non gestisce né password, né sessione, né registrazione:
  legge le intestazioni impostate dal tuo proxy di autenticazione (Authelia, authentik,
  oauth2-proxy, Keycloak). Nessuna rubrica in più da mantenere.
- **Un database, più le foto.** `bouee.db` — salvabile a caldo, cifrabile con `age`: chiave
  pubblica sul server, chiave privata da nessuna parte sul server. Le foto allegate stanno fuori dal
  database, in `data/pieces/`, e hanno il proprio archivio cifrato.
- **Quattro lingue**, interfaccia ed e-mail: francese, tedesco, italiano, inglese. Ognuno sceglie la
  sua in Impostazioni, e riceve la posta in quella lingua.
- **Ognuno decide cosa riceve.** La propria lingua, se le mail del team arrivano, e se l'apertura di
  un caso invia una conferma. Vuoto significa «come decide l'istanza».
- **Si innesta in ciò che già usi**: viste incorporabili per una dashboard, esportatore Prometheus
  opzionale, API a token per un agente.

## In cifre (misurato, non stimato)

| | |
|---|---|
| Codice del servizio | 2 985 righe, un file, commentato |
| Memoria a riposo | **26 MB** |
| Database vuoto | **108 KB**, un solo file SQLite |
| Dipendenze Python | **0** (12 import, tutti dalla libreria standard) |
| Lingue | 4 (FR, DE, IT, EN) |
| Asserzioni di test | **578** |

## Funzionalità

**Per la persona che scrive**
- aprire un caso: oggetto, etichetta, messaggio
- allegare una foto — graffetta, incolla o trascina: ridimensionata nel browser, EXIF rimosso,
  4 MiB al massimo. All'apertura di un caso, e quando il team di supporto ne apre uno
- conferma di ricezione automatica all'apertura
- seguire le proprie conversazioni, tornarci, rispondere
- ritrovare uno scambio con la ricerca, archivio compreso
- leggere gli annunci del team
- scegliere la propria lingua in Impostazioni; viene ricordata e vale anche per le e-mail
- scegliere se le mail del team arrivano e se l'apertura di un caso invia una conferma
- un caso chiuso resta nel suo elenco finché non ha letto il messaggio di chiusura — una chiusura
  non svanisce
- un avviso sopra il campo del messaggio: non scrivere mai password o chiavi in chiaro

**Per il team che risponde**
- vedere tutte le richieste delle proprie caselle, con l'anzianità dell'attesa
- rispondere, etichettare, chiudere con un messaggio finale
- chiusura manuale, o automatica dopo N giorni di inattività
- archivi paginati, ricerca su tutta la cronologia
- pubblicare un annuncio, ritirarlo
- una mail per caso e per gruppo di risposte non lette — mai tre mail per una conversazione, e solo
  alle persone che l'hanno chiesto e leggono quella casella

**Per l'esercizio**
- container con filesystem **in sola lettura**, uid non privilegiato, nessuna porta pubblicata
- backup cifrato a caldo e script di **ripristino verificato** (integrità, schema e conteggi
  controllati prima di installare)
- esportatore Prometheus opzionale, sette metriche utili
- API a token per collegare un agente (n8n, script, modello): ogni token porta le sue caselle, le
  sue etichette e il suo diritto di chiudere — mai di più
- **un agente lo dice.** Le sue risposte portano un contrassegno «agente IA» permanente, e un avviso
  alla sua prima risposta lo nomina. Entrambi sono disegnati dal ruolo nel database, mai dal testo:
  l'agente non può rimuoverli
- migrazione dello schema automatica all'avvio

## Cosa non fa

Meglio dirlo prima di installarlo:

- **nessun allegato oltre alle foto**: JPEG, PNG e WebP, 4 MiB, ridimensionate nel browser; nessun
  altro file, nessuna formattazione
- **niente account né password**: serve un proxy di autenticazione davanti — è un componente, non un
  prodotto autonomo
- **niente posta in entrata**: un caso non nasce scrivendo a un indirizzo; le mail escono, non
  entrano
- **niente SLA, niente pianificazione, niente team multipli**: un'istanza, un team
- **niente alta disponibilità**: un processo, un database su file. Una scelta, non una dimenticanza
- **il database è in chiaro sul disco**: sono i backup a essere cifrati
- **niente app mobile**: il web, responsive

Volume: comodo da qualche decina a qualche centinaio di persone e un team di risposta da una a
cinque persone. Non è un call center — per quello, usa Zammad.

## Avvio rapido

```bash
cp .env.example .env      # poi adattare BOUEE_HOST e le variabili di dominio
docker compose up -d
```

L'applicazione ascolta sulla porta 8000 **senza pubblicarla**: aspetta un proxy davanti che imposti
le intestazioni di identità. Vedi **[INSTALL.it.md](INSTALL.it.md)**.

Per provarlo in un comando — senza proxy, senza `.env`, nient'altro da configurare:

```bash
docker run --rm -p 8000:8000 -e BOUEE_DEMO=1 -v bouee-demo:/data ghcr.io/reyju2300/bouee:latest
```

poi <http://localhost:8000>. La modalità demo non deve **mai** essere attiva su un'istanza
raggiungibile da Internet: dà accesso senza autenticazione.

## Immagini

![Il lato della persona — i propri casi](captures/1-utilisateur.png)
![Il lato del supporto — una lista, tutti i casi](captures/2-sav.png)
![Le impostazioni, in francese](captures/3-config-fr.png)
![Una foto allegata alla conversazione](captures/4-photo.png)

## Lingue

```yaml
BOUEE_LANGUES=fr,de,it,en
```

L'ordine conta: la prima lingua è quella di ripiego. Un'installazione nuova parte solo in inglese, e
il selettore resta nascosto finché è configurata una sola lingua. Ognuno sceglie la propria
in Impostazioni; viene salvata lato server.

I testi personalizzabili (conferma, chiusura, mail) esistono **per lingua**, in `/config`: lasciare
un campo vuoto usa il testo integrato, già tradotto. Anche la pagina delle impostazioni è tradotta: etichette, testi di aiuto e contatori.

## Etichette

La lista è **chiusa** — è ciò che la rende conteggiabile e filtrabile — e si modifica in `/config`:
aggiunta, rinomina, eliminazione, import/export JSON. All'import sono accettate tre forme, e **un
import non rinomina mai un'etichetta esistente**: i duplicati vengono ignorati.

La via più semplice è partire dall'esistente: **`Export`** produce esattamente il formato che
**`Import`** accetta. Un esempio è versionato in
[`exemples/etiquettes.json`](exemples/etiquettes.json).

## Documentazione

- **[INSTALL.it.md](INSTALL.it.md)** — installazione, variabili, reverse proxy, backup, supervisione,
  aggiornamento.
- **[CHANGELOG.md](CHANGELOG.md)** — cosa è cambiato, versione per versione.
- `app/app.py` — tutto il servizio, un solo file, commentato.

## Licenza

MIT — vedi [LICENSE](LICENSE).
