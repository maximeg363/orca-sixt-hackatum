"""Fachlogik: Welche Termine brauchen ein Auto, wo und wann wird abgeholt, passt ein Angebot zur Richtlinie.
Reine Funktionen ohne I/O, damit sie testbar und vom Backend getrennt bleiben."""

from datetime import date, datetime, timedelta


def demo_day0(today: date) -> date:
    """Tag 0 der Demo-Daten (demo/calendar.json, demo/signals.json): der nächste Montag, heute eingeschlossen.
    So liegen die Demo-Termine immer auf denselben Wochentagen, egal an welchem Tag die Demo läuft."""
    return today + timedelta(days=-today.weekday() % 7)


# Ob ein Termin ein Auto braucht, wohin er geht und ob er ein Flug ist, entscheidet das Modell (cases/trip_ai.py, Feld e["ai"]).
# Dieses Modul liest nur das Urteil und rechnet damit: Zugehörigkeit zu einer Dienstreise, Abholort und Zeitraum, Richtlinie.


def _ai(e: dict) -> dict:
    return e.get("ai") or {}


def is_flight(e: dict) -> bool:
    return _ai(e).get("kind") == "flight"


def flight_route(e: dict) -> tuple[str | None, str] | None:
    """(von, nach) eines Flug-Termins, deutsche Städtenamen, wie das Modell sie liefert."""
    f = _ai(e).get("flight") if is_flight(e) else None
    return (f.get("from"), f["to"]) if f and f.get("to") else None


def dest_city(e: dict) -> str:
    d = _ai(e).get("destination") or {}
    return (d.get("city") or "").lower()


def annotate(events: list[dict]) -> list[dict]:
    """Ergänzt Kalendertermine in place: Ort aus dem Urteil des Modells, wenn das Ort-Feld leer ist (location_from = "ai"),
    und part_of für Termine, die innerhalb einer ganztägigen Dienstreise in derselben Stadt liegen (die Reise ist dann die Fahrt)."""
    for e in events:
        d = _ai(e).get("destination")
        if not e.get("location") and not e.get("online") and d:
            e["location"], e["location_from"] = d["city"], "ai"
    umbrellas = [t for t in events if t.get("all_day") and dest_city(t) and _ai(t).get("needs_car")]
    for e in events:
        if e.get("all_day") or not dest_city(e) or is_flight(e):
            continue
        t = next((t for t in umbrellas if t["start"] <= e["start"][:10] < t["end"] and dest_city(t) == dest_city(e)), None)
        if t:
            e["part_of"], e["part_title"] = t["id"], t["title"]
    return events


def classify(e: dict, company: dict) -> dict:
    """Ob ein Mietwagen nötig ist und warum: das Urteil des Modells. Teil einer Dienstreise erkennt der Code (gleiche Stadt, gleicher Zeitraum)."""
    if e.get("part_of"):
        return {"kind": "part", "needs_car": False, "reason": f"Part of {e.get('part_title') or 'a business trip'}"}
    ai = _ai(e)
    return {"kind": ai.get("kind") or "unknown", "needs_car": bool(ai.get("needs_car")), "reason": ai.get("reason") or "Orca could not read this event yet"}


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _clamp(d: datetime, lo: int, hi: int) -> datetime:
    """Hält eine Uhrzeit zwischen lo und hi Uhr (grob die Öffnungszeiten) und rundet auf 30 Minuten."""
    d = d.replace(minute=0 if d.minute < 30 else 30, second=0, microsecond=0)
    if d.hour < lo:
        d = d.replace(hour=lo, minute=0)
    if d.hour >= hi:
        d = d.replace(hour=hi, minute=0)
    return d


