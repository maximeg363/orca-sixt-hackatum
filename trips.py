"""Fachlogik: Welche Termine brauchen ein Auto, wo und wann wird abgeholt, passt ein Angebot zur Richtlinie.
Reine Funktionen ohne I/O, damit sie testbar und vom Backend getrennt bleiben."""

import re
from datetime import date, datetime, timedelta


def classify(e: dict, company: dict) -> dict:
    """Ergänzt pro Termin, ob ein Mietwagen nötig ist und warum."""
    loc = e.get("location") or ""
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
    assert check({"price_day": 900, "electric": False}, {"max_price_per_day": None})["compliant"]
    print("trips ok")
