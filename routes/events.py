"""Termine: Google-Kalender oder Demo-Kalender (MOCK_CALENDAR=1), /api/events und das Einzelangebot je Termin."""

import json
import time
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, HTTPException, Request

import cases
import rules
import sixt
import trips

from .auth import MOCK_CALENDAR, SESSIONS, access_token, session_id
from .common import BERLIN, COMPANY, ROOT
from .signals import CALENDAR

router = APIRouter()


def simplify(e: dict) -> dict:
    start, end = e.get("start", {}), e.get("end", {})
    return {
        "id": e["id"],
        "title": e.get("summary") or "(no title)",
        "start": start.get("dateTime") or start.get("date"),
        "end": end.get("dateTime") or end.get("date"),
        "all_day": "date" in start,
        "location": e.get("location"),
        "online": bool(e.get("hangoutLink") or e.get("conferenceData")),
        "attendees": len(e.get("attendees", [])),
        "description": (e.get("description") or "")[:600],  # Kontext für das Modell beim Vorschlag (cases._think_intro)
        "link": e.get("htmlLink"),
    }


def mock_events() -> list[dict]:
    """Demo-Termine relativ zu heute, damit sie immer in den nächsten 4 Wochen liegen."""
    today = trips.demo_day0(datetime.now(BERLIN).date())  # Tag 0 ist ein Montag: die Termine fallen nie aufs Wochenende
    out = []
    for i, m in enumerate(json.loads((ROOT / "demo" / "calendar.json").read_text())):
        day = today + timedelta(days=m["day"])
        if m.get("all_day"):
            start, end = day.isoformat(), (today + timedelta(days=m.get("end_day", m["day"]) + 1)).isoformat()
        else:
            at = lambda hhmm: datetime.combine(day, datetime.strptime(hhmm, "%H:%M").time(), BERLIN).isoformat()
            start, end = at(m["start"]), at(m["end"])
        out.append({
            "id": f"demo-{i}",
            "title": m["title"],
            "start": start,
            "end": end,
            "all_day": bool(m.get("all_day")),
            "location": m.get("location"),
            "online": bool(m.get("online")),
            "attendees": m.get("attendees", 0),
            "description": m.get("description", ""),
            "link": None,
        })
    return out


def fetch_events(request: Request) -> tuple[str, list[dict]]:
    """(source, events) der nächsten 12 Wochen. Wirft 401, wenn kein Kalender verbunden ist."""
    if MOCK_CALENDAR:
        evs = trips.annotate(cases.understand(mock_events()))  # das Modell entscheidet Auto ja oder nein und das Ziel
        CALENDAR.observe(evs, lambda e: trips.classify(e, COMPANY))
        return "demo", evs
    sid = session_id(request)
    if not sid:
        raise HTTPException(401, "Not connected")
    now = datetime.now(timezone.utc)
    r = httpx.get(
        "https://www.googleapis.com/calendar/v3/calendars/primary/events",
        headers={"Authorization": f"Bearer {access_token(sid)}"},
        params={
            "timeMin": now.isoformat(),
            "timeMax": (now + timedelta(weeks=12)).isoformat(),
            "singleEvents": "true",
            "orderBy": "startTime",
            "maxResults": 250,
        },
    )
    if r.status_code == 401:
        SESSIONS.pop(sid, None)
        raise HTTPException(401, "Connection expired")
    r.raise_for_status()
    evs = [simplify(e) for e in r.json().get("items", []) if e.get("status") != "cancelled"]
    trips.annotate(cases.understand(evs))  # Modell: Auto ja oder nein, Ziel, Flug; Code: Termine innerhalb einer Dienstreise gehören zu ihr
    CALENDAR.observe(evs, lambda e: trips.classify(e, COMPANY))  # Änderungen seit dem letzten Abruf werden Signale
    return "google", evs


@router.get("/api/events")
def events(request: Request):
    source, evs = fetch_events(request)
    return {"source": source, "events": [{**e, "trip": trips.classify(e, COMPANY)} for e in evs]}


def simplify_offer(o: dict) -> dict:
    img = (o.get("vehicle_images_v2") or [{}])[0].get("images", [{}])[0]
    return {
        "id": o["offer_id"],
        "acriss": o["offer_id"][:4],
        "title": o["title"],
        "subtitle": o.get("subtitle"),
        "image": img.get("medium_url"),
        "price_day": o["price_per_day"]["display_amount"]["value"],
        "price_total": o["price_total"]["display_amount"]["value"],
        "currency": o["price_total"]["display_amount"]["currency_code"],
        "electric": o.get("is_electric", False),
        "passengers": o.get("passengers_count"),
        "bags": o.get("bags_count"),
        "transmission": o.get("transmission_display"),
        "group": o.get("group_type", ""),
    }


def opening_hours(loc: dict) -> tuple[str, str] | None:
    """(öffnet, schließt) als 'HH:MM'. ponytail: nimmt das erste Zeitfenster, Wochentage ignoriert."""
    segs = [seg for s in loc.get("opening_hours", {}).get("summaries", []) for seg in s.get("opening_hours_segments", [])]
    return (segs[0]["start"][:5], segs[0]["end"][:5]) if segs else None


# ponytail: Angebote 10 min im Speicher, weil SIXT-Angebote schnell verfallen und der MCP nicht für Last gedacht ist
OFFER_CACHE: dict[str, tuple[float, dict]] = {}


@router.get("/api/events/{event_id}/offer")
def event_offer(event_id: str, request: Request):
    _, evs = fetch_events(request)
    e = next((x for x in evs if x["id"] == event_id), None)
    if not e:
        raise HTTPException(404, "Event not found")
    if not trips.classify(e, COMPANY)["needs_car"]:
        raise HTTPException(400, "This event does not need a rental car")
    key = f"{event_id}|{e['start']}"
    if key in OFFER_CACHE and time.time() - OFFER_CACHE[key][0] < 600:
        return OFFER_CACHE[key][1]
    p = trips.plan(e, evs, COMPANY)
    try:
        branch = sixt.find_branch(p["pickup_query"])
        if not branch:
            raise HTTPException(502, f"No SIXT branch found for {p['pickup_query']}")
        hours = opening_hours(branch)
        p = trips.fit_hours(p, *(hours or (None, None)))
        raw = sixt.offers(branch["location_id"], p["pickup"], p["return"])
    except (httpx.HTTPError, RuntimeError) as err:
        raise HTTPException(502, f"SIXT is not reachable: {err}")
    g = rules.guidelines(COMPANY["employee"]["id"])
    all_offers = [{**o, **trips.check(o, g)} for o in map(simplify_offer, raw)]
    compliant = sorted((o for o in all_offers if o["compliant"]), key=lambda o: o["price_day"])
    result = {
        "event_id": event_id,
        "station": {"id": branch["location_id"], "title": branch["title"], "type": branch.get("type"), "hours": f"{hours[0]} to {hours[1]}" if hours else None},
        "pickup": p["pickup"],
        "return": p["return"],
        "note": p["note"],
        "suggestion": (compliant or all_offers or [None])[0],
        "alternatives": compliant[1:4],
        "guidelines": g,
        "employee": COMPANY["employee"],
    }
    OFFER_CACHE[key] = (time.time(), result)
    return result