def plan(e: dict, events: list[dict], company: dict) -> dict:
    """Abholort und Zeitraum. Flug am selben Tag davor: Flughafen am Ziel, sonst Station am Firmenstandort.
    Ergebnis: pickup_query (Suchbegriff für den MCP), pickup/return als 'YYYY-MM-DDTHH:MM', note (Begründung)."""
    if e.get("all_day"):
        start, end = date.fromisoformat(e["start"]), date.fromisoformat(e["end"]) - timedelta(days=1)
        dest = (e.get("location") or "").lower() + " " + dest_city(e)
        flights = [(f, r) for f in events if not f.get("all_day") and (r := flight_route(f))]
        out = next((f for f, r in flights if _dt(f["start"]).date() == start and r[1].lower() in dest), None)
        if out:  # Hinflug am ersten Tag: Abholung am Zielflughafen, Rückgabe vor dem Rückflug
            city = flight_route(out)[1]
            back = next((f for f, r in flights if _dt(f["start"]).date() == end and r[0] and r[0].lower() == city.lower()), None)
            pickup = _clamp(_dt(out["end"]) + timedelta(minutes=30), 6, 22)
            ret = _clamp(_dt(back["start"]) - timedelta(minutes=90), 6, 22) if back else None
            note = f"You land in {city} on {start:%d %b} at {_dt(out['end']):%H:%M}, pickup right at the airport."
            if back:
                note += f" Return before your flight home at {_dt(back['start']):%H:%M}."
            return {"pickup_query": f"{city} Flughafen", "pickup": f"{pickup:%Y-%m-%dT%H:%M}",
                    "return": f"{ret:%Y-%m-%dT%H:%M}" if ret else f"{end}T18:00", "note": note}
        return {
            "pickup_query": company["home_branch_query"],
            "pickup": f"{start}T08:00",
            "return": f"{end}T18:00",
            "note": f"Pickup at the office in {company['home_city']}, multi-day event.",
        }
    start, end = _dt(e["start"]), _dt(e["end"])
    flight = next((f for f in events
                   if is_flight(f) and not f.get("all_day")
                   and _dt(f["start"]).date() == start.date() and _dt(f["end"]) <= start), None)
    route = flight and flight_route(flight)
    if route:
        city = route[1]
        pickup = _clamp(_dt(flight["end"]) + timedelta(minutes=30), 6, 22)
        query, note = f"{city} Flughafen", f"You land in {city} at {_dt(flight['end']):%H:%M}, pickup right at the airport."
    else:
        pickup = _clamp(start - timedelta(hours=2), 6, 22)
        query, note = company["home_branch_query"], f"Pickup at the office in {company['home_city']}, about 2 hours of driving planned."
    ret = _clamp(end + timedelta(hours=2), 6, 22)
    return {"pickup_query": query, "pickup": f"{pickup:%Y-%m-%dT%H:%M}", "return": f"{ret:%Y-%m-%dT%H:%M}", "note": note}


def fit_hours(p: dict, opens: str | None, closes: str | None) -> dict:
    """Verschiebt Abholung/Rückgabe in die Öffnungszeiten der Station ('HH:MM'). SIXT lehnt sonst ab."""
    if not opens or not closes:
        return p
    p = dict(p)
    if p["pickup"][11:16] < opens:
        p["pickup"] = p["pickup"][:11] + opens
        p["note"] += f" The branch only opens at {opens}."
    if p["return"][11:16] > closes:
        p["return"] = p["return"][:11] + closes
        p["note"] += f" Return by {closes}, when the branch closes."
    return p


GROUPS = {"SUV": "SUVs", "CONVERTIBLE": "convertibles", "COUPE": "coupes", "VAN": "vans", "STATION_WAGON": "estate cars", "SEDAN": "sedans"}


def check(offer: dict, guidelines: dict) -> dict:
    """Richtlinien-Check: deterministisch, nicht das LLM."""
    mx = guidelines.get("max_price_per_day")
    if mx and offer["price_day"] > mx:
        return {"compliant": False, "reason": f"Over the budget of €{mx:g} per day"}
    if offer["electric"] and not guidelines.get("allow_electric", True):
        return {"compliant": False, "reason": "Company rules exclude electric cars"}
    if guidelines.get("electric_only") and not offer["electric"]:
        return {"compliant": False, "reason": "Company rules allow electric cars only"}
    if offer.get("group") in guidelines.get("exclude_groups", []):
        return {"compliant": False, "reason": f"Company rules exclude {GROUPS.get(offer['group'], offer['group'])}"}
    return {"compliant": True, "reason": "Within budget" if mx else "Fits the company rules"}


