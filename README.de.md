# Bouée

[English](README.md) · [Français](README.fr.md) · **Deutsch** · [Italiano](README.it.md)

Private Support-Fäden, vertäut auf deinem eigenen Server.

Ein Haushalt, ein Verein, ein Club oder eine kleine Crew: jede Person ruft in ihrem eigenen
Faden um Hilfe, und wer antwortet, sieht alle Schiffbrüchigen auf einen Blick. Ein Container,
eine Datei, keine Abhängigkeiten — die Boje bleibt bei dir vor Anker.

**Ein Container. Keine Abhängigkeiten. 26 MB Arbeitsspeicher.**

---

## Was es ersetzt

osTicket, Zammad, FreeScout und GLPI sind Ozeandampfer: ein Webserver, ein Datenbank-Server,
mehrere Container, Gigabyte an Arbeitsspeicher und ein Kurs, den man halten muss — um dreißig
Personen zu zweit aus dem Wasser zu holen. Bouée ist ein Rettungsboot: es lädt keine Fracht, es
fischt Menschen heraus.

Konkret: **Wer antwortet, braucht kein Asset-Management-Werkzeug, sondern muss die Anfragen sehen
und beantworten können.**

## Was es unterscheidet

- **Nichts zu installieren.** Nur die Python-Standardbibliothek: kein `pip`, kein `npm`, kein
  Datenbank-Server, kein Cache, keine Message-Queue. Ein Image und eine Datenbankdatei.
- **Trennung, die nicht kosmetisch ist.** Fäden getrennt zu halten ist keine Anzeigeregel, sondern
  eine SQL-Klausel. Wer eine URL errät, liest nichts mehr.
- **Wasserdichte Schotten.** Jede Box ist ein Schalter, der an eine Gruppe in deinem Verzeichnis
  gebunden ist: der Support eines Dienstes sieht nur seine Boxen, alle anderen lesen nichts. Wer
  ein Anliegen hat, wählt seine Box selbst.
- **Die Identität kommt von anderswo.** Bouée verwaltet weder Passwort noch Sitzung noch
  Registrierung: es liest die Kopfzeilen, die dein Authentifizierungs-Proxy setzt (Authelia,
  authentik, oauth2-proxy, Keycloak). Kein zusätzliches Verzeichnis zu pflegen.
- **Eine Datenbank, dazu die Fotos.** `bouee.db` — im laufenden Betrieb sicherbar, mit `age`
  verschlüsselbar: öffentlicher Schlüssel auf dem Server, privater Schlüssel nirgends auf dem
  Server. Angehängte Fotos liegen außerhalb der Datenbank, in `data/pieces/`, und bekommen ihre
  eigene verschlüsselte Sicherung.
- **Vier Sprachen**, Oberfläche und E-Mail: Französisch, Deutsch, Italienisch, Englisch. Jede
  Person wählt ihre in den Einstellungen, und erhält Post in dieser Sprache.
- **Jede Person entscheidet, was sie erreicht.** Ihre Sprache, ob die Mails des Teams ankommen und
  ob die Eröffnung eines Falls eine Bestätigung auslöst. Leer heißt „wie die Instanz entscheidet".
- **Es dockt an, was du schon betreibst**: einbettbare Ansichten für ein Dashboard, Token-API für
  einen Agenten.
- **Ein Fernrohr, wenn du eins willst.** Ein optionaler Prometheus-Exporter veröffentlicht zwölf
  Metriken — offene Fäden, unbeantwortete Fälle, die längste Wartezeit, protokollierte Mails —
  aus einer Kopie der Datenbank: er spricht nie mit der Anwendung und öffnet keinen Port.

## In Zahlen (gemessen, nicht geschätzt)

| | |
|---|---|
| Dienstcode | 2 985 Zeilen, eine Datei, kommentiert |
| Arbeitsspeicher im Ruhezustand | **26 MB** |
| 10 000 Nachrichten | **2,5 MB**, rund 250 Byte pro Nachricht, ohne Fotos (gemessen am 2026-12-04) |
| Python-Abhängigkeiten | **0** (12 Importe, alle Standardbibliothek) |
| Sprachen | 4 (FR, DE, IT, EN) |
| Test-Zusicherungen | **578** |

## Funktionen

**Für die schreibende Person**
- einen Fall eröffnen: Betreff, Etikett, Nachricht
- ein Foto anhängen — Büroklammer, Einfügen oder Ziehen: im Browser verkleinert, EXIF entfernt,
  höchstens 4 MiB. Beim Eröffnen eines Falls und wenn das Support-Team einen eröffnet
- automatische Empfangsbestätigung beim Eröffnen
- die eigenen Gespräche verfolgen, zurückkehren, antworten
- ein Gespräch per Suche wiederfinden, Archiv eingeschlossen
- die Ankündigungen des Teams lesen
- die eigene Sprache in den Einstellungen wählen; sie wird gespeichert und gilt auch für die E-Mails
- wählen, ob die Mails des Teams ankommen und ob die Eröffnung eines Falls eine Bestätigung auslöst
- ein geschlossener Fall bleibt in der Liste, bis die Schlussnachricht gelesen ist — ein Abschluss
  verschwindet nicht
- ein Hinweis über dem Nachrichtenfeld: niemals ein Passwort oder einen Schlüssel im Klartext
  schreiben

