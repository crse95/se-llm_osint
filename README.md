# llm_osint

> llm_osint ist ein Machbarkeitsnachweis. Das Programm sammelt mit großen Sprachmodellen (Large Language Models, LLMs) Informationen im Internet. Danach erledigt es mit diesen Informationen eine Aufgabe.

_Erwähnt im [Wall Street Journal](https://archive.ph/p8XyR): „Generative AI Could Revolutionize Email—for Hackers“_.

[English version](README.en.md)

<img width="990" alt="Terminalausgabe einer Personensuche" src="https://user-images.githubusercontent.com/6625384/232262373-bbf80996-e38a-4d4e-8be9-3e05277417f0.png">

## Überblick

llm_osint recherchiert in offenen Quellen (Open Source Intelligence, OSINT) mit LLM-Agenten. Die Agenten durchsuchen das Web, lesen Seiten und speichern jede Angabe mit ihrer Quelle. Danach prüft llm_osint die Angaben und beantwortet Ihre Frage nur mit geprüften Angaben.

Dieses Dokument richtet sich an Entwickler, die llm_osint ausführen oder ändern. Sie brauchen Kenntnisse in Python und in der Kommandozeile.

| Merkmal | Wert |
| --- | --- |
| Paketversion | 0.0.1 |
| Getestet mit | Python 3.13 |
| Wichtigste Abhängigkeiten | langchain 0.3 (unter 1.0), langchain-openai, langchain-community, langchain-mistralai, ddgs, requests, beautifulsoup4 |
| Kostenpflichtige Dienste | Ein Modellanbieter (OpenAI oder Mistral), ein Suchanbieter (Serper, Keenable, Kagi oder das kostenlose DuckDuckGo) und optionale Abrufdienste (ScrapingBee, Firecrawl). Jina Reader ist mit niedrigem Ratenlimit kostenlos. |

## Änderungen gegenüber der ursprünglichen Version

Dieses Repository ist ein Fork von [sshh12/llm_osint](https://github.com/sshh12/llm_osint).

| Bereich | Ursprüngliche Version | Diese Version |
| --- | --- | --- |
| Bedienung | Beispielskript `examples/person_lookup.py` | Befehl `llm-osint` mit Eingabeaufforderung für Fragen und lokale Web-UI `llm-osint-web` |
| Umfang der Recherche | 21 Web-Agenten nacheinander, je 15 Werkzeugaufrufe | 46 Web-Agenten, 5 gleichzeitig, je 30 Werkzeugaufrufe |
| Angaben | Rohnotizen der Agenten | Jede Angabe hat eine Quell-URL und ein Zitat. llm_osint prüft die Angaben. |
| Antworten | Aus den Rohnotizen | Aus den geprüften Angaben und passenden Seitenpassagen, mit Quell-URLs |
| Seitenabruf | ScrapingBee | Jina Reader (Markdown), danach ScrapingBee. Firecrawl ist optional. |
| Suche | Serper oder Keenable | Zusätzlich Kagi und DuckDuckGo |
| Modelle | OpenAI | Zusätzlich Mistral und GLM auf der Mistral-Plattform. Einstellbarer Denkaufwand. |
| Speicher | Datei-Cache | SQLite-Cache und ein Faktenspeicher je Subjekt |

Diese Version behebt außerdem Fehler beim Seitenabruf, im Cache und in der Suche, durch die Daten verloren gingen oder beschädigt wurden.

## Datenschutz

> **HINWEIS**
> **Rechtliches Risiko bei der Recherche über andere Personen**
> llm_osint findet viele personenbezogene Daten in öffentlichen Quellen. Eine Recherche über andere Personen ohne Rechtsgrundlage kann gegen das Datenschutzrecht verstoßen.
> - Recherchieren Sie über andere Personen nur mit einer Rechtsgrundlage.
> - Verwenden Sie die Ergebnisse nicht, um einer Person zu schaden, sie zu täuschen oder sie zu verfolgen.

> **HINWEIS**
> **Personenbezogene Daten bleiben auf Ihrem Datenträger**
> llm_osint speichert alle gesammelten Angaben und den Text aller gelesenen Seiten in der Cache-Datenbank. Die Angaben und der Seitentext haben kein Ablaufdatum. Der Befehl `clear` löscht sie nicht. Jede Person mit Zugriff auf den Datenträger kann die Angaben lesen. Dieser Zugriff kann zu einem Verstoß gegen das Datenschutzrecht führen.
> - Löschen Sie die Datei `cache.sqlite3` im Cache-Ordner, um alle gespeicherten Angaben zu löschen.

> **HINWEIS**
> **Hohe API-Kosten**
> Ein Lauf mit den Standardoptionen startet 46 Web-Agenten. Jeder Web-Agent ruft bis zu 30 Werkzeuge auf. Diese Anzahl von Aufrufen kann zu hohen Gebühren bei OpenAI, Serper und ScrapingBee führen.
> - Verwenden Sie für einen ersten Test `--topics 3 --rounds 1`.

## llm_osint installieren

Voraussetzungen:

- Python 3 und `pip` sind installiert.
- Sie haben je einen API-Schlüssel für OpenAI und Serper. Serper bietet einen kostenlosen Testzugang.
- Optional: Sie haben einen API-Schlüssel für ScrapingBee. llm_osint nutzt ScrapingBee, wenn Jina Reader scheitert. ScrapingBee bietet einen kostenlosen Testzugang.

Vorgehen:

1. Installieren Sie das Paket:

   ```bash
   pip install git+https://github.com/crse95/se-llm_osint
   ```

2. Setzen Sie die API-Schlüssel als Umgebungsvariablen:

   ```
   OPENAI_API_KEY=
   SERPER_API_KEY=
   SCRAPINGBEE_API_KEY=
   ```

3. Optional: Wenn Sie mit [Keenable](https://docs.keenable.ai) statt mit Serper suchen wollen, setzen Sie `LLM_OSINT_SEARCH_PROVIDER=keenable` und `KEENABLE_API_KEY=`.
4. Optional: Wenn der Cache in einem anderen Ordner liegen soll, setzen Sie `LLM_OSINT_CACHE_DIR=`.
5. Optional: Wenn Sie ein höheres Ratenlimit bei Jina Reader brauchen, setzen Sie `JINA_API_KEY=`. Ohne Schlüssel nimmt Jina Reader 20 Anfragen pro Minute an. Mit einem kostenlosen Schlüssel nimmt Jina Reader 500 Anfragen pro Minute an.
6. Optional: Wenn Sie andere Dienste zum Abrufen der Seiten wollen, setzen Sie `LLM_OSINT_FETCHERS`. Der Standardwert ist `jina,scrapingbee`. Wenn Sie nur ScrapingBee nutzen wollen, setzen Sie `LLM_OSINT_FETCHERS=scrapingbee`. Wenn Sie Firecrawl nutzen wollen, ergänzen Sie `firecrawl` in der Liste, zum Beispiel `jina,firecrawl`, und setzen Sie `FIRECRAWL_API_KEY=`.
7. Optional: Wenn Sie einen anderen Suchanbieter wollen, setzen Sie `LLM_OSINT_SEARCH_PROVIDER`:
   - `kagi`: Setzen Sie `KAGI_API_KEY=`.
   - `duckduckgo`: Ein Schlüssel ist nicht nötig. DuckDuckGo begrenzt die Anfragerate, daher können Suchen fehlschlagen.
8. Optional: Wenn Sie die Modelle der Mistral-Plattform statt OpenAI nutzen wollen, setzen Sie `LLM_OSINT_LLM_PROVIDER=mistral` oder `glm` und `MISTRAL_API_KEY=`. `OPENAI_API_KEY` ist dann nicht nötig. Die Modelle ändern Sie mit `LLM_OSINT_LLM_MODEL` und `LLM_OSINT_LLM_FAST_MODEL`.
9. Optional: Wenn Sie den Denkaufwand (reasoning effort) des Hauptmodells ändern wollen, setzen Sie `LLM_OSINT_REASONING_EFFORT` auf `low`, `high` oder `max`. Der Anbieter muss den Wert annehmen. Der Standardwert ist `high` für OpenAI. Für die Mistral-Plattform sendet der Standard keinen Wert.

Ergebnis: `llm-osint --help` zeigt die Optionen. `python -m llm_osint` und `python examples/person_lookup.py` haben dieselbe Funktion.

Das Paket braucht langchain unter Version 1.0. Die Datei `requirements.txt` legt diese Grenze fest.

## Personensuche ausführen

Der Befehl `llm-osint` sammelt Angaben über eine Person. Danach beantwortet er Ihre Fragen zu dieser Person. Der Code liegt in [llm_osint/cli.py](llm_osint/cli.py).

Vorgehen:

1. Starten Sie einen kleinen ersten Lauf mit dem Namen der Person:

   ```bash
   llm-osint "Shrivu Shankar" --topics 3 --rounds 1
   ```

2. Wenn der Name häufig ist, ergänzen Sie bekannte Angaben mit `--anchor`:

   ```bash
   llm-osint "John Smith" --anchor "ML engineer in Austin, TX"
   ```

Ergebnis: Das Skript schreibt diese Dateien in das Arbeitsverzeichnis:

- `<name>.facts.md`: die geprüften Angaben mit ihren Quellen. Siehe Abschnitt [Prüfung der Angaben](#prüfung-der-angaben).
- `<name>.txt`: die Rohnotizen der Web-Agenten.

3. Geben Sie nach dem Lauf eine Frage an der Eingabeaufforderung `?` ein und drücken Sie die Eingabetaste. Zum Beenden drücken Sie die Eingabetaste in einer leeren Zeile.
4. Wenn Sie nur eine Frage beantworten lassen wollen, verwenden Sie `--ask`:

   ```bash
   llm-osint "Shrivu Shankar" --ask "Create a markdown resume."
   ```

Die Antwort nennt die Quell-URLs.

### Ausgabe im Terminal

Der Befehl zeigt die Arbeit in Schritten:

1. **Plan**: die Anzahl der Web-Agenten, die Werkzeugaufrufe, der Suchanbieter und die Dienste zum Abrufen der Seiten. Wenn der Lauf mehr als 10 Web-Agenten hat, fragt der Befehl nach einer Bestätigung. `--yes` überspringt diese Frage.
2. **First sweep** und **Deep-dive round**: die Themen jeder Runde, und eine Zeile für jede Suche (`⌕`) und jede Seite (`↳`, mit der Anzahl der Angaben). Die Marke in Klammern ist der Web-Agent. Zum Beispiel ist `[2.4]` Runde 2, Thema 4.
3. **Research done**: die Anzahl der Suchen, Seiten, Angaben und Passagen.
4. **Verifying**: die Anzahl der Angaben in jedem Abschnitt des Berichts, und die Dateinamen.
5. **Answer**: die Antwort in einem Rahmen.

Wenn ein Schlüssel fehlt, stoppt der Befehl vor dem Lauf und zeigt den fehlenden Schlüssel. Strg+C stoppt den Lauf. Wenn Sie das vollständige Protokoll der LangChain-Agenten sehen wollen, verwenden Sie `--verbose`. Wenn Sie die Zeilen für Suchen und Seiten ausblenden wollen, verwenden Sie `--quiet`. Für eine Ausgabe ohne Farben verwenden Sie `--no-color` oder setzen `NO_COLOR=1`.

### Optionen

| Option | Standardwert | Funktion |
| --- | --- | --- |
| `--ask QUESTION` | keiner | Beantwortet diese Frage mit den geprüften Angaben und stoppt dann. |
| `--no-chat` | aus | Zeigt nach dem Lauf keine Eingabeaufforderung für Fragen. |
| `--anchor TEXT` | keiner | Bekannte Angaben, die die Person kennzeichnen. Die Web-Agenten und die Prüfung verwerfen damit Seiten über andere Personen mit demselben Namen. |
| `--topics N` | 15 | Anzahl der Web-Agenten für Vertiefungsthemen je Runde. |
| `--rounds N` | 3 | Anzahl der Vertiefungsrunden. Die Standardwerte starten 1 + 15 × 3 = 46 Web-Agenten. |
| `--workers N` | 5 | Anzahl der Web-Agenten, die gleichzeitig laufen. |
| `--max-iterations N` | 30 | Höchstzahl der Werkzeugaufrufe je Web-Agent. |
| `--max-age DAYS` | 30 | Nutzt die gespeicherten Angaben, wenn der letzte Lauf jünger als diese Anzahl Tage ist. |
| `--refresh` | aus | Sucht erneut und ergänzt die gespeicherten Angaben um neue Angaben. |
| `--passages N` | 12 | Anzahl der Seitenpassagen, die `--ask` für die Frage abruft. `0` nutzt nur die geprüften Angaben. |
| `--no-cache` | aus | Liest und schreibt in diesem Lauf keinen API-Cache. |
| `--out DIR` | `.` | Ordner für die Berichtsdateien. |
| `-y`, `--yes` | aus | Startet einen großen Lauf ohne Bestätigung. |
| `-q`, `--quiet` | aus | Zeigt keine Zeile für jede Suche und jede Seite. |
| `-v`, `--verbose` | aus | Zeigt zusätzlich das vollständige Protokoll der LangChain-Agenten und die Cache-Nutzung. |
| `--no-color` | aus | Zeigt keine Farben. |

Verringern Sie `--topics`, `--rounds` und `--max-iterations`, um die API-Kosten zu senken.

## Web-UI verwenden

Die Web-UI erledigt dieselbe Arbeit wie `llm-osint` im Browser. Sie läuft nur auf Ihrem Computer.

Vorgehen:

1. Starten Sie den Server:

   ```bash
   llm-osint-web
   ```

2. Der Browser öffnet `http://127.0.0.1:8765`. Wenn er sich nicht öffnet, öffnen Sie diese Adresse selbst.
3. Geben Sie den Namen und auf Wunsch bekannte Angaben ein. Beginnen Sie klein: 3 Themen und 1 Runde.
4. Klicken Sie auf **Start research**. Der Reiter **Progress** zeigt die Themen jeder Runde, die Zähler und jede Suche und Seite. Wenn Sie den Lauf stoppen wollen, klicken Sie auf **Stop**.
5. Nach dem Lauf zeigt der Reiter **Facts** die geprüften Angaben nach Feldern. Die Balken zeigen die Anzahl der Websites, die eine Angabe nennen. Klicken Sie auf einen Status, um ihn ein- oder auszublenden.
6. Geben Sie im Reiter **Ask** eine Frage ein und klicken Sie auf **Ask**. Die Antwort nennt ihre Quellen. Unter der Antwort können Sie die verwendeten Seitenpassagen öffnen.

Ergebnis: Die Liste **Researched** zeigt alle Personen mit gespeicherten Angaben. Klicken Sie auf einen Namen, um die Angaben erneut zu sehen oder weitere Fragen zu stellen.

| Option | Standardwert | Funktion |
| --- | --- | --- |
| `--port N` | 8765 | Port auf 127.0.0.1. |
| `--out DIR` | `reports` | Ordner für die Berichtsdateien. |
| `--no-browser` | aus | Öffnet den Browser nicht. |
| `-q`, `--quiet` | aus | Zeigt im Terminal keine Zeile für jede Suche und jede Seite. |

Der Server nimmt nur Anfragen an `127.0.0.1` oder `localhost` an. Er führt jeweils nur einen Lauf aus. Das Webformular begrenzt einen Lauf auf 30 Themen, 5 Runden, 10 parallele Agenten und 60 Werkzeugaufrufe je Agent. Drücken Sie Strg+C im Terminal, um den Server zu stoppen.

## Beispiele

Die Beispielausgaben stehen in der [englischen Fassung](README.en.md#examples). Die ursprüngliche GPT-4-Version von llm_osint hat sie erzeugt. Diese Version hat keine Angaben geprüft.

## Funktionsweise

### Aufbau

Die erste Version nutzte einen einzigen LangChain-Agenten für die gesamte Aufgabe. Der Prompt lautete sinngemäß: „Finde mit diesen Werkzeugen Informationen über XYZ und beantworte dann diese Fragen.“ Dieser Agent las zu wenige Seiten und hörte zu früh auf. Änderungen am Prompt behoben das nicht.

Deshalb verteilt llm_osint die Aufgabe auf zwei Arten von Agenten:

- Ein **Wissensagent** steuert die Recherche. Er nutzt keine Werkzeuge.
- **Web-Agenten** sammeln Informationen. Jeder Web-Agent hat die Werkzeuge `search_term` und `read_link`.

Der Wissensagent erhält einen Sammel-Prompt. Dieser Prompt fordert ihn auf, so viele Informationen wie möglich zu sammeln. Die Recherche läuft in diesen Schritten ab:

1. Ein erster Web-Agent sucht allgemein, zum Beispiel nach dem Namen. Er liest die gefundenen Seiten.
2. Der Wissensagent liest die Ergebnisse. Er erstellt eine Liste von Vertiefungsthemen.
3. Je ein Web-Agent recherchiert ein Thema. Die Web-Agenten einer Runde laufen parallel (`--workers`).
4. Schritt 2 und 3 wiederholen sich in jeder Runde (`--rounds`).
5. Die Prüfung gruppiert die gespeicherten Angaben. Sie findet Widersprüche und Angaben über andere Personen. Sie zählt die unabhängigen Quellen jeder Angabe.
6. Das Hauptmodell beantwortet die Frage nur mit den geprüften Angaben. Es nennt die Quellen.

Während die Web-Agenten Seiten lesen, speichert llm_osint jede Angabe mit ihrer Quell-URL.

<img width="375" alt="Diagramm: Wissensagent mit erstem Web-Agenten und Web-Agenten für Vertiefungsthemen" src="https://user-images.githubusercontent.com/6625384/232329909-0af89f65-dea1-4391-aea3-2023e63b7fa4.png">

### Werkzeuge

Nur die Web-Agenten haben Werkzeuge.

#### search_term

Das Werkzeug `search_term` sucht einen Begriff im Web. Standardmäßig nutzt es die Serper-API, eine Schnittstelle zur Google-Suche. Es liefert je Suchanfrage 20 Ergebnisse mit ihren Links. Wenn eine Suche scheitert, gibt das Werkzeug dem Web-Agenten eine Fehlermeldung zurück. Der Web-Agent kann dann eine andere Suchanfrage stellen.

#### read_link

Das Werkzeug `read_link` liest einen beliebigen Link. Deshalb braucht llm_osint kein eigenes Werkzeug für jede Website.

Die erste Version holte die Seite mit `requests.get()` und gab das rohe HTML an den Web-Agenten. Das hatte zwei Nachteile:

1. Manche Websites, zum Beispiel LinkedIn, sperren Bots oder brauchen JavaScript. Deshalb nutzt `read_link` Dienste, die JavaScript ausführen.
2. Das rohe HTML ist für den Web-Agenten zu lang und kostet zu viele Tokens. Deshalb teilt `read_link` die Seite in Abschnitte und entnimmt ihnen Angaben.

`read_link` versucht die Dienste in der Reihenfolge von `LLM_OSINT_FETCHERS`:

1. [Jina Reader](https://jina.ai/reader) (`jina`) liefert die Seite als Markdown. Markdown enthält keine Tags, Skripte oder Stile. Deshalb hat eine Seite weniger Tokens und weniger Abschnitte. Jina Reader liest auch PDF-Dateien.
2. ScrapingBee (`scrapingbee`) liefert das rohe HTML. ScrapingBee umgeht die meisten Bot-Sperren.
3. [Firecrawl](https://firecrawl.dev) (`firecrawl`) liefert die Seite als Markdown. Der Dienst steht nicht in der Standardliste. Er liest auch PDF-Dateien.

Wenn ein Dienst scheitert oder Jina Reader oder Firecrawl weniger als 200 Zeichen liefert, nutzt `read_link` den nächsten Dienst.

#### Abschnitte bilden und Angaben entnehmen

`read_link` teilt die Seite in Abschnitte mit höchstens 4000 Zeichen. Markdown teilt es an Überschriften und Absätzen. Bei HTML teilt es den DOM-Baum (Document Object Model) rekursiv. Wenn ein Element zu groß ist, teilt `read_link` es in seine Kindelemente und Textknoten. Wenn ein Text keine Kindelemente hat, teilt `read_link` ihn zwischen zwei Wörtern. So bleibt der gesamte Seitentext erhalten.

Das schnelle Modell liest die Abschnitte parallel. Für jeden Abschnitt gibt es Angaben im JSON-Format zurück. Jede Angabe hat ein Feld, einen Wert und ein wörtliches Zitat aus dem Text. Danach führt `read_link` diese Schritte aus:

1. Es löscht jede Angabe, deren Zitat nicht im Abschnitt steht. So entfernt es Werte, die das Modell erfunden hat.
2. Es wandelt relative Links in absolute Links um.
3. Es löscht doppelte Angaben.

Der Web-Agent erhält die Angaben und Links als kurze Liste. Zusätzlich legt `read_link` alle Angaben mit der Quell-URL in einem gemeinsamen Faktenspeicher ab. Den Seitentext legt es in einem gemeinsamen Passagenspeicher ab. Siehe [Passagensuche für --ask](#passagensuche-für---ask).

<img width="231" alt="Diagramm: Abschnitte einer Seite durchlaufen das Extraktionsmodell" src="https://user-images.githubusercontent.com/6625384/232262181-2d904205-c9cd-44e7-b70a-f10e2c988bb7.png">

### Prüfung der Angaben

Nach der Recherche gruppiert die Prüfung die Angaben nach Feldern. Für jedes Feld erledigt das Hauptmodell diese Aufgaben:

- Es fasst Werte mit gleicher Bedeutung zusammen, zum Beispiel „Austin, TX“ und „Austin, Texas“.
- Es markiert Werte, die sich widersprechen, zum Beispiel zwei verschiedene Arbeitgeber.
- Es markiert Werte, die wahrscheinlich eine andere Person mit demselben Namen betreffen. `--anchor` macht diese Prüfung genauer.

Danach zählt llm_osint die unabhängigen Websites für jeden Wert. Alle Subdomains einer Website zählen als eine Website, zum Beispiel `uk.linkedin.com` und `linkedin.com`. Der Bericht `<name>.facts.md` hat vier Abschnitte. Ihre Titel sind englisch:

| Abschnitt | Bedeutung |
| --- | --- |
| Corroborated | Zwei oder mehr unabhängige Websites nennen die Angabe. |
| Single source | Eine Website nennt die Angabe. Diese Angabe ist weniger sicher. |
| Conflicts | Die Quellen widersprechen sich. Der Bericht zeigt alle Werte mit ihren Quellen. |
| Excluded | Die Angabe betrifft wahrscheinlich eine andere Person. `--ask` verwendet sie nicht. |

Wenn das Modell einen Wert nicht zurückgibt oder kein gültiges JSON liefert, bleibt der Wert im Bericht. Der Wert durchläuft dann keine Identitätsprüfung und keine Widerspruchsprüfung. Sein Abschnitt hängt nur von der Anzahl seiner Quellen ab. So bleiben alle Angaben erhalten.

Grenzen:

- llm_osint prüft keine Angaben, die die Web-Agenten nur in Suchergebnissen gesehen haben. `--ask` verwendet diese Angaben nicht. Sie stehen in `<name>.txt`.
- Wenn zwei Websites denselben Text kopieren, zählen sie als zwei Quellen.
- Die Prüfung findet Widersprüche nur zwischen Werten mit demselben Feldnamen.

### Passagensuche für --ask

Die geprüften Angaben enthalten nicht alle Details einer Seite. Deshalb erhält `--ask` auch Seitentext:

1. `read_link` teilt den Text jeder Seite in Passagen mit höchstens 1200 Zeichen. Der Lauf speichert die Passagen mit ihrer Quell-URL in der Cache-Datenbank.
2. `--ask` berechnet für jede neue Passage ein Embedding mit `text-embedding-3-small`, bei den Anbietern `mistral` und `glm` mit `mistral-embed`. Die Datenbank speichert die Embeddings. Ein neues Embedding-Modell berechnet sie neu.
3. `--ask` berechnet ein Embedding für die Frage. Es sucht die Passagen mit der höchsten Kosinus-Ähnlichkeit. Höchstens 3 Passagen stammen von einer Seite.
4. Der Prompt enthält die geprüften Angaben und die Passagen. Jede Passage hat ihre Quell-URL. Die Antwort nennt die URLs.

Die Suche durchläuft alle Passagen in Python. Sie braucht keine Vektordatenbank. 5000 Passagen dauern etwa 0,4 Sekunden.

### Cache

llm_osint speichert alle API-Ergebnisse in einer SQLite-Datenbank. Die Datenbankdatei heißt `cache.sqlite3` und liegt im Cache-Ordner:

- Wenn `LLM_OSINT_CACHE_DIR` gesetzt ist: in diesem Ordner.
- Sonst: in `~/.cache/llm_osint`.

Alle Läufe nutzen denselben Cache. Das Arbeitsverzeichnis spielt keine Rolle. Die Werte liegen im JSON-Format vor. Fehler speichert der Cache nicht.

| Daten | Speicherdauer |
| --- | --- |
| Suchergebnisse | 7 Tage |
| Seiten von Jina Reader, ScrapingBee und Firecrawl | 30 Tage |
| LLM-Antworten (Extraktion, Prüfung, `--ask`) | Unbegrenzt. Der Schlüssel enthält den Prompt, den Modellnamen und die Modelleinstellungen. Der Cache gibt die Antwort eines Modells nie für ein anderes Modell zurück. |

llm_osint speichert in der Datenbank auch die Angaben jedes Subjekts. Das Subjekt ist der Name zusammen mit dem Text von `--anchor`.

- Wenn der letzte Lauf jünger als `--max-age` Tage ist, nutzt das Skript die gespeicherten Angaben. Es startet keine Web-Agenten.
- Mit `--refresh` erhalten die Web-Agenten die bekannten Angaben und suchen nach neuen Informationen. Das Skript ergänzt die gespeicherten Angaben um die neuen Angaben.
- Der Cache speichert das Prüfergebnis jedes Felds. Nur Felder mit neuen Werten oder neuen Quellen lösen neue LLM-Aufrufe aus.
- Das Skript speichert auch die Seitenpassagen jedes Subjekts. `--refresh` ergänzt die Passagen neuer Seiten.

Der Cache speichert die Werkzeugaufrufe der Web-Agenten nicht, weil diese Aufrufe nicht deterministisch sind.

## Cache verwalten

Mit diesen Befehlen zeigen, bereinigen oder löschen Sie den Cache:

```bash
python -m llm_osint.cache_utils stats            # Einträge und Größe je Namensraum anzeigen
python -m llm_osint.cache_utils prune            # abgelaufene Einträge löschen
python -m llm_osint.cache_utils clear [NAME]     # API-Cache-Einträge löschen; gespeicherte Angaben bleiben
```

Löschen Sie die Datei `cache.sqlite3`, wenn Sie auch die gespeicherten Angaben löschen wollen.

## Fehlermeldungen

| Meldung | Ursache | Lösung |
| --- | --- | --- |
| `Did not find serper_api_key, please add an environment variable SERPER_API_KEY` | `SERPER_API_KEY` ist nicht gesetzt. | Setzen Sie `SERPER_API_KEY`. |
| `Missing credentials. Please pass an api_key ... or set the OPENAI_API_KEY ... environment variable.` | `OPENAI_API_KEY` ist nicht gesetzt. | Setzen Sie `OPENAI_API_KEY`. |
| `KEENABLE_API_KEY is not set` | Der Suchanbieter ist Keenable, aber `KEENABLE_API_KEY` ist nicht gesetzt. | Setzen Sie `KEENABLE_API_KEY` oder entfernen Sie `LLM_OSINT_SEARCH_PROVIDER`. |
| `LLM_OSINT_SEARCH_PROVIDER='...' is not known.` | `LLM_OSINT_SEARCH_PROVIDER` hat einen falschen Wert. | Setzen Sie den Wert auf `serper`, `keenable`, `kagi` oder `duckduckgo`. |
| `LLM_OSINT_LLM_PROVIDER='...' is not known.` | `LLM_OSINT_LLM_PROVIDER` hat einen falschen Wert. | Setzen Sie den Wert auf `openai`, `mistral` oder `glm`. |
| `No module named 'langchain.utilities'` | langchain 1.0 oder neuer ist installiert. | Führen Sie `pip install -r requirements.txt` aus. |
| `Could not read '<URL>': jina: ...; scrapingbee: ...` | Kein Dienst konnte die Seite abrufen. Die Meldung zeigt den Fehler jedes Diensts. Der Web-Agent versucht einen anderen Link. | Wenn alle Seiten scheitern: Setzen Sie `SCRAPINGBEE_API_KEY`. Wenn Jina Reader `429` meldet: Setzen Sie `JINA_API_KEY`. |
| `The model returned no topic list. Deep-dive rounds stop here.` | Das Modell hat keine Themenliste zurückgegeben. Der Befehl beendet die Vertiefungsrunden. | Starten Sie den Befehl erneut mit `--refresh`. |
| `✗ ... is not set.` | Vor dem Lauf fehlt ein API-Schlüssel. Der Befehl startet keine Web-Agenten. | Setzen Sie den genannten Schlüssel. |
| `✗ No page fetcher can run.` | Kein Dienst in `LLM_OSINT_FETCHERS` hat seinen API-Schlüssel, und `jina` steht nicht in der Liste. | Setzen Sie den genannten Schlüssel oder ergänzen Sie `jina` in `LLM_OSINT_FETCHERS`. |

## Kosten

Die Kosten hängen von drei Größen ab: von der Menge verfügbarer Informationen, von der Größe der Seiten und von den gewählten Themen.

Die ursprüngliche Version nutzte GPT-4 für die Agenten und GPT-3.5 für `read_link`. Eine Aufgabe eines Web-Agenten kostete etwa 1 US-Dollar. Die aktuellen Standardoptionen verbrauchen mehr:

- 46 Web-Agenten statt 21.
- 30 Werkzeugaufrufe je Web-Agent statt 15.
- Hoher Reasoning-Aufwand für das Hauptmodell.

Die Kosten der aktuellen Modelle hat niemand gemessen. Begrenzen Sie die Kosten mit den Optionen.

Der Cache senkt die Kosten wiederholter Arbeit. Ein zweiter Lauf für dasselbe Subjekt innerhalb von `--max-age` Tagen prüft und antwortet nur. Auch diese Aufrufe speichert der Cache. Deshalb kostet jede neue Frage zu einem bekannten Subjekt einen LLM-Aufruf.

## Modelle

| Zweck | Modell | Modellparameter |
| --- | --- | --- |
| Web-Agenten, Prüfung, `--ask` | `gpt-5.5` (`mistral`: `mistral-large-latest`, `glm`: `zai-glm-5-3`) | `reasoning_effort="high"` bei OpenAI |
| Extraktion in `read_link` | `gpt-5.4-mini` (`mistral`: `mistral-small-latest`, `glm`: `zai-glm-5-3-flash`) | Standard |
| Passagen-Embeddings für `--ask` | `text-embedding-3-small` (`mistral`, `glm`: `mistral-embed`) | Standard |

Ändern Sie die OpenAI-Modelle in der Datei `llm_osint/llm.py`.

## Tests ausführen

Die Tests stellen keine Netzwerkverbindungen her.

1. Installieren Sie die Abhängigkeiten:

   ```bash
   pip install -r requirements.txt pytest
   ```

2. Führen Sie die Tests aus:

   ```bash
   python -m pytest
   ```

Ergebnis: pytest meldet, dass alle Tests bestanden sind.