if __name__ == "__main__":
    # Das Urteil des Modells (e["ai"]) steht hier fest im Test, geprüft wird die Rechnung des Codes damit
    co = {"home_city": "Ingolstadt", "home_branch_query": "Ingolstadt Hauptbahnhof"}
    ai = lambda kind, city=None, fl=None: {"kind": kind, "needs_car": kind == "trip", "reason": kind,  # noqa: E731
                                           "destination": {"city": city, "country": "Germany"} if city else None, "flight": fl}
    flight = {"title": "Flug LH 2140 München nach Stuttgart", "start": "2026-12-01T07:10:00+01:00", "end": "2026-12-01T08:15:00+01:00",
              "location": "Flughafen München", "ai": ai("flight", "Stuttgart", {"from": "München", "to": "Stuttgart"})}
    audi = {"title": "Kundentermin Audi", "start": "2026-12-01T10:00:00+01:00", "end": "2026-12-01T11:30:00+01:00", "location": "Audi AG, Neckarsulm",
            "ai": ai("trip", "Neckarsulm")}
    lunch = {"title": "Mittagessen", "start": "2026-12-02T12:00:00+01:00", "end": "2026-12-02T13:00:00+01:00", "location": "Kantine, Ingolstadt", "ai": ai("local")}
    assert classify(audi, co)["needs_car"] and not classify(flight, co)["needs_car"] and not classify(lunch, co)["needs_car"]
    assert classify({"title": "x"}, co) == {"kind": "unknown", "needs_car": False, "reason": "Orca could not read this event yet"}
    p = plan(audi, [flight, audi], co)
    assert p["pickup_query"] == "Stuttgart Flughafen" and p["pickup"] == "2026-12-01T08:30" and p["return"] == "2026-12-01T13:30", p
    p2 = plan({**audi, "start": "2026-12-03T10:00:00+01:00", "end": "2026-12-03T11:00:00+01:00"}, [flight], co)
    assert p2["pickup_query"] == "Ingolstadt Hauptbahnhof" and p2["pickup"] == "2026-12-03T08:00", p2
    f = fit_hours({"pickup": "2026-12-03T06:30", "return": "2026-12-03T19:00", "note": "x"}, "07:30", "18:00")
    assert f["pickup"] == "2026-12-03T07:30" and f["return"] == "2026-12-03T18:00", f
    g = {"max_price_per_day": 100, "allow_electric": False}
    assert not check({"price_day": 510.48, "electric": False}, g)["compliant"]
    assert not check({"price_day": 40, "electric": True}, g)["compliant"] and check({"price_day": 40, "electric": False}, g)["compliant"]
    assert not check({"price_day": 40, "electric": False, "group": "SUV"}, {**g, "exclude_groups": ["SUV"]})["compliant"]
    assert not check({"price_day": 40, "electric": False}, {"electric_only": True})["compliant"]
    # Dienstreise ohne Ort-Feld, mit Hin- und Rückflug: Ort aus dem Urteil, Workshop in Paris gehört zur Reise, Abholung am Flughafen
    paris = {"id": "p", "title": "Dienstreise Paris", "start": "2027-01-28", "end": "2027-01-31", "all_day": True, "location": None, "ai": ai("trip", "Paris")}
    hin = {"id": "h", "title": "Flug MUC-PAR", "start": "2027-01-28T08:00:00+01:00", "end": "2027-01-28T09:45:00+01:00", "location": None,
           "ai": ai("flight", "Paris", {"from": "München", "to": "Paris"})}
    rueck = {"id": "r", "title": "Flug PAR-MUC", "start": "2027-01-30T12:45:00+01:00", "end": "2027-01-30T15:00:00+01:00", "location": None,
             "ai": ai("flight", "München", {"from": "Paris", "to": "München"})}
    meet = {"id": "m", "title": "Workshop", "start": "2027-01-29T10:00:00+01:00", "end": "2027-01-29T12:00:00+01:00", "location": "Rue de Rivoli 1, Paris",
            "ai": ai("trip", "Paris")}
    evs = annotate([paris, hin, rueck, meet])
    assert paris["location"] == "Paris" and paris["location_from"] == "ai"
    assert classify(paris, co)["needs_car"] and not classify(meet, co)["needs_car"] and classify(meet, co)["kind"] == "part"
    pp = plan(paris, evs, co)
    assert pp["pickup_query"] == "Paris Flughafen" and pp["pickup"] == "2027-01-28T10:00" and pp["return"] == "2027-01-30T11:00", pp
    assert check({"price_day": 900, "electric": False}, {"max_price_per_day": None})["compliant"]
    print("trips ok")