**Für das antwortende Team**
- alle Anfragen der eigenen Postfächer sehen, mit der Wartezeit
- antworten, etikettieren, mit einer Schlussnachricht schließen
- manuell schließen, oder automatisch nach N Tagen Untätigkeit
- seitenweise Archive, Suche über die ganze Historie
- eine Ankündigung veröffentlichen und zurückziehen
- eine Mail pro Fall und pro Schub ungelesener Antworten — nie drei Mails für ein Gespräch, und nur
  an die Personen, die es verlangt haben und dieses Postfach lesen

**Für den Betrieb**
- Container mit **schreibgeschütztem** Dateisystem, unprivilegierter uid, kein veröffentlichter Port
- verschlüsselte Sicherung im laufenden Betrieb plus Skript zur **geprüften Wiederherstellung**
  (Integrität, Schema und Zeilenzahlen werden vor dem Einspielen kontrolliert)
- optionaler Prometheus-Exporter, zwölf nützliche Metriken
- Token-API, um einen Agenten anzubinden (n8n, Skript, Modell): jedes Token trägt seine Postfächer,
  seine Etiketten und sein Schließrecht — nie mehr
- **ein Agent sagt es.** Seine Antworten tragen dauerhaft eine Marke „KI-Agent", und ein Hinweis an
  seiner ersten Antwort nennt ihn. Beides wird aus der Rolle in der Datenbank gezeichnet, nie aus
  dem Text: der Agent kann es nicht entfernen
- automatische Schema-Migration beim Start

## Was es nicht tut

Lieber vor der Installation gesagt:

- **keine Anhänge außer Fotos**: JPEG, PNG und WebP, 4 MiB, im Browser verkleinert; keine anderen
  Dateien, keine Formatierung
- **kein Konto, kein Passwort**: ein Authentifizierungs-Proxy muss davor stehen — das ist ein
  Baustein, kein eigenständiges Produkt
- **keine eingehende Mail**: ein Fall entsteht nicht durch Schreiben an eine Adresse; Mails gehen
  hinaus, sie kommen nicht herein
- **kein Multi-Tenant, kein SLA, keine Planung**: eine Instanz, eine Organisation
- **keine Hochverfügbarkeit**: ein Prozess, eine dateibasierte Datenbank. Eine Entscheidung, kein
  Versehen
- **die Datenbank liegt unverschlüsselt auf der Platte**: verschlüsselt werden die Sicherungen
- **keine mobile App**: das Web, responsiv

Volumen: bequem für einige Dutzend Personen, höchstens hundert, und ein Support-Team von einer bis
fünf Personen. Es ist kein Callcenter — dafür nimm Zammad.

## Schnellstart

```bash
cp .env.example .env      # dann BOUEE_HOST und die Domain-Variablen anpassen
docker compose up -d
```

Die Anwendung hört auf Port 8000, **ohne ihn zu veröffentlichen**: sie erwartet einen Proxy davor,
der die Identitäts-Kopfzeilen setzt. Siehe **[INSTALL.de.md](INSTALL.de.md)**.

Zum Ausprobieren mit einem Befehl — ohne Proxy, ohne `.env`, sonst nichts einzurichten:

```bash
docker run --rm -p 8000:8000 -e BOUEE_DEMO=1 -v bouee-demo:/data ghcr.io/reyju2300/bouee:latest
```

dann <http://localhost:8000>. Der Demo-Modus darf **niemals** auf einer aus dem Internet
erreichbaren Instanz aktiv sein: er gewährt Zugang ohne Authentifizierung.

## Bilder

![Die Seite der Person — ihre eigenen Fälle](captures/1-utilisateur.png)
![Die Seite des Supports — eine Liste, alle Fälle](captures/2-sav.png)
![Einstellungen, auf Französisch](captures/3-config-fr.png)
![Ein an das Gespräch angehängtes Foto](captures/4-photo.png)

## Sprachen

```yaml
BOUEE_LANGUES=fr,de,it,en
```

Die Reihenfolge zählt: die erste Sprache ist der Rückfall. Eine neue Installation startet nur auf
Englisch, und die Sprachwahl bleibt verborgen, solange eine einzige Sprache konfiguriert ist. Jede
Person wählt ihre in den Einstellungen; sie wird serverseitig gespeichert.

Anpassbare Texte (Bestätigung, Schluss, Mails) gibt es **pro Sprache** in `/config`: ein leeres
Feld verwendet den eingebauten, bereits übersetzten Text. Auch die Einstellungsseite ist übersetzt: Bezeichnungen, Hilfetexte und Zähler.

## Etiketten

Die Liste ist **geschlossen** — das macht sie zählbar und filterbar — und wird in `/config`
bearbeitet: hinzufügen, umbenennen, löschen, JSON-Import/Export. Beim Import werden drei Formen
akzeptiert, und **ein Import benennt ein vorhandenes Etikett nie um**: Dubletten werden ignoriert.

Am einfachsten vom Vorhandenen ausgehen: **`Export`** erzeugt genau das Format, das **`Import`**
akzeptiert. Ein Beispiel liegt unter [`exemples/etiquettes.json`](exemples/etiquettes.json).

## Dokumentation

- **[INSTALL.de.md](INSTALL.de.md)** — Installation, Variablen, Reverse-Proxy, Sicherung, Überwachung,
  Aktualisierung.
- **[CHANGELOG.md](CHANGELOG.md)** — was sich geändert hat, Version für Version.
- `app/app.py` — der ganze Dienst, eine Datei, kommentiert.

## Lizenz

MIT — siehe [LICENSE](LICENSE).
