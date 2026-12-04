# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Statisches HTML/CSS/JS ohne Build-Schritt (`static/index.html`), ausgeliefert von einem Python-FastAPI-Backend. Gewählt, damit HTML aus Claude Design direkt übernommen werden kann.

## Users

- **Reisende** in kleinen und mittleren Firmen ohne Reisebüro und ohne Buchungstool (Persona: Lena Hoffmann, Vertrieb). Buchen Mietwagen für Dienstreisen, oft unterwegs am Handy.
- **Approver** (Persona: Markus Brenner, Vertriebsleiter). Geben Ausnahmen von der Reiserichtlinie frei, nebenbei, in Sekunden.
- **Travel Manager / Office Management** (Persona: Sabine Kraus). Pflegen Richtlinie und Accounts, wollen Überblick über Ausgaben und Verstöße.
- **Publikum der Demo:** Jury der hackaTUM 2026 SIXT Challenge. Sieht das Produkt nur in einem 3-Minuten-Pitch auf einem Beamer.

## Product Purpose

Ein Chat-Agent als Zusatz zum SIXT business Account. Er macht aus dem Richtlinien-PDF einer Firma geprüfte Regeln, prüft jede Mietwagenbuchung dagegen, holt bei Verstößen die Freigabe des Vorgesetzten ein und meldet sich nach der Buchung von selbst, wenn unterwegs etwas schiefgeht. Aufbau in vier Stufen: Quellen (Kalender, später Slack und E-Mail) liefern Signale, das Gedächtnis hält Fakten zu Reise, Person und Firma mit Herkunft, der Agent baut daraus den Buchungsvorschlag, die Oberflächen (Web-App, später Slack) zeigen ihn und holen Freigaben ein. Details in `CLAUDE.md` unter „Unser Flow“. Erfolg: Die Jury versteht in 3 Minuten das Problem und sieht drei Momente, in denen der Agent etwas tut, was heute niemand tut.

## Positioning

Der Agent kommt vom Vermieter selbst. Plattform-Agenten (Otto, Navan, Perk, Concur, Egencia) behandeln den Mietwagen als dritte Zeile neben Flug und Hotel. Der Vermieter kennt Station, Fahrzeug, Schutz, Verlängerung, Schaden und Rechnung. Zielgruppe sind Firmen ohne Reisebüro, für die es heute kein Tool gibt, das eine Richtlinie prüft.

## Operating Context

- Demo-Story „Lenas Dienstag“: Sabine lädt die Richtlinie hoch, Lena will einen Porsche, der Agent blockt und bietet eine Alternative oder Freigabe an, Markus gibt frei, später meldet sich der Agent bei Lenas Flugverspätung, am Ende fragt Sabine nach der Monatsbilanz.
- Ein Bildschirm, Rollenwechsel per Umschalter. Wird auf einem Beamer gezeigt, muss aus Distanz lesbar sein.
- Reisende nutzen das Produkt mobil, Approver und Travel Manager am Desktop.

## Capabilities and Constraints

- Echt: Claude-Chat mit Tool Use, PDF-Extraktion der Regeln, deterministischer Richtlinien-Check, Freigabe-Flow, proaktive Nachricht (über versteckten Demo-Auslöser).
- Gemockt: Firma, Mitarbeitende, Kostenstellen, Firmenrate, Fahrzeugangebote (bis der SIXT MCP-Server angebunden ist), Flugstatus, Monatshistorie.
- Begriffe: SIXT business Account, business Hub, Travel Manager, Travel Arranger, Kostenstelle (KST), Firmenrate, ACRISS-Klasse, Reiserichtlinie, Freigabe.
- Sprache der Oberfläche: Deutsch.

## Brand Commitments

Produkt tritt als Teil von SIXT business auf. Frontend-Optionen dürfen variieren: eine Option im SIXT-Look (Orange, Schwarz, Weiß), andere als eigenständig gestaltetes SIXT-Zusatzprodukt.

## Evidence on Hand

- `docs/b2b-analyse-mietwagen.pdf`: Marktanalyse mit Quellen (Richtlinientreue ca. 70 % laut GBTA, 53 % der Firmen regeln Mietwagenbuchung laut Enterprise, Leakage laut Skift).
- Official SIXT challenge briefing (motto, judging criteria, MCP, LLM gateway): not part of this public repo, the key points are summarized in `CLAUDE.md`.
- Keine echten Kunden, Testimonials oder Nutzungszahlen. Zahlen der Monatsbilanz in der Demo sind Demo-Werte und müssen so benannt werden.

## Product Principles

1. Die Richtlinie entscheidet, nicht das Modell: jeder Verstoß zitiert eine konkrete Regel.
2. Nein mit Ausweg: Jede Ablehnung kommt mit konformer Alternative und Freigabe-Option.
3. Der Agent handelt, statt zu fragen: nach der Buchung meldet er sich von selbst.
4. Für Firmen ohne Reisebüro: kein Setup, keine Schulung, ein PDF genügt.
