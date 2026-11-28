# Reiseassistent (hackaTUM 2026 · SIXT Challenge)

Firmen-Mietwagen-Agent für SIXT business. Projektkontext und Entscheidungen: `CLAUDE.md`, Produkt: `PRODUCT.md`.

## Aktueller Stand: Kalender-MVP

Google Kalender verbinden und die Termine der nächsten 4 Wochen mit Ort anzeigen.

### Einmalig: Google OAuth einrichten

1. [Google Cloud Console](https://console.cloud.google.com/): Projekt anlegen.
2. **APIs & Dienste, Bibliothek:** „Google Calendar API“ aktivieren.
3. **OAuth-Zustimmungsbildschirm:** Typ „Extern“, App-Name eintragen, unter **Testnutzer** alle Team-Google-Konten hinzufügen.
4. **Anmeldedaten, OAuth-Client-ID erstellen:** Typ „Webanwendung“, autorisierte Weiterleitungs-URI `http://localhost:8000/auth/callback`.
5. `cp .env.example .env` und Client-ID sowie Secret eintragen. Die `.env` wird nicht committet, Credentials im Team privat teilen.

### Starten

```bash
uv run --with-requirements requirements.txt uvicorn app:app --reload --port 8000
```

Dann http://localhost:8000 öffnen.
