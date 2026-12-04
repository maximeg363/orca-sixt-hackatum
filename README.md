# Reiseassistent (hackaTUM 2026 · SIXT Challenge)

Firmen-Mietwagen-Agent für SIXT business. Projektkontext und Entscheidungen: `CLAUDE.md`, Produkt: `PRODUCT.md`.

## Offline demo (no keys needed)

The SIXT stage server from the hackathon is offline, so the app ships with a local stand-in.
One switch turns on everything the demo needs: the sample calendar, `sixt_fake.py` with sample stations,
cars and prices from `demo/sixt.json`, recorded trip verdicts from `demo/trip_ai.json` and simulated reservation numbers.

```bash
DEMO=1 uv run --with-requirements requirements.txt uvicorn app:app --port 8000
```

Then open http://localhost:8000. Buttons, chips, booking and the manager approval (switch to Markus Brenner at the top) work offline.
Free text in the chat needs a language model: set `ORCA_ANTHROPIC_API_KEY` in `.env` to try it.

## Aktueller Stand: Kalender-MVP

Google Kalender verbinden und die Termine der nächsten 12 Wochen mit Ort anzeigen.

### Einmalig: Google OAuth einrichten

1. [Google Cloud Console](https://console.cloud.google.com/): Projekt anlegen.
2. **APIs & Dienste, Bibliothek:** „Google Calendar API“ aktivieren.
3. **OAuth-Zustimmungsbildschirm:** Typ „Extern“, App-Name eintragen, unter **Testnutzer** alle Team-Google-Konten hinzufügen.
4. **Anmeldedaten, OAuth-Client-ID erstellen:** Typ „Webanwendung“, autorisierte Weiterleitungs-URI `http://localhost:8000/auth/callback`.
5. `cp .env.example .env` und Client-ID sowie Secret eintragen. Die `.env` wird nicht committet, Credentials im Team privat teilen.

### Sprachmodell einrichten (Pflicht: ohne Modell versteht Orca keinen Freitext)

1. `cp .env.example .env`, falls noch nicht geschehen.
2. In der `.env` **einen** Schlüssel eintragen: `ORCA_ANTHROPIC_API_KEY=` (eigener Schlüssel von console.anthropic.com) oder `LLM_GW_API_KEY=` (SIXT-Gateway aus dem Briefing). Jeder nutzt seinen eigenen Schlüssel, die `.env` wird nie committet.
3. Server neu starten und http://localhost:8000/api/llm öffnen. Dort steht, welches Modell antwortet und woher der Schlüssel kommt (ohne den Wert zu zeigen). Steht dort „No model“, wurde kein Schlüssel gefunden.

Ohne Schlüssel läuft die App vollständig, aber regelbasiert: Vorschläge, Preise und Reservierungen sind echt (SIXT-Server ohne Schlüssel), nur der Chat versteht dann weniger.

### Starten

```bash
uv run --with-requirements requirements.txt uvicorn app:app --reload --port 8000
```

Dann http://localhost:8000 öffnen.
