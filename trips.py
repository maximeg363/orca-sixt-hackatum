"""Fachlogik: Welche Termine brauchen ein Auto, wo und wann wird abgeholt, passt ein Angebot zur Richtlinie.
Reine Funktionen ohne I/O, damit sie testbar und vom Backend getrennt bleiben."""

import re
from datetime import date, datetime, timedelta


# Flughafen-Codes in Termintiteln wie "Flug MUC-PAR". ponytail: kleine Liste, bei Bedarf ergänzen.
IATA = {"MUC": "München", "PAR": "Paris", "CDG": "Paris", "ORY": "Paris", "HAM": "Hamburg", "DUS": "Düsseldorf", "BER": "Berlin",
        "STR": "Stuttgart", "FRA": "Frankfurt", "CGN": "Köln", "NUE": "Nürnberg", "HAJ": "Hannover", "LEJ": "Leipzig", "DRS": "Dresden",
        "BRE": "Bremen", "FDH": "Friedrichshafen", "FMM": "Memmingen", "VIE": "Wien", "ZRH": "Zürich", "LHR": "London", "LON": "London",
        "AMS": "Amsterdam", "MAD": "Madrid", "BCN": "Barcelona", "MXP": "Mailand", "MIL": "Mailand", "FCO": "Rom", "ROM": "Rom"}
TRIP_WORDS = r"(?:Dienstreise|Geschäftsreise|Reise|Kundenbesuch|Messe)"


def title_city(title: str) -> str | None:
    """Stadt aus Titeln wie "Dienstreise Paris" oder "Dienstreise Hamburg: Nordhafen Reederei" (Ort-Feld oft leer)."""
    m = re.match(rf"\s*{TRIP_WORDS}\s+(?:nach\s+|in\s+)?([A-ZÄÖÜ][\wäöüß.-]*)", title or "")
    return m.group(1).rstrip(".-") if m else None


def flight_route(title: str) -> tuple[str | None, str] | None:
    """(von, nach) aus "Flug LH 2072 München - Hamburg", "Flug MUC-PAR" oder "Flug LH 2140 München nach Stuttgart"."""
    if not (title or "").lower().startswith("flug"):
        return None
    t = re.sub(r"^\s*Flug\s+", "", title, flags=re.I)
    t = re.sub(r"^[A-Z0-9]{2}\s?\d{2,4}\s+", "", t).strip()  # Flugnummer
    city = lambda x: IATA.get(x.strip().upper(), x.strip().split()[0] if x.strip() else x)
    if m := re.search(r"nach\s+([A-ZÄÖÜ][\wäöüß-]+)", t):
        frm = re.search(r"(?:von\s+)?([A-ZÄÖÜ][\wäöüß-]+)\s+nach", t)
        return (city(frm.group(1)) if frm else None), city(m.group(1))
    parts = [x for x in re.split(r"\s*[-–>/]\s*", t) if x]
    return (city(parts[0]), city(parts[-1])) if len(parts) >= 2 else None


def annotate(events: list[dict]) -> list[dict]:
    """Ergänzt Kalendertermine in place: Ort aus dem Titel, wenn das Ort-Feld leer ist (location_from = "title"),
    und part_of für Termine, die innerhalb einer ganztägigen Dienstreise in derselben Stadt liegen (die Reise ist dann die Fahrt)."""
    for e in events:
        if not e.get("location") and not e.get("online") and (c := title_city(e.get("title", ""))):
            e["location"], e["location_from"] = c, "title"
    umbrellas = [t for t in events if t.get("all_day") and t.get("location")]
    for e in events:
        if e.get("all_day") or not e.get("location") or e["title"].lower().startswith("flug"):
            continue
        t = next((t for t in umbrellas if t["start"] <= e["start"][:10] < t["end"] and t["location"].lower() in e["location"].lower()), None)
        if t:
            e["part_of"], e["part_title"] = t["id"], t["title"]
    return events


