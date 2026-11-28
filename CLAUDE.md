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

## Aktueller Stand (28.11.)

Neuer Kern-Flow (ersetzt Teile der Story unten, Details folgen in `PLAN.md`): Chef hinterlegt Firmenregeln, Mitarbeiter verbindet Kalender (später auch E-Mail), Agent legt anstehende Termine in eine Inbox, Klick auf einen Termin öffnet einen Chat mit fertigem Autovorschlag, „Buchung abschließen“ geht zur Freigabe an den Chef.

**UI-Konzept (Team-Abstimmung, `docs/idee-transkript.md`):** zwei Hauptbereiche. Links/oben die **Übersicht aller anstehenden Termine bzw. Fahrten**, daneben das **Haupt-Chat-Fenster (agentisch)**, über das gebucht wird. Im Chat gibt man Kontext zur Buchung und bekommt immer das neueste Angebot, dann „Angebot annehmen“ und Freigabe durch den Chef. Company Guidelines sind firmenweiter Kontext für den Agenten und in ca. 90 % der Fälle reine Budgetregeln (z. B. max. 100 €/Tag, keine Premium-/Luxusklasse, ggf. keine E-Autos).

Gebaut: **Workspace mit Inbox links und Haupt-Chat rechts.** Inbox listet alle Termine, Auswärtstermine bekommen automatisch ein echtes SIXT-Angebot (im Budget markiert). Klick öffnet im Chat Agenten-Nachricht, Angebotskarte (Bild, Station, Zeiten, Öffnungszeiten, Preis, Kostenstelle), Alternativen und „Angebot annehmen“ (Freigabe ist noch Mock). Das Chat-Eingabefeld ist vorbereitet, der LLM-Agent fehlt noch. Logo: `static/orca.svg` (Team Orca).
Davor: **Kalender-MVP** (`app.py`, `static/index.html`). Google OAuth (nur `calendar.readonly`), Termine der nächsten 12 Wochen aus dem Primärkalender, Filter „Mit Ort“ und „Online“. Tokens nur im Speicher. Setup und Start: siehe `README.md`.
Start: `uv run --with-requirements requirements.txt uvicorn app:app --reload --port 8000`

### Unser Flow: Quelle, Gedächtnis, Agent, Oberfläche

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
| **Agent** | Macht aus Signalen und Gedächtnis einen fertigen Buchungsvorschlag und hält ihn aktuell | `cases.py` (LLM mit Tools, Regel-Agent als Plan B), `trips.check`, `sixt.py`, `engine.py` (Triage, Zuordnung, Vorschlag aus neuen Fakten) | |
| **Oberfläche** | Zeigt die Buchung und holt Entscheidungen ein | Web-App: Lena (Fahrten, Chat, Buchung), Markus (Freigaben, Firmenregeln) | Slack-DM für proaktive Meldungen, Freigabe-Buttons in Slack |

Regeln dazu:
- **Quellen kennen den Agenten nicht.** Jede Quelle liefert nur Signale in einem gemeinsamen Format an einen Eingang (`engine.sink`, von außen `POST /api/signals` mit `{ source, text, author, title, ts, link }`). Eine neue Quelle braucht dann keinen Umbau am Agenten.
- **Das Gedächtnis speichert Fakten, keine Chatlogs.** Jeder Fakt hat Quelle und Zitat, ist sichtbar und löschbar. Gelesen wird nur, wo der Bot eingeladen ist.
- **Das Modell extrahiert, der Code entscheidet.** Das LLM macht aus Text Fakten und formuliert Antworten. Ob eine Buchung zur Richtlinie passt, entscheidet `trips.check`.
- **Jede Quelle hat einen Mock** (wie `MOCK_CALENDAR`, für Slack z. B. `demo/slack.json` mit Replay-Knopf), damit die Demo ohne Netz und ohne Tokens läuft.
- **Die Web-App bleibt die Hauptbühne.** Slack ist zusätzliche Quelle und zusätzliche Oberfläche, nicht der Hauptkanal (siehe „Warum Web-App statt Slack“).

Demo-Moment, auf den das hinausläuft: Lena schreibt in Slack „Thomas kommt mit, wir haben zwei Musterkoffer dabei“, und rechts in der Web-App wechselt die Buchung auf einen Kombi, mit dem Vermerk „Aus Slack“.

### Team und Zuständigkeiten

- Repo-Mitglieder: AlexPtrvs (Owner), codekob, danjer8, maximeg373-web
- Google-Kalender-Sync einrichten (OAuth-Client in der Google Cloud Console, `.env`): codekob
- E-Mail-Sync: Jakob, spätere Phase
- UI/UX und Buchungs-Chat (`static/*`, `cases.py`, `demo/chat.json`): danjer8. Bitte dort nicht parallel umbauen, sondern kurz absprechen.

### Struktur: UI ist austauschbar

Strikte Trennung in drei Schichten. Die UI kann komplett neu gestaltet werden (z. B. aus Claude Design), ohne Backend oder Datenlogik anzufassen.

| Datei | Schicht | Regel |
|---|---|---|
| `app.py` | Backend | Liefert nur JSON und Redirects, kein HTML-Rendering. Kennt die UI nicht. |
| `trips.py` | Fachlogik | Braucht der Termin ein Auto, Abholort und -zeit, Öffnungszeiten, Richtlinien-Check. Reine Funktionen, Self-Check mit `python3 trips.py`. |
| `cases.py` | Buchungs-Chats (Daniel) | Ein Case pro Auswärtstermin: Vorschlag, Agent (SIXT-Gateway mit `LLM_GW_API_KEY`, sonst Regel-Agent als Plan B), Widgets, Chips, Checkout, Freigabe. Gleicher-Tag-Termine werden verknüpft (`linked`). Baut auf `sixt.call` und `trips.*`. |
| `sixt.py` | MCP-Client | `call(tool, args)`, `find_branch`, `offers`. Self-Check mit `uv run --with httpx python sixt.py`. |
| `demo/company.json` | Mock | Firma, Mitarbeiterin, Kostenstelle, Approver, Guidelines (max. 100 €/Tag). |
| `static/api.js` | Datenschicht | Alle `fetch`-Aufrufe und Domänenlogik (z. B. `eventKind`). Kein DOM. |
| `static/app.js` | UI-Logik | Rendert, was `api.js` liefert. Keine `fetch`-Aufrufe. |
| `static/styles.css` | Aussehen | Design-Tokens (`:root`) oben, Komponenten darunter. Kein Inline-Style im HTML. |
| `static/index.html` | Markup | Nur Struktur und IDs, die `app.js` anspricht. |

**API-Vertrag** (darauf baut jede UI):
- `GET /api/events`: `401` = nicht verbunden, sonst `{ "source": "google" | "demo", "events": [{ id, title, start, end, all_day, location, online, attendees, link, trip: { kind: trip|flight|local|online|none|part, needs_car, reason } }] }` (Termine der nächsten 12 Wochen, sortiert). Ohne Ort-Feld kommt der Ort aus dem Titel („Dienstreise Paris“, `location_from: "title"`), Termine innerhalb einer ganztägigen Dienstreise in derselben Stadt sind `part` (`part_of`), die Reise ist dann die Fahrt. Mit Hinflug am ersten Tag wird am Zielflughafen abgeholt und vor dem Rückflug zurückgegeben (`trips.annotate`, `trips.flight_route`).
- `GET /api/events/{id}/offer`: nur für `needs_car`-Termine. `{ station: {id, title, type, hours}, pickup, return, note, suggestion, alternatives, guidelines, employee }`, Angebote je `{ id, acriss, title, subtitle, image, price_day, price_total, currency, electric, passengers, bags, transmission, compliant, reason }`. Echte SIXT-Daten über MCP, 10 min gecacht. `502` mit Klartext, wenn SIXT ablehnt.
- **Cases (Buchungs-Chats):**
  - `GET /api/cases`: `{ source, events, employee, company, cases: [summary] }`, summary.status `preparing | open | pending | approved | declined | linked | error`. Baut Vorschläge im Hintergrund, also pollen bis nicht mehr `preparing`.
  - `GET /api/cases/{id}`: Case mit `booking`, `messages` (je `{role, text, widgets, chips}`), `approval`.
  - `POST /api/cases/{id}/messages`: `{ text }` (Chat) oder `{ action: {type, ...}, label }` (Chip/Widget, z. B. `select_offer`, `checkout`). Antwort: aktualisierter Case.
  - `POST /api/cases/{id}/retry`, `GET /api/approvals`, `POST /api/approvals/{id}` mit `{ decision: approve|decline|counter, comment }` (`counter`: siehe Gegenvorschlag), `POST /api/demo/reset`.
  - Rolle per URL: `?role=markus` (Freigeber), `?role=sixt` (Nachfrage-Vorschau aus Sicht von SIXT), sonst Lena.
