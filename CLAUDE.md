# HackaTUM 2026 · SIXT Challenge · Idee 10: Firmen-Mietwagen-Agent

Hackathon-Projekt. Ziel ist eine eindrucksvolle Live-Demo, kein Produkt.
Quellen: `docs/sixt-challenge-briefing.html` (offizielles Challenge-Deck von SIXT, im Browser öffnen, Pfeiltasten) und `docs/b2b-analyse-mietwagen.pdf` (eigene Marktanalyse).

## Aus dem SIXT-Briefing (verbindlich)

- **Motto „Burn the funnel“:** Weg von Angebotsliste, Paketen, Extras, Checkout. „Design the rental that should exist in 2030.“ Spark-Ideen von SIXT, die genau unsere Idee treffen: *„the car is already waiting before you know you need it“*, *„renting is a conversation, not a form“*, *„price, protection and extras are tailored to your trip, automatically“*.
- **AI native** wird erwartet: KI ist nicht aufgesetzt, sondern trägt die Erfahrung ab der ersten Sekunde.
- **Bewertung:** Kreativität und Innovation, technische Komplexität, Execution (funktioniert es?), AI-Nativeness, Design und UX, Präsentation.
- **MCP-Server:** echte **Test-Reservierungen** auf SIXT Stage, nichts wird berechnet, kein Auto wartet. Erfundene Fahrerdaten verwenden, **Testbuchungen danach stornieren**. Was fehlt: „Mock it!“
- **LLM-Zugang über den SIXT-Gateway** (OpenAI-kompatibel): `base_url="https://llm.orange.sixt.com/v1"`, Key in `LLM_GW_API_KEY`, immer `timeout` setzen. Kleine und mittlere Modelle bevorzugen: `claude-haiku-5.5` (erste Wahl), `azure/gpt-6.1-terra`, `vertex_ai/gemini-4-hydrogen`, `azure/gpt-6-luna`. Limits: 60 Requests/min, 1M Tokens/min, Pausen zwischen Requests.
Entscheidungsgrundlage der Story: `.lavish/demo-story.html`.

## Grundsatz: Orca ist eine AI-App, keine Regel-App (verbindlich)

- **Sprache versteht nur das Modell.** Alles, was Menschen schreiben (Chat, Kalendertitel und -beschreibungen, E-Mails, Slack, Reiserichtlinie als Text oder PDF), deutet das LLM über Tools oder strukturierte Ausgabe (JSON-Schema). Keine Regex, keine Schlüsselwortlisten und keine festen Ortslisten, um Bedeutung aus Text zu holen.
- **Der Code entscheidet nur Prüfbares:** Richtlinien-Check (`trips.check`), Preise und Verfügbarkeit von SIXT, Zeitrechnung, Öffnungszeiten, Strecken. Er prüft auch die Ausgabe des Modells (Schema, `_grounded` für Beträge, Uhrzeiten und Wochentage). Das Modell extrahiert und formuliert, der Code urteilt.
- **Regex nur für feste Formate:** ISO-Daten, Uhrzeiten, Preis-Labels von SIXT, HTML aus Mails entfernen, Ausgabe säubern (Gedankenstriche, Pfeile). Nie für die Absicht eines Menschen.
- **Kein stiller Regel-Rückfall.** Fällt das Modell aus, sagt die App das ehrlich (Fehlerzustand, „Noch einmal“) und tut nicht so, als hätte sie verstanden.
- **Neue Funktion = neues Tool oder neues Feld im Schema**, nicht neuer Regex. Wer Regel-Logik für Text findet, baut sie auf das Modell um.
- **Termine verstehen (`cases/trip_ai.py`):** Ob ein Termin ein Mietauto braucht, wohin er geht (jede Stadt, jedes Land) und ob er ein Flug oder eine Zugfahrt ist, entscheidet das Modell (nach Flug oder Zug holt die Reisende das Auto am Flughafen bzw. Hauptbahnhof am Ziel ab und gibt es vor der Rückreise zurück): ein Aufruf für alle neuen Termine, strukturierte Antwort `{ needs_car, kind, destination { city, country }, flight { from, to }, reason }`, gemerkt je Termin in `.trip_cache.json`. Das Urteil steht am Termin als `e["ai"]`, der Zielschlüssel als `e["dest"]`. `trips.py` liest nur dieses Feld und rechnet damit (Teil einer Dienstreise, Abholort, Zeitraum, Richtlinie). Orte bekommen Koordinaten per Geocoding (OpenStreetMap Nominatim, `place`, gemerkt in `.geo_cache.json`) und landen in `PLACES`, so laufen Karte, Strecke und Rückgabe für jedes Ziel. Ohne Modell steht am Termin ehrlich „Orca could not read this event yet“, kein Regel-Rückfall.