def classify(e: dict, company: dict) -> dict:
    """Ergänzt pro Termin, ob ein Mietwagen nötig ist und warum."""
    loc = e.get("location") or ""
    if e.get("part_of"):
        return {"kind": "part", "needs_car": False, "reason": f"Teil von {e.get('part_title') or 'einer Dienstreise'}"}
    if e.get("online") and not loc:
        return {"kind": "online", "needs_car": False, "reason": "Videocall"}
    if not loc:
        return {"kind": "none", "needs_car": False, "reason": "Kein Ort"}
    if e["title"].lower().startswith("flug"):
        return {"kind": "flight", "needs_car": False, "reason": "Anreise per Flug"}
    if company["home_city"].lower() in loc.lower():
        return {"kind": "local", "needs_car": False, "reason": f"Am Firmenstandort {company['home_city']}"}
    return {"kind": "trip", "needs_car": True, "reason": "Auswärtstermin"}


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
        dest = (e.get("location") or "").lower()
        flights = [(f, r) for f in events if not f.get("all_day") and (r := flight_route(f["title"]))]
        out = next((f for f, r in flights if _dt(f["start"]).date() == start and r[1].lower() in dest), None)
        if out:  # Hinflug am ersten Tag: Abholung am Zielflughafen, Rückgabe vor dem Rückflug
            city = flight_route(out["title"])[1]
            back = next((f for f, r in flights if _dt(f["start"]).date() == end and r[0] and r[0].lower() == city.lower()), None)
            pickup = _clamp(_dt(out["end"]) + timedelta(minutes=30), 6, 22)
            ret = _clamp(_dt(back["start"]) - timedelta(minutes=90), 6, 22) if back else None
            note = f"Du landest am {start:%d.%m.} um {_dt(out['end']):%H:%M} in {city}, Abholung direkt am Flughafen."
            if back:
                note += f" Rückgabe vor deinem Rückflug um {_dt(back['start']):%H:%M}."
            return {"pickup_query": f"{city} Flughafen", "pickup": f"{pickup:%Y-%m-%dT%H:%M}",
                    "return": f"{ret:%Y-%m-%dT%H:%M}" if ret else f"{end}T18:00", "note": note}
        return {
            "pickup_query": company["home_branch_query"],
            "pickup": f"{start}T08:00",
            "return": f"{end}T18:00",
            "note": f"Abholung am Firmenstandort {company['home_city']}, mehrtägiger Termin.",
        }
    start, end = _dt(e["start"]), _dt(e["end"])
    flight = next((f for f in events
                   if f["title"].lower().startswith("flug") and not f.get("all_day")
                   and _dt(f["start"]).date() == start.date() and _dt(f["end"]) <= start), None)
    m = flight and re.search(r"nach\s+([A-ZÄÖÜ][\wäöüß-]+)", flight["title"])
    if m:
        city = m.group(1)
        pickup = _clamp(_dt(flight["end"]) + timedelta(minutes=30), 6, 22)
        query, note = f"{city} Flughafen", f"Du landest um {_dt(flight['end']):%H:%M} in {city}, Abholung direkt am Flughafen."
    else:
        pickup = _clamp(start - timedelta(hours=2), 6, 22)
        query, note = company["home_branch_query"], f"Abholung am Firmenstandort {company['home_city']}, rund 2 Stunden Fahrt eingeplant."
    ret = _clamp(end + timedelta(hours=2), 6, 22)
    return {"pickup_query": query, "pickup": f"{pickup:%Y-%m-%dT%H:%M}", "return": f"{ret:%Y-%m-%dT%H:%M}", "note": note}


def fit_hours(p: dict, opens: str | None, closes: str | None) -> dict:
    """Verschiebt Abholung/Rückgabe in die Öffnungszeiten der Station ('HH:MM'). SIXT lehnt sonst ab."""
    if not opens or not closes:
        return p
    p = dict(p)
    if p["pickup"][11:16] < opens:
        p["pickup"] = p["pickup"][:11] + opens
        p["note"] += f" Die Station öffnet erst um {opens} Uhr."
    if p["return"][11:16] > closes:
        p["return"] = p["return"][:11] + closes
        p["note"] += f" Rückgabe bis {closes} Uhr, dann schließt die Station."
    return p