- **Nachfrage-Vorschau (SIXT, `cases.demand`):** `GET /api/demand?days=28` (7 bis 28): `{ today, days: [Datum], company, totals: { trips, detected, pending, reserved, value, lead_days, real, simulated, companies, simulated_companies }, stations: [{ title, type, trips, detected, pending, reserved, value }], hotspots: [{ station, day, trips, detected, pending, reserved, value }], trips: [{ id, company, station, station_type, pickup, return, days, car_class, car, state, value, lead_days, simulated }] }`.
  - `state`: `detected` (erkannt, noch nicht gebucht: Case `preparing`, `open`, `declined`, `error`), `pending` (gebucht, Freigabe offen), `reserved` (`approved`). `lead_days` = Tage von heute bis zur Abholung, `totals.lead_days` der Schnitt der noch nicht gebuchten Fahrten. Eine Fahrt zählt am Abholtag ihrer Station. `linked` und `draft` zählen nicht.
  - Echt sind nur die Fahrten von `company` (live aus `cases.CASES`, `simulated: false`). Weitere Firmenkunden sind simuliert (`simulated: true`, `cases._sim_demand`: fester Seed, relativ zu heute, 10 erfundene Firmen an fünf echten Stationen der Region). `hotspots` (höchstens 3) sind aus denselben Fahrten abgeleitet, ohne Bestandsdaten von SIXT.
  - An SIXT gehen nur Firma, Station, Zeitraum, Fahrzeugklasse, Zustand und Wert. Keine Namen von Personen, keine Termintitel, keine Kostenstellen.
  - UI: dritte Rolle „SIXT“ im Umschalter. Kernaussage oben, je Station eine Spur mit einer Marke pro Fahrt (Umriss: erkannt, grau: Freigabe offen, schwarz: reserviert, orange umrandet: echt und live), rechts die Fahrten hinter einem Tag. Lädt alle 2 Sekunden und zeichnet nur bei Änderung neu.
- **Fragen pro Fahrt** (`cases._trip_questions`): Einmaliges (Führerschein, Zahlung, Kostenstelle, Regeln) steht im Profil und wird nie gefragt. Pro Fahrt gefragt wird nur, was Termin und Regeln nicht liefern: Mitfahrer und Gepäck (`passengers`, passt das Auto an), Projekt oder Kunde (`project`, aus dem Termintitel erkannt, sonst Frage), Begründung bei Regelverstoß (`reason`, geht an den Chef). Offene Fragen sperren „Jetzt buchen“. Antwort per Chip oder Freitext (`_typed_answer`).
- **Entscheidungs-Stapel „Drei Entscheidungen“** (`cases.decisions`, `cases.checkout_all`): alle offenen Grundfragen (`c["questions"]`: Zeit, zweiter Termin, Fragen pro Fahrt) quer über die Fahrten, je eine Karte mit einem Tipp. Der Stapel liest nur, beantwortet wird über `POST /api/cases/{id}/messages` mit `{ action, label }`, darum steht jede Entscheidung im Chat der Fahrt.
  - `GET /api/decisions`: `{ decisions: [{ case_id, title, start, all_day, location, car, image, price_total, key, label, text, advice, question, options: [{ label, action, chat }], recommended }], trips, total, ready: { count, total, cases: [summary] }, preparing }`. Reihenfolge der Termine, nur Fahrten mit `status: "open"` und Angebot. `text` ist die Lage in einem Satz, `advice` Orcas Empfehlung als Satz (oder leer), `question` der Fragetext aus dem Chat, `recommended` der Index der empfohlenen Antwort (die erste, die wirklich entscheidet). `options[].chat: true` heißt: die Antwort öffnet nur eine Auswahl im Chat (Aktion `show`). `trips` und `total`: so viele Fahrten sind danach buchbar und das kosten sie zusammen. `ready`: was jetzt schon buchbar ist.
  - `POST /api/checkout-all`: bucht alle Fahrten mit `can_checkout` im Status `open` über `cases.checkout`. `{ booked: [summary], count, total }`.
  - UI: Eintrag ganz oben in der Schiene („11 offen, Entscheidungen“), öffnet den Stapel in der Mitte anstelle des Chats (`#stapel`). Beim Start steht der Stapel dort, solange Entscheidungen offen sind und die Adresse keine Fahrt nennt. Rechts steht die Buchung der Fahrt der aktuellen Karte. Enter nimmt die Empfehlung, 1 bis 9 wählen direkt, Pfeiltasten wechseln. Nach der letzten Karte: Summe und „Alle buchen“ (Orange). Geklärte Fahrten tragen in der Schiene „Fertig“.
- **Ordnung Chef und Einstellungen (28.11., verbindlich):** Die Chef-Ansicht ist eine Arbeitsliste: was auf eine Entscheidung wartet (Freigeben in Orange, Ablehnen, Gegenvorschlag), dann „Entschieden“. Alles Stehende liegt bei den Firmenregeln in den Einstellungen, für „Ganze Firma“ in dieser Reihenfolge: **Regeln** (Liste und Hinzufügen in einer Karte, Budget mit Limit-Spiegel), **Schutz-Standard**, **Vollmacht**. Jeder Abschnitt hat denselben Kopf (`secHead`: Bereichstitel links, Stand rechts) über genau einer Karte, die Fußnote ist die letzte Zeile der Karte. In den Einstellungen gibt es keine orange Fläche (gewählt ist schwarz).
  - **Deine Vorgaben** (`#standing`, `paintStanding`): Zeile im Kopf der Chef-Ansicht mit drei Pillen und aktuellem Wert: Budget („100 € pro Tag“, aus `approvals.guidelines`), Schutz (Name des Standards aus `GET /api/protection`, dazu leise „3 Fahrten ohne Schutz“ bei `uncovered > 0`), Vollmacht („aus“ oder „38,78 € von 1.000 €“). Ein Klick springt an die Stelle bei den Firmenregeln (`JUMP`, `jump`): scrollt dorthin, tönt sie kurz, setzt den Fokus. Unter 800px Höhe (Beamer) stehen die Pillen rechts neben Titel und Einleitungssatz.
  - **Wege** (`viewUrl`, `go`, `showSettings`, `leaveSettings`, `popstate`): Adresse `?role=markus`, `?settings=connectors|habits|rules`, dazu `&at=budget|protect|mandate`. Klicks legen einen Eintrag im Verlauf an, die Zurück-Taste des Browsers funktioniert. Die Rolle bleibt in den Einstellungen im Umschalter markiert (leiser, `.is-away`), der Rückweg („Zurück zu den Freigaben“ oben in der Navigation, Escape, Zahnrad, Klick auf die Rolle) führt in ihre Ansicht. Die Chef-Ansicht steht danach, wo sie war (Scrollposition, begonnener Ablehnungsgrund). Das Zahnrad öffnet für den Chef die Firmenregeln, sonst die Konnektoren.
  - **Meine Gewohnheiten** (`?settings=habits`, `renderHabits`, `refreshHabits`): der Ort für „Wie immer“. Liste aus `GET /api/preferences` mit Herkunft (Fahrt und Zeitpunkt), Wirkung (Autowahl, Abholzeit oder Hinweis) und Kreuz zum Vergessen (`DELETE /api/preferences/{id}`), leer mit einem Satz, wie man Orca etwas beibringt. Navigation der Einstellungen: „Für mich“ (Konnektoren, Meine Gewohnheiten), „Für die Firma“ (Firmenregeln).