## Wo steht was (zuerst lesen)

- **`ARCHITECTURE.md`: Dateikarte.** Welche Datei wofür zuständig ist, welches Modul in `cases/` was macht, wie ein Klick durch die Schichten läuft. Vor jeder Änderung dort nachsehen und nur die zuständige Datei öffnen.
- **`docs/API.md`: API-Vertrag und Funktionsbeschreibung** (Endpunkte, Widgets, Aktionen, alle Features). Bei jeder Änderung an Endpunkt, Widget oder Aktion aktuell halten.
- `docs/STORY.md`: Problem, Persona, Entscheidungen, Demo-Skript „Lenas Dienstag“, ursprünglicher Plan. `docs/SIXT-MCP.md`: MCP-Server-Notizen.
- Start: `uv run --with-requirements requirements.txt uvicorn app:app --reload --port 8000` (Setup: `README.md`).

## Struktur (verbindlich)

| Schicht | Wo | Regel |
|---|---|---|
| Einstieg | `app.py` | Nur `.env` laden, Router einhängen. Keine Endpunkte, keine Logik. |
| HTTP | `routes/*.py` | Eine Datei je API-Bereich. Nur JSON rein und raus, keine Fachlogik, kein HTML. |
| Agent und Buchung | `cases/*.py` | Ein Modul je Thema (Tabelle in `ARCHITECTURE.md`). Alles ist als `cases.X` erreichbar. Querverweise zwischen Modulen am Dateiende importieren, oben nur aus `config`, `state`, `tool_schema`. Keine Datei über ~500 Zeilen wachsen lassen, sonst teilen. |
| Fachlogik | `trips.py`, `rules.py`, `sixt.py`, `sources.py`, `engine.py`, `memory.py` | Ohne HTTP. Ob eine Buchung zur Richtlinie passt, entscheidet nur `trips.check`. |
| Daten | `static/api.js` | Alle `fetch`-Aufrufe und Domänenlogik, kein DOM. |
| UI | `static/app.js`, `static/styles.css`, `static/index.html` | Rendern, Aussehen, Struktur. Kein `fetch` in `app.js`, kein Inline-Style. Die UI ist austauschbar, ohne Backend anzufassen. |
| Mock | `demo/*.json` | Jede Quelle hat einen Mock, damit die Demo ohne Netz und ohne Tokens läuft. |

Neues Feature: Endpunkt in `routes/<bereich>.py`, Logik im passenden `cases/`-Modul, Funktion in `api.js`, Darstellung in `app.js`/`styles.css`, Vertrag in `docs/API.md`, neue Datei in `ARCHITECTURE.md` eintragen.

## Unser Flow: Quelle, Gedächtnis, Agent, Oberfläche

Das ist das Denkmodell für alles, was wir bauen (der „Harness“). Jede neue Funktion sollte sich einer der vier Stufen zuordnen lassen.

```
Quellen              Gedächtnis                      Agent                   Oberflächen
Kalender ──┐                                                                 Web-App (Hauptbühne)
Slack ─────┼──> Signale ──> Fakten je Reise,  ──> Cases, Tools, ────────>  Slack-DM (Reisende)
E-Mail ────┘    (roh)       Person, Firma         Richtlinien-Check          Slack-Freigabe (Chef)
                            mit Quelle + Zitat    (trips.check)
```

