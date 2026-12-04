# Architektur: wo liegt was

Dateikarte für Menschen und für Claude. Erst hier nachsehen, dann nur die eine Datei öffnen, die zuständig ist.
API-Vertrag (Endpunkte, Widgets, Aktionen): `docs/API.md`. Story und Pitch: `docs/STORY.md`. SIXT-MCP: `docs/SIXT-MCP.md`.

## Denkmodell

```
Quellen (sources.py)  ->  Gedächtnis (memory.py, rules.py)  ->  Agent (cases/, engine.py)  ->  Oberfläche (static/)
Kalender, Gmail, Demo      Fakten mit Quelle, Firmenregeln        Vorschlag, Chat, Freigabe       Web-App: Lena, Markus
```

- **Das Modell extrahiert und formuliert, der Code entscheidet.** Ob eine Buchung zur Richtlinie passt, sagt nur `trips.check`.
- **Voll agentisch: Freitext versteht nur das Modell** (Claude direkt, sonst SIXT-Gateway). Kein Regel-Agent, keine Regex-Parser. Ist kein Modell erreichbar, sagt Orca das ehrlich. Code-Vorlagen gibt es nur für Texte zu Klicks und für die Eröffnung, solange das Modell sie noch formuliert.
- **Zustand liegt im Speicher** (`cases.CASES`, `rules.RULES`, `memory`). Neustart = Demo-Reset. Ausnahmen: `.sessions.json`, `.reservations.json`, `.llm_cache.json` (alle gitignored).

## Ordner

```
app.py           Einstieg: .env laden, FastAPI bauen, Router einhängen (40 Zeilen)
routes/          HTTP-Schicht: eine Datei je API-Bereich, nur JSON rein und raus
cases/           Herz der App: Buchungs-Chats (ein Case pro Fahrt), Agent, Freigabe
*.py (Wurzel)    Fachmodule ohne HTTP: trips, rules, sixt, sources, engine, memory, charging
static/          Oberfläche (Vanilla JS, kein Build): index.html, api.js, app.js, styles.css
demo/            Mock-Daten: Firma, Kalender, Signale, Richtlinien-PDF, Orte, Ladesäulen
docs/            API-Vertrag, Story, MCP-Notizen, Marktanalyse, Screenshots
```

## routes/: HTTP-Schicht

Regel: keine Fachlogik hier. Ein Endpunkt prüft Eingaben, ruft `cases.*` / `rules.*` / `engine.*` und gibt JSON zurück.

| Datei | Endpunkte | Hier ändern, wenn ... |
|---|---|---|
| `common.py` | (Helfer) `ROOT`, `COMPANY`, `BERLIN`, `get_case` | ein Pfad oder das Firmenprofil anders geladen wird |
| `auth.py` | `/auth/google`, `/auth/callback`, `/auth/logout` | Google-Login, Scopes, Sessions (`SESSIONS`, `access_token`, `gmail_token`) |
| `events.py` | `/api/events`, `/api/events/{id}/offer` | Termine holen (Google oder `MOCK_CALENDAR`), `fetch_events` |
| `case_api.py` | `/api/cases*`, `/api/approvals*`, `/api/decisions`, `/api/checkout-all` | Fahrten-Liste, Chat-Nachrichten, Freigabe |
| `policy.py` | `/api/rules*`, `/api/protection`, `/api/limit-preview` | Firmenregeln des Chefs |
| `settings.py` | `/api/connectors*`, `/api/llm`, `/api/preferences*` | Konnektoren-Kacheln, Modell-Diagnose, Gewohnheiten |
| `signals.py` | `/api/signals*`, `/api/cases/{id}/seen`, `/api/demo/signals` | Quellen-Objekte und Poller-Start |
| `demo.py` | `/api/demo/*` (reset, flight-cancelled, returned, reservations) | versteckte Demo-Steuerung |
| `media.py` | `/`, `/api/dev/version`, `/api/image`, `/api/tile/...` | Startseite, Live-Reload, Bild- und Kachel-Cache |

Neuer Endpunkt: in die passende Datei (oder neue Datei mit `router = APIRouter()` und in `app.py` in die Liste eintragen),
Funktion in `static/api.js`, Darstellung in `static/app.js`, Vertrag in `docs/API.md`.

## cases/: Buchungs-Chats und Agent

`import cases` stellt **alle** Funktionen und Konstanten der Module unter `cases.X` bereit (auch `_privat`), genau wie früher
die eine Datei `cases.py`. Innerhalb des Pakets importieren Module einander:
- **oben** nur aus Blatt-Modulen ohne Paket-Importe (`config`, `state`, `tool_schema`),
- **am Dateiende** alles andere (Abschnitt „Querverweise am Ende“). So dürfen sich Module gegenseitig aufrufen.
Neue Funktion aus einem anderen Modul nutzen: Namen in dessen `from .x import ...`-Zeile am Dateiende ergänzen.