- **Einstellungen** (Zahnrad oben rechts) mit Seitennavigation: **Konnektoren** (`?settings=connectors`), **Meine Gewohnheiten** (`?settings=habits`) und **Firmenregeln** (`?settings=rules`). Konnektoren: Kacheln mit echten Anbieter-Logos (`static/logos/`, Herkunft in `QUELLEN.md`) für Google Kalender, Gmail, SIXT (verbunden), Slack und Microsoft 365 (bald). `GET /api/connectors`, `POST /api/connectors/{id}/disconnect`. Welches Sprachmodell arbeitet, steht nur für die Entwicklung in `GET /api/llm` (`mode: claude | paused | gateway | mock | none`, `model`, `until`, nie ein Schlüsselwert), nicht als Kachel bei den Konnektoren. „Gmail verbinden“ holt per OAuth zusätzlich `gmail.readonly` (gleiche Session, `include_granted_scopes`), der Token liegt in `SESSIONS[sid]` für den E-Mail-Sync. Dafür in der Google Cloud Console die Gmail API aktivieren und den Scope im Zustimmungsbildschirm eintragen.
- **Fahrten-Liste:** alle Kacheln gleich hoch (122 px, schmal 68 px), Papierkorb pro Eintrag mit Rückfrage (`DELETE /api/cases/{id}`, `cases.dismiss`): Kalender bleibt unverändert, gelöschte Termine kommen nicht wieder (`DISMISSED`), eine echte Testreservierung wird storniert.
- **Spracheingabe im Chat:** Mikrofon im Eingabefeld, Web Speech API des Browsers (`de-DE`, Chrome und Safari). Halten und sprechen oder einmal klicken, Text erscheint live, Senden mit Enter. Ohne Browser-Unterstützung ist der Knopf ausgeblendet.
- **Entwicklung:** Live-Reload (`GET /api/dev/version`, die Seite lädt neu, sobald sich etwas in `static/` ändert, nicht während getippt wird) und `Cache-Control: no-cache` für die Oberfläche. Google-Sessions liegen in `.sessions.json` (gitignored) und überleben Server-Neustarts. **Vor der Demo `ORCA_LIVE_RELOAD=0` in die `.env`.**
- **Ausgebaut (28.11.):** Entscheidungs-Stapel in der Schiene (Experiment, Backend bleibt), Bereich „Wie immer“ unten in der Schiene, große Überschrift über der E-Auto-Karte.
- **Ad-hoc-Buchung:** Knopf „Buchung erstellen“ in der Schiene, `POST /api/cases/new` legt einen Case mit `status: "draft"` an. Der Chat sammelt Ziel, Tag und Uhrzeit (`adhoc_chat`: mit Claude ein echtes Gespräch über `_adhoc_talk`, siehe „LLM-first“ unten, sonst Regel-Parser für „Donnerstag 10 Uhr bei Bosch in Stuttgart, zu zweit“). Danach entsteht ein Termin, und der normale Ablauf startet (`_build`). Ad-hoc-Fahrten stehen oben in der Liste.
- **Firmenregeln (Chef, `rules.py`):** Regeln gelten für `company` oder eine Person aus `demo/company.json` (`team`), persönliche Regeln gehen vor. Arten: `max_price_per_day` (Zahl), `electric` (`allow|forbid|only`), `exclude_group` (`SUV|CONVERTIBLE|COUPE|VAN|STATION_WAGON|SEDAN`), `note` (Hinweis, nicht automatisch geprüft). Geprüft wird nur im Code (`trips.check`), `cases.G` ist ein lebendes Dict und wird bei Änderungen in place aktualisiert. Danach prüft `cases.recheck` offene Fahrten neu und schreibt bei geändertem Status eine Agenten-Nachricht in den Chat.
  - `GET /api/rules`, `POST /api/rules` mit `{scope, kind, value}` oder `{scope, text}` (Satz in eigenen Worten), `POST /api/rules/pdf?scope=..&name=..` (PDF als Rohdaten, `pypdf`), `DELETE /api/rules/{id}`.
  - Text und PDF: mit `LLM_GW_API_KEY` über den SIXT-Gateway, sonst Regel-Parser (Budget, E-Auto, Fahrzeuggruppen, Rest als Hinweis). Demo-PDF: `demo/reiserichtlinie.pdf`.
  - UI: in den Einstellungen (Zahnrad, `?settings=rules`), nicht mehr in der Chef-Ansicht. Die Chef-Rolle zeigt nur Freigaben. Links Firma und Team, rechts die Abschnitte: Regeln (Liste, darunter Hinzufügen per Budget, häufigen Regeln als Chips, Satz oder PDF), für eine Person danach „Gilt insgesamt“, für die ganze Firma danach Schutz-Standard und Vollmacht.
- **Abholort-Logik:** Flug am selben Tag vor dem Termin: Flughafen-Station am Zielort. Sonst Station am Firmenstandort (`home_branch_query`). Der MCP findet Stationen nur über Stadtnamen, nicht über Adressen.
- **Demo-Modus:** `MOCK_CALENDAR=1` in `.env` liefert `demo/calendar.json` (Termine relativ zu heute, mit echten Adressen) über denselben Vertrag. So können Inbox und Autovorschlag gebaut werden, bevor der Google-Sync steht.
- `GET /auth/google`: startet den Google-Login, kommt auf `/` zurück, bei Fehler `/?error=<code>` (`setup` = Credentials fehlen)
- `POST /auth/logout`

Neue Features: Endpunkt in `app.py`, Funktion in `api.js`, Darstellung in `app.js`/`styles.css`. Vertrag hier aktuell halten.

**Ergänzungen zu den Buchungs-Chats:**
- `booking` enthält `offer`, `station`, `pickup`, `return`, `days`, `protection_info`, `price_day`, `price_total`, `cost_center`, `check { compliant, reason, notes }`, `missing [{ key, label }]` (offene Grundfragen, solange vorhanden ist der Buchen-Knopf grau), `can_checkout` und `changed` (zuletzt geänderte Felder, für die Hervorhebung rechts).
- **Ordnung im Arbeitsplatz der Reisenden (28.11., verbindlich):** Liste = Überblick und Status, Chat = Gespräch und Entscheidungen, rechte Spalte = die Buchung, wie sie gerade gilt. Dazu im Vertrag:
  - `booking.assumed [{ key, label }]`: weiche Fragen (Mitfahrer, Projekt) als Annahmen. Sie sperren den Knopf nicht und stehen rechts leise neben den offenen Punkten. `booking.self_approve`: mit Vollmacht reserviert Orca diese Buchung selbst (gleiche Bedingung wie in `checkout`), der Satz unter dem Knopf sagt das.
  - Reihenfolge der Fragen (`_finish`): erst, was den Knopf sperrt, dann die Annahmen. Der Chat fragt also immer das, was rechts als offener Punkt steht. Grundfragen und Durchmieten-Chips hängen nur an Antworten offener Fahrten (`open`, `declined`), nie an gebuchten oder reservierten. Im Chef-Brief stehen die Begründungen zum Antippen, dort gibt es keine zweite Frage. `set_note` und das Modell-Tool `note_for_approver` rechnen die Fragen neu (der Knopf wird frei).
  - `GET /api/cases/{id}/activity` liefert `steps` auch, solange die Fahrt `preparing` ist (`_build` schreibt Station, Strecke, Angebote, Regeln). UI: `watchBuild`, das Gespräch von "Buchung erstellen" bleibt dabei stehen.
  - Alternative im Budget (`_alt_in_budget`): Chef-Karte (`approval.alternative`), Chef-Brief und Regelhinweis nennen nur ein Auto, das den erkennbaren Bedarf erfüllt (Antworten zur Fahrt, Vorlieben, Begründung), sonst keins.
  - Liste: Statusfolge "Vorschlag wird gebaut", "Eine Frage offen", "Bereit zum Buchen", "Freigabe läuft", "Reserviert", "Zurück, Beleg im Chat" (`summary.done`, kein "Abgerechnet": der Beleg ist keine Rechnung). Verknüpfte Termine (`linked`) haben keinen eigenen Eintrag, ihr Ort steht in der Ortszeile der Fahrt.
- Aktionen in `POST /api/cases/{id}/messages`: `select_offer`, `set_times`, `set_station`, `set_return`, `set_protection`, `set_mileage`, `set_extra`, `show`, `answer`, `say` (Antwortvorschlag des Modells, läuft wie eine getippte Nachricht), `apply_replan`, `checkout`, dazu `pref_once { id }` (Wie immer), `counter_keep` und `counter_take { offer_id, title, surcharge_day, verdict, reason }` (Schalter-Check), `ask { key }` (Klick auf eine Annahme rechts: die Frage steht mit ihren Antwortknöpfen im Chat; von selbst stellt Orca jede Annahme-Frage höchstens einmal je Fahrt, `case.soft_asked`, und nie direkt nach einer harten Frage oder einer Begründung).
- Kilometerpakete, Schutzpakete und Extras sind echt: sie kommen aus einem unverbindlichen Entwurf bei SIXT (`CreateBooking`, wird nie bestätigt) und stehen in `booking.options { mileage, protection, extras, real }`. Gewählt: `booking.mileage_info`, `booking.protection_info`, `booking.extras_info`. `booking.trip_km` ist die geschätzte Strecke der ganzen Fahrt, auf 10 km gerundet (`cases._trip_km`, weitere Ziele aus `_trip_more`), `booking.trip_round` sagt, ob das ein einfaches Hin und Zurück ist (rechts „Hin und zurück rund 160 km“, sonst „Ganze Fahrt“). Die Karte im Chat zeigt bei mehreren Zielen dieselbe Zahl (`map.total_km`), bei einem Ziel die einfache Strecke (`map.km`). Liegt die Strecke beim ersten Vorschlag über den Inklusiv-Kilometern, wählt `_fit_mileage` gleich das günstigste Paket ohne Nachzahlung.
- `GET /api/cases/{id}/activity`: Live-Protokoll des laufenden Chat-Zugs, `{ busy, steps: [Text], text, writing, voices }`. Die UI fragt es ab, solange eine Nachricht läuft (etwa alle 120 ms).
  - `text`: die Antwort, soweit Claude sie schon geschrieben hat (Streaming, `cases._agent_claude` schreibt jeden Schnipsel in `c["say"]`), `writing`: es schreibt gerade. Text aus mehreren Tool-Runden läuft zu einer Antwort zusammen (`_join`), die fertige Nachricht beginnt mit dem Live-Text. Die UI zeigt ihn als wachsende Nachricht an ihrem endgültigen Platz (`renderSay`), die fertige Nachricht übernimmt ihn ohne zweite Animation (`reveal(node, shown)`).
  - `voices { Nachricht-ID: Text bisher }`: Nachrichten, deren Text das Modell nachträglich schreibt (`cases._voice`). Solche Nachrichten kommen mit `{ text: "", draft: Vorlage des Codes, writing: true }`, am Ende steht der Text in `text` und `writing` ist weg. UI: `watchWriting`, der unsichtbare Entwurf (`.msg-ghost`) hält den Platz frei.
