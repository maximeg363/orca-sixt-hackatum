"""Termine verstehen mit dem Modell: Braucht der Termin ein Mietauto, wohin geht es, ist es ein Flug.

Ein Modellaufruf für alle neuen Termine (strukturierte Antwort), das Ergebnis je Termin gemerkt in .trip_cache.json,
damit das Polling nichts kostet. Das Ergebnis steht am Termin als e["ai"], trips.py liest nur dieses Feld.
Orte bekommen Koordinaten per Geocoding (OpenStreetMap Nominatim, gemerkt in .geo_cache.json) und landen in PLACES,
so funktionieren Karte, Strecke und Rückgabe für jede Stadt in jedem Land.
"""

import hashlib
import json
import os
import threading
import time
from pathlib import Path

import httpx

from .config import CLAUDE_MODEL, COMPANY, LLM_BASE, LLM_KEY, LLM_MODEL, PLACES, _claude
from .live import _pause

ROOT = Path(__file__).parent.parent
TRIP_CACHE = ROOT / ".trip_cache.json"
GEO_CACHE = ROOT / ".geo_cache.json"
VERSION = 3  # erhöhen, wenn sich Prompt oder Schema ändern: alte Urteile gelten dann nicht mehr
KINDS = ("trip", "flight", "train", "local", "online", "none")
_lock = threading.Lock()