| Modul | Aufgabe | Wichtigste Funktionen |
|---|---|---|
| `config.py` | Umgebung, Schlüssel, Modelle, Pfade, Firmenprofil, lebende Richtlinie `G`, Claude-Client | `COMPANY`, `EMP`, `G`, `LLM_KEY`, `_claude` |
| `state.py` | Zustand im Speicher, Pools, Caches, Register | `CASES`, `LOCK`, `_pool`, `MORE_TOOLS`, `MORE_ACTS`, `STEP_LABELS` |
| `tool_schema.py` | Tool-Schema fürs Modell; andere Module hängen Tools an | `TOOLS` |
| `live.py` | Live-Protokoll eines laufenden Zugs, Pause bei Modellausfall | `activity`, `_begin`, `_step`, `_end`, `_pause` |
| `trip_ai.py` | Termine verstehen mit dem Modell: Auto ja oder nein, Ziel (jede Stadt, jedes Land), Flug; Geocoding für Orte | `understand`, `place` |
| `util.py` | Datum, Euro, Straßenroute (OSRM), Ortsnamen für die Karte, Nachricht bauen | `road`, `eur`, `_when`, `_msg`, `_city` (Geocoding) |
| `offers.py` | SIXT-Stationen und Angebote (gecacht), Öffnungszeiten, E-Reichweite | `offers_for`, `find_station`, `ev_plan` |
| `build.py` | Cases aus Terminen anlegen, Vorschlag bauen, Autowahl | `ensure`, `_build`, `retry`, `_choose` |
| `finish.py` | Vorschlag fertig rechnen: offene Fragen, Strecke, Optionen, Eröffnungsnachricht | `_finish`, `_questions`, `_trip_km`, `_intro` |
| `tools.py` | Werkzeuge an der Buchung: Autosuche, Wunsch-Abgleich, Auto, Chef-Brief, Zeiten, Station | `tool_select`, `_rank_by_need`, `tool_times`, `tool_station` |
| `options.py` | Schutz, Kilometer, Extras, weitere Ziele, Sparhebel, Anzeigen | `tool_protection`, `tool_mileage`, `tool_extras`, `tool_savings`, `tool_show` |
| `returns.py` | Rückgabe-Retter (Auswege mit echtem Preis) | `tool_returns`, `tool_return` |
| `chain.py` | Durchmieten statt Doppelmiete | `_chain_pairs`, `_chain_offer`, `_chain_apply` |
| `actions.py` | Klick auf Chip oder Widget: Einstieg, Verteiler, Sichern/Zurückrollen, Antwort | `act`, `_act`, `_reply`, `linked_reply` |
| `agent.py` | Getippte Nachricht: Systemprompt, Claude- und Gateway-Agent, Tool-Ausführung, ehrliche Meldung bei Modellausfall | `chat`, `_system`, `_agent_claude`, `_run_tool` |
| `questions.py` | Fragen pro Fahrt (Mitfahrer, Projekt, Begründung), Antworten per Chip | `_trip_questions`, `_trip_answer` |
| `booking.py` | Checkout, Freigabe, echte Testreservierung, Spielraum, Gegenvorschlag | `checkout`, `decide`, `counter`, `_book_real`, `RESERVATIONS` |
| `company.py` | Firmenweite Stellschrauben | `protection_overview`, `limit_preview` |
| `output.py` | JSON für die API, Neuprüfung bei Regeländerung, Löschen, Reset | `summary`, `detail`, `recheck`, `dismiss`, `reset` |
| `decision_stack.py` | Entscheidungs-Stapel über alle Fahrten | `decisions`, `checkout_all` |
| `prefs.py` | Wie immer: Gewohnheiten merken, anwenden, vergessen | `tool_remember`, `forget`, `preferences` |
| `receipt.py` | Fahrtbeleg nach der Rückgabe (Demo-Knopf oder Tool `car_returned`) | `returned`, `tool_car_returned`, `_receipt_widget` |
| `counter_check.py` | Schalter-Check (anderes Auto oder Aufpreis am Schalter) | `tool_counter` |
| `demo_script.py` | Demo-Drehbuch im Demo-Modus: Modell ordnet Freitext einem Pitch-Schritt zu (E-Auto, Luxus), der Code liefert immer dieselbe Antwort | `demo_turn` |
| `demo_events.py` | Demo: Flug fällt aus, Orca plant um | `flight_cancelled` |
| `adhoc.py` | Buchung ohne Termin: Gespräch mit Claude (Gateway liest nur Felder) | `create_adhoc`, `adhoc_chat`, `_adhoc_talk`, `_extract_llm` |
| `llm.py` | LLM-first: Eröffnung durch das Modell, Texte zu Klicks, Cache | `_think_intro`, `_voice`, `_mind`, `_cache_get` |