- **LLM-first (`cases.py`, Abschnitt am Dateiende). Jeder Modellweg hat Zeitlimit und die Code-Vorlage als Rückfall, ohne Schlüssel und mit `MOCK_LLM=1` läuft alles wie vorher:**
  - **Eröffnung (`_think_intro`, `_open`):** Nach `_build` schaut Claude einmal auf Termin (Titel, Ort, Zeit, Teilnehmer, `event.description`, weitere Termine am Tag in `case.day`), Vorlieben, Regeln und Vorschlag, darf ihn mit `find_cars`, `select_car`, `change_trip`, `set_mileage` anpassen und schreibt die erste Nachricht (`message.by = "model"`). Läuft im Pool `_minds`, solange die Fahrt `preparing` zeigt, Limit `ORCA_INTRO_LIMIT` (15 s). Der Code behält das letzte Wort: Beträge, Uhrzeiten und Wochentage im Text müssen in den Fakten stehen (`_grounded`), ein konformer Vorschlag darf nicht unkonform werden, sonst wird alles zurückgestellt und die Vorlage gilt.
  - **Cache `.llm_cache.json`** (nicht im Repo): Schlüssel aus allem, was das Modell sieht (Termin, Vorschlag, Regeln, Vorlieben, Aufgabe, Modell). Ein Neustart spielt die gemerkten Tool-Aufrufe erneut ab und kostet keinen Modellaufruf. Auch verworfene Ergebnisse sind gemerkt. Zähler in `GET /api/llm` unter `modell_seit_start`.
  - **Antworten auf Klicks (`_voice`):** `POST /api/cases/{id}/messages` mit `{ action, label, voice: true }` (nur der Chat schickt `voice`). Die Aktion wirkt sofort und kommt so schnell zurück wie bisher, den Text schreibt Claude danach (ohne Nachdenken, erstes Wort nach rund einer Sekunde, Limit `ORCA_VOICE_LIMIT` 6 s). Vom Modell kommen Aktionen, die die Buchung ändern (`cases.VOICED`). Reine Anzeigen (`show`) und Quittungen („Passt so“, Projekt, Begründung) behalten die Vorlage.
  - **Proaktive Meldungen** (Flugausfall, Durchmieten, Regeländerung: höchstens drei Fahrten je Änderung) laufen über dasselbe `_voice`, mit den Fakten aus der Vorlage.
  - **Freitext gehört dem Modell:** `_typed_answer` greift nur ohne Modell oder wenn es gerade ausgefallen ist. Neue Tools: `trip_details { people, luggage, project }` (Mitfahrende, Gepäck, Projekt aus einem freien Satz) und `ask_open_question { key }` (hängt die Antwortknöpfe des Codes an die Nachricht des Modells). Im Code bleibt nur `_said_returned` („Auto ist zurück“ bei einer reservierten Fahrt: Zustandswechsel mit Beleg).
  - **Ad-hoc als Gespräch (`_adhoc_talk`):** Mit Claude führt das Modell das Gespräch von „Buchung erstellen“: striktes JSON-Schema mit den Feldern der Fahrt, den Wünschen (`car_wish`, `electric`) und einer eigenen Antwort (`reply`, live gestreamt über `activity.text`). Ein Wunsch steht in `case.wish` und wird beim Bauen mit echten Angeboten eingelöst (`_apply_wish`), das Urteil über die Regeln bleibt `trips.check`. Ohne Modell bleibt der Formular-Automat, ein Firmenname allein ist dort kein Terminzweck mehr.
- `POST /api/demo/flight-cancelled` (in der UI: Strg+Umschalt+F): Der Flug zur Flug-Fahrt fällt aus. Der Agent rechnet die Anfahrt ab Firmenstandort mit echten Angeboten und meldet sich von selbst im Chat (`summary.alert = true`), mit den Chips „Umplanung übernehmen“ und „Beim alten Plan bleiben“.
- **Quellen-Engine** (`sources.py`, `engine.py`, `memory.py`): Jede Quelle ist eine Klasse mit `poll()` (nur Neues) und `body(sig)` (voller Text erst auf Nachfrage). Signal: `{ id, source, ts, author, title, snippet, link, structured }`. Ein Poller-Thread gibt alles an `engine.sink`. Ablauf je Signal:
  1. Vorfilter im Code (Duplikate, Newsletter ohne Reisebezug).
  2. Triage mit kleinem Modell, **nur Kopfdaten** (Betreff, Absender, Anriss), mehrere Signale pro Aufruf.
  3. Zuordnung: Code wählt bis zu 5 Kandidaten (Flugnummer, Datum, Ort, Kunde), das Modell entscheidet mit vollem Text `trip_id | "new" | null`, `confidence` und Fakten (Schlüssel `passengers, bags, flight, hotel, pickup_hint, return_hint, project, note`, je mit Zitat). Exakte Flugnummer schlägt das Modell. JSON-LD aus Mails geht vor.
  4. Anhängen: ab 0,75 direkt, ab 0,45 Rückfrage „Gehört das zu dieser Fahrt?“, darunter „nicht zugeordnet“, `"new"` legt eine Fahrt an. Was Auto, Zeit oder Preis ändert, wird ein Vorschlag mit Chips (`level: action`), der Rest wird still übernommen (`level: info`).
  Ohne Modell (`MOCK_LLM=1`, kein Key) dieselbe Kette mit Regeln. Kalender: Der erste Abruf ist die Grundlinie, danach werden neue, verschobene und abgesagte Termine zu Signalen. Ein verschobener Termin baut den Vorschlag neu und behält Chat und Antworten.
  - `summary.updates = { unseen, action }` (Punkt in der Liste: orange „Neue Info, bitte prüfen“ bei `action`, neutral „Neue Info“ bei `unseen`), `summary.sources`. `detail.update_list`, `detail.facts`. Nachrichten aus der Engine haben `source { kind, label, author, quote, link, demo }`.
  - Aktionen: `signal_apply`, `signal_dismiss`, `signal_confirm` (je `{ update }`). Eine Aktion kann über `c["_chips"]` eigene Chips an die Antwort hängen.
  - `GET /api/signals` (Eingang mit Status `irrelevant | unassigned | assigned | error`), `POST /api/signals`, `POST /api/signals/{id}/assign { case_id }`, `POST /api/cases/{id}/seen`.
  - Demo: `GET/POST /api/demo/signals[?key=]`, in der UI **Strg+Umschalt+M** spielt das nächste Signal (Slack: Thomas kommt mit, LH-Flugänderung, Hotel Friedrichshafen, BMW-Agenda mit Projekt, Newsletter, Continental-Einladung ohne Termin).
- `GET /api/image?u=...`: liefert SIXT-Fahrzeugbilder gecacht aus (SIXT blockt manche Clients, und so hängt die Demo nicht am WLAN). Die Bild-URLs in Angeboten zeigen schon dorthin.
- **Echte Testreservierung:** Die Freigabe bucht über `CreateBooking` bis `ConfirmBooking` eine echte Test-Reservierung auf SIXT Stage, nur zum freigegebenen Preis (ist der Preis gestiegen, kommt `approval.price_changed` zurück und der Chef gibt neu frei). `approval.real` sagt, ob die Nummer echt ist; fällt SIXT aus, gibt es eine simulierte Nummer (`TEST-...`). Abschalten mit `SIXT_REAL_BOOKING=0`. Alle Testreservierungen stehen in `.reservations.json` (nicht im Repo): `GET /api/demo/reservations`, stornieren mit `POST /api/demo/reservations/cancel` oder `POST /api/demo/reset`. **Nach der Demo stornieren.**
- **Spielraum:** Ändert sich eine freigegebene Buchung um höchstens `ORCA_TOLERANCE` Euro (Standard 30) und bleibt im Budget, bleibt die Freigabe gültig: Orca bucht bei SIXT neu, storniert die alte Reservierung, und der Chef wird nur informiert (`detail.adjustments [{ at, text, delta }]`, `detail.tolerance`). Darüber braucht es eine neue Freigabe.
- **Schutz-Entscheid:** `GET /api/protection` liefert `{ trips, days, uncovered, current, options: [{ key, title, text, per_day, total }] }` aus den echten SIXT-Paketen der offenen Fahrten. `POST /api/protection { level: none | basic | smart | all }` setzt den Firmenstandard für offene und neue Fahrten.
- **UI dazu (`static/app.js`):** Ab `status: approved` wird die rechte Spalte zum Abholpass (`passHtml`: Zeit bis zur Abholung aus `booking.pickup` gegen die Uhr des Geräts, Station mit Route auf OpenStreetMap, Reservierungsnummer mit Herkunft aus `approval.real`, Preis, Kilometer, Rückgabe, Selbstbeteiligung, Änderungen im Spielraum). Beim Chef steht je Änderung eine Infozeile ohne Knopf an der entschiedenen Karte (`adjustLines`). Der Schutz-Standard ist ein Abschnitt der Firmenregeln der ganzen Firma (Einstellungen, zwischen Regeln und Vollmacht; `protectHtml`, `renderProtect`, Platz `PROTECT_SLOT` in `renderRulesMain`), die Pakete stehen als Zeilen untereinander, der gewählte Standard ist schwarz. Ohne Pakete (`loadProtection` liefert `null` oder keine Optionen) sagt der Abschnitt, wann er sich füllt. In der Chef-Ansicht steht nur der Stand in „Deine Vorgaben“.
- **Vollmacht (standardmäßig aus):** `GET /api/mandate`, `POST /api/mandate { on, per_trip, per_month }`. Ist sie an, reserviert Orca regelkonforme Fahrten bis zum Betrag pro Fahrt und Monat selbst (`approval.by = "orca"`), nur Ausnahmen gehen zum Chef.
  - Antwort: `{ on, per_trip, per_month, used, open, covered, covered_total, exceptions, over_trip, over_month, booked_by_orca, approver }`. `open`: anstehende Fahrten (Status `open` oder `declined`), `covered`: davon ohne Chef, in Reihenfolge der Termine bis der Rest des Monatsbetrags aufgebraucht ist. `exceptions`: über den Firmenregeln, `over_trip` und `over_month`: passen nicht in den Betrag. `used` zählt ab dem Start (keine Historie) und steht so in der Oberfläche.
  - UI: Karte „Vollmacht“ in den Einstellungen bei den Firmenregeln der ganzen Firma (`?settings=rules`, `mandateHtml`, `paintMandate`): Schalter „Orca darf im Rahmen selbst buchen“, die zwei Beträge (speichern beim Tippen, entprellt), die Wirkung als Satz mit Zahlen, Pegel „Vollmacht diesen Monat“. Sie steht dort, weil sie eine stehende Regel ist und keine Entscheidung zu einer Buchung. In der Chef-Ansicht zeigt die Pille „Vollmacht“ in der Zeile „Deine Vorgaben“ (`#standing`) den Stand und springt dorthin. Unter „Entschieden“ tragen solche Buchungen „Von Orca im Rahmen deiner Vollmacht gebucht“.