def _load(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


_trips, _geo = _load(TRIP_CACHE), _load(GEO_CACHE)


def _save_cache(p: Path, data: dict):
    data.update({k: v for k, v in _load(p).items() if k not in data})  # andere Prozesse (zweiter Server, Tests) schreiben dieselbe Datei
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.replace(p)


def _sig(e: dict) -> str:
    keep = {k: e.get(k) for k in ("title", "location", "description", "all_day", "online", "start", "end")}
    if e.get("location_from") == "ai":  # trips.annotate hat das Ziel ins leere Ort-Feld geschrieben: Schlüssel wie vorher
        keep["location"] = None
    return hashlib.sha1(json.dumps([VERSION, COMPANY["home_city"], keep], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


PROMPT = """You decide for each calendar event of a business traveller whether a rental car is needed.
The traveller works at {company} in {home}. Rental cars are picked up from SIXT.

Rules:
- needs_car is true when she has to be physically somewhere away from the office in {home} and a car is the sensible way there or around there:
  customer visits, plant tours, workshops, trade fairs, business trips, supplier meetings in another town or country.
- needs_car is false for video calls, meetings in the office or elsewhere in {home}, focus time, lunch, private items, events without any place,
  and for travel events themselves (a flight or a train ride is not a car booking; the car belongs to the meeting at the destination).
- kind: "trip" (needs a car), "flight" (the event is a flight), "train" (the event is a train ride, e.g. ICE, IC, RE, Bahn), "local" (in {home}), "online" (video call), "none" (anything else).
- destination: the city and country where she has to be, from the location field, the title or the description. Any city in any country.
  Write the city as it is named in German (München, Köln, Wien, Mailand, Paris, Wolfsburg) and the country in English. null if there is no place.
- flight: only for kind "flight" or "train": {{"from": departure city, "to": arrival city}} (German names as above), and destination is the arrival city. null otherwise.
- reason: at most six English words for the traveller, e.g. "Customer visit in Wolfsburg", "Video call", "At the office in {home}".

Events:
{events}

Answer only with JSON, one entry per event, for example:
{{"events": [{{"id": "a", "needs_car": true, "kind": "trip", "destination": {{"city": "Wolfsburg", "country": "Germany"}}, "flight": null, "reason": "Customer visit in Wolfsburg"}},
 {{"id": "b", "needs_car": false, "kind": "flight", "destination": {{"city": "Lissabon", "country": "Portugal"}}, "flight": {{"from": "München", "to": "Lissabon"}}, "reason": "Flight to Lisbon"}},
 {{"id": "c", "needs_car": false, "kind": "train", "destination": {{"city": "Nürnberg", "country": "Germany"}}, "flight": {{"from": "München", "to": "Nürnberg"}}, "reason": "Train to Nuremberg"}}]}}"""


def _ask(batch: list[dict]) -> dict:
    """Ein Modellaufruf für bis zu 40 Termine. {id: Urteil}, leer ohne Modell oder bei Fehler."""
    lines = [json.dumps({"id": e["id"], "title": e.get("title"), "location": e.get("location"), "description": (e.get("description") or "")[:400],
                         "start": e.get("start"), "end": e.get("end"), "all_day": e.get("all_day"), "online": e.get("online"),
                         "attendees": e.get("attendees")}, ensure_ascii=False) for e in batch]
    prompt = PROMPT.format(company=COMPANY["company"], home=COMPANY["home_city"], events="\n".join(lines))
    use_claude = bool(_claude) and time.time() > _pause["claude_until"]
    try:
        if use_claude:
            r = _claude.with_options(timeout=30, max_retries=1).messages.create(
                model=CLAUDE_MODEL, max_tokens=6000, messages=[{"role": "user", "content": prompt}], thinking={"type": "disabled"})
            raw = "".join(getattr(x, "text", "") for x in r.content)
        elif LLM_KEY:
            r = httpx.post(f"{LLM_BASE}/chat/completions", timeout=30, headers={"Authorization": f"Bearer {LLM_KEY}"},
                           json={"model": LLM_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 6000, "temperature": 0})
            r.raise_for_status()
            raw = r.json()["choices"][0]["message"]["content"]
        elif os.environ.get("DEMO") == "1":
            # Offline demo without a model: recorded verdicts for the demo calendar, unknown events stay unread
            rec = json.loads((ROOT / "demo" / "trip_ai.json").read_text())
            data = {"events": [{**rec[e["title"]], "id": e["id"]} for e in batch if e.get("title") in rec]}
        else:
            return {}
        if use_claude or LLM_KEY:
            data = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
    except Exception as err:
        print(f"[trip_ai] Termine verstehen: {type(err).__name__}: {str(err)[:160]}")
        return {}
    out = {}
    for x in data.get("events") or []:
        kind = x.get("kind") if x.get("kind") in KINDS else "none"
        dest = x.get("destination") if isinstance(x.get("destination"), dict) and x["destination"].get("city") else None
        f = x.get("flight") if isinstance(x.get("flight"), dict) else {}
        f = {"from": f.get("from") or f.get("departure"), "to": f.get("to") or f.get("arrival")}
        fl = f if kind in ("flight", "train") and f["to"] else None
        out[str(x.get("id"))] = {"needs_car": bool(x.get("needs_car")) and kind == "trip", "kind": kind,
                                 "destination": dest, "flight": fl, "reason": str(x.get("reason") or "")[:60]}
    return out


def understand(events: list[dict]) -> list[dict]:
    """Ergänzt jeden Termin in place um e["ai"] (Urteil des Modells) und e["dest"] (Ortsschlüssel in PLACES).
    Ohne Modell steht dort ehrlich, dass Orca den Termin nicht lesen konnte (kein Regel-Rückfall)."""
    with _lock:
        todo = [e for e in events if _sig(e) not in _trips]
        for i in range(0, len(todo), 40):
            got = _ask(todo[i:i + 40])
            for e in todo[i:i + 40]:
                if e["id"] in got:
                    _trips[_sig(e)] = got[e["id"]]
            if got:
                _save_cache(TRIP_CACHE, _trips)
    for e in events:
        ai = _trips.get(_sig(e))
        e["ai"] = ai or {"needs_car": False, "kind": "unknown", "destination": None, "flight": None,
                         "reason": "Orca could not read this event yet"}
        d = e["ai"].get("destination")
        e["dest"] = place(f"{d['city']}, {d.get('country') or ''}".strip(", ")) if d else None
    return events


def place(text: str) -> str | None:
    """Ortsschlüssel (kleingeschriebener deutscher Stadtname) für eine Stadt oder Adresse, Koordinaten stehen dann in PLACES.
    Geocoding über Nominatim, gemerkt. None, wenn der Ort nicht zu finden ist."""
    q = (text or "").strip()
    if not q:
        return None
    if q.lower() in PLACES:
        return q.lower()
    if q.lower() not in _geo:
        try:
            r = httpx.get("https://nominatim.openstreetmap.org/search", timeout=6, headers={"User-Agent": "orca-hackathon-demo"},
                          params={"q": q, "format": "jsonv2", "addressdetails": 1, "limit": 1, "accept-language": "de"})
            hit = (r.json() or [None])[0] if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return None  # Netz weg: nicht merken, beim nächsten Mal neu fragen
        a = (hit or {}).get("address") or {}
        city = a.get("city") or a.get("town") or a.get("village") or a.get("municipality") or a.get("county") or (hit or {}).get("name")
        _geo[q.lower()] = [city.lower(), float(hit["lat"]), float(hit["lon"])] if hit and city else None
        _save_cache(GEO_CACHE, _geo)
    got = _geo[q.lower()]
    if not got:
        return None
    PLACES.setdefault(got[0], [got[1], got[2]])
    return got[0]
