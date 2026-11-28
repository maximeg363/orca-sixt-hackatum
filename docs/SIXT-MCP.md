# SIXT MCP-Server: Notizen

Client im Code: `sixt.py` (`call`), Buchungskette in `cases/booking.py` (`_book_real`), Angebote in `cases/offers.py` (`offers_for`).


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