- **Gegenvorschlag (Chef):** Bei einer Anfrage über den Firmenregeln rechnet `cases.checkout` über `cases._counter` das Auto im Budget aus, das die erkennbaren Anforderungen erfüllt: Sitze und Koffer aus `c["trip_info"]`, aus gemerkten Vorlieben (`_need`) und aus der Begründung (`_note_needs`, etwa „wir sind zu siebt“), gewählt mit `_choose` aus den geladenen Angeboten (`_loaded`). Schutz, Kilometer und Extras der Anfrage sind eingerechnet.
  - `approval.counter { offer, price_total, saving, requested: { title, price_total }, needs: { seats, bags, automatic, from: [Quelle] } }` oder `null` (kein passendes Auto oder keine Ersparnis: dann gibt es keinen Knopf). `approval.alternative` nennt dann dasselbe Auto.
  - `POST /api/approvals/{id}` mit `{ decision: "counter", comment? }` (`cases.counter`): tauscht das Auto, rechnet neu (`_finish`), gibt über `cases.decide` frei und reserviert. Danach steht `approval.countered { from, from_total, to, saving, why }`, und die Reisende liest im Chat „Markus hat den X statt des Y freigegeben“ mit dem Grund. `400`, wenn das Auto bei SIXT nicht mehr frei ist.
  - UI: dritter Knopf auf der Freigabe-Karte (`counterButton`), als Linie unter „Freigeben“ und „Ablehnen“, nie orange: „Stattdessen X freigeben“, die Unterschiede zum gewünschten Auto in einer Zeile (Sitze, Koffer, Antrieb, Getriebe), rechts Preis und Ersparnis.
- **Einmal sagen reicht (Chef):** Nach einer Ablehnung mit Kommentar steht unter der entschiedenen Karte „Künftig gelten lassen?“ mit „Für alle“, „Nur für <Vorname>“, „Nur dieses Mal“ (`ruleAsk`). Die ersten beiden legen über `POST /api/rules { scope, text }` eine Regel aus dem Satz an (`api.ruleFromComment`, ergänzt ein fehlendes Satzende, weil der Regel-Parser kurze Zeilen ohne Satzende als Überschrift verwirft). Die Antwort von `POST /api/rules` trägt zusätzlich `understood` (wie viele Regeln der Satz ergab). Das Ergebnis steht ehrlich an der Karte: Regel angelegt (mit Regeltext), gilt schon, nur als Hinweis gespeichert (wird nicht geprüft) oder „Das kann ich noch nicht als prüfbare Regel anlegen“. Offene Fahrten prüft `cases.recheck` danach neu. Die Antwort je Ablehnung merkt sich der Browser (`localStorage`, Schlüssel `orca-rule-answers`).
- **Limit-Spiegel (Chef):** `GET /api/limit-preview?max=60&scope=company` (`cases.limit_preview`): was ein Tagesbudget an echten SIXT-Angeboten erlaubt, über die anstehenden Fahrten und nur aus bereits geladenen Angeboten (keine neuen großen Abfragen). `{ max, trips, keep, switch, none, top: { title, price_day } | null, today: dasselbe für das heutige Limit oder null, today_max, offers, complete, scope }`. `keep`: die Fahrt behält ihr Auto, `switch`: sie braucht ein anderes, `none`: kein passendes Auto, `top`: teuerstes erlaubtes Auto. `complete: false`: für manche Fahrten sind nur die günstigsten Angebote geladen. `400` außerhalb von 10 bis 2000.
  - UI: eine Zeile unter dem Budgetfeld der Firmenregeln (`askLimit`, `paintLimit`), rechnet beim Tippen neu (entprellt), mit Vergleich zum heutigen Limit. Fußnote: echte Preise vom SIXT-Testserver, keine Marktpreise.
- Strecke und Fahrzeit kommen aus der echten Straßenroute (OSRM auf OpenStreetMap-Daten, `cases.road`), die Karte im Chat nutzt OpenStreetMap-Kacheln über `GET /api/tile/{z}/{x}/{y}.png`. Fällt der Routendienst aus, gilt die Schätzung über die Luftlinie.
  - **Kartenbühne im Chat** (`mapSvg`, `mapPlace`, Element `orca-map` in `app.js`, Block „Kartenbühne im Chat“ in `styles.css`): `trip.map` und `ev.map` tragen `{ line, real, km, minutes, points [{ kind, label, lat, lon, time }], legs [{ line, real, km, minutes }], total_km, stops, places [{ name, lat, lon }] }`. Die Kacheln werden per SVG-Filter in den dunklen Ton der Bühne gelegt, ihre Ortsnamen überdeckt (`MAP.tone`). Stattdessen setzt die Karte höchstens acht eigene, leise Ortsnamen aus `demo/orte.json` (rund 350 größere Orte mit Koordinaten und Gewicht, einmalig über Nominatim aus OpenStreetMap geholt, `cases._map_places`). Regeln des Nutzers: Route in Orange (bewusste Ausnahme von der Ein-Orange-Regel), kein heller Rand, Pillen immer über oder unter dem Marker, Norden immer oben, ein weißer Punkt fährt die Strecke in Dauerschleife (nur die neueste Karte, pausiert außerhalb des Bilds und im Hintergrund-Tab, steht bei reduzierter Bewegung still).
- Widgets im Chat (`type`): `trip`, `offers`, `ev`, `stations`, `protection`, `mileage`, `extras`, `savings`, `returns`, `chain`, `brief`, `rules`, `policy`, `status`, `memory`, `receipt`, `compare`. Neues Widget: in `cases.py` erzeugen, Renderer im Objekt `W` in `app.js`.
  - `mileage` (Kilometer-Check): `{ options [{ id, title, included_km, price_total, extra_km, over_km, surcharge, cost }], selected, trip_km, verdict, best, saving, estimate }`. Nachzahlung = Überhang mal Kilometerpreis von SIXT, die Strecke ist geschätzt. Erscheint von selbst im Vorschlag, wenn die Strecke über den Inklusiv-Kilometern liegt.
  - `extras` (Extras zum Termin): `{ options, selected, days, featured [{ id, reason }] }`. `featured` kommt vom Modell (Tool `suggest_extras`) oder aus Regeln (`_featured_extras`). Schutzbausteine und Kündigungsoptionen sind keine Extras.
  - `savings` (Sparhebel, Aktion `show what=savings`, Modell-Tool `find_savings`): `{ verdict, base, car, station, levers [{ kind: station|car|time, title, sub, saving, action, label }], checked, fee }`. Jeder Hebel ist eine vorhandene Aktion, alle Preise echt, `fee` ist der Standortzuschlag aus `GetBookingSummary`.
  - `brief` (Chef-Brief, erscheint mit `policy`, Aktion `show what=brief`, Modell-Tool `approval_brief`): Vorschau der Anfrage mit Begründungen zum Antippen, Aktion `set_note { text }`.
  - Weiteres Ziel auf derselben Fahrt: Modell-Tool `add_stop { city }` bzw. „danach noch nach Zürich“ im Regel-Agenten, steht in `case.stops` und verlängert `booking.trip_km`.
  - `returns` (Rückgabe-Retter, `cases.tool_returns`): `{ verdict, car, base, back, assumed, station, options [{ kind: same|morning|late|dest, icon, title, why, sub, price, delta, key, action, label }], selected, estimate }`. Bis zu drei Auswege, wenn die Rückgabe nicht zu den Öffnungszeiten passt: nächster Morgen an derselben Station, am selben Abend an einer länger geöffneten Station in der Nähe (Einweg), Abgabe am Zielort (Einweg, nur bei mindestens 120 km einfacher Strecke). `price` ist der echte SIXT-Preis der ganzen Miete mit dieser Rückgabe, `delta` der Unterschied zum jetzigen Mietpreis. Ohne Preis gibt es keine Zeile. `key` ist `Stations-ID|Rückgabezeit` und markiert die gewählte Zeile. `assumed`: die Rückkehrzeit ist angenommen (zwei Stunden nach der geplanten Rückgabe). `estimate`: die Entfernung kommt aus der Luftlinie statt aus der Straßenroute. Auslöser: Aktion `show what=returns` (Chip „Auswege mit Preis zeigen“ an der Grundfrage `return_early`), Modell-Tool `return_options { back? }`, im Regel-Agenten Sätze wie „ich komme erst 21 Uhr an“ oder „der Termin dauert länger“, außerdem jede Wunschzeit für die Rückgabe außerhalb der Öffnungszeiten (statt stiller Verschiebung).
  - `chain` (Durchmieten statt Doppelmiete, `cases._chain_widget`): `{ verdict, station, first, second, one { pickup, return, car, price, days }, two, saving, gap_hours, points [Text], late }`, `first` und `second` je `{ title, start, end, all_day, pickup, return, car, price, days }`. `one.price` ist der echte SIXT-Preis für dasselbe Auto über den durchgehenden Zeitraum, `two` die Summe der zwei jetzigen Mietpreise (ohne Schutz und Extras).