**Neues Widget:** in dem Modul erzeugen, das die Daten hat, Renderer im Objekt `W` in `static/app.js`, Typ in `docs/API.md`.
**Neues Modell-Tool:** Schema mit `TOOLS.append({...})` und Ausführung mit `MORE_TOOLS["name"] = ...` im zuständigen Modul (Beispiel: Ende von `prefs.py`).
**Neue Aktion für Chips:** `MORE_ACTS["name"] = funktion` (Beispiel: `counter_check.py`) oder ein Zweig in `actions._act`.

## Fachmodule in der Wurzel

| Datei | Aufgabe | Self-Check |
|---|---|---|
| `trips.py` | Reine Fachlogik auf dem Urteil des Modells (`e["ai"]`): Teil einer Dienstreise, Abholort und -zeit, Öffnungszeiten, **Richtlinien-Check `check`** | `python3 trips.py` |
| `rules.py` | Firmenregeln (Firma und Person), Satz und PDF liest das Modell (`parse`), `guidelines`, `ON_CHANGE` | `python3 rules.py` |
| `sixt.py` | MCP-Client: `call(tool, args)`, `find_branch`, `offers` | `uv run --with httpx python sixt.py` |
| `sources.py` | Quellen (Kalender, Gmail, Demo): `poll()` liefert Signale, `start_poller` | |
| `engine.py` | Signal zu Fahrt: Vorfilter, Triage, Zuordnung, Anhängen (`sink`, `assign`) | |
| `memory.py` | Gedächtnis: Signale, Fakten mit Quelle und Zitat, Updates je Fahrt | |
| `charging.py` | Ladesäulen entlang der Route (Demo-Daten `demo/chargers.json`) | |

## Beispiel: ein Klick durch alle Schichten

„Angebot annehmen“ im Chat:
1. `static/app.js` (Widget `offers`, `data-act`) ruft `sendAction` in `static/api.js`.
2. `POST /api/cases/{id}/messages` landet in `routes/case_api.py` `post_message`.
3. `cases.act` (`cases/actions.py`) sichert den Zustand und ruft `_act`, das `tool_select` (`cases/tools.py`) aufruft.
4. `_finish` (`cases/finish.py`) rechnet Preis, Regeln (`trips.check`) und offene Fragen neu.
5. Antwort: `cases.detail` (`cases/output.py`), den Text schreibt danach ggf. das Modell (`cases/llm.py` `_voice`).

## Frontend (static/)

Bleibt unverändert in vier Dateien. `api.js` = alle `fetch`-Aufrufe, `app.js` = Rendern, `styles.css` = Aussehen, `index.html` = Struktur.
`app.js` (3.800 Zeilen) und `styles.css` sind in Abschnitte mit Markern gegliedert. Finden statt lesen:

```
grep -n '^// ----------' static/app.js       # z. B. Schiene, Widgets im Chat, Chat, Buchung (rechts), Abholpass, Freigaben (Chef), ...
grep -n '^/\* ----------' static/styles.css  # Kopfzeile, Buttons, Arbeitsplatz, Buchung (rechts), ...
grep -n '^  [a-z_]*: (w' static/app.js     # Widget-Renderer im Objekt W (W.trip, W.offers, ...)
```

## Umgebungsvariablen (.env)

| Variable | Wirkung |
|---|---|
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `BASE_URL` | Google-Login (`routes/auth.py`) |
| `MOCK_CALENDAR=1` | Demo-Kalender aus `demo/calendar.json` statt Google |
| `ORCA_ANTHROPIC_API_KEY` / `ANTHROPIC_API_KEY` | Claude direkt (hat Vorrang), Modell `ANTHROPIC_MODEL`, `ANTHROPIC_EFFORT` |
| `LLM_GW_API_KEY`, `LLM_GW_BASE_URL`, `LLM_MODEL` | SIXT-Gateway als zweiter Weg |
| `SIXT_REAL_BOOKING=0` | Freigabe erzeugt simulierte statt echter Test-Reservierung |
| `ORCA_TOLERANCE` | Spielraum in Euro nach der Freigabe (Standard 30) |
| `ORCA_INTRO_LIMIT`, `ORCA_VOICE_LIMIT`, `ORCA_NEED_LIMIT` | Zeitlimits der Modellwege in Sekunden |
| `ORCA_LIVE_RELOAD=0` | Live-Reload aus (vor der Demo setzen) |
| `SIXT_MCP_URL`, `SIXT_LANGUAGE` | MCP-Server und Sprache der SIXT-Antworten |