| Stufe | Aufgabe | Heute gebaut | Geplant |
|---|---|---|---|
| **Quelle** | Liefert rohe Signale über anstehende Reisen | `sources.py`: Kalender (Änderungen als Signale), Gmail (`history.list`, Body erst auf Nachfrage), Demo-Signale (`demo/signals.json`), `POST /api/signals` | Slack-Bot (Socket Mode), Microsoft 365 |
| **Gedächtnis** | Hält Wissen mit Herkunft: pro Reise (Mitfahrer, Gepäck, Kunde), pro Person (Vorlieben, persönliche Regeln), pro Firma (Richtlinie) | Firmen- und Personenregeln (`rules.py`, `demo/company.json`), Zustand der Cases, `memory.py` (Signale, Fakten mit Quelle und Zitat, Updates je Fahrt) | Panel „Was weiß der Agent?“ aus `detail.facts` |
| **Agent** | Macht aus Signalen und Gedächtnis einen fertigen Buchungsvorschlag und hält ihn aktuell | `cases/` (LLM mit Tools, kein Regel-Agent), `trips.check`, `sixt.py`, `engine.py` (Triage, Zuordnung, Vorschlag aus neuen Fakten) | |
| **Oberfläche** | Zeigt die Buchung und holt Entscheidungen ein | Web-App: Lena (Fahrten, Chat, Buchung), Markus (Freigaben, Firmenregeln) | Slack-DM für proaktive Meldungen, Freigabe-Buttons in Slack |

Regeln dazu:
- **Quellen kennen den Agenten nicht.** Jede Quelle liefert nur Signale in einem gemeinsamen Format an einen Eingang (`engine.sink`, von außen `POST /api/signals` mit `{ source, text, author, title, ts, link }`). Eine neue Quelle braucht dann keinen Umbau am Agenten.
- **Das Gedächtnis speichert Fakten, keine Chatlogs.** Jeder Fakt hat Quelle und Zitat, ist sichtbar und löschbar. Gelesen wird nur, wo der Bot eingeladen ist.
- **Das Modell extrahiert, der Code entscheidet.** Das LLM macht aus Text Fakten und formuliert Antworten. Ob eine Buchung zur Richtlinie passt, entscheidet `trips.check`.
- **Jede Quelle hat einen Mock** (wie `MOCK_CALENDAR`, für Slack z. B. `demo/slack.json` mit Replay-Knopf), damit die Demo ohne Netz und ohne Tokens läuft.
- **Die Web-App bleibt die Hauptbühne.** Slack ist zusätzliche Quelle und zusätzliche Oberfläche, nicht der Hauptkanal (siehe „Warum Web-App statt Slack“).

Demo-Moment, auf den das hinausläuft: Lena schreibt in Slack „Thomas kommt mit, wir haben zwei Musterkoffer dabei“, und rechts in der Web-App wechselt die Buchung auf einen Kombi, mit dem Vermerk „Aus Slack“.

## Team und Zuständigkeiten

- Repo-Mitglieder: AlexPtrvs (Owner), codekob, danjer8, maximeg373-web
- Google-Kalender-Sync einrichten (OAuth-Client in der Google Cloud Console, `.env`): codekob
- E-Mail-Sync: Jakob, spätere Phase
- UI/UX und Buchungs-Chat (`static/*`, `cases/`, `demo/chat.json`): danjer8. Bitte dort nicht parallel umbauen, sondern kurz absprechen.

## Design-Regeln (verbindlich für jede UI-Änderung)

Richtung und Begründung stehen in `.impeccable/surfaces/static-index-html.md`. Kurzfassung:

- **Aufbau:** drei Spalten. Links die Fahrten (ein Case pro Auswärtstermin), in der Mitte der Chat, rechts dauerhaft die konkrete Buchung, an der gerade gearbeitet wird. Der Chef hat eine eigene Ansicht (`?role=markus`).
- **Leitidee:** Die Buchung ist schon da, bevor jemand fragt. Der Chat verändert sie sichtbar. Kein Suchformular, keine Angebotsliste als Startpunkt.
- **Welt: SIXT.** Fast schwarze Schale (`--black`), Orange (`--orange`, `#ff5f00`) nur für die eine verbindliche Aktion und für Live-Zustände, weiße Arbeitsflächen auf kühlem Hellgrau. Keine weiteren Akzentfarben. Grün und Rot nur für Status.
- **Schrift:** Fahrzeugnamen, Preise und Bereichstitel in schmalen fetten Versalien (`--display`, Helvetica Neue Condensed Black), alles andere in `--text`. Keine Webfonts aus dem Netz. Zahlen immer mit `font-variant-numeric: tabular-nums`.
- **Signatur-Fläche:** die dunkle Fahrzeugbühne mit Lichtkegel (`--stage`) hinter dem freigestellten Auto, wie die Fahrzeugkarten auf sixt.de. Nur für Fahrzeuge verwenden.
- **Signatur-Interaktion:** Ändert der Chat die Buchung, reagiert die rechte Spalte: Auto wechselt mit Bewegung, Preis zählt um, die geänderte Zeile leuchtet kurz, der Knopf wird frei.
- **Knopf „Jetzt buchen“:** immer unten rechts sichtbar. Grau mit Grund, solange Grundfragen offen sind (`booking.missing`). Nach dem Klick läuft die Freigabe sichtbar.
- **Formen:** Schalter und Chips als Pillen (`--pill`), Karten mit `--radius` (12px), feine Linien statt dicker Rahmen, keine farbigen Seitenstreifen, keine verschachtelten Karten.
- **Chat:** Agent ohne Sprechblase mit Orca-Zeichen, Nutzer als dunkle Blase rechts. Antworten kurz, dazu Widgets und Chips statt Textwände. Chips nur an der letzten Nachricht.
- **Bewegung:** Rückmeldung sofort beim Drücken (`:active`), federnd (`--spring`), unterbrechbar, nur `transform`, `opacity` und Filter. `prefers-reduced-motion` wird beachtet.
- **Ehrlichkeit:** Schätz- und Demo-Werte sind im Widget als solche benannt (E-Reichweite, Ladepunkte, Vollschutz-Preis, simulierte Reservierungsnummer).
- **Technik:** Tokens stehen oben in `styles.css` und werden nur ergänzt. Kein Inline-Style im Markup, kein `fetch` in `app.js`, Icons als Inline-SVG, keine Emojis, keine Pfeilzeichen im Text.
- **Prüfen:** nach jeder UI-Änderung Screenshot bei 1440x900 und 1280x720 (Beamer) ansehen, dann `impeccable detect static/`.

## Konventionen

- Keine langen Gedankenstriche (Em-Dash) und keine Pfeilzeichen in Code, Texten oder Folien.
- **App-Sprache Englisch** (Oberfläche, Agent-Texte, Prompts, Demo-Daten, SIXT mit `SIXT_LANGUAGE=en`). Eingaben versteht das Modell auf Deutsch und Englisch, es gibt keinen Regex-Rückfall. Code-Kommentare bleiben Deutsch. Texte kurz, mit Karten und Buttons statt Textwänden.
- **Alle UI/UX-Komponenten mit Impeccable** (https://github.com/pbakaus/impeccable, im Projekt installiert unter `.claude/skills/impeccable`, Hook in `.claude/settings.json`). Produktkontext steht in `PRODUCT.md`. Vor UI-Arbeit `/impeccable` nutzen (z. B. `critique`, `polish`, `audit`), Slop-Check mit `npx impeccable detect static/`.
- UI-Änderungen immer mit Playwright öffnen, Screenshot prüfen.
- Simpel vor vollständig: Was nicht in der Demo vorkommt, wird nicht gebaut.
- **Git:** Repo `github.com/AlexPtrvs/hackatum26-sixt` (privat). Es wird immer direkt auf `main` committet und gepusht, keine Feature-Branches, keine PRs. Vor dem Push `git pull --rebase`, damit parallele Pushes im Team nicht kollidieren. Niemals `.env` committen.
- **Move fast, break things:** Vor jeder Arbeit `git pull --rebase`, nach jeder abgeschlossenen Änderung sofort committen und pushen, kleine Commits statt großer Pakete. Das Team soll jederzeit den aktuellen Stand haben. Bei Rebase-Konflikten die Änderungen der anderen respektieren und zusammenführen, nie mit `--force` überschreiben.