- **Einweg und Rückgabestation:** `booking.return_station` (gleiche Felder wie `booking.station`) ist nur gesetzt, wenn die Rückgabe an einer anderen Station liegt, sonst `null`. Aktion `set_return { station_id?, time?, query? }` stellt Rückgabezeit und Rückgabestation um, die Abholstation als Ziel beendet den Einweg. Modell: `change_trip { return_station_query }`. `cases.offers_for` fragt SIXT dann mit eigener `return_location_selection_id` an (der Einwegpreis steckt im Angebot, die `offer_id` endet auf die Rückgabestation, z. B. `IWAE-2426-11`), `_book_real` bucht mit derselben Rückgabestation. `set_station` setzt den Einweg zurück. `booking.changed` kann `return_station` enthalten, rechts leuchtet dann die Zeile Rückgabe mit der Marke „Einweg“. Die Regelprüfung gilt unverändert: der Einwegpreis zählt zum Tagespreis.
- **Durchmieten statt Doppelmiete (`cases._chain_pairs`, `_chain_offer`, `_chain_apply`):** Zwei eigene offene Fahrten ab derselben Station, Rückgabe der ersten und Abholung der zweiten höchstens 18 Stunden auseinander (`CHAIN_GAP_H`, auch überlappend). Geprüft wird bei jedem `ensure`, höchstens einmal je Paar (`case.chains`). Orca meldet sich von selbst in der ersten Fahrt (`summary.alert = true`) mit dem Widget `chain` und den Chips „Durchmieten“ und „Getrennt lassen“: Aktion `answer { key: chain, value: yes|no }`, im Modell `answer_question` mit `key: chain`. Bei Ja bekommt die erste Fahrt den Zeitraum bis zur Rückgabe der zweiten, die zweite wird `linked` mit `linked_to`, und der zweite Termin läuft als `case.merge` mit `chain: true` mit (Tagesablauf, Rückgabe-Frage und Kilometer rechnen mit beiden Terminen). Ohne echten Preis für dasselbe Auto gibt es keinen Vorschlag.
- Chat-Agent: mit `ORCA_ANTHROPIC_API_KEY` (oder `ANTHROPIC_API_KEY`) in `.env` antwortet Claude über die Anthropic API mit Tool Use und gestreamtem Text (Modell `claude-haiku-5-5`, `ANTHROPIC_EFFORT=low`), sonst mit `LLM_GW_API_KEY` ein Modell über den SIXT-Gateway, sonst ein regelbasierter Agent mit denselben Tools (Plan B für die Bühne, `MOCK_LLM=1` erzwingt ihn). Ob eine Buchung zur Richtlinie passt, entscheidet immer der Code (`trips.check`), nie das Modell.
- **Wie immer (Gedächtnis für Gewohnheiten, `cases.PREFS`, `tool_remember`, `forget`):** Sagt die Reisende etwas, das grundsätzlich gilt („ich fahre nur Automatik“, „wir haben immer den Messekoffer dabei“, „Vorabend geht nicht, ich habe abends ein Kind“), ruft das Modell `remember { text, kind, value?, because? }` auf (`kind`: `automatic | min_bags | min_seats | no_evening_pickup | note`), im Regel-Agenten erkennt `_habit` „immer“, „nie“, „nur Automatik“ und den Vorabend. Die Vorliebe liegt im Speicher des Servers, gilt für alle Fahrten und steht im Systemprompt jeder Fahrt (`_prefs_line`). Auswertbare Arten wirken im Code: `_choose` nimmt nur Autos, die dazu passen (Firmenregeln gehen vor: gewählt wird nur unter konformen Autos), `_questions` lässt bei `no_evening_pickup` den Chip zur Abholung am Vorabend weg. Andere offene Fahrten, deren Vorschlag sich dadurch ändert, bekommen eine Agentennachricht („Ich habe deinen Vorschlag an … angepasst“), `summary.alert = true` und ein höheres `seq`.
  - `GET /api/preferences`: `{ preferences: [{ id, text, kind, value, why, from, at }] }`. Dieselbe Liste kommt mit `GET /api/cases` und mit jedem Case (`preferences`). `DELETE /api/preferences/{id}` vergisst eine Vorliebe, Fahrten, die sie angepasst hat, gehen auf ihren Vorschlag davor zurück (`case.pref_marks`). `POST /api/demo/reset` leert die Liste.
  - Widget `memory`: `{ id, text, why, trips [{ id, title, text }] }` mit „Nur diesmal“ (Aktion `pref_once { id }`: die Vorliebe gilt nur noch für diese Fahrt, `case.own_prefs`). UI: Renderer `W.memory`. Die Liste aller Gewohnheiten mit Kreuz zum Vergessen steht in den Einstellungen unter „Meine Gewohnheiten“ (`?settings=habits`, `renderHabits`). Die frühere Liste im Fuß der Schiene (`renderPrefs`, `#prefs`) ist ausgebaut.
- **Fahrtbeleg von selbst (`cases.returned`, `_said_returned`, `_receipt_widget`):** `POST /api/demo/returned { case_id? }` (in der UI: Strg+Umschalt+R) oder der Satz „Auto ist zurück“ bei `status: approved`. Orca meldet sich mit dem Widget `receipt`, `summary.done` wird `true` (Schiene: „Beleg liegt bereit“, danach „Zurück, Beleg im Chat“; der Abholpass rechts zeigt „Fahrt abgeschlossen“), der Status bleibt `approved`. 404, wenn es keine reservierte Fahrt ohne Beleg gibt.
  - Widget `receipt`: `{ event, location, traveler, company, cost_center, project, car, station, pickup, return, days, reservation, real, lines [{ group, label, amount }], lines_real, total, approved_total, approval { by, who, at, comment, note }, adjustments, tolerance, trip_km, included_km, mileage, issued_at }`. `lines` ist die echte Preisaufschlüsselung von SIXT (`GetBookingSummary` für einen frischen, nie bestätigten Entwurf des gebuchten Angebots), wenn deren Summe zum freigegebenen oder von SIXT bestätigten Preis passt (`lines_real: true`), sonst die lokalen Positionen Auto, Kilometerpaket, Schutz, Extras. Der Beleg heißt „Buchungsbeleg, keine SIXT-Rechnung“: Endbetrag, gefahrene Kilometer und Rückgabezeit kennt die App nicht. „Als PDF“ nutzt die Druckansicht des Browsers (`#print-root`, `@media print` in `styles.css`).
- **Schalter-Check (`cases.tool_counter`, `_counter_find`):** Am Schalter wird ein anderes Auto oder ein Aufpreis angeboten. Modell-Tool `counter_check { car, surcharge_per_day?, surcharge_total?, reason? }`, im Regel-Agenten `_counter_said` („die geben mir einen Kona statt dem Octavia“, „Diesel-SUV für 15 Euro Aufpreis“). Das angebotene Auto kommt aus den echten SIXT-Angeboten: erst im Zeitraum der Buchung, sonst aus Angeboten derselben Station für einen anderen Tag (`in_slot: false`, dann zählen nur Sitze, Koffer, Antrieb, Getriebe), bei einer Art statt eines Modells das günstigste dieser Art (`guess: true`). Das Urteil fällt der Code: zu wenig Sitze oder Koffer für den Bedarf (Antworten der Fahrt plus gemerkte Vorlieben, `_wants`), keine Automatik trotz Vorliebe, Firmenregel über `trips.check` mit Tagespreis plus Aufpreis, anderer Antrieb als gebucht, Aufpreis über dem Spielraum.
  - Widget `compare`: `{ ok, verdict, say, notes, station, guess, in_slot, booked_label, booked { title, image, sub }, offered { title, image, sub }, rows [{ label, booked, offered, flag: worse|better|"", hint }], keep { label, action }, take { label, action } }`. `say` ist der Satz zum Vorlesen am Schalter.
  - `counter_keep` ändert nichts. `counter_take` trägt den Tausch ein, zum reservierten Preis plus Aufpreis: bei `approved` im Spielraum als `detail.adjustments` mit Grund und Urteil, ohne neue Freigabe und ohne Neubuchung bei SIXT (den Wagen tauscht der Schalter, die Reservierung bleibt: `c["_counter"]` in `_reply`), sonst als Notiz für den Chef in der neuen Anfrage (`case.note`).