GROUPS = {"SUV": "SUVs", "CONVERTIBLE": "Cabrios", "COUPE": "Coupés", "VAN": "Transporter", "STATION_WAGON": "Kombis", "SEDAN": "Limousinen"}


def check(offer: dict, guidelines: dict) -> dict:
    """Richtlinien-Check: deterministisch, nicht das LLM."""
    mx = guidelines.get("max_price_per_day")
    if mx and offer["price_day"] > mx:
        return {"compliant": False, "reason": f"Über dem Budget von {mx:g} € pro Tag"}
    if offer["electric"] and not guidelines.get("allow_electric", True):
        return {"compliant": False, "reason": "E-Autos sind laut Firmenregel ausgeschlossen"}
    if guidelines.get("electric_only") and not offer["electric"]:
        return {"compliant": False, "reason": "Laut Firmenregel nur E-Autos"}
    if offer.get("group") in guidelines.get("exclude_groups", []):
        return {"compliant": False, "reason": f"{GROUPS.get(offer['group'], offer['group'])} sind laut Firmenregel ausgeschlossen"}
    return {"compliant": True, "reason": "Im Budget" if mx else "Passt zu den Firmenregeln"}


if __name__ == "__main__":
    co = {"home_city": "Ingolstadt", "home_branch_query": "Ingolstadt Hauptbahnhof"}
    flight = {"title": "Flug LH 2140 München nach Stuttgart", "start": "2026-12-01T07:10:00+01:00", "end": "2026-12-01T08:15:00+01:00", "location": "Flughafen München"}
    audi = {"title": "Kundentermin Audi", "start": "2026-12-01T10:00:00+01:00", "end": "2026-12-01T11:30:00+01:00", "location": "Audi AG, Neckarsulm"}
    lunch = {"title": "Mittagessen", "start": "2026-12-02T12:00:00+01:00", "end": "2026-12-02T13:00:00+01:00", "location": "Kantine, Ingolstadt"}
    assert classify(audi, co)["needs_car"] and not classify(flight, co)["needs_car"] and not classify(lunch, co)["needs_car"]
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
    # Dienstreise ohne Ort-Feld, mit Hin- und Rückflug (echter Fall aus dem Testkalender)
    assert title_city("Dienstreise Paris") == "Paris" and title_city("Dienstreise Hamburg: Nordhafen Reederei") == "Hamburg"
    assert flight_route("Flug MUC-PAR") == ("München", "Paris") and flight_route("Flug LH 2072 München - Hamburg") == ("München", "Hamburg")
    assert flight_route("Flug LH 2140 München nach Stuttgart") == ("München", "Stuttgart")
    paris = {"id": "p", "title": "Dienstreise Paris", "start": "2027-01-28", "end": "2027-01-31", "all_day": True, "location": None}
    hin = {"id": "h", "title": "Flug MUC-PAR", "start": "2027-01-28T08:00:00+01:00", "end": "2027-01-28T09:45:00+01:00", "location": None}
    rueck = {"id": "r", "title": "Flug PAR-MUC", "start": "2027-01-30T12:45:00+01:00", "end": "2027-01-30T15:00:00+01:00", "location": None}
    meet = {"id": "m", "title": "Workshop", "start": "2027-01-29T10:00:00+01:00", "end": "2027-01-29T12:00:00+01:00", "location": "Rue de Rivoli 1, Paris"}
    evs = annotate([paris, hin, rueck, meet])
    assert classify(paris, co)["needs_car"] and not classify(meet, co)["needs_car"] and classify(meet, co)["kind"] == "part"
    pp = plan(paris, evs, co)
    assert pp["pickup_query"] == "Paris Flughafen" and pp["pickup"] == "2027-01-28T10:00" and pp["return"] == "2027-01-30T11:00", pp
    assert check({"price_day": 900, "electric": False}, {"max_price_per_day": None})["compliant"]
    print("trips ok")