### Design-Regeln (verbindlich für jede UI-Änderung)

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

## Das Problem (konkretisiert)

**Kleine und mittlere Firmen buchen Mietwagen direkt bei SIXT. Ihre Reiserichtlinie steht in einem PDF, das beim Buchen niemand prüft.**

- Großkunden haben Concur/Navan plus Reisebüro, dort wird die Richtlinie geprüft. Das KMU hat nur den SIXT business Account, und der kennt **nur die Rate**: keine Richtlinie, keine Freigabe, keine Kostenstelle.
- Die Folgen: zu teure Fahrzeugklassen, Schutzpakete und Extras, die niemand erlaubt hat, keine Kostenstelle, vergessene Firmenkennung (dann gilt die Firmenrate nicht mehr) und Buchungen an der Firma vorbei (Leakage).
- Nach der Buchung (verlängern, umbuchen, Verspätung, Beleg) läuft alles über Hotline und E-Mail.
- Belege aus dem Deck: Richtlinientreue liegt selbst in gemanagten Programmen nur bei etwa 70 % (GBTA). 53 % der Firmen schreiben vor, wie Mietwagen zu buchen sind (Enterprise). Laut Skift hält die Leakage auch 2025 an.
- Marktlücke: Agenten gibt es nur von Plattformen (Otto, Navan, Perk, Concur, Egencia ...), dort ist der Mietwagen bloß die dritte Zeile nach Flug und Hotel. **Einen B2B-Agenten, der direkt vom Vermieter kommt, gibt es nicht.**

### Problem-Statement (Pitch-Satz)

> „Für kleine Firmen ist die Reiserichtlinie ein PDF, das niemand liest. Wir machen daraus einen SIXT-Agenten, der jede Mietwagenbuchung gegen die Richtlinie prüft, Ausnahmen in Sekunden vom Chef freigeben lässt und sich unterwegs von selbst meldet. Ganz ohne Reisebüro und ohne Concur.“

### Persona für die Demo (gemockt)

- **Firma:** Brenner Maschinenbau GmbH, 180 Mitarbeitende, Standort Ingolstadt, SIXT business Account, kein Reisebüro.
- **Lena Hoffmann**, Vertrieb, ist die Reisende (Kostenstelle `KST-4100 Vertrieb Süd`).
- **Markus Brenner**, Vertriebsleiter, gibt frei (Approver).
- **Sabine Kraus**, Office Management, ist Travel Manager und Travel Arranger.
- **Richtlinie (`demo/reiserichtlinie.pdf`, selbst erstellen, ruhig 10+ Seiten Fließtext, damit die Extraktion beeindruckt):**
  - bis 3 Tage: maximal ACRISS-Klasse `C***` (Kompakt), darüber `I***`
  - Premium oder Sport (`P***`, `L***`, `X***`, `*S**`) nur mit Freigabe des Vorgesetzten
  - E-Auto bevorzugt, sobald eins an der Station verfügbar ist
  - Schutz: nur das Basispaket, Vollkasko ohne Selbstbeteiligung braucht Freigabe
  - Extras: Navi nein, Kindersitz ja
  - Tageslimit 90 €, darüber Freigabe
  - Kostenstelle ist bei jeder Buchung Pflicht

## Entscheidungen (aus Lavish-Runde, 28.11.)

| Thema | Entscheidung |
|---|---|
| Story-Rahmen | „Lenas Dienstag“: eine Dienstreise, drei Perspektiven (Sabine, Lena, Markus) |
| Wow-Momente | **A** PDF rein, Regeln gelten sofort · **B** Porsche-Verstoß plus Freigabe durch den Chef · **C** Agent meldet sich bei Flugverspätung von selbst |
| Bühne | Ein Bildschirm, Rollenwechsel per Umschalter |
| Schluss | Bilanz für den Travel Manager mit Zahlen |
| Kanal | **Eigene Web-App** im SIXT-Look (Begründung unten) |

### Warum Web-App statt Slack

Auftrag war: am einfachsten umzusetzen und zu testen.
- **Kein Setup-Risiko:** keine Slack-App, keine Tokens, keine Scopes für Datei-Upload, kein Workspace-Einladen. Läuft mit `localhost`.
- **Testbar:** Jeder Flow lässt sich mit Playwright durchklicken und per Screenshot prüfen. Slack lässt sich kaum automatisiert testen.
- **Ein Bildschirm mit Rollenwechsel** ist in einer Web-App ein Umschalter oben. In Slack bräuchte man drei Accounts und Fensterwechsel.
- **Wow C (proaktiv)** ist ein Server-Push (SSE) plus ein versteckter Auslöser-Knopf. Trivial.
- **Passt zur Positionierung:** „Der Agent kommt vom Vermieter“. Er lebt im SIXT business Hub, nicht in einem fremden Tool.
- Bonus ohne Mehraufwand: Markus' Ansicht hat eine eigene URL (`?role=markus`). Falls doch ein Jury-Mitglied freigeben soll, reicht ein QR-Code.
- Nachteil: kann nach Mock aussehen. Gegenmittel: echte Claude-Antworten mit sichtbarem Streaming, echter PDF-Upload, später echte Buchung per MCP.
- Nachtrag 28.11.: Slack kommt als **zusätzliche Quelle und Oberfläche** dazu (siehe „Unser Flow“), mit Mock-Fallback. Die Web-App bleibt der Hauptkanal.

## Was gebaut wird

Eine Web-App „SIXT business Assistant“: Chat-Agent als **Zusatz zum SIXT business Account**, kein weiteres Reise-Tool.

**Echt (Muss):**
1. **Richtlinie hochladen (Wow A):** Sabine zieht das PDF in den Chat. Claude extrahiert strukturierte Regeln (JSON), die als Regelkarte erscheinen und ab sofort gelten.
2. **Buchen per Chat:** Lena schreibt Freitext. Der Agent sucht Fahrzeuge (zunächst Mock-Angebote, später SIXT MCP).
3. **Richtlinien-Check:** Jedes Angebot wird geprüft. Bei Verstoß: Grund mit Regel-Zitat, konforme Alternative mit Ersparnis, Angebot einer Freigabe.
4. **Freigabe (Wow B):** Anfrage erscheint in Markus' Ansicht mit Grund, Mehrkosten, Kostenstelle und Buttons. Klick auf „Freigeben“ bucht.
5. **Kostenstelle** automatisch aus dem Profil, steht auf jeder Bestätigung.
6. **Proaktive Meldung (Wow C):** Auslöser „Flug LH 2041 +3 h“. Der Agent schreibt Lena ungefragt: Station schließt 22 Uhr, Abholung auf Schlüsselbox umgestellt, QR-Code, Mehrkosten 0 €.
7. **Bilanz (Schluss):** Sabine fragt „Wie lief der November?“. Antwort aus Buchungslog plus Mock-Historie: Richtlinientreue, Ersparnis, Buchungen mit Kostenstelle.

**Gemockt (lokales JSON, sichtbar „Demo-Daten“):** Firma, Mitarbeitende, Rollen, Kostenstellen, Firmenrate (z. B. 12 % Rabatt), Fahrzeugangebote (bis MCP angebunden ist), Flugstatus, Monatshistorie.

**Nur bei Restzeit:** Verlängern/Stornieren per Chat, Beleg plus CSV-Export, echte Buchung über den SIXT MCP-Server.

**Bewusst nicht:** Login, Datenbank, Flug/Hotel, Slack/Teams als Hauptkanal (als Quelle ja, siehe „Unser Flow“), Concur-Anbindung, Sprache.

## Demo-Skript „Lenas Dienstag“ (3 Minuten, das ist der Abnahmetest)

| Zeit | Rolle | Was passiert |
|---|---|---|
| 0:00 | Pitch | „Brenner Maschinenbau, 180 Leute, kein Reisebüro. Die Reiserichtlinie ist ein PDF, das niemand liest. SIXT sieht davon nichts.“ |
| 0:20 | Sabine | PDF in den Chat. Regelkarte erscheint (**Wow A**). |
| 0:45 | Lena | „Montag bis Mittwoch, Flughafen München, am liebsten einen Porsche.“ Agent: Verstoß §4 Premium und §6 Tageslimit, konform wäre BMW i4 für 79 €/Tag (412 € weniger). Lena: „Freigabe bitte, Kundentermin bei Audi.“ |
| 1:15 | Markus | Umschalten. Anfrage mit Grund, Mehrkosten, KST-4100. „Freigeben“. Buchung mit Nummer und Firmenrate (**Wow B**). |
| 1:45 | Lena | Umschalten. Agent meldet sich ungefragt zur Flugverspätung, Schlüsselbox, QR-Code (**Wow C**). |
| 2:20 | Sabine | „Wie lief der November?“ 98 % Richtlinientreue (Deck: ca. 70 % üblich), 2.340 € gespart, alle Buchungen mit Kostenstelle. |
| 2:40 | Pitch | „Otto und Navan sehen den Mietwagen als dritte Zeile. Wir sind der Agent vom Vermieter, für Firmen ohne Reisebüro, und begleiten auch nach der Buchung.“ |

Die Zahlen in der Bilanz sind Demo-Werte aus der Mock-Historie, nicht belegt. Im Pitch so benennen.
Jeder Schritt muss auch bei langsamem WLAN laufen. Plan B: `MOCK_LLM=1` spielt aufgezeichnete Claude-Antworten ab.

## Architektur (so klein wie möglich)

```
Browser (eine Seite, Rollen-Umschalter)  <-- SSE / fetch -->  FastAPI (ein Prozess)  <-->  Claude API (Tool Use)
                                                                    |
                                                         demo/*.json, state im Speicher
                                                         Tools: search_cars, check_policy,
                                                         request_approval, book, get_stats
```

- **Backend:** Python 3.12, FastAPI, `anthropic` SDK. Ein Chat-Endpunkt pro Rolle, ein SSE-Stream pro Rolle für Push (Freigabe-Anfragen, proaktive Meldungen).
- **Frontend:** eine `static/index.html` mit Vanilla JS, kein Build-Schritt. Rollen-Umschalter oben (Sabine, Lena, Markus), Lena in einem Handy-Rahmen, Sabine und Markus als Desktop-Hub. Design im SIXT-Look (Orange `#ff5f00`, Schwarz, Weiß).
- **Modell:** `claude-haiku-5.5` über den SIXT-LLM-Gateway (OpenAI-SDK, siehe Briefing oben). Mehrere Tools pro Chat-Runde sparsam einsetzen, wegen 60 Requests/min.
- **Richtlinien-Check ist deterministischer Code** (`check_policy(offer, rules, employee) -> list[Violation]`). Das LLM extrahiert Regeln und formuliert Antworten, entscheidet aber nicht selbst über konform oder nicht. Demo reproduzierbar, jeder Verstoß zitiert eine Regel.
- **State:** im Speicher plus `demo/*.json` als Startzustand. Neustart = Demo-Reset.
- **Versteckte Demo-Steuerung:** `POST /demo/flight-delay` (Wow C), `POST /demo/reset`.
- Secrets in `.env`: `ANTHROPIC_API_KEY`, `SIXT_MCP_URL`. Niemals committen.

Geplante Dateien (erst anlegen, wenn gebraucht):
- `app.py`: FastAPI, Agent-Loop, SSE, Demo-Endpunkte
- `policy.py`: Regelschema, `check_policy`, `__main__`-Self-Check mit dem Porsche-Fall
- `static/index.html`: komplette UI
- `demo/`: `company.json`, `offers.json`, `history.json`, `reiserichtlinie.pdf`

## Bau-Reihenfolge

1. `policy.py` mit hartkodierten Regeln, Self-Check: Porsche ist Verstoß, Kompaktwagen ok.
2. `app.py` plus `index.html`: Lena chattet, Claude ruft `search_cars` (Mock) und `check_policy`.
3. Rollen-Umschalter und Freigabe-Flow (Markus' Ansicht, SSE-Push).
4. PDF-Upload und Regelextraktion ersetzt die hartkodierten Regeln.
5. Wow C: Verspätungs-Auslöser und proaktive Nachricht.
6. Bilanz für Sabine.
7. Demo dreimal komplett durchspielen (Playwright), Pitch-Folien.
8. Restzeit: SIXT MCP für echte Fahrzeugsuche und Buchung.

## Offene Fragen (am SIXT-Stand klären)

- Welche Tools und Parameter hat der Hackathon-MCP-Server genau? Gibt es Storno und Änderung? Liefert er ACRISS-Codes?
- Bildet der business Hub intern Kostenstellen, Freigaben oder Richtlinien ab? (Laut Deck nicht belegbar.)
- Gibt es Testdaten für Firmenraten oder Kennungen?

## MCP-Server-Notizen

- URL: `https://hackatum26-mcp-stage.goorange.sixt.com/customer/mcp` (Stage)
- Transport: Streamable HTTP, JSON-RPC per POST, **zustandslos** (keine Session-ID). Server: „Sixt Rent Booking Customer Service“ 1.0.0. Kein Login, keine Profile, keine Firmenrate.
- Buchungskette (laut Server-Instructions): `SuggestLocations`, `SelectLocation` (Abholung und Rückgabe), `GetOffers`, `CreateBooking` (Entwurf, verfällt ca. 60 min nach GetOffers), `GetMileagePlans`, `ConfigureMileagePlan`, `GetProtectionPackages`, `ConfigureAddOns` (Schutz), `GetAddOns`, `ConfigureAddOns` (Extras), `ConfigureDriver` (Pflicht: Name, E-Mail, Telefon, Geburtsdatum), `GetBookingSummary`, `ConfirmBooking` (mit `agreed_total_price`, endgültig). Danach: `GetBooking`, `CancelBooking` (zweistufig mit `confirmed`).
- Bezahlung immer bei Abholung, im Chat wird nichts belastet.
- Getestet 28.11. (nur lesend, ohne CreateBooking/ConfirmBooking):
  - `SuggestLocations` liefert `location_id` (z. B. `BRANCH:225` Stuttgart Flughafen) **mit Öffnungszeiten**.
  - `SelectLocation` liefert `location_selection_id`, Adresse, Koordinaten.
  - `GetOffers` liefert echte Angebote mit Titel, Bild-URLs, Preis pro Tag und gesamt, Sitze, Koffer, Automatik, `is_electric`. **Die ersten 4 Zeichen der `offer_id` sind der ACRISS-Code** (z. B. `EDAE-225-225`). Filter: `show_electric_only`, `car_group_types`, `min_passengers_count`, `show_most_expensive` u. a. 183 Angebote für Stuttgart Flughafen, von Peugeot E-208 (40,48 €/Tag) bis Porsche 911 Carrera (510,48 €/Tag).
- `ConfirmBooking` erzeugt laut Briefing eine echte **Test**-Reservierung auf Stage (nichts berechnet). Erlaubt, aber danach mit `CancelBooking` stornieren.
- **Einweg (getestet 28.11.):** `GetOffers` nimmt eine andere `return_location_selection_id` an und liefert dann Angebote mit eingerechnetem Einwegpreis. Die `offer_id` trägt beide Stationen (`EDAE-2426-11` = Abholung Ingolstadt Hauptbahnhof, Rückgabe München Flughafen). Beispiel für einen Tag ab Ingolstadt Hauptbahnhof: Peugeot E-208 29,88 € mit Rückgabe dort, 95,88 € mit Rückgabe München Flughafen (66 € mehr), Fiat 500 87,83 € mit Rückgabe Friedrichshafen. Nicht jedes Auto gibt es auf jeder Einwegstrecke (nach Friedrichshafen kein E-Auto). Mit `show_electric_only` antwortet SIXT dann mit einem Fehler statt einer leeren Liste, `cases.offers_for` fängt das ab. `ConfirmBooking` und `GetBooking` führen die Rückgabestation getrennt (`return.branch_name`).

## Konventionen

- Keine langen Gedankenstriche (Em-Dash) und keine Pfeilzeichen in Code, Texten oder Folien.
- Agent-Texte auf Deutsch, kurz, mit Karten und Buttons statt Textwänden.
- **Alle UI/UX-Komponenten mit Impeccable** (https://github.com/pbakaus/impeccable, im Projekt installiert unter `.claude/skills/impeccable`, Hook in `.claude/settings.json`). Produktkontext steht in `PRODUCT.md`. Vor UI-Arbeit `/impeccable` nutzen (z. B. `critique`, `polish`, `audit`), Slop-Check mit `npx impeccable detect static/`.
- UI-Änderungen immer mit Playwright öffnen, Screenshot prüfen.
- Simpel vor vollständig: Was nicht in der Demo vorkommt, wird nicht gebaut.
- **Git:** Repo `github.com/AlexPtrvs/hackatum26-sixt` (privat). Es wird immer direkt auf `main` committet und gepusht, keine Feature-Branches, keine PRs. Vor dem Push `git pull --rebase`, damit parallele Pushes im Team nicht kollidieren. Niemals `.env` committen.
- **Move fast, break things:** Vor jeder Arbeit `git pull --rebase`, nach jeder abgeschlossenen Änderung sofort committen und pushen, kleine Commits statt großer Pakete. Das Team soll jederzeit den aktuellen Stand haben. Bei Rebase-Konflikten die Änderungen der anderen respektieren und zusammenführen, nie mit `--force` überschreiben.
