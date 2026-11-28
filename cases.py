"""Buchungs-Chats: ein Case pro Auswärtstermin.

Jeder Case hat sofort einen Buchungsvorschlag (trips.plan + SIXT-Angebote), einen Chat mit Widgets,
der die Buchung anpasst, einen Checkout und die Freigabe durch den Chef.
Baut auf sixt.call und trips.* auf. State im Speicher: Neustart = Demo-Reset.

Agent: mit ANTHROPIC_API_KEY antwortet Claude über die Anthropic API und ruft Tools auf,
sonst mit LLM_GW_API_KEY ein Modell über den SIXT-Gateway.
Ohne Key oder bei Fehlern übernimmt ein regelbasierter Agent mit denselben Tools (Plan B für die Bühne).
"""

import difflib
import json
import math
import os
import random
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import httpx

import charging
import memory
import rules
import sixt
import trips

DEMO = Path(__file__).with_name("demo")
COMPANY = json.loads((DEMO / "company.json").read_text())
CHAT = json.loads((DEMO / "chat.json").read_text())
G = rules.guidelines(COMPANY["employee"]["id"])  # lebendes Dict: Regeländerungen des Chefs wirken sofort
EMP = COMPANY["employee"]
PLACES = CHAT["places"]
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
# Für "Extras zum Termin" (Regeln als Plan B): Ziele im Ausland und Ziele, an denen im Winter Schnee liegen kann
ABROAD = {"salzburg": "Austria", "wien": "Austria", "zürich": "Switzerland"}
SNOW = {"friedrichshafen": "on Lake Constance", "salzburg": "at the edge of the Alps", "zürich": "at the edge of the Alps", "freiburg": "by the Black Forest",
        "hof": "by the Fichtel Mountains", "bayreuth": "by the Fichtel Mountains"}

LLM_KEY = os.environ.get("LLM_GW_API_KEY", "")
LLM_BASE = os.environ.get("LLM_GW_BASE_URL", "https://llm.orange.sixt.com/v1")
LLM_MODEL = os.environ.get("LLM_MODEL", "claude-haiku-5.5")
MOCK_LLM = os.environ.get("MOCK_LLM") == "1"
# ORCA_ANTHROPIC_API_KEY hat Vorrang, weil ein ANTHROPIC_API_KEY aus der Shell sonst die .env überstimmt
CLAUDE_KEY = os.environ.get("ORCA_ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5")  # Projektentscheidung: schnelles Modell, siehe CLAUDE.md
CLAUDE_EFFORT = os.environ.get("ANTHROPIC_EFFORT", "low")
_claude = None
if CLAUDE_KEY and not MOCK_LLM:
    try:
        import anthropic
        _claude = anthropic.Anthropic(api_key=CLAUDE_KEY, timeout=25.0, max_retries=1)
    except ImportError:  # Paket fehlt: Gateway oder Regel-Agent übernehmen
        _claude = None

CASES: dict[str, dict] = {}
LOCK = threading.RLock()
_stations: dict[str, tuple[float, dict]] = {}
_queries: dict[str, list[dict]] = {}
_offers: dict[str, tuple[float, list[dict]]] = {}
_pool = ThreadPoolExecutor(max_workers=4)
_pages = ThreadPoolExecutor(max_workers=8)
_vars = ThreadPoolExecutor(max_workers=5)  # Sparhebel: Varianten parallel rechnen (eigener Pool, weil offers_for selbst _pages nutzt)
# Stationen, die für eine Dienstreise mit Pkw nicht taugen (Lkw-Zentrum, US-Militär, Privatflieger, Teststation)
BAD_STATION = re.compile(r"truck|lkw|aafes|military|barracks|\bpatch\b|\btest\b|\bgat\b|privatflughafen", re.I)
_cur = threading.local()  # Case, an dem dieser Request gerade arbeitet (für das Live-Protokoll)
STEP_LABELS = {
    "change_trip": "Changing station and times", "find_cars": "Searching cars at the station", "select_car": "Putting the car into the booking",
    "set_protection": "Changing the protection package", "set_mileage": "Changing the mileage package", "set_extra": "Changing an extra",
    "ev_route": "Calculating route and charging stops", "show": "Gathering the details", "answer_question": "Taking your answer",
    "note_for_approver": "Writing down the reason for your manager",
    "suggest_extras": "Picking extras for this trip", "add_stop": "Recalculating the route with the extra stop",
    "find_savings": "Checking cheaper options at SIXT", "approval_brief": "Preparing the request for your manager",
    "return_options": "Checking return options at SIXT",
}


def _step(text: str):
    """Ein Schritt im Live-Protokoll des laufenden Chat-Zugs. Die UI zeigt die Schritte, während der Agent arbeitet."""
    c = getattr(_cur, "case", None)
    if c is None:
        return
    steps = c.setdefault("activity", [])
    if not steps or steps[-1]["text"] != text:
        steps.append({"at": time.time(), "text": text})


def _begin(c: dict, first: str):
    c["activity"], c["busy"] = [], True
    c["say"], c["saying"] = "", False  # Live-Text der Antwort, die gerade entsteht (Streaming)
    _cur.case = c
    _step(first)


def _end(c: dict):
    c["busy"], c["saying"] = False, False
    _cur.case = None


def activity(c: dict) -> dict:
    """Live-Protokoll des laufenden Zugs. text: die Antwort, soweit das Modell sie schon geschrieben hat, writing: es schreibt gerade."""
    return {"busy": bool(c.get("busy")), "steps": [s["text"] for s in c.get("activity") or []],
            "text": c.get("say") or "", "writing": bool(c.get("saying")),
            "voices": dict(c.get("voices") or {})}  # Nachrichten, deren Text das Modell gerade nachträglich schreibt (_voice): id auf Text bisher


def _join(a: str, b: str) -> str:
    """Text aus mehreren Tool-Runden läuft zu einer Antwort zusammen, ohne Wiederholung."""
    a, b = (a or "").strip(), (b or "").strip()
    return a if not b or b in a else b if not a or a in b else f"{a} {b}"
_pause = {"claude_until": 0.0}


# ---------- kleine Helfer ----------

def eur(x: float) -> str:
    return ("-" if x < 0 else "") + f"€{abs(x):,.2f}"


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s[:16])


def _iso(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M")


def _day(d: datetime) -> str:
    return f"{DAYS[d.weekday()]}, {d.day} {MONTHS[d.month - 1]}"


def _when(s: str) -> str:
    d = _dt(s)
    return f"{_day(d)} {d:%H:%M}"


def _days(pickup: str, ret: str) -> int:
    return max(1, math.ceil((_dt(ret) - _dt(pickup)).total_seconds() / 86400))


def _km(a, b) -> float:
    """Grobe Straßendistanz: Luftlinie mal 1,25."""
    la1, lo1, la2, lo2 = map(math.radians, [a[0], a[1], b[0], b[1]])
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h)) * 1.25


_routes: dict[str, dict | None] = {}


def road(a, b) -> dict | None:
    """Echte Straßenroute zwischen zwei Punkten (lat, lon) über den freien Routendienst OSRM auf OpenStreetMap-Daten.
    Liefert km, Minuten und die Linie für die Karte. None, wenn der Dienst nicht antwortet: dann gilt die Schätzung."""
    key = f"{a[0]:.3f},{a[1]:.3f};{b[0]:.3f},{b[1]:.3f}"
    if key not in _routes:
        out = None
        try:
            r = httpx.get(f"https://router.project-osrm.org/route/v1/driving/{a[1]:.5f},{a[0]:.5f};{b[1]:.5f},{b[0]:.5f}",
                          params={"overview": "full", "geometries": "geojson"}, timeout=6, headers={"User-Agent": "orca-demo"})
            rt = r.json()["routes"][0]
            # volle Geometrie, auf rund 320 Punkte ausgedünnt: die Linie folgt der Straße auf der Karte, bleibt aber klein
            line = [[round(q[1], 5), round(q[0], 5)] for q in rt["geometry"]["coordinates"]]
            if len(line) > 340:
                line = line[:-1:len(line) // 320] + [line[-1]]
            out = {"km": rt["distance"] / 1000, "min": rt["duration"] / 60, "line": line}
        except Exception:
            out = None
        _routes[key] = out
    return _routes[key]


def _measure(c: dict, st: dict):
    """Strecke und Fahrzeit Station zum Termin: echte Route, sonst Luftlinie mal 1,25."""
    dest = c.get("dest")
    if not dest or not st.get("lat"):
        return
    a, b = (st["lat"], st["lon"]), tuple(PLACES[dest])
    r = road(a, b)
    if r:
        c["oneway_km"], c["drive_min"], c["route"] = r["km"], r["min"], {"line": r["line"], "real": True, "from": list(a), "to": list(b)}
    else:
        c["oneway_km"], c["drive_min"] = _km(a, b), None
        c["route"] = {"line": [list(a), list(b)], "real": False, "from": list(a), "to": list(b)}


def _map_places(lines: list, marks: list) -> list[dict]:
    """Größere Orte entlang und um die Strecke für die Karte im Chat. Die Karte blendet die Ortsnamen der Kacheln aus
    und setzt stattdessen wenige eigene: die wichtigsten zuerst, ohne die Orte, an denen schon ein Marker steht.
    Quelle: demo/orte.json (Name, Breite, Länge, Gewicht, rund 350 Orte), sonst die Orte aus demo/chat.json.
    Die UI zeigt davon höchstens acht, und nur, was frei steht. Die Datei wird einmal je Serverstart gelesen."""
    pts = [p for line in lines for p in line[::max(1, len(line) // 60)]]
    if not pts:
        return []
    if not hasattr(_map_places, "orte"):
        try:
            _map_places.orte = json.loads((DEMO / "orte.json").read_text())["orte"]
        except Exception:
            _map_places.orte = [[k.title(), v[0], v[1], 0.5] for k, v in PLACES.items()]
    lats, lons = [p[0] for p in pts], [p[1] for p in pts]
    # Ausschnitt der Karte (Seitenverhältnis 2:1, die Strecke füllt Breite oder Höhe), etwas großzügig gerechnet
    wide = max((max(lons) - min(lons)) * 0.66 * 1.15, (max(lats) - min(lats)) * 3.8, 0.2)
    mid = ((max(lats) + min(lats)) / 2, (max(lons) + min(lons)) / 2)
    box = (mid[0] - wide * 0.3, mid[0] + wide * 0.3, mid[1] - wide / 0.66 / 2, mid[1] + wide / 0.66 / 2)
    out = []
    for name, lat, lon, weight in _map_places.orte:
        if not (box[0] <= lat <= box[1] and box[2] <= lon <= box[3]) or any(_km((lat, lon), mk) / 1.25 < 6 for mk in marks):
            continue
        out.append((-weight, {"name": name, "lat": lat, "lon": lon}))
    return [p for _, p in sorted(out, key=lambda t: t[0])[:30]]


def _city(text: str, skip: str = "") -> str | None:
    """Erster bekannter Ort im Text (Schlüssel aus demo/chat.json)."""
    t = _en_places((text or "").lower())
    # ganze Wörter: "Hauptbahnhof" ist nicht die Stadt Hof
    hits = [(m[-1].start(), k) for k in PLACES if k != skip and k in t and (m := list(re.finditer(rf"\b{re.escape(k)}\b", t)))]
    return max(hits)[1] if hits else None


def _msg(role: str, text: str, widgets: list | None = None, chips: list | None = None) -> dict:
    return {"id": uuid.uuid4().hex[:10], "role": role, "text": text, "widgets": widgets or [], "chips": chips or [], "at": time.time()}


# ---------- SIXT: Stationen und Angebote (gecacht) ----------

def _hours(loc: dict) -> list[dict]:
    out = []
    for s in (loc.get("opening_hours") or {}).get("summaries", []):
        segs = s.get("opening_hours_segments") or []
        if segs and s.get("start_day", 8) <= 7:
            close = segs[-1]["end"][:5]
            out.append({"from": s["start_day"] - 1, "to": min(s["end_day"], 7) - 1, "open": segs[0]["start"][:5],
                        "close": "24:00" if close == "00:00" else close})
    return out


def _hours_text(hours: list[dict]) -> str:
    if not hours:
        return "Opening hours unknown"
    return ", ".join(
        f"{DAYS[h['from']] if h['from'] == h['to'] else DAYS[h['from']] + '-' + DAYS[h['to']]} {h['open']}-{h['close']}" for h in hours)


def _window(st: dict, d: datetime) -> tuple[str, str] | None:
    """(öffnet, schließt) am Tag von d. None = geschlossen."""
    for h in st["hours"]:
        if h["from"] <= d.weekday() <= h["to"]:
            return h["open"], h["close"]
    return None


def _is_open(st: dict, s: str) -> bool:
    if not st["hours"]:
        return True  # unbekannt: nicht blockieren
    d = _dt(s)
    w = _window(st, d)
    return bool(w) and w[0] <= d.strftime("%H:%M") <= w[1]


def _hm(t: str) -> str:
    return "23:59" if t == "24:00" else t


def _before(t: str, minutes: int = 30) -> str:
    h, m = map(int, t.split(":"))
    total = h * 60 + m - minutes
    return f"{total // 60:02d}:{total % 60:02d}"


def _open_day(st: dict, d: datetime, step: int) -> tuple[datetime, tuple[str, str]] | None:
    """Nächster offener Tag vor (step -1) oder nach (step 1) d."""
    for _ in range(6):
        d += timedelta(days=step)
        w = _window(st, d)
        if w:
            return d, w
    return None


def _fit(st: dict, s: str, which: str) -> str:
    """Schiebt eine Zeit in die Öffnungszeiten der Station. SIXT lehnt Abholung und Rückgabe außerhalb ab."""
    if not st["hours"] or _is_open(st, s):
        return s
    d = _dt(s)
    w = _window(st, d)
    if w:
        return f"{d:%Y-%m-%d}T{_hm(w[0] if d.strftime('%H:%M') < w[0] else w[1])}"
    other = _open_day(st, d, -1 if which == "pickup" else 1)
    if not other:
        return s
    return f"{other[0]:%Y-%m-%d}T{_before(other[1][1]) if which == 'pickup' else other[1][0]}"


def _station(loc: dict) -> dict:
    """SIXT-Station mit Auswahl-ID, Adresse und Koordinaten (20 min gecacht)."""
    sid = loc["location_id"]
    hit = _stations.get(sid)
    if hit and time.time() - hit[0] < 1200:
        return hit[1]
    sel = sixt.call("SelectLocation", {"location_id": sid})
    pos = sel.get("position") or {}
    hrs = _hours(loc)
    st = {"id": sid, "title": loc.get("title", ""), "type": loc.get("type", ""), "hours": hrs, "hours_text": _hours_text(hrs),
          "selection": sel["location_selection_id"], "address": sel.get("formatted_address", ""),
          "lat": pos.get("latitude"), "lon": pos.get("longitude"), "_loc": loc}
    _stations[sid] = (time.time(), st)
    return st


def find_stations(query: str) -> list[dict]:
    q = query.lower().strip()
    if q not in _queries:
        res = sixt.call("SuggestLocations", {"query": query})
        _queries[q] = [s["location"] for s in res.get("suggestions", []) if s["location"].get("is_sixt_branch")]
    return _queries[q]


def find_station(query: str) -> dict | None:
    locs = find_stations(query)
    if not locs:
        return None
    q = query.lower()
    want = "airport" if ("flughafen" in q or "airport" in q) else "train_station" if ("bahnhof" in q or "hbf" in q or "station" in q) else ""
    return _station(next((l for l in locs if l.get("type") == want), locs[0]))


def _rst(b: dict) -> dict:
    """Rückgabestation der Buchung. Ohne eigenes Feld b['return_station'] ist es die Abholstation (Einweg nur, wenn es gesetzt ist)."""
    return b.get("return_station") or b["station"]


def _okey(b: dict) -> str:
    """Cache-Schlüssel der Angebote: Abholstation, Zeitraum und bei Einweg die Rückgabestation."""
    rs = b.get("return_station")
    return f"{b['station']['id']}|{b['pickup']}|{b['return']}" + (f"|r{rs['id']}" if rs and rs["id"] != b["station"]["id"] else "")


def _station_by_id(sid: str) -> dict | None:
    """Station zu einer ID, die schon in einer Suche vorkam (Widgets schicken nur die ID zurück)."""
    hit = _stations.get(sid)
    if hit and time.time() - hit[0] < 1200:
        return hit[1]
    loc = next((l for ls in list(_queries.values()) for l in ls if l["location_id"] == sid), None)
    if loc:
        return _station(loc)
    sel = _safe(lambda: sixt.call("SelectLocation", {"location_id": sid}))  # nach einem Neustart: Station direkt bei SIXT holen, Öffnungszeiten dann unbekannt
    if not sel or not sel.get("location_selection_id"):
        return None
    pos = sel.get("position") or {}
    return {"id": sid, "title": sel.get("title", ""), "type": "", "hours": [], "hours_text": _hours_text([]), "selection": sel["location_selection_id"],
            "address": sel.get("formatted_address", ""), "lat": pos.get("latitude"), "lon": pos.get("longitude"), "_loc": {"location_id": sid}}


def _leg(a, b) -> tuple[float, int, bool]:
    """Strecke zwischen zwei Punkten als (km, Minuten, echt): Straßenroute über road(), sonst Luftlinie mal 1,25 bei 85 km/h."""
    r = road(a, b)
    if r:
        return r["km"], int(r["min"]), True
    km = _km(a, b)
    return km, int(km / 85 * 60), False


def _img(url: str | None) -> str | None:
    """Fahrzeugbild über /api/image ausliefern: gecacht, unabhängig vom Hotlink-Schutz und vom WLAN am Demo-Tag."""
    return f"/api/image?u={quote(url, safe='')}" if url else None


def _offer(o: dict) -> dict:
    img = (o.get("vehicle_images_v2") or [{}])[0].get("images", [{}])[0]
    out = {
        "id": o["offer_id"], "acriss": o["offer_id"][:4], "title": o["title"], "subtitle": o.get("subtitle"),
        "image": _img(img.get("medium_url")), "image_large": _img(img.get("large_url")),
        "price_day": o["price_per_day"]["display_amount"]["value"], "price_total": o["price_total"]["display_amount"]["value"],
        "currency": o["price_total"]["display_amount"]["currency_code"], "electric": o.get("is_electric", False),
        "passengers": o.get("passengers_count"), "bags": o.get("bags_count"), "transmission": o.get("transmission_display"),
        "automatic": o.get("transmission_type") == "automatic", "group": o.get("group_type", ""), "matrix": o.get("offer_matrix_id"),
    }
    return {**out, **trips.check(out, G)}


def offers_for(b: dict, full: bool = False) -> list[dict]:
    """Angebote für Station und Zeitraum der Buchung. full=False: günstigste plus elektrische (2 Aufrufe).
    Mit b['return_station'] (Einweg) fragt SIXT die Rückgabe an der anderen Station an, der Einwegpreis steckt dann im Angebot."""
    key = _okey(b)
    for k in (key + "|full", key + "|quick"):
        hit = _offers.get(k)
        if hit and time.time() - hit[0] < 600 and (k.endswith("full") or not full):
            return hit[1]
    sel = b["station"]["selection"]
    base = {"pickup_location_selection_id": sel, "return_location_selection_id": _rst(b)["selection"],
            "pickup_date": b["pickup"][:10], "pickup_time": b["pickup"][11:16],
            "return_date": b["return"][:10], "return_time": b["return"][11:16]}
    first = sixt.call("GetOffers", base)
    pages = [first]
    if full:
        total = first.get("total_pages", 1)
        rest = range(2, min(total, 12) + 1)
        pages += list(_pages.map(lambda n: sixt.call("GetOffers", {**base, "page": n}), rest))  # parallel: spart mehrere Sekunden
        if total > 12:  # große Stationen: die teuersten gezielt dazuholen, die Liste ist nach Preis sortiert
            pages += list(_pages.map(lambda n: sixt.call("GetOffers", {**base, "show_most_expensive": True, "page": n}), range(1, 4)))
    else:
        # ohne E-Auto meldet SIXT einen Fehler statt einer leeren Liste (oft bei Einweg): dann zählt nur die erste Seite
        pages.append(_safe(lambda: sixt.call("GetOffers", {**base, "show_electric_only": True})) or {})
    seen, out = set(), []
    for pg in pages:
        for o in pg.get("offers", []):
            if o["offer_id"] not in seen and o.get("group_type") != "UNKNOWN":  # Mystery Car auslassen
                seen.add(o["offer_id"])
                out.append(_offer(o))
    out.sort(key=lambda o: o["price_total"])
    _step(f"Loaded {len(out)} SIXT offers at {b['station']['title']}")
    _offers[key + ("|full" if full else "|quick")] = (time.time(), out)
    return out


def _prefetch(b: dict):
    snap = {"station": b["station"], "return_station": b.get("return_station"), "pickup": b["pickup"], "return": b["return"]}
    _pool.submit(lambda: _safe(lambda: offers_for(snap, full=True)))


def _safe(fn):
    try:
        return fn()
    except Exception:
        return None


# ---------- E-Auto: Reichweite und Ladestopps (Schätzung) ----------

def _range(title: str, when: str | None = None) -> int:
    """Geschätzte Reichweite. In den Wintermonaten 20 Prozent weniger."""
    t = title.lower()
    km = next((v for k, v in CHAT["ev_range_km"].items() if k in t), CHAT["ev_range_km"]["default"])
    return int(km * 0.8) if when and int(when[5:7]) in (11, 12, 1, 2, 3) else km


def _winter(when: str | None) -> bool:
    return bool(when) and int(when[5:7]) in (11, 12, 1, 2, 3)


def _stop_out(s: dict) -> dict:
    """Ladestopp für Karte und Zeitleiste: Name der Säule, Leistung, Akkustand vorher und nachher, Ladezeit."""
    near = min(PLACES, key=lambda k: _km((s["lat"], s["lon"]), PLACES[k]))
    name = s["name"] if not s["estimate"] else f"Fast charger near {near.title()}"
    return {**s, "label": name, "near": name, "near_km": round(_km((s["lat"], s["lon"]), PLACES[near]) / 1.25)}


def ev_plan(title: str, a, b, from_label: str, to_label: str, when: str | None = None) -> dict:
    r = road(a, b)  # echte Route für Strecke, Fahrzeit und Karte, sonst Luftlinie mal 1,25
    dist = r["km"] if r else _km(a, b)
    line = r["line"] if r else [list(a), list(b)]
    p = charging.plan(line, dist, _range(title), _winter(when))
    stops = [_stop_out(s) for s in p["stops"]]
    n = len(stops)
    drive = r["min"] if r else dist / 105 * 60
    charge = sum(s["minutes"] for s in stops)
    if n == 0:
        verdict = f"Yes. The car covers the roughly {round(dist / 10) * 10} km without charging and arrives with about {p['arrive_pct']} percent."
    else:
        verdict = f"Yes, with {n} charging stop{'s' if n > 1 else ''} at fast chargers on the way, about {charge} minutes in total."
    return {"type": "ev", "from": from_label, "to": to_label, "car": title, "distance_km": round(dist / 10) * 10, "range_km": p["range_km"],
            "stops": stops, "drive_min": round(drive + charge), "verdict": verdict, "arrive_pct": p["arrive_pct"], "source": p["source"],
            "map": {"line": line, "real": bool(r), "km": round(dist), "minutes": round(drive + charge), "stops": stops, "oneway": True,
                    "places": _map_places([line], [tuple(a), tuple(b)]),
                    "points": [{"kind": "pickup", "label": from_label, "lat": a[0], "lon": a[1]},
                               {"kind": "meeting", "label": to_label, "lat": b[0], "lon": b[1]}]}}


_charge_cache: dict = {}


def _trip_charge(c: dict, line: list, total_km: float, marks: list) -> dict | None:
    """Ladeplan für die ganze Fahrt mit dem gebuchten E-Auto. None bei Verbrenner."""
    o = c["booking"].get("offer") or {}
    if not o.get("electric") or not total_km or len(line) < 2:
        return None
    key = (o["title"], c["event"]["start"][:10], round(total_km), len(line), tuple(line[0]), tuple(line[-1]))
    if key not in _charge_cache:
        _charge_cache[key] = charging.plan(line, total_km, _range(o["title"]), _winter(c["event"]["start"]), marks)
    return _charge_cache[key]


# ---------- Case anlegen und Vorschlag bauen ----------

def ensure(events: list[dict]):
    """Legt für jeden Auswärtstermin einen Case an und baut die Vorschläge im Hintergrund."""
    new, pairs = [], []
    if not LOCK.acquire(timeout=0.3):  # ein laufender Chat-Zug hält die Sperre: Liste trotzdem sofort liefern
        return
    try:
        for e in events:
            if not trips.classify(e, COMPANY)["needs_car"] or e["id"] in DISMISSED:
                continue
            old = CASES.get(e["id"])
            if old and old["event"]["start"] == e["start"]:
                continue
            flight = None if e.get("all_day") else next((f for f in events if f["title"].lower().startswith(("flug", "flight")) and not f.get("all_day")
                                                         and f["start"][:10] == e["start"][:10] and f["end"] <= e["start"]), None)
            c = CASES[e["id"]] = {"id": e["id"], "event": e, "status": "preparing", "plan": trips.plan(e, events, COMPANY), "flight_event": flight,
                                  "booking": None, "messages": [], "merge": None, "linked_to": None, "error": None,
                                  "approval": None, "seq": 0}
            c["day"] = [{k: x.get(k) for k in ("title", "start", "end", "location")} for x in events
                        if x is not e and x["start"][:10] == e["start"][:10]][:6]  # weitere Termine am selben Tag: Kontext für das Modell (_think_intro)
            if old:  # Termin verschoben: Vorschlag neu bauen, aber Chat und Antworten behalten
                c["messages"], c["seq"] = old["messages"], old["seq"] + 1
                for k in ("trip_info", "own_prefs", "note", "soft_asked"):
                    if old.get(k):
                        c[k] = old[k]
            new.append(c)
        # Zweiter Termin am selben Tag mit derselben Abholung: gehört zur selben Fahrt
        for c in new:
            first = next((o for o in CASES.values() if o is not c and not o["linked_to"]
                          and o["plan"]["pickup_query"] == c["plan"]["pickup_query"]
                          and o["plan"]["pickup"][:10] == c["plan"]["pickup"][:10]
                          and o["plan"]["pickup"] <= c["plan"]["pickup"] and o["event"]["start"] < c["event"]["start"]), None)
            if first and not c["event"].get("all_day"):
                c["linked_to"], c["status"] = first["id"], "linked"
                if not first["merge"] or first["merge"]["return"] < c["plan"]["return"]:
                    first["merge"] = {"event_id": c["id"], "title": c["event"]["title"], "return": c["plan"]["return"],
                                      "start": c["event"]["start"], "end": c["event"]["end"], "state": "open"}
        pairs = _safe(_chain_pairs) or []  # Durchmieten: zwei fertige Fahrten, die eine Miete sein könnten (höchstens einmal je Paar)
    finally:
        LOCK.release()
    for c in new:
        if c["status"] == "preparing":
            _pool.submit(_build, c)
    for a, z in pairs:
        _pool.submit(_chain_offer, a, z)


def _build(c: dict):
    _cur.case, c["activity"] = c, []  # Live-Protokoll auch beim Bauen: die UI zeigt die Schritte, solange die Fahrt "preparing" ist
    try:
        p = c["plan"]
        _step(f"Looking for a SIXT station: {p['pickup_query']}")
        st = find_station(p["pickup_query"])
        if not st:
            raise RuntimeError(f"No SIXT station found for {p['pickup_query']}")
        _step(f"Found {st['title']}, checked opening hours")
        # Abholung/Rückgabe in die Öffnungszeiten schieben, sonst lehnt SIXT ab (ERROR_BRANCH_CLOSED_AT_PICKUP_TIME).
        # _fit kennt die Zeiten je Wochentag und weicht bei Ruhetag auf den nächsten offenen Tag aus.
        b = {"station": st, "pickup": _fit(st, p["pickup"], "pickup"), "return": _fit(st, p["return"], "return"),
             "protection": "", "mileage": None, "extras": [], "offer": None, "changed": []}
        c["flight"] = p["pickup_query"] != COMPANY["home_branch_query"] and not c.get("own_pickup")  # eigener Abholort ("von München") ist kein Flug
        dest = _city(c["event"].get("location") or "")
        c["dest"] = dest
        if dest and st.get("lat"):
            _step(f"Calculating the route to {dest.title()}")
            _measure(c, st)
        _fit_drive(c, b, st)
        info = c.setdefault("trip_info", {})
        if "passengers" not in info:
            info.update(_event_trip_info(c["event"]) or {})  # "Thomas fährt mit, drei Musterkoffer": steht im Termin, keine Frage nötig
        _step("Getting offers from SIXT")
        offers = offers_for(b)
        b["offer"] = _choose(offers, c)
        if _mind_on() or c.get("wish"):
            _warm(b)  # alle Angebote der Station schon laden, während das Modell überlegt (find_cars braucht die ganze Liste)
        if c.get("wish"):
            _warm_wait(b)  # der Wunsch wird gleich unter der Sperre eingelöst: die Liste vorher ohne Sperre holen
        with LOCK:
            c["booking"] = b
            _finish(c)
            if c.get("wish"):  # ausdrücklicher Autowunsch aus dem Ad-hoc-Gespräch ("einen Porsche"): der erste Vorschlag zeigt ihn schon
                _safe(lambda: _apply_wish(c))
            _safe(lambda: _fit_mileage(c))  # Strecke über den Inklusiv-Kilometern: gleich das Paket ohne Nachzahlung
            if _mind_on():  # ein Modell ist da: es schaut einmal auf Termin und Vorschlag und schreibt die Eröffnung (_open, eigener Pool, Zeitlimit, Cache)
                _minds.submit(_open, c)
                return
            c["messages"].append(_intro(c))
            _soft_seen(c, c["messages"][-1]["chips"])
            c["status"] = "open"
        _prefetch(b)
    except Exception as err:  # SIXT nicht erreichbar o. ä.: Case zeigt den Fehler, erneuter Aufruf versucht es wieder
        with LOCK:
            c["status"], c["error"] = "error", _human_error(err)
    finally:
        _cur.case = None


def _fit_drive(c: dict, b: dict, st: dict):
    """Zeiten an die echte Fahrzeit anpassen. trips.plan rechnet pauschal mit zwei Stunden, nach Berlin sind es eher sechs.
    Danach gilt: Abholung nicht in der Vergangenheit, Rückgabe deutlich nach der Abholung (sonst lehnt SIXT mit
    ERROR_INVALID_PICKUP_RETURN_TIME ab, z. B. sonntags, wenn die Station nur bis 12 Uhr offen hat)."""
    e = c["event"]
    if c.get("depart_fixed") and c.get("drive_min"):  # Abfahrt statt Termin: "am Ziel" ist die Ankunft, von dort startet die Rückfahrt
        arr = datetime.combine(_dt(b["pickup"]).date(), _dt(b["pickup"]).time(), TZ) + timedelta(minutes=_drive(c))
        e["start"] = e["end"] = arr.isoformat()
    if not c.get("flight_event") and not e.get("all_day") and c.get("drive_min"):  # mit Flug rechnet trips.plan schon vom Flughafen aus
        go = _dt(e["start"]) - timedelta(minutes=_drive(c) + 15)
        go -= timedelta(minutes=go.minute % 15)  # auf Viertelstunden: 08:15 statt 08:24
        if go < _dt(b["pickup"]) and not c.get("depart_fixed"):
            b["pickup"] = _fit(st, _iso(go), "pickup")
        back = _dt(e["end"]) + timedelta(minutes=_drive(c) + 15)
        back += timedelta(minutes=-back.minute % 15)
        if back > _dt(b["return"]) and not c.get("back_fixed"):
            b["return"] = _fit(st, _iso(back), "return")
    soon = datetime.now(TZ).replace(tzinfo=None) + timedelta(minutes=45)
    if _dt(b["pickup"]) < soon:  # heute gebucht, Termin bald: frühestens in einer Dreiviertelstunde abholen
        soon += timedelta(minutes=-soon.minute % 15)
        b["pickup"] = _fit(st, _iso(soon), "return")  # "return": bei geschlossener Station der nächste offene Tag, nicht der vorige
    if _dt(b["return"]) < _dt(b["pickup"]) + timedelta(hours=2):
        nxt = _open_day(st, _dt(b["pickup"]), 1) if st["hours"] else None
        b["return"] = f"{nxt[0]:%Y-%m-%d}T{nxt[1][0]}" if nxt else _iso(_dt(b["pickup"]) + timedelta(hours=4))


SIXT_ERRORS = {  # Fehlercodes von SIXT in einem Satz für die Reisende. Der rohe Text steht weiter im Server-Log.
    "INVALID_PICKUP_RETURN_TIME": "the pickup or return time doesn't fit the station's opening hours",
    "BRANCH_CLOSED": "the station is closed at that time",
    "PICKUP_IN_PAST": "the pickup time is in the past",
    "NO_VEHICLES": "no car is available at the station for that time",
}


def _human_error(err: Exception) -> str:
    raw = str(err)
    print(f"[orca] SIXT error: {raw[:300]}")
    hit = next((v for k, v in SIXT_ERRORS.items() if k in raw), None)
    if hit:
        return hit
    if "station" in raw.lower() and "found" in raw.lower():
        return raw[:200]
    return "SIXT can't be reached right now or declined the request"


def retry(c: dict):
    with LOCK:
        c["status"], c["error"] = "preparing", None
    _pool.submit(_build, c)


def _fit_mileage(c: dict):
    """Erster Vorschlag: liegt die Strecke über den Inklusiv-Kilometern, gilt gleich das günstigste Kilometerpaket ohne Nachzahlung.
    Nur wenn es nicht teurer ist als die Nachzahlung und der Vorschlag dadurch nicht aus den Firmenregeln fällt.
    c['km_fit'] merkt sich das für die Eröffnung (_intro nennt es in einem Halbsatz)."""
    b = c["booking"]
    c.pop("km_fit", None)
    k = _km_check(c)
    cur = k["current"]
    if not cur or not cur["over_km"]:
        return
    fits =[m for m in k["options"] if not m["over_km"]]
    best = min(fits, key=lambda m: m["price_total"]) if fits else None
    if not best or best["price_total"] > cur["cost"]:
        return
    was_ok = b["check"]["compliant"]
    b["mileage"] = best["id"]
    _finish(c)
    if was_ok and not b["check"]["compliant"]:
        b["mileage"] = cur["id"]
        _finish(c)
        return
    c["km_fit"] = {"to": best.get("included_km")}


def _ev_ok(o: dict, c: dict) -> bool:
    """E-Auto nur vorschlagen, wenn Hin- und Rückweg ohne Laden drin sind."""
    km = c.get("oneway_km")
    return bool(km) and km * 2 <= _range(o["title"], c["event"]["start"]) * 0.75


def _choose(offers: list[dict], c: dict) -> dict | None:
    ok = [o for o in offers if o["compliant"] and (o["passengers"] or 0) >= 4]
    need = _wants(c)  # gemerkte Vorlieben und Mitfahrer/Gepäck der Fahrt: nur innerhalb der Firmenregeln, sonst bleibt es beim Auto im Budget
    ok = [o for o in ok if _pref_ok(o, need)] or ok
    if (c.get("oneway_km") or 0) * 2 > 250:  # lange Strecke: kein Kleinstwagen, lieber fünf Sitze, Kofferraum und Automatik
        roomy = [o for o in ok if (o["passengers"] or 0) >= 5 and (o["bags"] or 0) >= 3]
        ok = [o for o in roomy if o["automatic"]] or roomy or ok
    if G.get("allow_electric", True):
        ev = [o for o in ok if o["electric"] and _ev_ok(o, c)]
        if ev:
            return ev[0]
    plain = [o for o in ok if not o["electric"]]
    return (plain or ok or offers or [None])[0]


def _drive(c: dict) -> int:
    """Fahrzeit einfache Strecke in Minuten, grob. Ohne bekanntes Ziel zwei Stunden. Beim E-Auto zählen die Ladestopps dazu."""
    if c.get("drive_min"):
        return int(c["drive_min"]) + 10 + _charge_out(c)  # echte Fahrzeit plus Puffer fürs Parken
    km = c.get("oneway_km")
    return int(km / 85 * 60) + 10 + _charge_out(c) if km else 120


def _charge_out(c: dict) -> int:
    """Ladezeit auf dem Hinweg in Minuten (0 beim Verbrenner oder wenn der Akku reicht). Gleicher Plan wie auf der Karte."""
    b, km, line = c.get("booking") or {}, c.get("oneway_km"), (c.get("route") or {}).get("line")
    if not (b.get("offer") or {}).get("electric") or not km or not line:
        return 0
    p = _safe(lambda: _trip_charge(c, line + line[::-1], km * 2, [(0, "Outbound"), (km, "Return trip")]))
    return sum(x["minutes"] for x in (p or {}).get("stops", []) if x["km"] < km)


def _dur(minutes: float) -> str:
    """Fahrzeit im Format der Karte im Chat: "2 h 46 min", unter einer Stunde "56 min"."""
    n = int(minutes)
    return f"{n // 60} h {n % 60:02d} min" if n >= 60 else f"{n} min"


def _questions(c: dict) -> list[dict]:
    """Offene Grundfragen. Solange welche offen sind, bleibt der Buchen-Knopf grau."""
    b, e, qs = c["booking"], c["event"], []
    st = b["station"]
    acks = c.setdefault("acks", {})
    m = c.get("merge")
    if m and m["state"] == "open" and b["return"] < m["return"]:
        qs.append({"key": "merge", "label": "Sort out the second meeting",
                   "text": f"At {_dt(m['start']):%H:%M} you also have **{m['title']}**. Keep the car for that?",
                   "chips": [{"label": f"Yes, keep it until {_dt(_fit(st, m['return'], 'return')):%H:%M}", "action": {"type": "answer", "key": "merge", "value": "yes"}},
                             {"label": "No, book separately", "action": {"type": "answer", "key": "merge", "value": "no"}}]})
    chain = m if m and m["state"] == "yes" and m.get("chain") else None  # durchgemietet: die Rückgabe richtet sich nach dem zweiten Termin
    if e.get("all_day") and not chain:
        return qs
    drive = _drive(c)
    start, end = _dt(e["start"]), _dt(e["end"])
    if m and m["state"] == "yes":
        end = max(end, _dt(m["end"]))
    pick, ret = _dt(b["pickup"]), _dt(b["return"])
    arrive = pick + timedelta(minutes=drive)
    if not e.get("all_day") and arrive > start + timedelta(minutes=5) and not acks.get("pickup_late") and not c.get("depart_fixed"):
        w = _window(st, pick)
        opens = " The station doesn't open earlier." if w and pick.strftime("%H:%M") <= w[0] else ""
        chips = []
        prev = _open_day(st, pick, -1) if st["hours"] else (pick - timedelta(days=1), ("08:00", "18:00"))
        if prev and not _need(c)["no_eve"]:  # gemerkte Vorliebe "keine Abholung am Vorabend": der Vorschlag entfällt
            t = _before(prev[1][1])
            label = "the evening before" if (pick.date() - prev[0].date()).days == 1 and t >= "15:00" else _day(prev[0])
            new = f"{prev[0]:%Y-%m-%d}T{t}"
            more = _days(new, b["return"]) - _days(b["pickup"], b["return"])  # SIXT rechnet in 24-Stunden-Tagen: der Vorabend kostet nicht immer mehr
            chips.append({"label": f"Pick up {label} at {t}" + (f", {'one extra rental day' if more == 1 else f'{more} extra rental days'}" if more > 0 else ""),
                          "action": {"type": "set_times", "pickup": new}})
        if not chips:  # statt des Vorabends: eine Station, die früher öffnet
            chips.append({"label": "Show another station", "action": {"type": "show", "what": "stations", "city": COMPANY["home_city"] if not c.get("flight") else ""}})
        chips.append({"label": "Fine, I'll arrive later", "action": {"type": "answer", "key": "pickup_late", "value": "ok"}})
        qs.append({"key": "pickup_late", "label": "Sort out pickup time",
                   # Fahrzeit wie auf der Karte (reine Fahrzeit, gleiches Format), die Ankunft rechnet mit dem Puffer fürs Parken
                   "text": (f"With pickup at {pick:%H:%M} and about {_dur(c.get('drive_min') or drive)} of driving, you'd only get there around {arrive:%H:%M}, "
                            f"but your meeting starts at {start:%H:%M}.{opens} What works better for you?"),
                   "chips": chips})
    rst = _rst(b)  # Einweg: Öffnungszeiten und Rückweg zählen für die Rückgabestation
    if chain:  # der Rückweg startet am zweiten Termin, mit dessen Fahrzeit
        drive = chain.get("drive") or drive
    back = end + timedelta(minutes=c["return_drive"] if b.get("return_station") and c.get("return_drive") is not None and not chain else drive)
    if ret < back - timedelta(minutes=5) and not acks.get("return_early"):
        w = _window(rst, ret)
        closes = ", when the station closes" if w and ret.strftime("%H:%M") >= _hm(w[1]) else ""
        chips = []
        nxt = _open_day(rst, ret, 1) if rst["hours"] else (ret + timedelta(days=1), ("08:00", "18:00"))
        if nxt:
            chips.append({"label": f"Return {_day(nxt[0])} at {nxt[1][0]}", "action": {"type": "set_times", "return": f"{nxt[0]:%Y-%m-%d}T{nxt[1][0]}"}})
        chips.append({"label": "Show options with prices", "action": {"type": "show", "what": "returns"}})  # Rückgabe-Retter: echte Varianten statt Hotline
        chips.append({"label": f"I'll be back by {ret:%H:%M}", "action": {"type": "answer", "key": "return_early", "value": "ok"}})
        qs.append({"key": "return_early", "label": "Sort out return time",
                   "text": ((f"You'd be in {(c.get('dest') or 'the destination').title()} around {end:%H:%M}, so with the drive back you'd be at the station around {back:%H:%M} at the earliest. "
                             if c.get("depart_fixed") else
                             f"{chain['title'] + ' runs' if chain else 'Your meeting runs'} until {end:%H:%M}, so with the drive back you'd be at the station around {back:%H:%M}. ")
                            + f"But the return is set for {ret:%H:%M}{closes}. What works better for you?"),
                   "chips": chips})
    return qs


def _num(label: str | None) -> float:
    m = re.search(r"((?<![\w.,])-)?(\d+(?:[.,]\d+)?)", label or "")  # Vorzeichen behalten: SIXT nennt z. B. "-0.31 EUR"
    return float((m.group(1) or "") + m.group(2).replace(",", ".")) if m else 0.0


def _trip_more(c: dict, chain: bool = True) -> list[tuple[str, str]]:
    """Weitere Ziele derselben Fahrt nach dem ersten Termin, in Fahrreihenfolge, je (Ort, Uhrzeit): der mitlaufende zweite Termin, dann Ziele aus dem Chat.
    Eine Quelle für die Karte (_trip_widget) und die Kilometer der Buchung (_trip_km). chain=False lässt den zweiten Termin einer durchgemieteten
    Fahrt weg: seine Strecke zählt _finish schon als eigene Fahrt dazu."""
    m, more = c.get("merge"), []
    if m and m["state"] == "yes" and (chain or not m.get("chain")):
        k = _city(((CASES.get(m.get("event_id")) or {}).get("event") or {}).get("location") or "")
        if k:
            more.append((k, m["start"][11:16]))
    more += [(k, "") for k in c.get("stops") or [] if k in PLACES]
    out, seen = [], {c.get("dest")}
    for k, at in more:
        if k not in seen:
            seen.add(k)
            out.append((k, at))
    return out


def _trip_km(c: dict) -> float | None:
    """Geschätzte Strecke der ganzen Fahrt: Station, Termin, weitere Ziele (_trip_more), zurück zur Station. Dieselbe Zahl steht auf der Karte."""
    st = (c.get("booking") or {}).get("station") or {}
    if not c.get("oneway_km") or not c.get("dest") or not st.get("lat"):
        return c["oneway_km"] * 2 if c.get("oneway_km") else None
    home = (st["lat"], st["lon"])
    rs = (c.get("booking") or {}).get("return_station") or {}
    last = (rs["lat"], rs["lon"]) if rs.get("lat") else home  # Einweg: die Fahrt endet an der Rückgabestation
    pts = [PLACES[c["dest"]], *[PLACES[k] for k, _ in _trip_more(c, chain=False)], last]
    if len(pts) == 2 and last == home:
        return c["oneway_km"] * 2  # einfacher Fall: echte Route hin und zurück, wie auf der Karte

    def leg(a, z):  # echte Straßenkilometer je Abschnitt, sonst Schätzung über die Luftlinie
        r = road(tuple(a), tuple(z))
        return r["km"] if r else _km(a, z)
    return c["oneway_km"] + sum(leg(a, z) for a, z in zip(pts, pts[1:]))  # Hinweg wie auf der Karte, dann jeder weitere Abschnitt


def _options(c: dict) -> dict | None:
    """Echte Kilometerpakete, Schutzpakete und Extras für das gewählte Auto.
    Kommt aus einem unverbindlichen Entwurf bei SIXT (CreateBooking), nichts wird reserviert."""
    b = c["booking"]
    o = b["offer"]
    if not o or not o.get("matrix"):
        return None
    key = f"{o['id']}|{b['station']['id']}|{b['pickup']}|{b['return']}"
    if c.get("options_key") == key:
        return c.get("options")
    dr = sixt.call("CreateBooking", {"offer_matrix_id": o["matrix"], "offer_id": o["id"]})
    _step("Checked mileage, protection and extras at SIXT")
    mileage = []
    for m in dr.get("mileage_plans") or []:
        km = re.match(r"\s*(\d+)\s*km", m.get("title", ""))
        mileage.append({"id": m["plan_number"], "title": m.get("title", ""), "text": m.get("description", ""),
                        "included_km": int(km.group(1)) if km else None, "price_total": _num(m.get("price_label")),
                        "extra_km": _num(m.get("extra_mileage_cost")), "default": bool(m.get("is_selected"))})
    protection = [{"id": str(p["id"]), "title": p.get("name", ""), "text": p.get("deductible_text", ""), "features": p.get("features") or [],
                   "per_day": round(p.get("price") or 0, 2), "stars": p.get("stars", 0)} for p in dr.get("packages") or []]
    # Schutzbausteine gehören zu den Schutzpaketen, Kündigungsoptionen zu Langzeitmieten: beides sind hier keine Extras
    covered = {f.lower() for p in protection for f in p["features"]}
    extras = [{"id": a["charge_code"], "title": a.get("name", ""), "price": _num(a.get("price_label")),
               "per_day": bool(re.search(r"tag|day", a.get("price_label") or "", re.I)), "label": (a.get("price_label") or "").replace("EUR", "€").replace("Tag", "day")}
              for a in dr.get("addons") or []
              if not a.get("is_protection") and a.get("name", "").lower() not in covered
              and not re.search(r"selbstbeteiligung|kündigungsoption|excess|deductible|cancellation", a.get("name", "").lower())]
    c["options"], c["options_key"], c["draft_id"] = {"mileage": mileage, "protection": protection, "extras": extras}, key, dr.get("booking_id")
    return c["options"]


def _level(title: str) -> str | None:
    """Schutzstufe eines SIXT-Pakets: none, basic, smart, all."""
    t = (title or "").lower()
    return "all" if "inclus" in t else "smart" if "smart" in t else "basic" if "basic" in t else "none" if ("kein" in t or t.startswith("no ")) else None


def _finish(c: dict):
    """Preise, Richtlinie und offene Fragen der Buchung neu berechnen."""
    b = c["booking"]
    o = b["offer"]
    days = _days(b["pickup"], b["return"])
    opts = _safe(lambda: _options(c)) or {}
    prots = opts.get("protection") or CHAT["protection"]
    prot = (next((p for p in prots if p["id"] == b["protection"]), None)
            or next((p for p in prots if PROTECT["level"] and _level(p["title"]) == PROTECT["level"]), None)  # Firmenstandard für neue Fahrten
            or min(prots, key=lambda p: p["per_day"]))
    b["protection"] = prot["id"]
    plans = opts.get("mileage") or []
    prev = b.get("mileage_info") or {}
    if b.get("mileage") and prev.get("id") == b["mileage"] and prev.get("included_km") is None:
        plan = next((m for m in plans if m["included_km"] is None), None)  # unbegrenzt bleibt gewählt, auch wenn Auto oder Station wechseln (die IDs unterscheiden sich je Auto)
    else:
        plan = next((m for m in plans if m["id"] == b.get("mileage")), None)
    plan = plan or next((m for m in plans if m["default"]), plans[0] if plans else None)
    b["mileage"] = plan["id"] if plan else None
    b["mileage_info"] = plan
    km = _trip_km(c)
    if km and (c.get("merge") or {}).get("chain") and c["merge"]["state"] == "yes":
        km += c["merge"].get("km") or 0  # durchgemietet: die Strecke der zweiten Fahrt zählt für das Kilometerpaket mit
    b["trip_km"] = round(km / 10) * 10 if km else None
    b["trip_round"] = bool(km) and not _trip_more(c) and not b.get("return_station")  # einfaches Hin und Zurück: rechts steht "Hin und zurück", sonst "Ganze Fahrt"
    extras = [x for x in opts.get("extras") or [] if x["id"] in (b.get("extras") or [])]
    b["extras"] = [x["id"] for x in extras]
    b["extras_info"] = extras
    b["options"] = {"mileage": plans, "protection": prots, "extras": opts.get("extras") or [], "real": bool(opts)}
    b["days"] = days
    b["protection_info"] = prot
    b["price_day"] = o["price_day"] if o else 0
    b["price_total"] = round((o["price_total"] if o else 0) + prot["per_day"] * days + (plan["price_total"] if plan else 0)
                             + sum(x["price"] * (days if x["per_day"] else 1) for x in extras), 2)
    b["cost_center"] = EMP["cost_center"]
    b["approver"] = EMP["approver"]
    check = trips.check(o, G) if o else {"compliant": False, "reason": "No offer found"}
    notes = []
    if o and not check["compliant"]:
        notes.append(check["reason"])
    limit = G.get("max_price_per_day")
    if o and not notes and limit and b["price_total"] / days > limit + 0.005:
        notes.append(f"With protection and extras over the budget of €{limit} per day")
    b["check"] = {"compliant": not notes, "reason": check["reason"] if not notes else notes[0], "notes": notes}
    _step("Checked company rules: fits" if not notes else f"Checked company rules: {notes[0]}")
    qs = sorted(_questions(c) + _trip_questions(c), key=lambda q: bool(q.get("soft")))  # erst, was den Knopf sperrt, dann die Annahmen: Chat und Buchung fragen dasselbe
    c["questions"] = qs
    hard = [q for q in qs if not q.get("soft")]  # nur echte Entscheidungen sperren den Knopf, Kontextfragen sind Annahmen
    b["missing"] = [{"key": q["key"], "label": q["label"]} for q in hard]
    b["assumed"] = [{"key": q["key"], "label": {"passengers": "Assumed: travelling alone, normal luggage", "project": f"Billed to {EMP['cost_center']}"}.get(q["key"], q["label"])}
                    for q in qs if q.get("soft")]
    info = c.get("trip_info") or {}
    if info.get("from_event") and info.get("label"):  # aus dem Termin gelesen: rechts sichtbar und per Klick korrigierbar
        b["assumed"].insert(0, {"key": "passengers", "label": info["label"]})
    b["can_checkout"] = bool(o) and not hard


def _refresh(c: dict):
    """Nach geänderter Station oder Zeit: Angebote neu holen und das gewählte Auto wiederfinden.
    Eine eigene Rückgabestation (b['return_station'], Einweg) läuft über offers_for mit."""
    b = c["booking"]
    if (b.get("return_station") or {}).get("id") == b["station"]["id"]:
        b["return_station"] = None  # Rückgabe wieder an der Abholstation: kein Einweg mehr
    offers = offers_for(b)
    cur = b["offer"]
    same = cur and next((o for o in offers if o["acriss"] == cur["acriss"] and o["title"] == cur["title"]), None)
    if not same and cur:
        full = _safe(lambda: offers_for(b, full=True)) or offers
        same = next((o for o in full if o["acriss"] == cur["acriss"] and o["title"] == cur["title"]), None)
    b["offer"] = same or _choose(offers, c)
    if c.get("dest") and b["station"].get("lat"):
        _measure(c, b["station"])
    _prefetch(b)


def _snap(b: dict) -> dict:
    o = b["offer"] or {}
    return {"offer": o.get("id"), "station": b["station"]["id"], "pickup": b["pickup"], "return": b["return"],
            "return_station": (b.get("return_station") or {}).get("id"),  # Einweg: die Zeile Rückgabe rechts leuchtet auf
            "protection": b["protection"], "mileage": f"{b.get('mileage')}|{b.get('trip_km')}",  # die Kilometer-Zeile rechts zeigt auch die Strecke
            "extras": ",".join(b.get("extras") or []), "price": b.get("price_total"), "note": b.get("note")}


def _intro(c: dict, said: dict | None = None) -> dict:
    """Eröffnungsnachricht zum fertigen Vorschlag. said = {text, chips} kommt vom Modell (_think_intro), ohne said gilt die Vorlage."""
    b, e = c["booking"], c["event"]
    o = b["offer"]
    if not o:
        return _msg("agent", f"For **{e['title']}** I couldn't find an offer at {b['station']['title']} right now. Tell me where or when you'd like to start.")
    # Kurz halten: Auto, Preis und Zeiten stehen rechts in der Buchung, hier nur das Warum und was auffällt
    why = "Electric and within budget." if o["electric"] else "The cheapest suitable car within budget."
    if c.get("oneway_km") and o["electric"]:
        ch = ((_trip_widget(c).get("map") or {}).get("charge")) or {}
        if ch.get("stops"):
            n = ch["stops"]
            why += " " + _charge_text(ch)
    info = c.get("trip_info") or {}
    if info.get("from_event") and (info.get("passengers", 1) > 1 or info.get("bags")):  # Mitfahrer oder Material stehen im Termin
        n = info["passengers"]
        why += f" Room for {n} {'people' if n > 1 else 'person'} and {o['bags']} bags, as described in the meeting."
    wish = c.get("wish") or {}
    if wish.get("done"):  # ausdrücklich gewünscht (Ad-hoc-Gespräch): das Urteil über die Firmenregeln kommt aus trips.check
        why = "As requested, and within budget." if b["check"]["compliant"] else f"As requested. {b['check']['reason']}, so {EMP['approver']} decides."
    elif wish.get("done") is False and _wish_text(c):
        why = f"There's no offer for your request ({_wish_text(c)}) at this station right now. {why}"
    text = f"**{o['title']}** for {eur(b['price_total'])}. {why}"
    fit, inc = c.get("km_fit"), (b.get("mileage_info") or {}).get("included_km")
    if fit and b.get("mileage_info") and inc == fit["to"] and b.get("trip_km"):  # _fit_mileage hat das Kilometerpaket schon passend gewählt: ein Halbsatz statt einer Nachzahlung
        text = (f"**{o['title']}** for {eur(b['price_total'])}, {'unlimited mileage' if inc is None else f'{inc} km'} already included, "
                f"because the {'round trip' if b.get('trip_round') else 'whole trip'} is about {b['trip_km']} km. {why}")
    if c.get("flight"):
        text += f" {c['plan']['note']}"
    qs = c.get("questions") or []
    if wish.get("done") and not b["check"]["compliant"]:
        qs = sorted(qs, key=lambda q: q["key"] != "reason")  # zuerst die Frage nach der Begründung für den Chef
    plan, km = b.get("mileage_info"), b.get("trip_km")
    more = next((m for m in b["options"]["mileage"] if m["included_km"] is None), None)
    km_chip = None
    if plan and km and plan.get("included_km") and km > plan["included_km"] and more:
        fee = round((km - plan["included_km"]) * (plan.get("extra_km") or 0), 2)
        text += (f" Your trip is about {km} km, the price includes {plan['included_km']} km"
                 + (f" (about {eur(fee)} extra to pay)." if fee else "."))
        km_chip = {"label": f"Unlimited mileage for {eur(more['price_total'])}", "action": {"type": "set_mileage", "id": more["id"]}}
    chips = ([km_chip] if km_chip else []) + [{"label": "Show other cars", "action": {"type": "show", "what": "offers"}},
             {"label": "Can I go electric?" if not o["electric"] else "Rather a combustion car", "action": {"type": "show", "what": "ev" if not o["electric"] else "plain"}},
             {"label": "Can it be cheaper?", "action": {"type": "show", "what": "savings"}},
             {"label": "Change station", "action": {"type": "show", "what": "stations"}}]
    widgets = [_trip_widget(c)] + ([_mileage_widget(c)] if km_chip else [])  # Kilometer-Check von selbst, wenn die Strecke nicht reicht
    if said:  # vom Modell geschrieben: der Text und die eine Frage kommen von dort, Widgets und Aktionen bleiben Code
        m = _msg("agent", said["text"], widgets, (said["chips"] + ([km_chip] if km_chip else [])) if said.get("chips") else chips)
        m["by"] = "model"
        return m
    if qs:
        text += "\n\n" + qs[0]["text"]
        chips = qs[0]["chips"] + ([km_chip] if km_chip else [])
    return _msg("agent", text, widgets, chips)


def _trip_widget(c: dict) -> dict:
    b, e = c["booking"], c["event"]
    stops = [{"kind": "pickup", "time": _when(b["pickup"]), "label": "Pickup", "sub": b["station"]["title"]}]
    if e.get("all_day"):
        stops.append({"kind": "meeting", "time": "All day", "label": e["title"], "sub": e.get("location") or ""})
    else:
        stops.append({"kind": "meeting", "time": _when(e["start"]), "label": e["title"], "sub": e.get("location") or ""})
    m = c.get("merge")
    if m and m["state"] == "yes":
        stops.append({"kind": "meeting", "time": _when(m["start"]), "label": m["title"], "sub": ""})
    stops.append({"kind": "return", "time": _when(b["return"]), "label": "Return", "sub": b["station"]["title"]})
    km = c.get("oneway_km")
    out = {"type": "trip", "stops": stops, "distance_km": round(km / 5) * 5 if km else None}
    rt = c.get("route")
    if rt and b["station"].get("lat") and abs(rt["from"][0] - b["station"]["lat"]) < 0.01:
        home = rt["from"]
        points = [{"kind": "pickup", "label": b["station"]["title"], "lat": home[0], "lon": home[1], "time": b["pickup"][11:16], "until": b["return"][11:16]},
                  {"kind": "meeting", "label": (c.get("dest") or "").title(), "lat": rt["to"][0], "lon": rt["to"][1],
                   "time": "" if e.get("all_day") else e["start"][11:16]}]
        # Weitere Ziele derselben Fahrt (zweiter Termin am selben Tag, Ziele aus dem Chat): je ein Abschnitt, am Ende der Rückweg zur Station
        legs, last = [], rt["to"]
        for k, at in _trip_more(c):
            legs.append((last, list(PLACES[k])))
            last = list(PLACES[k])
            points.append({"kind": "meeting", "label": k.title(), "lat": last[0], "lon": last[1], "time": at})
        if legs:
            legs.append((last, home))
        legs = [{"line": r["line"] if r else [p, q], "real": bool(r), "km": round(r["km"] if r else _km(p, q)),
                 "minutes": round(r["min"]) if r else None} for p, q in legs for r in [road(p, q)]]
        out["map"] = {"line": rt["line"], "real": rt["real"], "km": round(km) if km else None,
                      "minutes": int(c["drive_min"]) if c.get("drive_min") else None, "points": points, "legs": legs,
                      # ganze Fahrt: dieselbe Zahl wie rechts in der Buchung (booking.trip_km aus _trip_km, auf 10 km gerundet)
                      "total_km": b.get("trip_km") or (round(km) + sum(g["km"] for g in legs) if legs else round(km) * 2 if km else None),
                      "places": _map_places([rt["line"], *[g["line"] for g in legs]], [(p["lat"], p["lon"]) for p in points])}
        _add_charging(c, out, rt, legs, points)
    return out


def _add_charging(c: dict, out: dict, rt: dict, legs: list, points: list):
    """E-Auto: Ladestopps an echten Schnellladern auf der Karte und in der Zeitleiste, nur wenn die Fahrt sie braucht."""
    m, km = out["map"], c.get("oneway_km")
    if not km:
        return
    full = rt["line"] + ([p for g in legs for p in g["line"]] if legs else rt["line"][::-1])
    total = km + sum(g["km"] for g in legs) if legs else km * 2
    # Abschnitte der Fahrt: Hinweg bis zum ersten Termin, dann je ein Abschnitt pro weiterem Ziel, am Ende der Rückweg
    marks, at = [(0, "Outbound")], km
    for i, g in enumerate(legs):
        marks.append((at, "Return trip" if i == len(legs) - 1 else f"On to {points[i + 2]['label']}"))
        at += g["km"]
    if not legs:
        marks.append((km, "Return trip"))
    p = _trip_charge(c, full, total, marks)
    if not p:
        return
    stops = [_stop_out(s) for s in p["stops"]]
    out_min = sum(s["minutes"] for s in stops if s["km"] < km)
    m["charge"] = {"needed": p["needed"], "stops": len(stops), "minutes": sum(s["minutes"] for s in stops), "outbound_min": out_min,
                   "outbound_stops": len([s for s in stops if s["km"] < km]),
                   "arrive_pct": p["arrive_pct"], "range_km": p["range_km"], "source": p["source"]}
    if not stops:
        return
    before = [s for s in stops if s["km"] < km]
    after = [s for s in stops if s["km"] >= km]
    if not legs:  # einfaches Hin und Zurück: die Karte zeigt den Hinweg, also nur dessen Ladestopps; der Rückweg ist eine Zeile in der Zeitleiste
        m["charge"]["fig"] = (["Charging on the way", out_min] if before else ["Charging on the way back", sum(s["minutes"] for s in after)])
        stops = before
    # Karte: dieselbe Säule auf Hin- und Rückweg ist ein Marker mit beiden Ladezeiten
    shown: dict = {}
    for s in stops:
        k = (round(s["lat"], 3), round(s["lon"], 3))
        if k in shown:
            shown[k] = {**shown[k], "minutes": f"{shown[k]['minutes']} + {s['minutes']}"}
        else:
            shown[k] = dict(s)
    m["stops"] = list(shown.values())
    if not m["stops"]:
        m.pop("stops")
    # Zeitleiste: Ladestopps an ihrer Stelle, mit ungefährer Uhrzeit (Fahrzeit anteilig, ohne Verkehr)
    b, e = c["booking"], c["event"]
    per_km = (c.get("drive_min") or km / 85 * 60) / km
    line = out["stops"]
    ret = line.pop()  # Rückgabe kommt ans Ende

    def item(s, t):
        sub = f"{s['minutes']} min, {s['arrive_pct']} to {s['leave_pct']} %" + (" (estimated)" if s.get("estimate") else "")
        return {"kind": "charge", "time": t, "label": s["label"], "sub": sub}
    t0, waited = _dt(b["pickup"]), 0
    for i, s in enumerate(before):
        line.insert(1 + i, item(s, _when(_iso(t0 + timedelta(minutes=s["km"] * per_km + waited)))))
        waited += s["minutes"]
    t1, waited = (_dt(e["end"]) if e.get("end") and not e.get("all_day") and not legs else None), 0
    if after and not legs:
        n, mins = len(after), sum(s["minutes"] for s in after)
        line.append({"kind": "charge", "time": _when(_iso(t1 + timedelta(minutes=(after[0]["km"] - km) * per_km))) if t1 else "On the way back",
                     "label": "Charging on the way back", "sub": f"{'One stop' if n == 1 else f'{n} stops'}, about {mins} min"})
        after = []
    for s in after:
        when = _when(_iso(t1 + timedelta(minutes=(s["km"] - km) * per_km + waited))) if t1 else "On the way"
        line.append(item(s, when))
        waited += s["minutes"]
    line.append(ret)
    if out_min:
        pass  # steht schon im Chat-Text


# ---------- Tools: was Chips, Widgets und der Agent an der Buchung tun können ----------

def _offers_widget(c: dict, offers: list[dict], title: str) -> dict:
    cur = c["booking"]["offer"] or {}
    base = c["booking"]["offer"]["price_total"] if c["booking"]["offer"] else 0
    return {"type": "offers", "title": title, "selected": cur.get("id"),
            "offers": [{**o, "delta": round(o["price_total"] - base, 2)} for o in offers[:6]]}


def _search(c: dict, query: str = "", electric: bool | None = None, min_seats: int = 0, group: str = "", sort: str = "price", full: bool = False) -> list[dict]:
    b = c["booking"]
    need_full = bool(full or query or group or min_seats > 5 or sort == "premium")
    pool = (_safe(lambda: offers_for(b, full=True)) if need_full else None) or offers_for(b)
    words = [w for w in re.findall(r"[a-zäöüß0-9.\-]+", query.lower()) if len(w) >= 2]
    out = []
    for o in pool:
        t = (o["title"] + " " + (o["subtitle"] or "")).lower()
        if words and not any(w in t for w in words):
            continue
        if electric is not None and o["electric"] != electric:
            continue
        if min_seats and (o["passengers"] or 0) < min_seats:
            continue
        if group and group not in o["group"]:
            continue
        out.append(o)
    if sort == "premium":
        out.sort(key=lambda o: -o["price_total"])
    return out


NEED_LIMIT = float(os.environ.get("ORCA_NEED_LIMIT", "8"))  # Sekunden für den internen Abgleich "welches Auto passt zum Wunsch"


def _car_line(o: dict) -> str:
    return (f"{o['id']} | {o['title']} | ACRISS {o.get('acriss', '')} | group {o.get('group') or '-'} | {o.get('passengers') or '?'} seats | "
            f"{o.get('bags') or '?'} bags | {o.get('transmission') or '-'} | {'electric' if o.get('electric') else 'combustion'} | "
            f"€{o['price_day']}/day | {'within budget' if o.get('compliant') else 'over the rules'}")


def _rank_by_need(c: dict, found: list[dict], need: str) -> list[dict] | None:
    """Interner Modellaufruf: welche der echten Angebote erfüllen einen relativen Wunsch ("größer", "mehr Platz", "sportlicher")
    gemessen am Auto, das gerade in der Buchung ist? Liefert nur passende Autos, das beste zuerst. None ohne Modell oder bei Fehler
    (dann gilt die Regel-Variante). Das Modell wählt nur aus der Liste, über die Firmenregeln entscheidet weiter trips.check."""
    if MOCK_LLM or not need or not found:
        return None
    use_claude = bool(_claude) and time.time() > _pause["claude_until"]
    if not use_claude and not LLM_KEY:
        return None
    cur = c["booking"].get("offer") or {}
    pool = sorted(found, key=lambda o: (not o.get("compliant"), o["price_total"]))[:60]
    prompt = ("You help choose a rental car. The traveller's wish (may be German or English): " + need + "\n"
              "Car currently in the booking: " + (_car_line(cur) if cur else "(none)") + "\n\n"
              "Available offers (offer_id | model | ACRISS | group | seats | bags | transmission | drive | price | rules):\n"
              + "\n".join(_car_line(o) for o in pool) + "\n\n"
              "Only choose cars that really fulfil the wish compared with the car in the booking. For 'bigger' or 'more space' that means: "
              "noticeably more interior or boot space (higher vehicle class by ACRISS, estate, SUV or van, more seats or bags), never a small car "
              "and never fewer seats or bags than now. Use your knowledge of the models, not just the numbers. "
              "Sort: best fulfilment of the wish first, for similar size cars within budget and cheaper ones first. At most 6.\n"
              'Answer only with JSON: {"ids": ["offer_id", ...], "why": "one short sentence in English on why the first fits best"}')
    try:
        if use_claude:
            r = _claude.with_options(timeout=NEED_LIMIT, max_retries=0).messages.create(
                model=CLAUDE_MODEL, max_tokens=400, messages=[{"role": "user", "content": prompt}], thinking={"type": "disabled"})
            raw = "".join(getattr(x, "text", "") for x in r.content)
        else:
            r = httpx.post(f"{LLM_BASE}/chat/completions", timeout=NEED_LIMIT, headers={"Authorization": f"Bearer {LLM_KEY}"},
                           json={"model": LLM_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 400, "temperature": 0})
            r.raise_for_status()
            raw = r.json()["choices"][0]["message"]["content"]
        data = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
    except Exception as err:
        print(f"[cases] Wunsch-Abgleich: {type(err).__name__}: {str(err)[:160]}")
        return None
    by_id = {o["id"]: o for o in pool}
    out = [by_id[i] for i in dict.fromkeys(str(x) for x in data.get("ids") or []) if i in by_id]
    if out:
        c["_need_why"] = str(data.get("why") or "")[:200]
    return out


def _bigger_rule(c: dict, found: list[dict]) -> list[dict]:
    """Plan B ohne Modell: mehr Platz als das Auto in der Buchung, gemessen an Koffern, Sitzen und ACRISS-Klasse."""
    cur = c["booking"].get("offer") or {}
    order = "MNEHCDIJSRFGPULWXO"  # ACRISS-Größenklassen, klein nach groß
    size = lambda o: order.find((o.get("acriss") or "?")[:1])
    seats0, bags0, cls0 = cur.get("passengers") or 0, cur.get("bags") or 0, size(cur) if cur else -1
    out = [o for o in found if (o.get("passengers") or 0) >= seats0 and (o.get("bags") or 0) >= bags0
           and ((o.get("bags") or 0) > bags0 or size(o) > cls0 or any(g in (o.get("group") or "") for g in ("STATION_WAGON", "SUV", "VAN")))]
    return sorted(out, key=lambda o: (not o.get("compliant"), -(o.get("bags") or 0) - size(o), o["price_total"]))


def tool_select(c: dict, offer_id: str) -> tuple[str, list]:
    b = c["booking"]
    pool = (_safe(lambda: offers_for(b, full=True)) or []) + offers_for(b)
    o = next((x for x in pool if x["id"] == offer_id), None)
    if not o:
        return "This offer is no longer available. Here are the current ones.", [_offers_widget(c, offers_for(b), "Current offers")]
    b["offer"] = o
    _finish(c)
    ev_text, ev_w = _ev_switch(c)
    if o["compliant"]:
        return f"**{o['title']}** is in, {eur(b['price_total'])} in total. Within the company budget.{ev_text}", ev_w
    alt = _safe(lambda: _alt_in_budget(c))
    w = {"type": "policy", "offer": o, "reason": o["reason"], "rule": G["text"], "alternative": alt,
         "saving": round(o["price_total"] - alt["price_total"], 2) if alt else None, "approver": EMP["approver"]}
    return (f"**{o['title']}** is in, but {o['reason'][:1].lower() + o['reason'][1:]}.{ev_text} You can still book it, "
            f"then {EMP['approver']} decides. Tap a reason below or write me your own."), ev_w + [w, _brief_widget(c)]


def _ev_switch(c: dict) -> tuple[str, list]:
    """Wechsel auf ein E-Auto: reicht der Akku für die ganze Fahrt? Wenn nicht, Karte mit den geplanten Ladestopps."""
    if not (c["booking"].get("offer") or {}).get("electric"):
        return "", []
    moved = _early_for_charging(c)
    w = _trip_view(c)
    ch = (w.get("map") or {}).get("charge")
    if not ch:
        return "", []
    if not ch["stops"]:
        return " The battery lasts without charging.", []
    return " " + _charge_text(ch) + moved, [w]


def _early_for_charging(c: dict) -> str:
    """Ladepausen auf dem Hinweg verlängern die Fahrt: die Abholung rückt so weit vor, dass sie pünktlich ankommt.
    Nur am selben Tag und zu Öffnungszeiten, sonst bleibt es bei der Frage nach der Abholzeit (_questions)."""
    b, e = c["booking"], c["event"]
    if e.get("all_day") or c.get("flight_event") or c.get("depart_fixed") or not _charge_out(c):
        return ""
    go = _dt(e["start"]) - timedelta(minutes=_drive(c) + 15)
    go -= timedelta(minutes=go.minute % 15)
    new = _fit(b["station"], _iso(go), "pickup")
    if new >= b["pickup"] or new[:10] != b["pickup"][:10] or _dt(new) > go + timedelta(minutes=5):
        return ""  # Station öffnet zu spät oder es wäre der Vortag: das entscheidet sie selbst
    b["pickup"] = new
    _refresh(c)
    _finish(c)
    return f" I moved the pickup to {_dt(new):%H:%M} so you still arrive on time with the charging stops."


def _charge_text(ch: dict) -> str:
    """Ein Satz zu den Ladestopps, getrennt nach Hin- und Rückweg, mit denselben Zahlen wie Karte und Zeitleiste."""
    n_out, n_back = ch.get("outbound_stops", 0), ch["stops"] - ch.get("outbound_stops", 0)
    stops = lambda n: "one charging stop" if n == 1 else f"{n} charging stops"  # noqa: E731
    parts = ([f"{stops(n_out)} on the way there (about {ch['outbound_min']} min)"] if n_out else []) + \
            ([f"{stops(n_back)} on the way back (about {ch['minutes'] - ch['outbound_min']} min)"] if n_back else [])
    return (" and ".join(parts) + ".")[:1].upper() + (" and ".join(parts) + ".")[1:]


def _alt_in_budget(c: dict) -> dict | None:
    """Das Auto im Budget, das Orca statt des gewählten nennen darf: es erfüllt den erkennbaren Bedarf der Fahrt (Antworten zur Fahrt,
    gemerkte Vorlieben, Begründung), wie beim Gegenvorschlag (_counter). None, wenn keines passt: dann wird keine Alternative genannt."""
    want = _wants(c)
    seats, bags = _note_needs(c.get("note") or "")
    want["seats"], want["bags"] = max(want["seats"], seats), max(want["bags"], bags)
    pool = [o for o in _loaded(c["booking"])[0] if o["compliant"] and _pref_ok(o, want)]
    return _choose(pool, c) if pool else None


def _brief_reasons(c: dict) -> list[str]:
    """Begründungen für den Chef zum Antippen, aus Termin und Auto abgeleitet (Plan B, das Modell formuliert mit approval_brief eigene)."""
    b, e = c["booking"], c["event"]
    o = b["offer"] or {}
    title = e["title"].split(":")[0].strip()
    n = e.get("attendees") or 0
    out = [f"{title} with {n} attendees, first impressions count" if n >= 2 else f"Important meeting: {title}"]
    if (o.get("passengers") or 0) >= 5 and (o.get("bags") or 0) >= 4:
        out.append(f"I need the space: {o['passengers']} seats and {o['bags']} bags for equipment and passengers")
    if (b.get("trip_km") or 0) >= 300:
        out.append(f"Long drive, about {b['trip_km']} km on this trip")
    return out[:3]


def _brief_widget(c: dict, reasons: list | None = None) -> dict:
    """Chef-Brief: so kommt die Anfrage beim Chef an (Auto, Limit, Mehrkosten gegenüber der Alternative im Budget), dazu Begründungen."""
    b = c["booking"]
    o = b["offer"]
    alt = _safe(lambda: _alt_in_budget(c))
    extra = round(o["price_total"] - alt["price_total"], 2) if alt and alt["id"] != o["id"] and alt["compliant"] else None
    own = [" ".join(str(r).split())[:110] for r in (reasons or []) if str(r).strip()][:3]
    return {"type": "brief", "approver": EMP["approver"], "from": EMP["name"], "event": c["event"]["title"], "car": o["title"],
            "price_day": o["price_day"], "limit": G.get("max_price_per_day"), "reason": b["check"]["reason"],
            "extra": extra if extra and extra > 0 else None, "alternative": alt["title"] if extra and extra > 0 else None,
            "cost_center": EMP["cost_center"], "reasons": own or _brief_reasons(c), "note": c.get("note")}


def tool_brief(c: dict, reasons: list | None = None) -> tuple[str, list]:
    b = c["booking"]
    if not b["offer"] or b["check"]["compliant"]:
        return f"The booking fits the company rules. {EMP['approver']} doesn't need a reason for it.", []
    if c.get("note"):
        return f"This is how the request goes to {EMP['approver']}, your reason is already in it.", [_brief_widget(c, reasons)]
    return f"This is how the request goes to {EMP['approver']}. Tap a reason or write me your own.", [_brief_widget(c, reasons)]


def tool_note(c: dict, text: str) -> tuple[str, list]:
    text = " ".join((text or "").split())[:400]
    if not text:
        return "Please write me the reason in one sentence.", []
    c["note"] = c["booking"]["note"] = text
    return f"The reason is in the request to {EMP['approver']}: \"{text}\".", []


def tool_times(c: dict, pickup: str | None = None, ret: str | None = None) -> tuple[str, list]:
    b = c["booking"]
    np, nr = pickup or b["pickup"], ret or b["return"]
    fp, fr = _fit(b["station"], np, "pickup"), _fit(_rst(b), nr, "return")
    moved = " The station is closed at the time you wanted, so I took the next open time." if (fp, fr) != (np, nr) else ""
    if _dt(fr) <= _dt(fp):
        return "The return has to be after the pickup. Please give me both times.", []
    b["pickup"], b["return"] = fp, fr
    _refresh(c)
    _finish(c)
    return f"Changed: pickup {_when(b['pickup'])}, return {_when(b['return'])}.{moved} New price {eur(b['price_total'])}.", [_trip_view(c)]


def tool_station(c: dict, query: str = "", station_id: str = "") -> tuple[str, list]:
    b = c["booking"]
    st = None
    if station_id:
        loc = next((l for ls in _queries.values() for l in ls if l["location_id"] == station_id), None)
        st = _station(loc) if loc else None
    elif query:
        st = find_station(query)
    if not st:
        return f"I can't find a SIXT station for \"{query}\". Try a city, an airport or a train station.", []
    b["station"] = st
    b["return_station"] = None  # neue Abholstation: die Rückgabe läuft wieder dort, eine Einweg-Rückgabe wird neu gewählt
    b["pickup"], b["return"] = _fit(st, b["pickup"], "pickup"), _fit(st, b["return"], "return")
    _refresh(c)
    _finish(c)
    if not b["offer"]:
        return f"There's no offer at {st['title']} for these dates.", []
    return (f"Pickup and return are now at **{st['title']}** ({st['hours_text']}). "
            f"The {b['offer']['title']} costs {eur(b['price_total'])} there."), []


# ---------- Rückgabe-Retter: echte Auswege, wenn die Rückgabe nicht zu den Öffnungszeiten passt ----------
# Nur der Vermieter kennt Stationen, Öffnungszeiten und Einwegpreise. Statt zur Hotline zu schicken, rechnet Orca bis zu drei
# Varianten bei SIXT durch: nächster Morgen an derselben Station, am selben Abend an einer länger geöffneten Station in der
# Nähe (Einweg), Abgabe am Zielort (Einweg). Jede Zeile trägt einen echten Preis, ohne Preis gibt es keine Zeile.

def _trip_view(c: dict) -> dict:
    """Tagesablauf wie _trip_widget. Bei Einweg steht an der Rückgabe die Rückgabestation."""
    w = _trip_widget(c)
    rs = c["booking"].get("return_station")
    if rs:
        w["stops"][-1]["sub"] = f"{rs['title']} (one-way)"
    return w


def _up15(d: datetime) -> datetime:
    """Auf die nächste Viertelstunde aufrunden."""
    d = d.replace(second=0, microsecond=0)
    return d + timedelta(minutes=(15 - d.minute % 15) % 15)


def _return_variant(c: dict, target: dict, ret: str) -> dict | None:
    """Echtes Angebot für die Rückgabe an target zur Zeit ret: dasselbe Auto, sonst das Auto, das Orca dort wählen würde (wie _refresh)."""
    b = c["booking"]
    cur = b["offer"]
    snap = {"station": b["station"], "return_station": None if target["id"] == b["station"]["id"] else target, "pickup": b["pickup"], "return": ret}
    if _dt(ret) <= _dt(b["pickup"]):
        return None
    offers = offers_for(snap)
    same = _same_car(offers, cur) or _same_car(_safe(lambda: offers_for(snap, full=True)) or [], cur)
    o = same or _choose(offers, c)
    return {"offer": o, "same": bool(same)} if o else None


def _back_time(c: dict, said: str = "") -> tuple[datetime, bool]:
    """Wann die Reisende wieder am Abholort wäre: die genannte Uhrzeit, sonst Terminende plus Rückfahrt,
    sonst eine Annahme (zwei Stunden nach der geplanten Rückgabe, das zweite Feld sagt es)."""
    b, e, m = c["booking"], c["event"], c.get("merge")
    ret = _dt(b["return"])
    end = None if e.get("all_day") else _dt(e["end"])
    if m and m["state"] == "yes":
        end = max(end, _dt(m["end"])) if end else _dt(m["end"])
    s = (said or "").strip()
    full = re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", s)
    hm = re.search(r"\b(\d{1,2})(?:[:.](\d{2}))?", s)
    if full:
        return _up15(_dt(full.group(0))), False
    if hm and int(hm.group(1)) < 24 and int(hm.group(2) or 0) < 60:
        want = (end or ret).replace(hour=int(hm.group(1)), minute=int(hm.group(2) or 0))
        return _up15(want + timedelta(days=1) if end and want < end else want), False
    calc = end + timedelta(minutes=_drive(c)) if end else None
    if calc and calc > ret:
        return _up15(calc), False
    return _up15(ret + timedelta(hours=2)), True


def tool_returns(c: dict, back: str = "") -> tuple[str, list]:
    """Rückgabe-Retter: rechnet echte Auswege bei SIXT durch und zeigt bis zu drei als Widget. Ändert nichts,
    jede Zeile ist die Aktion set_return. back: wann sie wieder am Abholort wäre (HH:MM oder YYYY-MM-DDTHH:MM)."""
    b = c["booking"]
    cur, st, rst = b["offer"], b["station"], _rst(b)
    if not cur:
        return "For that I need a car in the booking first.", []
    want, assumed = _back_time(c, back)
    dest = c.get("dest")
    home = (st["lat"], st["lon"]) if st.get("lat") else None
    origin = tuple(PLACES[dest]) if dest else home
    leave = want - timedelta(minutes=_drive(c)) if dest else want  # so spät fährt sie am Termin los
    jobs: list[tuple[str, dict, str]] = []  # (Art, Rückgabestation, Rückgabezeit)
    seen = {st["id"]}

    # (a) Dieselbe Station: zur genannten Zeit, wenn sie dann offen hat, sonst am nächsten Morgen zur Öffnung
    open_then = not st["hours"] or _is_open(st, _iso(want))
    if open_then:
        jobs.append(("same", st, _iso(want)))
    else:
        w = _window(st, want)
        nxt = (want, w) if w and want.strftime("%H:%M") < w[0] else _open_day(st, want, 1)
        if nxt:
            jobs.append(("morning", st, f"{nxt[0]:%Y-%m-%d}T{nxt[1][0]}"))

    # (b) Am selben Abend an einer Station in der Nähe, die dann noch offen hat (Einweg)
    if home and not open_then:
        near = sorted((k for k in PLACES if _km(home, PLACES[k]) <= 130), key=lambda k: _km(home, PLACES[k]))[:6]
        found = list(_vars.map(lambda k: _safe(lambda: find_stations(k.title())) or [], near))
        locs = []
        for l in (l for ls in found for l in ls):
            if l["location_id"] in seen or BAD_STATION.search(l.get("title", "")):
                continue
            seen.add(l["location_id"])
            hrs = _hours(l)
            if hrs and _is_open({"hours": hrs}, _iso(want)):
                locs.append(l)
        sts = [s for s in _vars.map(lambda l: _safe(lambda: _station(l)), locs[:10]) if s and s.get("lat")]
        sts.sort(key=lambda s: _km(home, (s["lat"], s["lon"])))
        _step(f"Checked opening hours of {len(seen)} stations nearby, {len(sts)} are still open at {want:%H:%M}")
        for s in sts[:3]:
            t = _up15(leave + timedelta(minutes=_leg(origin, (s["lat"], s["lon"]))[1] + 10))
            if _is_open(s, _iso(t)):
                jobs.append(("late", s, _iso(t)))

    # (c) Der Termin ist weit weg: gleich am Zielort abgeben (Einweg), die Rückfahrt mit dem Auto entfällt
    if dest and not c.get("flight") and (c.get("oneway_km") or 0) >= 120:
        # ohne genannte Uhrzeit zählt der bisherige Plan: sie fährt so los, dass sie zur geplanten Rückgabe zurück wäre
        t = _up15((_dt(b["return"]) - timedelta(minutes=_drive(c)) if assumed else leave) + timedelta(minutes=30))
        locs = [l for l in (_safe(lambda: find_stations(dest.title())) or [])
                if l["location_id"] not in seen and not BAD_STATION.search(l.get("title", "")) and _hours(l) and _is_open({"hours": _hours(l)}, _iso(t))]
        locs.sort(key=lambda l: l.get("type") != "train_station")  # Bahnhof zuerst: von dort geht es ohne Auto heim
        for s in (s for s in _vars.map(lambda l: _safe(lambda: _station(l)), locs[:2]) if s):
            jobs.append(("dest", s, _iso(t)))

    got = list(_vars.map(lambda j: _safe(lambda: _return_variant(c, j[1], j[2])), jobs))
    _step(f"Got real SIXT prices for {len(jobs)} returns")
    base = cur["price_total"]
    picked: dict[str, tuple] = {}
    for (kind, s, iso), v in zip(jobs, got):
        if not v:  # ohne echten Preis keine Zeile
            continue
        key = "home" if kind in ("same", "morning") else kind
        if key not in picked or (kind == "dest" and v["offer"]["price_total"] < picked[key][3]["offer"]["price_total"]):
            picked[key] = (kind, s, iso, v)
    opts, guess = [], False
    for kind, s, iso, v in (picked[k] for k in ("home", "late", "dest") if k in picked):
        o, t = v["offer"], _dt(iso)
        delta = round(o["price_total"] - base, 2)
        pay = (f"The {cur['title']} isn't available for that, with the {o['title']} {eur(o['price_total'])} instead of {eur(base)}." if not v["same"]
               else f"The {o['title']} stays at {eur(base)}." if abs(delta) < 0.01 else f"The {o['title']} for {eur(o['price_total'])} instead of {eur(base)}.")
        close = (_window(s, t) or ("", ""))[1]
        # why: die Konsequenz in einem Halbsatz, sub: Zeit, Station und der echte Preis
        if kind == "same":
            title = f"Return at {t:%H:%M} at the same station"
            why = f"The station is still open then{' (until ' + close + ')' if close else ''}, you return as planned."
            sub = f"{_day(t)}, {st['title']}. {pay}"
        elif kind == "morning":
            title = f"{'Next morning' if (t.date() - want.date()).days == 1 else _day(t)} at {t:%H:%M} at the same station"
            why = "You keep the car overnight."
            sub = f"{_day(t)}, {st['title']}. {pay}"
        elif kind == "late":
            km, _mins, real = _leg(home, (s["lat"], s["lon"]))
            guess = guess or not real
            onward = "then carry on without a car" if c.get("flight") else "then home by train" if s["type"] in ("airport", "train_station") else "then home without a car"
            title = f"{'Same evening' if t.hour >= 17 else 'Same day'} at {s['title']}"
            why = f"{max(1, round(km))} km from {st['title']}{'' if real else ' (estimate)'}, {onward}."
            sub = f"Return {t:%H:%M}, open until {close}. One-way: {pay}"
        else:
            title = f"Drop it off in {dest.title()}"
            why = "No drive back, you go home without the car."
            sub = f"Return {t:%H:%M} at {s['title']}. One-way: {pay}"
        opts.append({"kind": kind, "icon": s["type"], "title": title, "why": why, "sub": sub, "price": o["price_total"], "delta": delta, "key": f"{s['id']}|{iso}",
                     "action": {"type": "set_return", "station_id": s["id"], "time": iso}, "label": f"Return {_when(iso)}, {s['title']}"})

    w = _window(rst, want)
    shut = f"closes at {w[1]}" if w and want.strftime("%H:%M") > _hm(w[1]) else "is closed then"
    lead = (f"You'd be back around {want:%H:%M}" + (", I'm assuming that until you tell me a time" if assumed else "")
            + (f". The station {rst['title']} {shut}." if not open_then else "."))
    if not opts:
        return (f"{lead} I can't find a priced return at SIXT for that right now, so the booking stays at {_when(b['return'])}. "
                "Give me another time or a station and I'll recalculate."), []
    if (c.get("questions") or [{}])[0].get("key") == "return_early":
        c["asked"] = "return_early"  # die Auswege beantworten die offene Frage: ihr Text wird nicht noch einmal angehängt
    ways = {1: "one option", 2: "two options", 3: "three options"}[len(opts)]
    best = min(opts, key=lambda x: x["delta"])
    cost = "at no extra cost" if best["delta"] < 0.01 else f"for {eur(best['delta'])} more"
    widget = {"type": "returns", "verdict": f"Back around {want:%H:%M}, the station {shut}" if not open_then else f"Return at {want:%H:%M} works",
              "car": cur["title"], "base": base, "back": _iso(want), "assumed": assumed, "station": st["title"], "options": opts,
              "selected": f"{rst['id']}|{b['return']}", "estimate": guess}
    return (f"{lead} There are {ways}, each with a real SIXT price. Cheapest, {cost}: {best['title'][:1].lower() + best['title'][1:]}. "
            "Tap one and I'll change the return."), [widget]


def tool_return(c: dict, station_id: str = "", when: str = "", query: str = "") -> tuple[str, list]:
    """Rückgabe umstellen: andere Zeit, andere Station (Einweg) oder beides. Die Abholstation als Ziel beendet den Einweg."""
    b = c["booking"]
    st, target = b["station"], _rst(b)
    if station_id or query:
        target = _station_by_id(station_id) if station_id else find_station(query)
        if not target:
            return "I can't find that station at SIXT. Give me a city, an airport or a train station.", []
    want = when or b["return"]
    fr = _fit(target, want, "return")
    if _dt(fr) <= _dt(b["pickup"]):
        return "The return has to be after the pickup. Please give me a later time.", []
    one_way = target["id"] != st["id"]
    b["return_station"], b["return"] = (target if one_way else None), fr
    _refresh(c)  # holt die Angebote mit der Rückgabestation: bei Einweg steckt der Einwegpreis im Angebot
    if not b["offer"]:
        raise RuntimeError(f"no offer for a return at {target['title']}")
    c["return_drive"] = _leg(tuple(PLACES[c["dest"]]), (target["lat"], target["lon"]))[1] + 10 if one_way and c.get("dest") and target.get("lat") else None
    c.setdefault("acks", {})["return_early"] = True  # die Rückgabe ist jetzt bewusst gewählt
    _finish(c)
    moved = " The station is closed at the time you wanted, so I took the next open time." if fr != want else ""
    where = f"at **{target['title']}** (one-way, {target['hours_text']})" if one_way else f"at {st['title']}"
    why = b["check"]["reason"]
    over = "" if b["check"]["compliant"] else f" That means: {why[:1].lower() + why[1:]}. {EMP['approver']} decides at approval."
    return (f"Return is now {_when(b['return'])} {where}.{moved} The **{b['offer']['title']}** now costs {eur(b['price_total'])} in total.{over}"), [_trip_view(c)]


# ---------- Durchmieten statt Doppelmiete ----------
# Zwei eigene Fahrten ab derselben Station, die Rückgabe der ersten und die Abholung der zweiten liegen höchstens CHAIN_GAP_H Stunden
# auseinander (oder überlappen): das ist eine Miete. Orca meldet sich von selbst in der ersten Fahrt, mit dem echten Preis von SIXT
# für den durchgehenden Zeitraum. Verknüpft wird mit denselben Mitteln wie zwei Termine am selben Tag (merge, linked, linked_to).

CHAIN_GAP_H = 18


def _chain_chips() -> list[dict]:
    return [{"label": "Keep the car through", "action": {"type": "answer", "key": "chain", "value": "yes"}},
            {"label": "Keep them separate", "action": {"type": "answer", "key": "chain", "value": "no"}}]


def _chain_pairs() -> list[tuple[dict, dict]]:
    """Paare (erste, zweite Fahrt), die eine Miete sein könnten und noch nie angeboten wurden. Merkt sich jedes Paar in a['chains'],
    damit es höchstens einmal gefragt wird. Läuft unter der Sperre (ensure)."""
    def free(c):  # eigene Fahrt mit fertigem Vorschlag, noch nicht gebucht, ohne Einweg und ohne verknüpften zweiten Termin
        b = c.get("booking")
        return (b and b.get("offer") and c["status"] == "open" and not c["linked_to"] and not b.get("return_station")
                and not (c.get("merge") and c["merge"]["state"] != "no"))
    live = [c for c in CASES.values() if free(c)]
    out = []
    for a in live:
        if a.get("busy") or (a.get("chain") or {}).get("state") == "open" or (a.get("replan") or {}).get("state") == "open" or time.time() < a.get("chain_wait", 0):
            continue
        ba = a["booking"]
        for z in sorted(live, key=lambda c: c["booking"]["pickup"]):
            bz = z["booking"]
            if z is a or z["id"] in a.get("chains", []) or bz["station"]["id"] != ba["station"]["id"]:
                continue
            gap = (_dt(bz["pickup"]) - _dt(ba["return"])).total_seconds() / 3600
            if _dt(bz["pickup"]) > _dt(ba["pickup"]) and _dt(bz["return"]) > _dt(ba["return"]) and gap <= CHAIN_GAP_H:
                a.setdefault("chains", []).append(z["id"])
                out.append((a, z))
                break
    return out


def _chain_late(z: dict) -> tuple[datetime, str] | None:
    """Käme die zweite Fahrt getrennt gebucht zu spät zum Termin? Dann (Ankunft, Öffnungszeit der Station)."""
    e, b = z["event"], z["booking"]
    if e.get("all_day"):
        return None
    pick = _dt(b["pickup"])
    arrive = pick + timedelta(minutes=_drive(z))
    w = _window(b["station"], pick)
    return (arrive, w[0] if w else "") if arrive > _dt(e["start"]) + timedelta(minutes=5) else None


def _chain_widget(a: dict, z: dict, one: dict) -> dict:
    """Zeitleiste mit beiden Terminen, den zwei Mieten und der einen durchgehenden Miete, dazu der echte Preisvergleich."""
    ba, bz = a["booking"], z["booking"]

    def lane(c, b):
        e = c["event"]
        return {"title": e["title"], "start": e["start"], "end": e["end"], "all_day": bool(e.get("all_day")), "pickup": b["pickup"], "return": b["return"],
                "car": b["offer"]["title"], "price": b["offer"]["price_total"], "days": _days(b["pickup"], b["return"])}
    two = round(ba["offer"]["price_total"] + bz["offer"]["price_total"], 2)
    saving = round(two - one["price_total"], 2)
    gap = (_dt(bz["pickup"]) - _dt(ba["return"])).total_seconds() / 3600
    late = _chain_late(z)
    points = [f"One handover less: the return on {_when(ba['return'])} and the pickup on {_when(bz['pickup'])} are no longer needed."]
    if late:
        points.append(f"You're on time: booked separately you'd only reach {z['event']['title']} around {late[0]:%H:%M}, "
                      f"{'the station only opens at ' + late[1] if late[1] else 'the station is closed that early'}. This way the car is already with you.")
    else:
        points.append(f"The car is already with you{' in the morning' if _dt(bz['pickup']).hour < 11 else ''}, you leave for {z['event']['title']} whenever you like.")
    verdict = (f"One rental instead of two: {eur(saving)} cheaper" if saving >= 0.5 else
               f"One rental instead of two: {eur(-saving)} more, but one handover less" if saving <= -0.5 else "One rental instead of two, same price")
    return {"type": "chain", "verdict": verdict, "station": ba["station"]["title"], "first": lane(a, ba), "second": lane(z, bz),
            "one": {"pickup": ba["pickup"], "return": bz["return"], "car": one["title"], "price": one["price_total"], "days": _days(ba["pickup"], bz["return"])},
            "two": two, "saving": saving, "gap_hours": round(gap, 1), "points": points, "late": bool(late)}


def _chain_offer(a: dict, z: dict):
    """Rechnet die durchgehende Miete mit demselben Auto echt bei SIXT und meldet sich von selbst in der ersten Fahrt
    (wie flight_cancelled: Nachricht anhängen, alert, seq). Ohne echten Preis gibt es keinen Vorschlag."""
    ba, bz = a["booking"], z["booking"]
    stamp = (ba["pickup"], ba["return"], bz["pickup"], bz["return"], ba["offer"]["id"], bz["offer"]["id"])
    snap = {"station": ba["station"], "pickup": ba["pickup"], "return": bz["return"]}
    try:
        one = _same_car(offers_for(snap), ba["offer"]) or _same_car(offers_for(snap, full=True), ba["offer"])
    except Exception:  # SIXT nicht erreichbar: das Paar in einer Minute noch einmal versuchen
        with LOCK:
            a["chains"] = [x for x in a.get("chains", []) if x != z["id"]]
            a["chain_wait"] = time.time() + 60
        return
    if not one:
        return
    for _ in range(60):
        with LOCK:
            if not a.get("busy"):
                now_a, now_z = a.get("booking") or {}, z.get("booking") or {}
                same = (a["status"] == "open" and z["status"] == "open" and not z["linked_to"] and now_a.get("offer") and now_z.get("offer")
                        and stamp == (now_a["pickup"], now_a["return"], now_z["pickup"], now_z["return"], now_a["offer"]["id"], now_z["offer"]["id"]))
                if not same:  # inzwischen hat sich eine der beiden Fahrten geändert: beim nächsten ensure neu prüfen
                    a["chains"] = [x for x in a.get("chains", []) if x != z["id"]]
                    return
                w = _chain_widget(a, z, one)
                a["chain"] = {"with": z["id"], "title": z["event"]["title"], "state": "open", "one": one["price_total"], "two": w["two"]}
                late = _chain_late(z)
                text = (f"On {_when(bz['pickup'])[:-6]} you need a car again for **{z['event']['title']}**. "
                        f"Keeping this one through costs {eur(one['price_total'])} instead of {eur(w['two'])}"
                        + (" and you're on time." if late else ".") + " Shall I?")
                a["messages"].append(_msg("agent", text, [w], _chain_chips()))
                _voice(a, a["messages"][-1], "two back-to-back trips from the same station can be one continuous rental")  # das Modell formuliert, die Zahlen bleiben die des Codes
                a["alert"] = True
                a["seq"] += 1
                return
        time.sleep(0.5)
    with LOCK:  # die Fahrt war die ganze Zeit beschäftigt: später noch einmal
        a["chains"] = [x for x in a.get("chains", []) if x != z["id"]]


def _chain_apply(c: dict, yes: bool) -> tuple[str, list]:
    """Antwort auf den Vorschlag. Ja: die erste Fahrt bekommt den Zeitraum bis zur Rückgabe der zweiten, die zweite wird verknüpft
    (linked, linked_to), der zweite Termin läuft als merge mit. Danach rechnen Tagesablauf, Rückfragen und Schiene mit beiden Terminen."""
    ch, b = c["chain"], c["booking"]
    z = CASES.get(ch["with"])
    if not yes:
        ch["state"] = "no"
        return f"Okay, **{ch['title']}** stays a separate trip with its own booking.", []
    bz = (z or {}).get("booking")
    if not bz or z["status"] not in ("open", "declined") or z["linked_to"] or bz["station"]["id"] != b["station"]["id"] or _dt(bz["return"]) <= _dt(b["pickup"]):
        ch["state"] = "no"
        return f"**{ch['title']}** has changed in the meantime, so it stays two separate bookings.", []
    old_ret, old_pick = b["return"], bz["pickup"]
    b["return_station"], b["return"] = None, _fit(b["station"], bz["return"], "return")
    _refresh(c)  # echtes Angebot für den durchgehenden Zeitraum. Lehnt SIXT ab, stellt act die Buchung zurück und der Vorschlag bleibt offen.
    if not b["offer"]:
        raise RuntimeError("no offer for the continuous period")
    ez, dz = z["event"], _drive(z)
    start, end = ((_iso(_dt(bz["pickup"]) + timedelta(minutes=dz)), _iso(_dt(bz["return"]) - timedelta(minutes=dz))) if ez.get("all_day")
                  else (ez["start"], ez["end"]))
    ch["state"] = "yes"
    c["merge"] = {"event_id": z["id"], "title": ez["title"], "return": bz["return"], "start": start, "end": end, "state": "yes",
                  "chain": True, "drive": dz, "km": bz.get("trip_km")}
    z["linked_to"], z["status"] = c["id"], "linked"
    z["alert"] = False
    z["seq"] += 1
    (c.get("acks") or {}).pop("return_early", None)  # die Rückgabe ist neu: gegen den zweiten Termin frisch prüfen
    _finish(c)
    return (f"Done: one rental from {_when(b['pickup'])} to {_when(b['return'])}, **{b['offer']['title']}** for {eur(b['price_total'])} in total. "
            f"**{ez['title']}** now runs on this trip. The return on {_when(old_ret)} and the pickup on {_when(old_pick)} are no longer needed."), [_trip_view(c)]


def _unchain(c: dict) -> tuple[str, list]:
    """Durchmieten zurücknehmen (z. B. nach einer Ablehnung): die erste Fahrt endet wieder mit ihrem eigenen Termin,
    der zweite Termin bekommt einen eigenen Vorschlag."""
    m = c.get("merge") or {}
    z = CASES.get(m.get("event_id")) if m.get("chain") else None
    if not z or z.get("linked_to") != c["id"] or c["status"] not in ("open", "declined"):
        return "Nothing is combined into one rental here.", []
    b = c["booking"]
    c["merge"] = None
    (c.get("chain") or {})["state"] = "no"
    b["return"] = _fit(b["station"], c["plan"]["return"], "return")
    _refresh(c)
    _finish(c)
    z["linked_to"], z["status"], z["error"] = None, "preparing", None
    z["seq"] += 1
    _pool.submit(_build, z)
    return (f"Split up: this trip ends at {_when(b['return'])} again, **{b['offer']['title']}** for {eur(b['price_total'])}. "
            f"I'm building a separate proposal for **{z['event']['title']}** now."), [_trip_view(c)]


def tool_protection(c: dict, pid: str) -> tuple[str, list]:
    b = c["booking"]
    opts = b["options"]["protection"]
    hit = next((p for p in opts if p["id"] == str(pid) or (pid and pid.lower() in p["title"].lower())), None)
    if not hit:
        return "That protection package isn't available for this car.", [_protection_widget(c)]
    b["protection"] = hit["id"]
    _finish(c)
    p = b["protection_info"]
    extra = f" That's {eur(p['per_day'])} per day." if p["per_day"] else ""
    return f"**{p['title']}** is selected ({p['text']}).{extra} Total {eur(b['price_total'])}.", []


def tool_mileage(c: dict, mid: str) -> tuple[str, list]:
    b = c["booking"]
    plans = b["options"]["mileage"]
    hit = next((m for m in plans if m["id"] == str(mid)), None) or (next((m for m in plans if m["included_km"] is None), None) if re.search(r"unbe|unlim", str(mid).lower()) else None)
    if not hit:
        return "That mileage package isn't available for this car.", [_mileage_widget(c)]
    before = (_km_check(c)["current"] or {}).get("surcharge") or 0
    b["mileage"] = hit["id"]
    _finish(c)
    after = (_km_check(c)["current"] or {}).get("surcharge") or 0
    note = (f" That saves you about {eur(before)} in extra mileage charges for the trip." if before and not after
            else f" For your trip that adds about {eur(after)} in extra mileage charges." if after else "")
    return f"Mileage package **{hit['title']}** is selected.{note} Total {eur(b['price_total'])}.", []


def tool_extra(c: dict, xid: str, on: bool = True) -> tuple[str, list]:
    b = c["booking"]
    hit = next((x for x in b["options"]["extras"] if x["id"] == xid or (xid and xid.lower() in x["title"].lower())), None)
    if not hit:
        return "That extra isn't available for this car.", [_extras_widget(c)]
    cur = set(b.get("extras") or [])
    cur.add(hit["id"]) if on else cur.discard(hit["id"])
    b["extras"] = sorted(cur)
    _finish(c)
    return f"**{hit['title']}** is {'added' if on else 'removed'} ({hit['label']}). Total {eur(b['price_total'])}.", []


def _protection_widget(c: dict) -> dict:
    b = c["booking"]
    return {"type": "protection", "options": b["options"]["protection"], "selected": b["protection"], "days": b["days"], "real": b["options"]["real"]}


def _km_check(c: dict) -> dict:
    """Kilometer-Check: geschätzte Strecke gegen die Inklusiv-Kilometer. Nachzahlung je Paket = Überhang mal Kilometerpreis von SIXT."""
    b = c["booking"]
    km = b.get("trip_km")
    opts = []
    for m in b["options"]["mileage"]:
        over = max(0, km - m["included_km"]) if km and m.get("included_km") else 0
        fee = round(over * (m.get("extra_km") or 0), 2)
        opts.append({**m, "over_km": over, "surcharge": fee, "cost": round(m["price_total"] + fee, 2)})
    cur = next((m for m in opts if m["id"] == b.get("mileage")), None)
    best = min(opts, key=lambda m: m["cost"]) if km and opts else None
    worst = max(opts, key=lambda m: m["cost"]) if km and opts else None
    return {"options": opts, "current": cur, "best": best, "trip_km": km,
            "saving": round(worst["cost"] - best["cost"], 2) if best else 0}


def _mileage_widget(c: dict) -> dict:
    b = c["booking"]
    k = _km_check(c)
    base = next((m for m in k["options"] if m.get("included_km")), None)
    best = k["best"] if k["best"] and k["saving"] > 0 else None
    verdict = ""
    if k["trip_km"] and base:
        if not base["over_km"]:
            verdict = f"Fits: about {k['trip_km']} of {base['included_km']} km"
        elif best and best["id"] != base["id"]:
            verdict = f"About {eur(base['surcharge'])} extra to pay or {eur(best['price_total'])} for unlimited"
        else:
            verdict = f"About {base['over_km']} km more than included"
    return {"type": "mileage", "options": k["options"], "selected": b.get("mileage"), "trip_km": k["trip_km"], "verdict": verdict,
            "best": best["id"] if best else None, "saving": k["saving"], "estimate": bool(k["trip_km"])}


def _extra(c: dict, *words: str) -> dict | None:
    """Erstes echtes Extra, dessen Titel eines der Wörter enthält."""
    return next((x for x in c["booking"]["options"]["extras"] if any(w in x["title"].lower() for w in words)), None)


def _featured_extras(c: dict) -> list[dict]:
    """Extras, die zu diesem Termin passen, je mit Grund. Regeln als Plan B, das Modell schlägt mit suggest_extras selbst vor."""
    b, e = c["booking"], c["event"]
    places = [p for p in [c.get("dest"), *(c.get("stops") or [])] if p]
    out: list[dict] = []

    def add(x, reason):
        if x and len(out) < 3 and all(f["id"] != x["id"] for f in out):
            out.append({"id": x["id"], "reason": reason})

    far = next((p for p in places if p in ABROAD), None)
    if far:
        add(_extra(c, "auslandsfahrt", "cross-border", "cross border", "foreign"), f"You're driving to {far.title()}, which is in {ABROAD[far]}.")
    month = _dt(b["pickup"]).month
    snow = next((p for p in places if p in SNOW), None)
    if snow and month in (11, 12, 1, 2, 3):
        add(_extra(c, "schneeketten", "snow chain"), f"{snow.title()} is {SNOW[snow]}, there can be snow there in {MONTH_NAMES[month - 1]}.")
    riders, drive = c.get("riders") or 0, _drive(c)
    hours = f"{round(drive / 30) / 2:g}"
    if riders >= 2:
        group = {2: "two", 3: "three", 4: "four", 5: "five"}.get(riders, str(riders))
        add(_extra(c, "zusatzfahrer", "additional driver"), f"There are {group} of you: with an additional driver someone else may drive too.")
    elif (e.get("attendees") or 0) >= 2 and c.get("oneway_km") and drive >= 120:
        add(_extra(c, "zusatzfahrer", "additional driver"), f"About {hours} hours of driving each way: if someone comes along, you can take turns.")
    if c.get("flight") and not e.get("all_day"):
        slack = (_dt(e["start"]) - _dt(b["pickup"])).total_seconds() / 60 - drive
        if slack <= 45:
            add(_extra(c, "priority"), "There's little time between landing and the meeting: at the priority counter you get the key without queueing.")
        if not (b["offer"] or {}).get("electric"):
            add(_extra(c, "tankservice", "refuel", "fuel service"), "You return at the airport: with the refuelling service you skip the petrol station before.")
    return out


def _extras_widget(c: dict, featured: list[dict] | None = None) -> dict:
    """Extras von SIXT. featured: bis zu drei passende mit Grund, sie stehen oben, der Rest hinter 'alle zeigen'."""
    b = c["booking"]
    opts = b["options"]["extras"]
    feat = _featured_extras(c) if featured is None else featured
    ids = {x["id"] for x in opts}
    feat = [f for f in feat if f["id"] in ids][:3]
    order = {f["id"]: i for i, f in enumerate(feat)}
    opts = sorted(opts, key=lambda x: order.get(x["id"], len(order)))  # stabil: der Rest behält die Reihenfolge von SIXT
    return {"type": "extras", "options": opts, "selected": b.get("extras") or [], "days": b["days"], "featured": feat}


def tool_extras(c: dict, items: list | None = None) -> tuple[str, list]:
    """Extras zum Termin: hebt passende Extras mit Grund hervor. items vom Modell ([{id, reason}]), sonst die Regeln."""
    opts = c["booking"]["options"]["extras"]
    if not opts:
        return "SIXT doesn't offer any extras for this car right now.", []
    feat = None
    if items:
        feat = []
        for it in items[:3]:
            key = str((it or {}).get("id", "")).lower()
            hit = next((x for x in opts if x["id"].lower() == key or (key and key in x["title"].lower())), None)
            reason = " ".join(str((it or {}).get("reason", "")).split())[:140]
            if hit and reason and all(f["id"] != hit["id"] for f in feat):
                feat.append({"id": hit["id"], "reason": reason})
    w = _extras_widget(c, feat or None)
    names = [x["title"] for f in w["featured"] for x in w["options"] if x["id"] == f["id"]]
    if not names:
        return "I don't see an extra you need for this trip. Below is everything SIXT offers for the car anyway.", [w]
    listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return (f"For this trip, **{listed}** {'fits' if len(names) == 1 else 'fit'}. Nothing is booked yet, "
            "tap the switch to add it."), [w]


def tool_stop(c: dict, city: str) -> tuple[str, list]:
    """Weiteres Ziel auf derselben Fahrt: die geschätzte Strecke wird länger, danach Kilometer-Check und passende Extras."""
    b = c["booking"]
    key = _city(city or "") or (city or "").lower().strip()
    if key not in PLACES or not c.get("dest"):
        return f"I can't add \"{city}\" to the route. Please give me a bigger town nearby.", []
    stops = c.setdefault("stops", [])
    if key != c["dest"] and key not in stops:
        stops.append(key)
    _finish(c)
    k = _km_check(c)
    cur = k["current"] or {}
    text = f"With the detour to **{key.title()}** it's about {b['trip_km']} km (estimate)."
    if cur.get("surcharge"):
        text += f" That's {cur['over_km']} km more than the package, about {eur(cur['surcharge'])} extra to pay."
    widgets = [_mileage_widget(c)]
    feat = _featured_extras(c)
    if feat:
        w = _extras_widget(c, feat)
        names = [x["title"] for f in w["featured"] for x in w["options"] if x["id"] == f["id"]]
        listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        text += f" {listed} {'fits' if len(names) == 1 else 'fit'} well with that."
        widgets.append(w)
    return text, widgets


def _same_car(offers: list[dict], cur: dict) -> dict | None:
    return next((o for o in offers if o["acriss"] == cur["acriss"] and o["title"] == cur["title"]), None)


def _station_variant(loc: dict, b: dict, cur: dict) -> tuple[dict, dict] | None:
    """Dasselbe Auto an einer anderen Station, gleicher Zeitraum. None, wenn die Station dann zu hat oder das Auto dort fehlt."""
    st = _station(loc)
    if _fit(st, b["pickup"], "pickup") != b["pickup"] or _fit(st, b["return"], "return") != b["return"]:
        return None
    snap = {"station": st, "pickup": b["pickup"], "return": b["return"]}
    same = _same_car(offers_for(snap), cur) or _same_car(_safe(lambda: offers_for(snap, full=True)) or [], cur)
    return (st, same) if same else None


def _station_fee(draft_id: str | None) -> float | None:
    """Standortzuschlag im jetzigen Preis, aus der Preisaufschlüsselung des Entwurfs bei SIXT."""
    if not draft_id:
        return None
    s = sixt.call("GetBookingSummary", {"booking_id": draft_id})
    for grp in s.get("price_breakdown") or []:
        for ln in grp.get("lines") or []:
            if re.search(r"standortzuschlag|location (fee|surcharge)", (ln.get("description") or "").lower()):
                return round(ln.get("amount") or 0, 2) or None
    return None


def tool_savings(c: dict) -> tuple[str, list]:
    """Sparhebel: rechnet echte Varianten bei SIXT durch (andere Station derselben Stadt, günstigeres Auto im Budget,
    ein Miettag weniger) und zeigt die bis zu drei größten Ersparnisse. Jeder Hebel ist eine vorhandene Aktion. Ändert nichts."""
    b = c["booking"]
    cur, st = b["offer"], b["station"]
    if not cur:
        return "For that I need a car in the booking first.", []
    base = cur["price_total"]
    levers: list[dict] = []
    draft = c.get("draft_id")
    fee_job = _vars.submit(lambda: _safe(lambda: _station_fee(draft)))

    # 1. Andere Stationen derselben Stadt, dasselbe Auto
    city = re.split(r"[\s\-]", st["title"].strip())[0]  # "Stuttgart Flughafen", "Ingolstadt-Manching Flughafen": der Stadtname steht vorn
    locs = [l for l in (_safe(lambda: find_stations(city)) or [])
            if l["location_id"] != st["id"] and not BAD_STATION.search(l.get("title", ""))][:4]
    hits = [h for h in _vars.map(lambda l: _safe(lambda: _station_variant(l, b, cur)), locs) if h]
    _step(f"Compared prices at {len(locs) + 1} stations in {city}" if locs else f"{city} only has this station")
    by_station = []
    for other, same in hits:
        save = round(base - same["price_total"], 2)
        if save < 1:
            continue
        away = ""
        if st.get("lat") and other.get("lat"):
            away = f" About {max(1, round(_km((st['lat'], st['lon']), (other['lat'], other['lon']))))} km from {st['title']} (estimate)."
        by_station.append({"kind": "station", "icon": other["type"], "title": f"Pick up at {other['title']}",
                           "sub": f"The {same['title']} there for {eur(same['price_total'])} instead of {eur(base)}.{away}",
                           "saving": save, "action": {"type": "set_station", "station_id": other["id"]}, "label": f"Station {other['title']}"})
    levers += sorted(by_station, key=lambda x: -x["saving"])[:2]

    # 2. Günstigstes passendes Auto im Budget an der jetzigen Station
    pool = _safe(lambda: offers_for(b, full=True)) or offers_for(b)
    fits = [o for o in pool if o["compliant"] and (o["passengers"] or 0) >= 4 and (not o["electric"] or _ev_ok(o, c))]
    _step(f"Compared {len(fits)} cars within budget at {st['title']}")
    cheap = next((o for o in fits if o["id"] != cur["id"] and o["price_total"] <= base - 1), None)
    if cheap:
        spec = ", ".join(str(x) for x in [cheap["passengers"] and f"{cheap['passengers']} seats", cheap["bags"] and f"{cheap['bags']} bags",
                                           cheap["transmission"], cheap["electric"] and "electric"] if x)
        levers.append({"kind": "car", "icon": "car", "title": f"{cheap['title']} instead of {cur['title']}",
                       "sub": f"{spec}. {eur(cheap['price_total'])} instead of {eur(base)}.", "saving": round(base - cheap["price_total"], 2),
                       "action": {"type": "select_offer", "offer_id": cheap["id"]}, "label": f"Take the {cheap['title']}"})

    # 3. Ein Miettag weniger: SIXT rechnet in 24-Stunden-Blöcken ab der Abholung
    e = c["event"]
    if b["days"] >= 2 and not e.get("all_day"):
        end = _dt(e["end"])
        m = c.get("merge")
        if m and m["state"] == "yes":
            end = max(end, _dt(m["end"]))
        ret = _iso(_dt(b["pickup"]) + timedelta(days=b["days"] - 1))
        if _dt(ret) >= end + timedelta(minutes=_drive(c)) and _fit(st, ret, "return") == ret:
            snap = {"station": st, "return_station": b.get("return_station"), "pickup": b["pickup"], "return": ret}
            same = _same_car(_safe(lambda: offers_for(snap)) or [], cur) or _same_car(_safe(lambda: offers_for(snap, full=True)) or [], cur)
            _step("Checked the price with one rental day less")
            if same and same["price_total"] <= base - 1:
                levers.append({"kind": "time", "icon": "clock", "title": f"Return already on {_when(ret)}",
                               "sub": f"One rental day less, SIXT bills in 24-hour blocks from pickup. {eur(same['price_total'])} instead of {eur(base)}.",
                               "saving": round(base - same["price_total"], 2), "action": {"type": "set_times", "return": ret}, "label": f"Return {_when(ret)}"})

    levers = sorted(levers, key=lambda x: -x["saving"])[:3]
    fee = fee_job.result()
    checked = "compared " + (f"{len(locs) + 1} stations in {city}" if locs else f"the station {st['title']}") + f" and {len(fits)} cars within budget"
    if not levers:
        return (f"It doesn't get cheaper for these dates: I {checked}. "
                f"The **{cur['title']}** for {eur(base)} is already the best price."), []
    w = {"type": "savings", "verdict": f"Up to {eur(levers[0]['saving'])} cheaper", "base": base, "car": cur["title"], "station": st["title"],
         "levers": levers, "checked": checked[0].upper() + checked[1:], "fee": fee}
    top = levers[0]
    return (f"I {checked}. The biggest lever: {top['title']}, which saves **{eur(top['saving'])}** on the rental price."), [w]


def tool_show(c: dict, what: str, city: str = "") -> tuple[str, list]:
    b = c["booking"]
    if what in ("offers", "plain", "electric", "premium", "cheap"):
        if what == "electric":
            found, title = _search(c, electric=True), "Electric at this station"
        elif what == "plain":
            found, title = [o for o in _search(c, electric=False) if o["compliant"]], "Combustion cars within budget"
        elif what == "premium":
            found, title = _search(c, sort="premium"), "The biggest cars at this station"
        else:
            found, title = [o for o in _search(c) if (o["passengers"] or 0) >= 4], "Suitable cars, cheapest first"
        if not found:
            return "There's nothing like that at this station right now.", []
        return "Tap one and I'll update the booking.", [_offers_widget(c, found, title)]
    if what == "stations":
        q = city or c.get("dest") or COMPANY["home_city"]
        locs = _safe(lambda: find_stations(q)) or []
        if not locs:
            locs = find_stations(COMPANY["home_city"])
        sts = [{"id": l["location_id"], "title": l.get("title", ""), "type": l.get("type", ""), "hours_text": _hours_text(_hours(l))} for l in locs[:5]]
        return "These stations would work.", [{"type": "stations", "stations": sts, "selected": b["station"]["id"]}]
    if what == "protection":
        return "These are the SIXT protection packages for this car.", [_protection_widget(c)]
    if what == "mileage":
        k = _km_check(c)
        cur, best = k["current"], k["best"]
        if not k["trip_km"] or not cur:
            return "These are the mileage packages for this car. I don't know the destination to work out the distance.", [_mileage_widget(c)]
        if cur["surcharge"] and best and best["id"] != cur["id"]:
            text = (f"Your trip is about {k['trip_km']} km (estimate), the package includes {cur['included_km']} km. That would be about {eur(cur['surcharge'])} extra to pay "
                    f"at return. **{best['title']}** costs {eur(best['price_total'])}.")
        elif cur.get("included_km"):
            text = f"Your trip is about {k['trip_km']} km (estimate), the package includes {cur['included_km']} km. That's enough."
        else:
            text = f"You have unlimited mileage, so the roughly {k['trip_km']} km are covered."
        return text, [_mileage_widget(c)]
    if what == "extras":
        return tool_extras(c)
    if what == "savings":
        return tool_savings(c)
    if what == "returns":
        return tool_returns(c)
    if what == "brief":
        return tool_brief(c)
    if what == "rules":
        rules = [*G["lines"],
                 f"Cost center {EMP['cost_center']} is on every booking",
                 f"Every booking goes to {EMP['approver']} for approval"]
        return "These are your company's rules for rental cars.", [{"type": "rules", "company": COMPANY["company"], "rules": rules}]
    if what == "ev":
        return tool_ev(c, city)
    return "", []


def tool_ev(c: dict, city: str = "") -> tuple[str, list]:
    """Geht die Strecke elektrisch? Route mit Ladestopps und die E-Autos der Station."""
    b = c["booking"]
    st = b["station"]
    dest = (city or "").lower() if (city or "").lower() in PLACES else c.get("dest")
    evs = _search(c, electric=True)
    if not G.get("allow_electric", True):
        return "Electric cars are excluded by the company rules.", []
    if not evs:
        return f"There's no electric car available at {st['title']} for these dates.", []
    car = b["offer"] if b["offer"] and b["offer"]["electric"] else next((o for o in evs if o["compliant"]), evs[0])
    widgets = []
    if dest and st.get("lat") and (b["offer"] or {}).get("electric"):  # schon elektrisch: die Karte der Fahrt zeigt Strecke und Ladestopps, keine zweite Karte
        w = _trip_view(c)
        ch = (w.get("map") or {}).get("charge") or {}
        text = (f"Yes, the **{car['title']}** makes it without charging." if not ch.get("stops") else
                f"Yes, the **{car['title']}** works. {_charge_text(ch)}")
        return text, [w]
    if dest and st.get("lat"):
        w = ev_plan(car["title"], (st["lat"], st["lon"]), PLACES[dest], st["title"], dest.title(), c["event"]["start"])
        widgets.append(w)
        text = f"{w['verdict']} Calculated with the **{car['title']}** and a range of about {w['range_km']} km."
    else:
        text = "I don't know the destination for the route, but these electric cars are available at the station."
    widgets.append(_offers_widget(c, evs, "Electric at this station"))
    return text, widgets


def _ack(c: dict, key: str) -> str:
    """Sie lässt die knappe Abhol- oder Rückgabezeit bewusst so: Frage schließen und sagen, was das heißt."""
    c.setdefault("acks", {})[key] = True
    _finish(c)
    b = c["booking"]
    if key == "return_early":
        return (f"All right, the return stays at {_when(b['return'])}. If you're later, SIXT charges another rental day, "
                f"and after closing time you can only use the key box, if the station has one.")
    return f"All right, the pickup stays at {_when(b['pickup'])}, you'll get there around {_dt(b['pickup']) + timedelta(minutes=_drive(c)):%H:%M}."


def linked_reply(c: dict, text: str) -> dict:
    """Nachricht an einen Termin, der über eine andere Fahrt läuft (zweiter Termin am Tag, durchgemietet)."""
    main = CASES.get(c.get("linked_to") or "")
    with LOCK:
        if text:
            c["messages"].append(_msg("user", text))
        where = f"**{main['event']['title']}**" if main else "another trip"
        c["messages"].append(_msg("agent", f"This meeting runs on {where}, with the same car. Make changes to the car, times or station there."))
        c["seq"] += 1
    return c


def act(c: dict, action: dict, say: str | None = None) -> dict:
    """Führt eine Aktion aus Chip oder Widget aus und antwortet als Agent.
    say (Beschriftung des Chips): Der Chat will den Antworttext vom Modell. Die Aktion wirkt sofort und kommt sofort zurück,
    den Text schreibt das Modell danach (_voice). Ohne say, ohne Modell und für reine Anzeigen (show) bleibt die Vorlage."""
    t = action.get("type")
    _begin(c, "Got your choice")
    try:
        with LOCK:
            c["alert"] = False
            before = _snap(c["booking"])
            saved = _save(c)
            c.pop("_chips", None)  # Antwortvorschläge des Modells aus einem früheren Zug gehören nicht an diese Antwort
            try:
                text, widgets = _act(c, t, action)
            except (httpx.HTTPError, RuntimeError) as err:
                text, widgets = _restore(c, saved, err), []
                say = None  # eine Fehlermeldung formuliert niemand um
            m = _reply(c, before, text, widgets, c.pop("_chips", None))  # _chips: Aktion will eigene Antwortknöpfe (engine.py)
            # Vom Modell formuliert wird, was die Buchung ändert oder einordnet. Reine Anzeigen (show) und Quittungen ("Passt so", Projekt, Begründung)
            # behalten die Vorlage: dort gibt es nichts einzuordnen, und der Text steht ohne Wartezeit da.
            if say is not None and t in VOICED and not (t == "answer" and action.get("key") in ("pickup_late", "return_early", "project", "reason")):
                was, now = before.get("price") or 0, c["booking"].get("price_total") or 0
                _voice(c, m, "click", say, f"Total price before {eur(was)}, now {eur(now)}." if abs(was - now) > 0.005 else "The total price stayed the same.")
            return m
    finally:
        _end(c)


def _save(c: dict) -> dict:
    return {k: c["booking"].get(k) for k in ("station", "return_station", "pickup", "return", "protection", "mileage", "extras", "offer")}


def _restore(c: dict, saved: dict, err: Exception) -> str:
    """SIXT hat eine Änderung abgelehnt: Buchung zurück auf den Stand davor."""
    c["booking"].update(saved)
    _finish(c)
    return f"SIXT doesn't accept that ({str(err)[:120]}). I left the booking as it was."


def _act(c: dict, t: str, action: dict) -> tuple[str, list]:
    if t == "answer" and action.get("key") in TRIP_KEYS:
        return _trip_answer(c, action["key"], str(action.get("value", "")))
    if t in MORE_ACTS:  # Aktionen aus Gedächtnis, Fahrtbeleg und Schalter-Check (weiter unten)
        return MORE_ACTS[t](c, action)
    if True:
        if t == "apply_replan" and (c.get("replan") or {}).get("state") == "open":
            r, b = c["replan"], c["booking"]
            r["state"] = "applied"
            b["station"], b["pickup"], b["return"], b["offer"] = r["station"], r["pickup"], r["return"], r["offer"]
            b["return_station"] = None  # die Umplanung gibt an der neuen Abholstation zurück
            c["flight"] = False
            c["oneway_km"] = r.get("oneway_km") or c.get("oneway_km")
            if r.get("merge") and c.get("merge"):
                c["merge"]["state"] = "yes"
            c["acks"] = {}
            _finish(c)
            again = ""
            if c["status"] in ("pending", "approved"):
                if b["check"]["compliant"] and b["price_total"] <= (r.get("old_total") or 0) + 0.005:
                    c["_keep_approval"] = True  # im Budget und nicht teurer: die Freigabe bleibt gültig
                    again = f" The booking stays within budget and doesn't get more expensive, {EMP['approver']} just gets informed."
                else:
                    c["status"], c["approval"] = "open", None
                    again = f" Because the booking got more expensive, it needs a new approval from {EMP['approver']}."
            return (f"Replanned: pickup {_when(b['pickup'])} at **{b['station']['title']}**, "
                    f"**{b['offer']['title']}** for {eur(b['price_total'])}.{again}"), [_trip_widget(c)]
        if t == "answer" and action.get("key") == "replan" and c.get("replan"):
            c["replan"]["state"] = "declined"
            return "Okay, the booking stays as it was. Let me know if you want me to replan after all.", []
        if t == "select_offer":
            text, widgets = tool_select(c, action.get("offer_id", ""))
        elif t == "set_times":
            text, widgets = tool_times(c, action.get("pickup"), action.get("return"))
        elif t == "set_station":
            text, widgets = tool_station(c, action.get("query", ""), action.get("station_id", ""))
        elif t == "set_return":  # Rückgabe-Retter: andere Rückgabezeit, andere Rückgabestation (Einweg) oder beides
            text, widgets = tool_return(c, str(action.get("station_id") or ""), str(action.get("time") or ""), str(action.get("query") or ""))
        elif t == "set_protection":
            text, widgets = tool_protection(c, str(action.get("id", "")))
        elif t == "set_mileage":
            text, widgets = tool_mileage(c, str(action.get("id", "")))
        elif t == "set_extra":
            text, widgets = tool_extra(c, str(action.get("id", "")), bool(action.get("on", True)))
        elif t == "set_note":
            text, widgets = tool_note(c, str(action.get("text", "")))
            _finish(c)  # die Begründung steht: die offene Frage danach fällt weg, der Knopf rechts wird frei
        elif t == "show":
            text, widgets = tool_show(c, action.get("what", ""), action.get("city", ""))
        elif t == "ask":  # Annahme-Zeile rechts in der Buchung: die Frage steht mit ihren Antwortknöpfen im Chat
            q = next((x for x in c.get("questions") or [] if x["key"] == action.get("key")), None)
            if not q and action.get("key") == "passengers" and (c.get("trip_info") or {}).get("from_event"):
                q = _pax_question(f"{c['trip_info']['label']}. Is that right?")  # aus dem Termin gelesen: zum Korrigieren
            text, widgets = (q["text"] if q else "That's already sorted."), []
            if q:
                c["_chips"], c["asked"] = q["chips"], q["key"]
        elif t == "unchain":
            text, widgets = _unchain(c)
        elif t == "answer" and action.get("key") == "chain" and (c.get("chain") or {}).get("state") == "open":
            text, widgets = _chain_apply(c, action.get("value") == "yes")  # Durchmieten statt Doppelmiete
        elif t == "answer" and action.get("key") in ("pickup_late", "return_early"):
            text, widgets = _ack(c, action["key"]), []
        elif t == "answer" and action.get("key") == "merge" and c.get("merge"):
            m = c["merge"]
            m["state"] = action.get("value", "no")
            if m["state"] == "yes":
                text, widgets = tool_times(c, None, m["return"])
                b = c["booking"]
                text = f"Good, you keep the car until after **{m['title']}**: return {_when(b['return'])}, the price is {eur(b['price_total'])}."
            else:
                other = CASES.get(m["event_id"])
                if other and other["status"] == "linked":
                    other["linked_to"], other["status"] = None, "preparing"
                    _pool.submit(_build, other)
                _finish(c)
                text, widgets = f"Okay, **{m['title']}** gets its own booking in your list.", []
        else:
            text, widgets = "I can't do that here.", []
        return text, widgets


SOFT_KEYS = ("passengers", "project")  # Annahme-Fragen: sperren den Buchen-Knopf nicht (soft in _trip_questions)


def _soft_seen(c: dict, chips: list | None):
    """Merkt sich, welche Annahme-Fragen schon mit ihren Antwortknöpfen im Chat standen: von selbst stellt Orca jede nur einmal je Fahrt (_reply)."""
    for ch in chips or []:
        a = ch.get("action") or {}
        if a.get("type") == "answer" and a.get("key") in SOFT_KEYS and a["key"] not in c.setdefault("soft_asked", []):
            c["soft_asked"].append(a["key"])


def _reply(c: dict, before: dict, text: str, widgets: list, chips: list | None = None, by_model: bool = False) -> dict:
    """Agentennachricht anhängen, geänderte Felder markieren, nächste offene Frage stellen."""
    # eine Karte pro Antwort: rufen mehrere Tools eine Karte auf (Auto gewählt, dann "geht das elektrisch?"), gilt die Fahrt-Karte mit dem aktuellen Auto
    kinds = [w.get("type") for w in widgets]
    if "trip" in kinds:
        last = len(kinds) - 1 - kinds[::-1].index("trip")
        widgets = [w for i, w in enumerate(widgets) if (w.get("type") not in ("trip", "ev") or i == last)]
    b = c["booking"]
    after = _snap(b)
    b["changed"] = [k for k in after if after[k] != before[k]]
    real = [k for k in b["changed"] if k != "note"]
    swap = c.pop("_counter", None)  # Schalter-Check: Tausch am Schalter mit eigenem Text für den Chef
    if real and c["status"] == "declined":
        c["status"] = "open"
    elif real and c["status"] in ("pending", "approved") and not c.pop("_keep_approval", False):  # eine freigegebene Buchung darf sich nicht still ändern
        a = c["approval"] or {}
        delta = round(b["price_total"] - (a.get("total") or b["price_total"]), 2)
        if c["status"] == "approved" and b["check"]["compliant"] and delta <= TOLERANCE:
            # Spielraum: kleine Änderung nach der Freigabe, der Chef wird nur informiert
            what = {"return": f"Return {_when(b['return'])}", "pickup": f"Pickup {_when(b['pickup'])}", "offer": f"Car {(b['offer'] or {}).get('title')}",
                    "station": f"Station {b['station']['title']}", "return_station": f"Return at {_rst(b)['title']}",
                    "mileage": f"Mileage {(b.get('mileage_info') or {}).get('title')}",
                    "extras": "Extras changed", "protection": f"Protection {b['protection_info']['title']}"}
            parts = [swap] if swap else [what[k] for k in real if k in what] or ["Booking adjusted"]
            c.setdefault("adjustments", []).append({"at": time.time(), "text": ", ".join(parts), "delta": delta})
            old = a.get("reservation") if a.get("real") and not swap else None  # am Schalter tauscht SIXT das Auto selbst: die Reservierung bleibt, Orca bucht nicht neu
            a["total"] = b["price_total"]
            if old:  # echte Reservierung: neu anlegen, die alte stornieren (der MCP kann keine Buchung ändern)
                try:
                    got = _book_real(c)
                    a["reservation"], a["confirmed_total"] = got["reservation"], got["confirmed_total"]
                    _cancel_real(old)
                except Exception as err:
                    a["book_error"] = str(err)[:200]
            amount = f"plus {eur(delta)}" if delta > 0.005 else f"minus {eur(-delta)}" if delta < -0.005 else "no extra cost"
            text = (text + " " if text else "") + f"That's within your leeway of €{TOLERANCE:.0f} ({amount}), {EMP['approver']} is informed and doesn't need to do anything."
        else:
            if a.get("real") and a.get("reservation"):
                _cancel_real(a["reservation"])
            c["status"], c["approval"] = "open", None
            text = (text + " " if text else "") + f"Because the booking changed, it needs a new approval from {EMP['approver']}."
    c["seq"] += 1
    qs = (c.get("questions") or []) if c["status"] in ("open", "declined") else []  # gebucht oder reserviert: keine Grundfragen mehr unter den Antworten
    if qs and qs[0]["key"] == "reason" and any(w.get("type") == "brief" for w in widgets):
        qs = []  # die Begründungen zum Antippen stehen im Chef-Brief darüber: keine zweite Frage, keine zweiten Knöpfe
    if qs and qs[0].get("soft"):
        # Annahmen (Mitfahrer, Projekt) stellt Orca höchstens einmal je Fahrt von selbst, und nie direkt nach einer harten Frage oder einer Begründung.
        # Danach bleiben sie über die Annahme-Zeile rechts erreichbar (Aktion ask).
        last = next((x for x in reversed(c["messages"]) if x["role"] == "agent"), None) or {}
        after_hard = any((ch.get("action") or {}).get("type") == "answer" and ch["action"].get("key") not in SOFT_KEYS for ch in last.get("chips") or [])
        if after_hard or "note" in b["changed"] or qs[0]["key"] in c.get("soft_asked", []):
            qs = []
    if by_model:
        if not chips and qs and "?" not in (text or ""):  # keine eigene Frage des Modells: Antwortknöpfe zur offenen Grundfrage zeigen
            chips = qs[0]["chips"]
        elif not chips and b["changed"] and b["can_checkout"] and c["status"] == "open":
            chips = [{"label": "Book now", "action": {"type": "checkout"}}]
    elif qs and not chips:
        # schon gestellt (auch in der Eröffnung): nicht unter jede Antwort hängen, die Knöpfe reichen. Neu fragen nur, wenn sich die Buchung geändert hat.
        asked = c.get("asked") == qs[0]["key"] or any(qs[0]["text"] in (x.get("text") or "") for x in c["messages"] if x["role"] == "agent")
        if (not asked or b["changed"]) and not (by_model and text):  # das Modell stellt die Rückfrage selbst
            text = (text + "\n\n" if text else "") + qs[0]["text"]
        chips = qs[0]["chips"]
        c["asked"] = qs[0]["key"]
    elif not qs and b["changed"] and b["can_checkout"] and c["status"] in ("open", "declined") and not chips:
        chips = [{"label": "Request again" if c["status"] == "declined" else "Book now", "action": {"type": "checkout"}}]
    if chips and qs and qs[0]["key"] == "return_early" and any(w.get("type") == "returns" for w in widgets):
        chips = [ch for ch in chips if ch["action"].get("type") == "answer"]  # die Auswege stehen im Widget darüber: nur "Passt so" bleibt als Chip
    if not chips and c["status"] in ("open", "declined") and (c.get("chain") or {}).get("state") == "open":
        chips = _chain_chips()  # der Vorschlag zum Durchmieten bleibt beantwortbar, solange nichts anderes gefragt ist
    _soft_seen(c, chips)
    m = _msg("agent", text, widgets, chips)
    c["messages"].append(m)
    return m


# ---------- Chat ----------

def chat(c: dict, text: str) -> dict:
    _begin(c, "Read your message")
    try:
        return _chat(c, text)
    finally:
        _end(c)


def _chat(c: dict, text: str) -> dict:
    with LOCK:
        c["messages"].append(_msg("user", text))
        before = _snap(c["booking"])
        c["alert"] = False
        # Freitext gehört dem Modell, sobald eins da ist: es versteht auch "zwei Kollegen, ein Messestand, und abends noch nach Ulm" in einem Satz
        # (trip_details, add_stop, answer_question, note_for_approver). Die Regex-Abkürzung _typed_answer greift nur noch ohne Modell.
        # eine Gewohnheit ("immer den Messekoffer dabei") ist mehr als die Antwort auf die offene Frage: der Agent merkt sie sich
        model_on = (bool(_claude) and time.time() > _pause["claude_until"]) or bool(LLM_KEY and not MOCK_LLM)
        typed = None if model_on or _habit(text) else _typed_answer(c, text)
        # Sofort-Fall, der Code bleibt: "Auto ist zurück" bei einer reservierten Fahrt ist ein Zustandswechsel mit Beleg, kein Gespräch
        typed = typed or _said_returned(c, text)
        if typed:
            return _reply(c, before, typed[0], typed[1])
    out = None
    c["llm_error_now"] = False
    c["_chips"] = None
    use_claude = bool(_claude) and time.time() > _pause["claude_until"]
    if use_claude or (LLM_KEY and not MOCK_LLM):
        try:
            out = _agent_claude(c, text) if use_claude else _agent_llm(c, text)
        except Exception as err:  # Modell nicht erreichbar oder Limit: Plan B antwortet
            c["llm_error"] = f"{type(err).__name__}: {str(err)[:200]}"
            c["llm_error_now"] = True
            code = getattr(err, "status_code", 0)
            limit = "usage limits" in str(err)
            if use_claude and (code in (401, 403, 429) or limit):
                _pause["claude_until"] = time.time() + (600 if code in (401, 403) or limit else 30)  # Key oder Limit: nicht bei jeder Nachricht erneut versuchen
                if LLM_KEY and not MOCK_LLM:
                    out = _safe(lambda: _agent_llm(c, text))
    if out is None:
        saved = _save(c)
        try:
            if model_on and not _habit(text):  # das Modell ist gerade ausgefallen: jetzt darf die Regex-Abkürzung doch antworten
                with LOCK:
                    out = _typed_answer(c, text)
            out = out or _agent_rules(c, text)
        except (httpx.HTTPError, RuntimeError) as err:
            out = (_restore(c, saved, err), [])
    with LOCK:
        by_model = (use_claude or bool(LLM_KEY and not MOCK_LLM)) and not c.get("llm_error_now")
        chips = out[2] if len(out) > 2 else None
        if by_model:
            chips = c.get("_chips") or []
        return _reply(c, before, out[0], out[1], chips, by_model=by_model)


def _clock(m) -> str:
    h = int(m.group(1))
    if re.search(r"p\.?m\b", m.group(0)) and h < 12:  # englisch: "9pm", "9:30 pm"
        h += 12
    return f"{h:02d}:{int(m.group(2) or 0):02d}"


# Englische Ortsnamen auf die Schlüssel aus demo/chat.json abbilden ("Munich" ist "münchen")
EN_PLACES = {"munich": "münchen", "nuremberg": "nürnberg", "cologne": "köln", "vienna": "wien", "zurich": "zürich",
             "hanover": "hannover", "dusseldorf": "düsseldorf", "wurzburg": "würzburg"}


_GROUP = {"zweit": 2, "dritt": 3, "viert": 4, "fünft": 5, "sechst": 6, "siebt": 7,
          "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}  # "zu dritt" und "three of us"


def _en_places(t: str) -> str:
    return re.sub(r"\b(" + "|".join(EN_PLACES) + r")\b", lambda m: EN_PLACES[m.group(1)], t)


def _agent_rules(c: dict, text: str) -> tuple:
    """Regelbasierter Agent: erkennt die häufigen Wünsche (Deutsch und Englisch) und nutzt dieselben Tools wie das Modell."""
    t = _en_places(text.lower())
    b = c["booking"]
    parts, widgets = [], []

    def add(res):
        if res[0]:
            parts.append(res[0])
        widgets.extend(res[1])

    pre = _rules_pre(c, text)  # Gewohnheit merken, Auto ist zurück, Angebot am Schalter (weiter unten)
    if pre:
        return pre
    if (c.get("chain") or {}).get("state") == "open" and re.search(r"durchmiet|eine miete|zusammenleg|getrennt|zwei mieten|keep (?:the car|it) through|one rental|separate|two rentals", t):
        return _chain_apply(c, not re.search(r"getrennt|zwei mieten|\bnicht\b|\bnein\b|separate|two rentals|\bnot\b|\bno\b|don't", t))  # Antwort auf den Vorschlag zum Durchmieten

    dest = None
    m = re.search(r"\b(?:nach|to)\s+([a-zäöüß]+)", t)
    if m and m.group(1) in PLACES:
        dest = m.group(1)

    # Station: "am Flughafen München", "ab Hauptbahnhof Nürnberg", "Abholung in Stuttgart"
    kind = "Flughafen" if re.search(r"flughafen|airport", t) else "Hauptbahnhof" if re.search(r"bahnhof|hbf|train station|central station", t) else ""
    city = _city(t, skip=dest or "")
    # Rückgabe an einer anderen Station (Einweg): "ich gebe am Flughafen München ab", "Rückgabe in Friedrichshafen"
    drop = re.search(r"abgeben|abgabe|zurückgeben|rückgabe|\bgebe\b[^.!?]{0,40}\b(?:ab|zurück)\b|drop\w* (?:it |the car )?off|\breturn\b|hand (?:it |the car )?back", t) and not re.search(r"abhol|pick\w* ?up", t)
    if city and drop:
        add(tool_return(c, query=f"{city.title()} {kind}".strip()))
    elif city and (kind or re.search(r"abhol|ausborgen|ausleihen|mieten ab|station|pick\w* ?up|rent from|collect", t)) and city != dest:
        add(tool_station(c, f"{city.title()} {kind}".strip()))
    elif re.search(r"andere station|station wechseln|welche station|other station|different station|change (?:the )?station|which station", t):
        add(tool_show(c, "stations", city or ""))

    # Zeiten
    np = nr = None
    m = re.search(r"(?:abhol\w*|hole?n?|pick\w* ?up|collect\w*)\D{0,12}?(\d{1,2})(?:[:.](\d{2}))?\s*(?:uhr|h\b|[ap]\.?m\b|o'?clock)?", t)
    if m and int(m.group(1)) < 24:
        np = b["pickup"][:11] + _clock(m)
    m = re.search(r"(?:rückgabe|zurück\w*|abgeben|abgabe|return\w*|back|drop\w* ?off)\D{0,12}?(\d{1,2})(?:[:.](\d{2}))?\s*(?:uhr|h\b|[ap]\.?m\b|o'?clock)?", t)
    if m and int(m.group(1)) < 24:
        nr = b["return"][:11] + _clock(m)
    if re.search(r"tag länger|einen tag mehr|verlänger|day longer|one more day|extra day|extend", t):
        nr = _iso(_dt(nr or b["return"]) + timedelta(days=1))
    if re.search(r"vorabend|abend vorher|am vortag|tag vorher|evening before|night before|day before", t):
        np = _iso((_dt(b["pickup"]) - timedelta(days=1)).replace(hour=17, minute=30))
    # Rückgabe-Retter: sie kommt später zurück, oder die Wunschzeit liegt außerhalb der Öffnungszeiten.
    # Dann echte Auswege zeigen, statt die Zeit still auf die Schließzeit zu schieben.
    late = not np and not (city and drop) and re.search(
        r"\b(?:komme|bin|lande|schaffe)\b[^.!?]{0,30}\berst\b|\berst\b[^.!?]{0,30}\b(?:zurück|wieder da|fertig)\b|dauert\w* länger|länger dauern|zieht sich"
        r"|verspät|später zurück|zu spät zurück|nicht rechtzeitig zurück|rückgabe\b[^.!?]{0,30}(?:schaff|klappt nicht|zu knapp|zu früh)|schaffe\b[^.!?]{0,30}rückgabe"
        r"|\b(?:only|not)\b[^.!?]{0,20}\bback\b|won't be back|running late|take[sn]? longer|runs? (?:over|late|longer)|back late|later back"
        r"|\bdelayed\b|won't make (?:it|the return)|can't make (?:it|the return)|return is too early", t)
    if late:
        clk = re.search(r"(\d{1,2})(?:[:.](\d{2}))?\s*(?:uhr|h\b|[ap]\.?m\b|o'?clock)", t)
        said = _clock(clk) if clk and int(clk.group(1)) < 24 else ""
        back = _back_time(c, said)[0]
        if said and _rst(b)["hours"] and _is_open(_rst(b), _iso(back)):
            nr = _iso(back)  # die Station hat dann noch offen: einfach die Rückgabe verschieben
        else:
            add(tool_returns(c, said))
            nr = None
    elif nr and _fit(_rst(b), nr, "return") != nr:
        add(tool_returns(c, nr))
        nr = None
    if np or nr:
        add(tool_times(c, np, nr))

    # Weiteres Ziel auf derselben Fahrt: "danach noch nach Zürich"
    m = re.search(r"(?:weiter|danach|anschließend|anschliessend|abstecher|außerdem|ausserdem|noch|then|afterwards|after that|also|detour|on)\b[^.!?]{0,40}?\b(?:nach|to)\s+([a-zäöüß]+)", t)
    if m and m.group(1) in PLACES and m.group(1) != c.get("dest"):
        add(tool_stop(c, m.group(1)))
    m = re.search(r"\bzu\s+(zweit|dritt|viert|fünft)\b|(\d)\s*(?:personen|leute|kollegen|people|persons|colleagues)|\b(two|three|four|five)\s+of\s+us\b", t)
    if m:
        c["riders"] = _GROUP.get(m.group(1) or m.group(3) or "", 0) or int(m.group(2) or 0)

    # Elektrisch?
    if re.search(r"e-?auto|elektr|lade|reichweite|e-?tankstelle|stromer|electric|\bevs?\b|charg|\brange\b", t):
        add(tool_ev(c, dest or ""))
    else:
        # Autowunsch
        group = next((g for k, g in (("suv", "SUV"), ("kombi", "STATION_WAGON"), ("estate", "STATION_WAGON"), ("cabrio", "CONVERTIBLE"), ("convertible", "CONVERTIBLE"),
                                      ("coup", "COUPE"), ("van", "VAN"), ("minivan", "VAN"), ("bus", "VAN"), ("limousine", "SEDAN"), ("sedan", "SEDAN"), ("saloon", "SEDAN"))
                      if re.search(rf"\b{k}", t)), "")
        seats = 0
        m = re.search(r"(\d)\s*(?:personen|leute|sitze|sitzer|kollegen|people|persons|seats|seater|colleagues)|zu\s+(\w+)|\b(\w+)\s+of\s+us\b", t)
        if m:
            seats = int(m.group(1)) if m.group(1) else _GROUP.get(m.group(2) or m.group(3), 0)
        brands = [w for w in re.findall(r"[a-zäöü0-9\-]+", t) if any(w in (o["title"].lower().split()) for o in (_safe(lambda: offers_for(b, full=True)) or offers_for(b))) and len(w) > 2]
        if "volkswagen" in t:
            brands.append("vw")
        if brands or group or seats > 4:
            found = _search(c, " ".join(brands), min_seats=seats, group=group)
            if not found:
                parts.append("A car like that isn't available at this station for these dates.")
                add(tool_show(c, "offers"))
            elif len(found) == 1 or re.search(r"\b(nimm|buch|will|möchte|hätte|lieber|gib mir|am liebsten|take|book|want|rather|prefer|give me|i'd like|i would like)\b", t):
                add(tool_select(c, found[0]["id"]))
                if len(found) > 1:
                    widgets.append(_offers_widget(c, found, "More matches"))
            else:
                parts.append("Here's what I found. Tap one and I'll update the booking.")
                widgets.append(_offers_widget(c, found, "Matches at this station"))
        elif re.search(r"günstig|billig|sparen|zu teuer|preiswert|cheap|save|too expensive|less expensive|lower price", t):
            ok = [o for o in _search(c) if o["compliant"] and (o["passengers"] or 0) >= 4]
            if ok and re.search(r"\b(nimm|buch|gib mir|take|book|give me)\b", t):  # "nimm das günstigste": direkt umstellen
                add(tool_select(c, ok[0]["id"]))
            else:  # "geht das günstiger?": Sparhebel zeigen
                add(tool_savings(c))
        elif re.search(r"zu klein|größer|grösser|mehr platz|gepäck|material|koffer|kombi|geräumig|too small|bigger|larger|more (?:space|room)|luggage|baggage|bags|suitcase|equipment|roomy|estate", t):
            pool = (_safe(lambda: offers_for(b, full=True)) or _search(c))
            roomy = _rank_by_need(c, pool, t) or _bigger_rule(c, [o for o in pool if o["compliant"]])
            roomy = [o for o in roomy if (o["passengers"] or 0) >= seats]
            if roomy:
                parts.append("These cars have a lot more space and are within budget. Tap one and I'll update the booking.")
                widgets.append(_offers_widget(c, roomy, "More space, within budget"))
            else:
                add(tool_show(c, "offers"))
        elif re.search(r"premium|luxus|schick|bequem|luxury|fancy|comfortable", t):
            add(tool_show(c, "premium"))
        elif re.search(r"ander\w* auto|andere wagen|alternativ|auswahl|welche autos|other cars?|different car|which cars|options", t):
            add(tool_show(c, "offers"))

    if re.search(r"vollkasko|vollschutz|selbstbeteiligung|versicher|schutz|insurance|protection|deductible|excess|full cover", t):
        if re.search(r"vollkasko|vollschutz|ohne selbst|full (?:cover|protection)|(?:no|zero) (?:deductible|excess)", t) and re.search(r"\b(nimm|buch|will|möchte|bitte|dazu|take|book|want|please|add)\b", t):
            full = next((p for p in b["options"]["protection"] if re.search(r"keine selbst|no deductible|no excess|zero", p["text"].lower())), None)
            add(tool_protection(c, full["id"]) if full else tool_show(c, "protection"))
        else:
            add(tool_show(c, "protection"))
    if re.search(r"kilometer|\bkm\b|freikilometer|mileage|\bmiles\b", t):
        add(tool_show(c, "mileage"))
    if re.search(r"schneekette|kindersitz|navi|skiträger|extras|zusatzfahrer|ausstattung|mitfahr|abwechseln|brauche ich noch|snow chain|child seat|sat ?nav|ski rack|additional driver|take turns|do i need", t) and not any(w.get("type") == "extras" for w in widgets):
        add(tool_show(c, "extras"))
    if re.search(r"richtlinie|regel|darf ich|erlaubt|budget|policy|rules?\b|am i allowed|allowed", t) and not parts:
        add(tool_show(c, "rules"))

    if not parts and not widgets:
        if re.search(r"\b(buchen|buch das|buche|passt so|passt\b|ok\b|okay|mach das so|bestätigen|book|confirm|looks good|go ahead|that's fine|sounds good)", t):
            if b["can_checkout"]:
                return ("Then all it takes is your click. After that the booking goes to " + EMP["approver"] + " for approval.", [],
                        [{"label": "Book now", "action": {"type": "checkout"}}])
            return "Sure. I just need one more answer from you first.", []
        if b["check"]["notes"] and len(text) > 12:
            c["note"] = text
            return f"Thanks, I'll pass that reason on to {EMP['approver']}.", []
        if re.search(r"hallo|hi\b|hey|danke|hello|thanks|thank you", t):
            return "Happy to help. Just tell me what you'd like to change about the booking.", []
        return ("I'm not sure I understood that. I can change the car, the station, the times and the protection, "
                "or check whether the trip works electric.", [],
                [{"label": "Show other cars", "action": {"type": "show", "what": "offers"}},
                 {"label": "Can I go electric?", "action": {"type": "show", "what": "ev"}},
                 {"label": "Show company rules", "action": {"type": "show", "what": "rules"}}])
    return " ".join(parts), widgets


TOOLS = [
    {"name": "change_trip", "description": "Change the pickup station or the times of the booking. The return is at the pickup station unless you set return_station_query (one-way rental, SIXT includes the one-way price).",
     "parameters": {"type": "object", "properties": {
         "station_query": {"type": "string", "description": "Pickup station, e.g. 'München Flughafen' or 'Nürnberg Hauptbahnhof'"},
         "return_station_query": {"type": "string", "description": "Only if she wants to return the car at a different station, e.g. 'München Flughafen'. The pickup station itself ends the one-way rental."},
         "pickup": {"type": "string", "description": "YYYY-MM-DDTHH:MM"}, "return": {"type": "string", "description": "YYYY-MM-DDTHH:MM"}}}},
    {"name": "return_options", "description": "Return rescue: when the return no longer fits the opening hours (she gets back later, the meeting runs longer, "
     "the station is closed then), calculates real options at SIXT and shows up to three as a widget with prices: next morning at the same station, the same evening "
     "at a station nearby that is open longer (one-way), drop-off at the destination (one-way). Changes nothing in the booking, tapping a row applies it. "
     "Use it instead of silently moving the time and instead of pointing to the hotline.",
     "parameters": {"type": "object", "properties": {"back": {"type": "string", "description": "When she would be back at the pickup location, HH:MM or YYYY-MM-DDTHH:MM. Leave out if she gave no time."}}}},
    {"name": "find_cars", "description": "Search cars at the station and show them as a choice widget. With select=true the best match goes straight into the booking.",
     "parameters": {"type": "object", "properties": {
         "query": {"type": "string", "description": "Brand or model, e.g. 'Porsche' or 'Golf'"},
         "electric": {"type": "boolean"}, "min_seats": {"type": "integer"}, "min_bags": {"type": "integer", "description": "For lots of luggage or equipment: 4 or more"},
         "budget_only": {"type": "boolean", "description": "Only cars within the company budget"},
         "group": {"type": "string", "enum": ["SUV", "STATION_WAGON", "CONVERTIBLE", "COUPE", "VAN", "SEDAN"]},
         "need": {"type": "string", "description": "Relative or soft wish in her words, measured against the car in the booking, e.g. 'bigger than the Peugeot E-208, more space', "
                  "'sportier', 'more comfortable for long drives'. An internal check then looks at every offer and returns only matching ones, the best first."},
         "sort": {"type": "string", "enum": ["price", "premium"]}, "select": {"type": "boolean"}}}},
    {"name": "set_protection", "description": "Choose a protection package. id from the list 'Protection packages' in the state.", "parameters": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}},
    {"name": "set_mileage", "description": "Choose a mileage package. plan from the list 'Mileage packages' in the state.", "parameters": {"type": "object", "properties": {"plan": {"type": "string"}}, "required": ["plan"]}},
    {"name": "set_extra", "description": "Add or remove an extra (e.g. child seat, snow chains, navigation). id from the list 'Extras' in the state.",
     "parameters": {"type": "object", "properties": {"id": {"type": "string"}, "on": {"type": "boolean"}}, "required": ["id"]}},
    {"name": "ev_route", "description": "Check whether a route works electric. Shows the route with charging stops and the electric cars at the station.",
     "parameters": {"type": "object", "properties": {"destination_city": {"type": "string"}}}},
    {"name": "select_car", "description": "Put a specific car into the booking. offer_id comes from the result of find_cars.",
     "parameters": {"type": "object", "properties": {"offer_id": {"type": "string"}}, "required": ["offer_id"]}},
    {"name": "answer_question", "description": "Answer an open basic question for the traveller when she has said something about it in the chat. key and possible values are under 'Open questions'.",
     "parameters": {"type": "object", "properties": {"key": {"type": "string", "enum": ["merge", "pickup_late", "return_early", "chain"]},
                                                      "value": {"type": "string", "enum": ["yes", "no", "ok"]}}, "required": ["key", "value"]}},
    {"name": "note_for_approver", "description": "Record the traveller's reason for the manager, e.g. why a more expensive car is needed.",
     "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "quick_replies", "description": "Put two or three short suggested replies as buttons under your message. Always use this when you ask a question.",
     "parameters": {"type": "object", "properties": {"options": {"type": "array", "items": {"type": "string"}, "description": "At most five words each, phrased from the traveller's point of view"}}, "required": ["options"]}},
    {"name": "suggest_extras", "description": "Extras for the trip: shows the extras widget and highlights up to three extras that fit exactly this trip, each with a short reason. "
     "Books nothing. Use it when she asks about extras or when something about the trip suggests an extra (abroad, winter near mountains, passengers, little time after landing). "
     "ids from the list 'Extras' in the state. Without items the default suggestions apply. Don't suggest anything that doesn't fit the trip.",
     "parameters": {"type": "object", "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {
         "id": {"type": "string"}, "reason": {"type": "string", "description": "One short sentence, concrete from meeting, place, season, route or passengers. No marketing language."}},
         "required": ["id", "reason"]}}}}},
    {"name": "find_savings", "description": "Savings levers: calculates real cheaper options at SIXT (another station in the same city with the same car, a cheaper car within budget, "
     "one rental day less) and shows the up to three biggest savings as a widget, each one click to apply. Changes nothing in the booking. "
     "Use it for 'can it be cheaper', 'too expensive', 'where can I save'.", "parameters": {"type": "object", "properties": {}}},
    {"name": "approval_brief", "description": "Manager brief: shows as a widget how the request reaches the manager (car, company limit, extra cost compared with the alternative within budget, cost center) "
     "and offers up to three reasons to tap. Only when the booking doesn't fit the company rules. Phrase the reasons from the traveller's point of view, "
     "concrete from meeting, route or passengers, at most 90 characters each, invent nothing.",
     "parameters": {"type": "object", "properties": {"reasons": {"type": "array", "items": {"type": "string"}}}}},
    {"name": "add_stop", "description": "Add another destination to the same trip, e.g. 'afterwards I'm driving on to Zürich'. Recalculates the estimated distance and shows the mileage check and fitting extras.",
     "parameters": {"type": "object", "properties": {"city": {"type": "string", "description": "City name, e.g. 'Zürich'"}}, "required": ["city"]}},
    {"name": "show", "description": "Show a widget: stations, protection (protection packages), mileage (mileage check: distance against included kilometres), extras, rules (company rules).",
     "parameters": {"type": "object", "properties": {"what": {"type": "string", "enum": ["stations", "protection", "mileage", "extras", "rules"]}, "city": {"type": "string"}}, "required": ["what"]}},
]


def _system(c: dict) -> str:
    """Rolle, Regeln und aktueller Stand der Buchung für das Modell."""
    b, e = c["booking"], c["event"]
    o = b["offer"] or {}
    qs = c.get("questions") or []
    m = c.get("merge")
    return (
        f"You are Orca, the SIXT business travel assistant for {EMP['name']} at {COMPANY['company']} (based in {COMPANY['home_city']}). "
        "You look after exactly one rental car booking for one calendar event. Next to the chat the traveller sees the booking "
        "with the price and the button to book. You only change the booking through tools, she sees every change immediately.\n\n"
        "How you work:\n"
        "If something she says changes the booking (car, station, times, protection), do it right away with the right tool and then say what you changed. "
        "Don't ask permission for something she just said: 'I want to pick up at Munich airport' means change_trip with station_query 'München Flughafen'. "
        "For vague times take the most obvious allowed time within the opening hours ('Friday evening' means 30 minutes before closing on Friday) and name it. "
        "Every change can be undone with one sentence, so act rather than ask. "
        "If you do ask a question, add two or three short suggested replies with quick_replies. "
        "If you ask one of the questions from 'Open questions' below, use ask_open_question instead. "
        "If she says anything about passengers, luggage, equipment or the project of this trip, record it with trip_details, even if it's only mentioned in passing. "
        "If she wants to see or compare something, show a widget (find_cars, ev_route, show) instead of writing data into the text. "
        "If she names another destination on the same trip, add it with add_stop. For extras use suggest_extras and justify at most three from the meeting instead of listing everything. "
        "Priority Service only affects the pickup (key without queueing). If she asks whether it can be cheaper, calculate real options with find_savings instead of guessing. "
        "Never invent cars, prices, stations or opening hours: everything comes from tool results or from the state below. "
        "Whether something fits the company rules is decided by the code: take the statement from the tool result. "
        "A car over budget can be booked, but then goes to the manager with a reason: in that case briefly ask for the reason and record it with note_for_approver. "
        "Think ahead: point out things she might have missed (opening hours, driving time to the meeting, luggage, passengers, range, "
        "included kilometres against the distance, snow chains in winter in the mountains), but ask at most one question per reply. "
        "If she names a habit that applies beyond this one trip ('I only drive automatic', 'we always bring the trade fair case', "
        "'the evening before doesn't work, I have a child in the evenings'), call remember right away, without asking whether you should remember it. The code then adjusts all open trips. "
        "Whatever is under 'Remembered preferences' below she has already said once: stick to it and never ask about it again. "
        "If she is offered a different car or a surcharge at the counter, counter_check decides: take its verdict and don't change the booking yourself. "
        "You can't book yourself: when everything fits, point to the button on the right.\n\n"
        "How you write:\n"
        "Always answer in English, informal and friendly, one to three short sentences, direct. You may highlight important names and prices with **double asterisks**. "
        "No lists, no headings, no dashes as punctuation, no arrow characters, no emojis. "
        "Don't repeat what a widget already shows, say in one sentence what follows from it. "
        "Only write once your tool calls are done: no text before, and always a closing sentence of your own after. "
        "Only quick_replies and ask_open_question are called in the same turn as your text. Never talk about widgets, tools or systems, just say 'here' or 'below'. "
        "When you show cars, recommend exactly one of them with a reason instead of just listing them, namely the first one in the result. "
        "For relative wishes ('bigger', 'more space', 'sportier', 'more comfortable') always call find_cars with need instead of guessing seats or classes yourself. "
        "Only name cars and prices that appear word for word in the result of find_cars in this turn, never any from memory or from earlier turns. "
        "Don't correct or apologise for earlier answers, just say what applies now. "
        "Never say what you didn't do ('I haven't changed anything yet'). For a clear wish ('take the Tesla', 'with a child seat', 'the cheapest one') "
        "carry it out directly: find_cars with select=true, set_extra, set_mileage. Only for a real choice question ('what sporty cars are there?') show first and recommend one. "
        "Never say 'booked' or 'reserved' until the button on the right has been pressed: until then a car is 'selected' or 'in the booking'. "
        "State prices as they appear in the tool result, and only say 'stays' if the price really didn't change. "
        "Write dates like 'Tue, 1 Dec', times like '10:00' and prices like '€57.99'. "
        "Never send her off to look things up or to the hotline: you get opening hours of other stations with show what=stations, "
        "for liability name the deductible of the selected protection package and show the packages with show what=protection. "
        "If she gets back later, the meeting runs longer or the return doesn't fit the opening hours, calculate real options with return_options "
        "(next morning, a station nearby that is open longer, drop-off at the destination) instead of silently moving the time. "
        "If she wants to return the car at a specific other station, use change_trip with return_station_query.\n\n"
        f"Company rules: {G['text']} Electric cars are {'allowed and preferred' if G.get('allow_electric', True) else 'not allowed'}. "
        f"Cost center {EMP['cost_center']}. {EMP['approver']} approves every booking.\n"
        f"{_prefs_line(c)}"
        f"Event: {e['title']}, {'all day from ' + e['start'] if e.get('all_day') else _when(e['start']) + ' to ' + _dt(e['end']).strftime('%H:%M')}, location: {e.get('location')}.\n"
        + (f"Rented through, second event on the same rental: {m['title']}, {_when(m['start'])} to {_dt(m['end']):%H:%M}.\n" if m and m.get("chain") and m["state"] == "yes"
           else f"Second event on the same day: {m['title']} at {_dt(m['start']):%H:%M} (state: {m['state']}).\n" if m else "")
        + (f"Your open suggestion: keep the car through to the next trip ({c['chain']['title']}), one rental for €{c['chain']['one']} instead of two rentals for €{c['chain']['two']}. "
           "If she says yes or no to it, use answer_question with key chain.\n" if (c.get("chain") or {}).get("state") == "open" else "")
        + f"One-way distance from the station to the event: {'about ' + str(round(c['oneway_km'])) + ' km, roughly ' + str(_drive(c)) + ' minutes' if c.get('oneway_km') else 'unknown'}.\n"
        f"Booking now: {o.get('title')} ({'electric' if o.get('electric') else 'combustion'}, {o.get('passengers')} seats, {o.get('transmission')}), "
        f"€{b['price_day']} per day, €{b['price_total']} in total for {b['days']} day(s). "
        + (f"Pickup {b['pickup']} at {b['station']['title']} ({b['station']['hours_text']}), return {b['return']} as a one-way rental "
           f"at {b['return_station']['title']} ({b['return_station']['hours_text']}). " if b.get("return_station") else
           f"Pickup {b['pickup']}, return {b['return']}, both at {b['station']['title']} ({b['station']['hours_text']}). ")
        +
        f"Protection: {b['protection_info']['title']}. Mileage package: {(b.get('mileage_info') or {}).get('title')}. Extras: {[x['title'] for x in b.get('extras_info') or []] or 'none'}. "
        f"Round trip distance: {str(b['trip_km']) + ' km' if b.get('trip_km') else 'unknown'}.\n"
        f"Mileage packages: {[(m['id'], m['title'], '€' + str(m['price_total']) + ' total') for m in b['options']['mileage']]}.\n"
        f"Protection packages: {[(p['id'], p['title'], '€' + str(p['per_day']) + '/day', p['text']) for p in b['options']['protection']]}.\n"
        f"Extras: {[(x['id'], x['title'], x['label']) for x in b['options']['extras']]}.\n"
        f"Rule check: {'fits' if b['check']['compliant'] else 'not compliant: ' + '; '.join(b['check']['notes'])}. "
        f"Status: {c['status']}"
        + {"open": " (not booked yet).", "declined": " (declined by the manager, not rebooked yet).",
           "pending": " (booked, the manager's approval is running: don't say nothing is booked).",
           "approved": f" (approved and reserved, number {(c.get('approval') or {}).get('reservation')}: the trip is set. Small changes up to €{TOLERANCE:.0f} "
                       "extra cost you may carry out without a new approval, the manager gets informed)."}.get(c["status"], ".") + "\n"
        f"Open questions (block the book button): {[{'key': q['key'], 'question': q['text']} for q in qs] or 'none'}."
    )


def _history(c: dict, text: str) -> list[dict]:
    msgs = []
    for m in c["messages"][-13:-1]:
        if m["text"] or m.get("draft"):  # draft: der Text dieser Nachricht wird gerade noch vom Modell geschrieben (_voice), solange zählt die Vorlage
            msgs.append({"role": "assistant" if m["role"] == "agent" else "user", "content": m["text"] or m["draft"]})
    if not msgs or msgs[0]["role"] != "user":
        msgs.insert(0, {"role": "user", "content": f"(New calendar event detected: {c['event']['title']})"})
    msgs.append({"role": "user", "content": text})
    return msgs


def _agent_claude(c: dict, text: str) -> tuple:
    """Claude über die Anthropic API mit Tool Use. Die Schleife läuft hier, weil die Tools den Case im Speicher ändern."""
    tools = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in TOOLS]
    msgs = _history(c, text)
    widgets: list = []
    last = ""
    spoken = ""
    nudged = False
    results_seen = False
    for _ in range(7):
        rules_part, state_part = _system(c).split("\n\nCompany rules:", 1)
        system = [{"type": "text", "text": rules_part, "cache_control": {"type": "ephemeral"}},
                  {"type": "text", "text": "Company rules:" + state_part}]
        args = dict(model=CLAUDE_MODEL, max_tokens=8000, system=system, tools=tools, messages=msgs,
                    output_config={"effort": CLAUDE_EFFORT})
        _step("Orca is thinking" if not results_seen else "Orca is writing the reply")
        try:
            # Streaming: jeder Textschnipsel landet sofort im Live-Puffer des Cases (activity liefert ihn als text an die UI)
            if CLAUDE_MODEL.startswith("claude-haiku"):
                opened = _claude.messages.stream(**args)  # Haiku hat kein serverseitiges Ersatzmodell
            else:  # bei einer Ablehnung übernimmt ein Ersatzmodell
                opened = _claude.beta.messages.stream(**args, betas=["server-side-fallback-2026-07-01"], fallbacks="default")
            part = ""
            with opened as stream:
                for ev in stream:
                    if ev.type == "text":
                        part += ev.text
                        c["say"], c["saying"] = _join(spoken, part), True
                r = stream.get_final_message()
            c["saying"] = False
        except Exception:
            c["saying"] = False
            if results_seen:  # Tools haben die Buchung schon geändert: nicht noch einmal über den Regel-Agenten anwenden
                c["say"] = spoken  # ein abgerissener Satz bleibt nicht stehen
                return spoken or last or "I've updated the booking. Check on the right that everything fits.", widgets
            c["say"] = ""
            raise
        if r.stop_reason == "refusal":
            c["say"] = ""
            return "I can't help with that. But I'm happy to help with your rental car booking.", widgets
        said = "".join(b.text for b in r.content if b.type == "text").strip()
        if said:
            spoken = _join(spoken, said)  # Text vor und nach den Tool-Aufrufen läuft zu einer Antwort zusammen, so wie er live erschienen ist
            c["say"] = spoken
        if r.stop_reason != "tool_use":
            said = spoken if said or results_seen else ""
            if not said and not nudged and len(msgs) > 1:  # Tools gelaufen, aber kein Satz dazu: einmal nachfassen
                nudged = True
                msgs.append({"role": "assistant", "content": r.content or "(no reply)"} if r.content else {"role": "assistant", "content": "(changes carried out)"})
                msgs.append({"role": "user", "content": "(System note: now write your reply to the traveller in English, one or two natural sentences. Say what changed or what you recommend, and if needed the one next question. Don't mention what you didn't do, and don't talk about widgets or tools.)"})
                continue
            return said or last or "Done. Check on the right that everything fits.", widgets
        msgs.append({"role": "assistant", "content": r.content})
        results = []
        for blk in r.content:
            if blk.type != "tool_use":
                continue
            with LOCK:
                saved = _save(c)
                try:
                    res, ws = _run_tool(c, blk.name, blk.input or {})
                    widgets.extend(ws)
                    if blk.name not in ("quick_replies", "note_for_approver", "find_cars"):
                        last = res or last
                    results.append({"type": "tool_result", "tool_use_id": blk.id, "content": res or "ok"})
                except Exception as err:  # auch falsche Argumenttypen vom Modell
                    results.append({"type": "tool_result", "tool_use_id": blk.id, "is_error": True, "content": _restore(c, saved, err)})
        if said and all(blk.name in UI_TOOLS for blk in r.content if blk.type == "tool_use"):
            return spoken, widgets  # die Antwort steht schon, dazu kamen nur Antwortknöpfe: keine weitere Modellrunde (spart rund eine Sekunde)
        msgs.append({"role": "user", "content": results})
        results_seen = True
    return "I've updated the booking. Check on the right that everything fits.", widgets


def _agent_llm(c: dict, text: str) -> tuple:
    """Modell über den SIXT-Gateway (OpenAI-kompatibel) mit Tool Use. Höchstens 4 Runden."""
    b, e = c["booking"], c["event"]
    o = b["offer"] or {}
    system = (
        "You are the SIXT business assistant for " + EMP["name"] + " at " + COMPANY["company"] + ". "
        "You adjust exactly one rental car booking and always answer in English, in one to three short, friendly sentences. "
        "Use the tools for every change and every display, never invent cars, prices or stations. "
        "Whether something fits the policy is decided by the code, not by you: take the statement from the tool result. "
        "No dashes as punctuation, no arrows, no bullet lists. Ask at most one question.\n"
        f"Company rules: {G['text']} Cost center {EMP['cost_center']}. Approval by {EMP['approver']}.\n"
        f"{_prefs_line(c)}"
        f"Event: {e['title']} on {_when(e['start']) if not e.get('all_day') else e['start']}, location: {e.get('location')}.\n"
        f"Booking: {o.get('title')} ({'electric' if o.get('electric') else 'combustion'}), €{b['price_total']} in total, "
        f"pickup {b['pickup']} and return {b['return']} at {b['station']['title']} ({b['station']['hours_text']}), "
        f"protection {b['protection']}, compliant: {b['check']['compliant']}. Open questions: {[q['label'] for q in c.get('questions', [])]}."
    )
    msgs = [{"role": "system", "content": system}]
    for m in c["messages"][-9:-1]:
        if m["text"]:
            msgs.append({"role": "assistant" if m["role"] == "agent" else "user", "content": m["text"]})
    msgs.append({"role": "user", "content": text})
    widgets: list = []
    for _ in range(4):
        r = httpx.post(f"{LLM_BASE}/chat/completions", timeout=40, headers={"Authorization": f"Bearer {LLM_KEY}"},
                       json={"model": LLM_MODEL, "messages": msgs, "max_tokens": 500, "temperature": 0.3,
                             "tools": [{"type": "function", "function": t} for t in TOOLS]})
        r.raise_for_status()
        msg = r.json()["choices"][0]["message"]
        calls = msg.get("tool_calls") or []
        if not calls:
            return (msg.get("content") or "").strip(), widgets
        msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for call in calls:
            args = json.loads(call["function"].get("arguments") or "{}")
            with LOCK:
                res, ws = _run_tool(c, call["function"]["name"], args)
            widgets.extend(ws)
            msgs.append({"role": "tool", "tool_call_id": call["id"], "content": res})
    return "I've updated the booking.", widgets


def _run_tool(c: dict, name: str, a: dict) -> tuple[str, list]:
    if name in STEP_LABELS:
        _step(STEP_LABELS[name] + (f": {a['query']}" if name == "find_cars" and a.get("query") else ""))
    if name == "change_trip":
        out, ws = [], []
        if a.get("station_query"):
            r = tool_station(c, a["station_query"])
            out.append(r[0])
        if a.get("return_station_query"):  # Einweg: Rückgabe an einer anderen Station, die Zeit gleich mit
            r = tool_return(c, query=str(a["return_station_query"]), when=str(a.get("return") or ""))
            out.append(r[0])
            ws, a = r[1], {**a, "return": None}
        elif a.get("return") and _fit(_rst(c["booking"]), a["return"], "return") != a["return"]:
            r = tool_returns(c, str(a["return"]))  # Wunschzeit außerhalb der Öffnungszeiten: Auswege zeigen statt still verschieben
            out.append(r[0])
            ws, a = r[1], {**a, "return": None}
        if a.get("pickup") or a.get("return"):
            r = tool_times(c, a.get("pickup"), a.get("return"))
            out.append(r[0])
            ws = r[1]
        return " ".join(out) or "Nothing changed.", ws
    if name == "find_cars":
        found = _search(c, a.get("query", ""), a.get("electric"), a.get("min_seats") or 0, a.get("group", ""), a.get("sort", "price"), full=bool(a.get("need")))
        if a.get("min_bags"):
            found = [o for o in found if (o["bags"] or 0) >= a["min_bags"]] or found
        if a.get("budget_only"):
            found = [o for o in found if o["compliant"]] or found
        need = str(a.get("need") or "").strip()
        if need and found:
            _step("Matching offers against your wish")
            ranked = _rank_by_need(c, found, need)
            if ranked is None and re.search(r"größer|grösser|platz|geräumig|kofferraum|bigger|larger|more space", need.lower()):
                ranked = _bigger_rule(c, found)
            if ranked is not None:
                found = ranked
            if not found:
                return f"No car at this station fits '{need}'. The current one stays in.", []
        if not found:
            return "No suitable car at this station.", []
        if a.get("select"):
            return tool_select(c, found[0]["id"])
        brief = "; ".join(f"{o['title']} (offer_id {o['id']}, €{o['price_day']}/day, {o['passengers']} seats, {o['bags']} bags, {o['transmission']}, {'electric, ' if o['electric'] else ''}"
                          f"{'within budget' if o['compliant'] else 'not compliant: ' + o['reason']})" for o in found[:6])
        why = c.pop("_need_why", "") if need else ""
        head = ("Choice widget is shown, sorted by the wish, the first fits best" + (f" ({why})" if why else "") + ": ") if need else "Choice widget is shown: "
        return head + brief, [_offers_widget(c, found, "Matches your wish" if need else "Matches at this station")]
    if name == "quick_replies":
        c["_chips"] = [{"label": str(o)[:48], "action": {"type": "say", "text": str(o)[:200]}} for o in (a.get("options") or [])[:3]]
        return "Suggested replies set.", []
    if name == "select_car":
        return tool_select(c, a.get("offer_id", ""))
    if name == "answer_question":
        return _act(c, "answer", {"type": "answer", "key": a.get("key"), "value": a.get("value")})
    if name == "note_for_approver":
        c["note"] = c["booking"]["note"] = (a.get("text") or "")[:400]
        _finish(c)  # wie beim Antippen im Chef-Brief: die Frage nach der Begründung ist beantwortet, der Knopf wird frei
        return f"Reason for {EMP['approver']} saved.", []
    if name == "set_protection":
        return tool_protection(c, str(a.get("id", "")))
    if name == "set_mileage":
        return tool_mileage(c, str(a.get("plan", "")))
    if name == "set_extra":
        return tool_extra(c, str(a.get("id", "")), bool(a.get("on", True)))
    if name == "ev_route":
        return tool_ev(c, a.get("destination_city", ""))
    if name == "suggest_extras":
        return tool_extras(c, a.get("items") if isinstance(a.get("items"), list) else None)
    if name == "add_stop":
        return tool_stop(c, str(a.get("city", "")))
    if name == "find_savings":
        return tool_savings(c)
    if name == "return_options":
        return tool_returns(c, str(a.get("back") or ""))
    if name == "approval_brief":
        return tool_brief(c, a.get("reasons") if isinstance(a.get("reasons"), list) else None)
    if name == "show":
        return tool_show(c, a.get("what", ""), a.get("city", ""))
    if name in MORE_TOOLS:  # Gedächtnis und Schalter-Check (weiter unten)
        return MORE_TOOLS[name](c, a)
    return "Unknown tool.", []


# ---------- Checkout und Freigabe ----------

def checkout(c: dict) -> dict:
    with LOCK:
        b = c["booking"]
        if not b or not b["can_checkout"] or c["status"] not in ("open", "declined"):
            raise ValueError("The booking isn't complete yet.")
        c["status"] = "pending"
        alt = None
        if not b["check"]["compliant"]:  # für die Karte des Chefs: was hätte das Auto im Budget gekostet
            best = _safe(lambda: _alt_in_budget(c))  # nur ein Auto, das den Bedarf der Fahrt erfüllt: sonst steht keine Alternative auf der Karte
            if best and best["id"] != (b["offer"] or {}).get("id"):
                alt = {"title": best["title"], "price_total": best["price_total"],
                       "extra": round(b["offer"]["price_total"] - best["price_total"], 2)}
        counter = _safe(lambda: _counter(c)) if not b["check"]["compliant"] else None  # Gegenvorschlag: der Chef gibt ihn mit einem Tipp frei
        if counter:  # Hinweis und Knopf auf der Karte nennen dasselbe Auto
            alt = {"title": counter["offer"]["title"], "price_total": counter["price_total"], "extra": counter["saving"]}
        c["approval"] = {"requested_at": time.time(), "note": c.get("note"), "decided_at": None, "decision": None, "comment": None,
                         "reservation": None, "alternative": alt, "counter": counter}
        b["changed"] = []
        c["seq"] += 1
        total = b["price_total"]
        auto = (MANDATE["on"] and b["check"]["compliant"] and total <= MANDATE["per_trip"] and MANDATE["used"] + total <= MANDATE["per_month"])
        if not auto:
            c["messages"].append(_msg("agent", f"Requested. Approval is now with **{EMP['approver']}**, I'll let you know as soon as he has decided.",
                                      [{"type": "status", "state": "pending", "approver": EMP["approver"]}]))
            return c
        MANDATE["used"] = round(MANDATE["used"] + total, 2)
    out = decide(c, True, by="orca")  # im Budget und innerhalb der Vollmacht: Orca reserviert selbst, der Chef wird nur informiert
    if c["status"] != "approved":  # SIXT hat den Preis erhöht, die Fahrt wartet wieder: der Betrag zählt nicht zur Vollmacht
        MANDATE["used"] = round(max(0.0, MANDATE["used"] - total), 2)
    return out


REAL_BOOKING = os.environ.get("SIXT_REAL_BOOKING", "1") == "1"  # echte TEST-Reservierung auf SIXT Stage, 0 = simulierte Nummer
TOLERANCE = float(os.environ.get("ORCA_TOLERANCE", "30"))     # Spielraum in Euro für Änderungen nach der Freigabe
DRIVER = {"first_name": EMP["name"].split()[0], "last_name": EMP["name"].split()[-1], "email": "lena.hoffmann@example.com",
          "phone_number": "+4915112345678", "date_of_birth": "1992-04-18"}  # erfundene Fahrerdaten, wie im Briefing verlangt
RES_FILE = Path(__file__).with_name(".reservations.json")  # überlebt Neustarts, damit keine Testreservierung verwaist
RESERVATIONS: list[dict] = json.loads(RES_FILE.read_text()) if RES_FILE.exists() else []


def _save_reservations():
    _safe(lambda: RES_FILE.write_text(json.dumps(RESERVATIONS)))
MANDATE = {"on": False, "per_trip": 150.0, "per_month": 1000.0, "used": 0.0}  # Vollmacht: Orca bucht im Rahmen selbst
PROTECT = {"level": None}       # Firmenstandard für den Schutz: none, basic, smart, all


class PriceChanged(Exception):
    def __init__(self, now: float):
        self.now = now


def _book_real(c: dict) -> dict:
    """Bucht die Fahrt als echte Testreservierung auf SIXT Stage, nur zum freigegebenen Preis. Nichts wird berechnet."""
    b = c["booking"]
    o = b["offer"]
    key = _okey(b)  # mit der Rückgabestation: eine Einwegmiete wird mit ihrem eigenen Angebot gebucht
    _offers.pop(key + "|full", None)  # Angebote verfallen nach etwa einer Stunde: frisch holen
    _offers.pop(key + "|quick", None)
    fresh = offers_for(b, full=True)
    m = next((x for x in fresh if x["id"] == o["id"]), None) or next((x for x in fresh if x["title"] == o["title"] and x["acriss"] == o["acriss"]), None)
    if not m:
        raise RuntimeError("The offer is no longer available at SIXT")
    _step("Created the booking at SIXT")
    dr = sixt.call("CreateBooking", {"offer_matrix_id": m["matrix"], "offer_id": m["id"]})
    bid = dr["booking_id"]
    plan = b.get("mileage_info")
    if plan and not plan.get("default"):
        hit = next((x for x in dr.get("mileage_plans") or [] if x.get("title") == plan["title"]), None)
        if hit:
            sixt.call("ConfigureMileagePlan", {"booking_id": bid, "plan_number": hit["plan_number"]})
    prot = b.get("protection_info") or {}
    pkg = next((x for x in dr.get("packages") or [] if x.get("name") == prot.get("title") and (x.get("price") or 0) > 0), None)
    extras = [{"charge_code": x["id"], "quantity": 1} for x in b.get("extras_info") or []]
    if pkg or extras:
        sixt.call("ConfigureAddOns", {"booking_id": bid, **({"packages": [str(pkg["id"])]} if pkg else {}), **({"product_options": extras} if extras else {})})
    sixt.call("ConfigureDriver", {"booking_id": bid, **DRIVER})
    sm = sixt.call("GetBookingSummary", {"booking_id": bid})
    now = _num(sm.get("total_price"))
    if now > b["price_total"] + 0.5:  # nie mehr bestätigen, als freigegeben wurde
        raise PriceChanged(now)
    consents = [t["consent_id"] for t in sm.get("terms") or [] if t.get("required")] + ["NO_SMS"]
    done = sixt.call("ConfirmBooking", {"booking_id": bid, "confirmed": True, "agreed_total_price": sm["total_price"], "consent_ids": consents})
    rid = str(done.get("reservation_id") or "")
    if not rid:
        raise RuntimeError("SIXT didn't return a reservation number")
    RESERVATIONS.append({"id": rid, "case": c["id"], "at": time.time(), "cancelled": False})
    _save_reservations()
    return {"reservation": rid, "confirmed_total": now}


def _cancel_real(rid: str):
    """Storniert eine Testreservierung. Eine frische Reservierung ist erst nach bis zu einer Minute sichtbar: mit Wiederholung."""
    def work():
        for _ in range(10):
            try:
                c1 = sixt.call("CancelBooking", {"reservation_id": rid, "last_name": DRIVER["last_name"], "email": DRIVER["email"], "confirmed": False})
                cost = c1.get("cancellation_cost") or {}
                sixt.call("CancelBooking", {"reservation_id": rid, "last_name": DRIVER["last_name"], "email": DRIVER["email"], "confirmed": True,
                                            "agreed_amount": cost.get("amount", 0), "agreed_currency": cost.get("currency", "EUR")})
                for r in RESERVATIONS:
                    if r["id"] == rid:
                        r["cancelled"] = True
                _save_reservations()
                return
            except Exception:
                time.sleep(12)
    threading.Thread(target=work, daemon=True).start()


def _reserve(c: dict, a: dict):
    """Reserviert echt, wenn möglich, sonst mit simulierter Nummer. Setzt a['reservation'] und a['real']."""
    if REAL_BOOKING:
        try:
            got = _book_real(c)
            a["reservation"], a["real"], a["confirmed_total"] = got["reservation"], True, got["confirmed_total"]
            return
        except PriceChanged:
            raise
        except Exception as err:  # SIXT hängt oder lehnt ab: die Demo läuft mit simulierter Nummer weiter
            a["book_error"] = str(err)[:200]
    a["reservation"], a["real"] = f"TEST-{random.randint(10_000_000, 99_999_999)}", False


def decide(c: dict, approve: bool, comment: str = "", by: str = "chef") -> dict:
    with LOCK:
        if c["status"] != "pending":
            raise ValueError("There's no open approval for this booking.")
        a = c["approval"]
        if not approve:
            a["decided_at"], a["decision"], a["comment"] = time.time(), "declined", comment or None
            a["snap"] = _snap(c["booking"])  # so wie abgelehnt: "Erneut buchen" geht erst nach einer Änderung oder Begründung
            c["seq"] += 1
            c["status"] = "declined"
            _finish(c)
            why = f" His comment: \"{comment}\"." if comment else ""
            b = c["booking"]
            if b["check"]["compliant"]:  # im Budget abgelehnt: ein Auto im Budget hilft nicht, es geht um die Fahrt selbst
                ask, chips = (" Shall I look for something cheaper, or do you want to tell him why this trip is needed?",
                              [{"label": "Find something cheaper", "action": {"type": "show", "what": "savings"}}])
            else:
                ask, chips = " Shall I find you a car within budget?", [{"label": "Show cars within budget", "action": {"type": "show", "what": "offers"}}]
            linked = [o for o in CASES.values() if o.get("linked_to") == c["id"] and (c.get("merge") or {}).get("chain")]
            if linked:  # durchgemietet: der zweite Termin hängt an dieser Fahrt und hat sonst kein Auto
                ask += f" **{linked[0]['event']['title']}** runs on this trip, so it is open again too."
                chips.append({"label": "Book separately again", "action": {"type": "unchain"}})
            c["messages"].append(_msg("agent", f"**{EMP['approver']}** declined the booking.{why}{ask}",
                                      [{"type": "status", "state": "declined", "approver": EMP["approver"]}], chips))
            return c
    try:  # die Buchung bei SIXT dauert einige Sekunden: ohne die Sperre, damit die Oberfläche nicht wartet
        _reserve(c, a)
    except PriceChanged as pc:
        with LOCK:
            old = c["booking"]["price_total"]
            _offers.pop(f"{c['booking']['station']['id']}|{c['booking']['pickup']}|{c['booking']['return']}|full", None)
            _safe(lambda: _refresh(c))
            _finish(c)
            a["price_changed"] = {"approved": old, "now": c["booking"]["price_total"]}
            c["seq"] += 1
        return c
    with LOCK:
        a["decided_at"], a["decision"], a["comment"], a["by"] = time.time(), "approved", comment or None, by
        a["total"] = c["booking"]["price_total"]
        a.pop("price_changed", None)
        c["status"] = "approved"
        c["seq"] += 1
        who = f"**{EMP['approver']}** approved it." if by == "chef" else f"Booked within the authority from **{EMP['approver']}**, he doesn't need to do anything."
        if by == "chef" and a.get("countered"):  # Gegenvorschlag: ein anderes Auto als das gewünschte, mit dem Grund dazu
            k = a["countered"]
            who = f"**{EMP['approver']}** approved the **{k['to']}** instead of the {k['from']}. {k['why']}"
        kind = "This is a real test reservation at SIXT" if a["real"] else "The reservation number is simulated"
        c["messages"].append(_msg("agent", f"{who} Your car is reserved, number **{a['reservation']}**. {kind}, payment is at pickup.",
                                  [{"type": "status", "state": "approved", "approver": EMP["approver"], "reservation": a["reservation"], "real": a["real"]}]))
        return c


# ---------- Gegenvorschlag: statt Ja oder Nein gibt der Chef das günstigste Auto frei, das zur Anfrage passt ----------

def _loaded(b: dict) -> tuple[list[dict], bool]:
    """Bereits geladene Angebote zur Buchung, ohne neue große Abfrage bei SIXT: (Liste, vollständig).
    Die ganze Liste der Station, wenn sie im Speicher liegt (auch älter als zehn Minuten), sonst der schnelle Abruf."""
    hit = _offers.get(_okey(b) + "|full")
    if hit:
        return hit[1], True
    hit = _offers.get(_okey(b) + "|quick")
    return (hit[1], False) if hit else (offers_for(b), False)


def _note_needs(text: str) -> tuple[int, int]:
    """Sitze und Koffer, die eine Begründung nennt ("wir sind zu fünft", "mit zwei Kollegen und drei Koffern", "viel Material",
    englisch "there are five of us", "three big suitcases")."""
    t = (text or "").lower()
    num = {**_NUM, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "five": 5, "six": 6, "seven": 7, "eight": 8, "5": 5, "6": 6, "7": 7, "8": 8, "9": 9}
    words = "|".join(sorted(num, key=len, reverse=True))
    n, many = _passengers_in(t)
    m = (re.search(rf"\b({words})\s*(?:sitze|sitzplätze|plätze|personen|leute|mann|fahrgäste|seats|people|persons|passengers)", t)
         or re.search(rf"\bzu\s+({words})\b", t) or re.search(rf"\b({words})\s+of\s+us\b", t))
    n = max(n or 0, num[m.group(1)] if m else 0, next((v for w, v in (("zu sechst", 6), ("zu siebt", 7), ("zu acht", 8)) if w in t), 0))
    k = re.search(rf"\b({words})\s*(?:große[nr]?\s+|schwere[nr]?\s+|big\s+|large\s+|heavy\s+)?(?:koffer|taschen|kisten|kartons|suitcases|bags|cases|boxes)", t)
    return (5 if n == 4 else n), (num[k.group(1)] if k else 3 if many else 0)


def _counter(c: dict) -> dict | None:
    """Gegenvorschlag zu einer Anfrage über den Firmenregeln: das Auto, das Orca innerhalb der Regeln vorschlagen würde und das
    die erkennbaren Anforderungen der Fahrt erfüllt (Sitze und Koffer aus den Antworten zur Fahrt, aus gemerkten Vorlieben und
    aus der Begründung). Der Preis rechnet Schutz, Kilometer und Extras der Anfrage mit. None, wenn es kein sinnvolles gibt."""
    b = c["booking"]
    cur, days = b["offer"], max(1, b["days"])
    want, info, src = _wants(c), c.get("trip_info") or {}, []
    if info.get("passengers") or info.get("bags"):
        src.append("trip answers")
    if any(_need(c)[k] for k in ("automatic", "bags", "seats")):
        src.append("remembered preferences")
    seats, bags = _note_needs(c.get("note") or "")
    if seats > want["seats"] or bags > want["bags"]:
        src.append("reason")
        want["seats"], want["bags"] = max(want["seats"], seats), max(want["bags"], bags)
    rest = b["price_total"] - cur["price_total"]  # Schutz, Kilometerpaket und Extras bleiben, wie sie angefragt sind
    limit = G.get("max_price_per_day")
    pool = [o for o in _loaded(b)[0] if o["compliant"] and o["id"] != cur["id"] and _pref_ok(o, want)
            and (not limit or (o["price_total"] + rest) / days <= limit + 0.005)]
    best = _choose(pool, c) if pool else None
    if not best:
        return None
    total = round(best["price_total"] + rest, 2)
    saving = round(b["price_total"] - total, 2)
    if saving < 1:  # kein Gegenvorschlag, wenn er nichts spart
        return None
    keep = ("id", "acriss", "title", "subtitle", "image", "price_day", "price_total", "passengers", "bags", "transmission", "automatic", "electric", "group")
    return {"offer": {k: best.get(k) for k in keep}, "price_total": total, "saving": saving,
            "requested": {"title": cur["title"], "price_total": b["price_total"]},
            "needs": {"seats": want["seats"], "bags": want["bags"], "automatic": want["automatic"], "from": src}}


def counter(c: dict, comment: str = "") -> dict:
    """Der Chef nimmt den Gegenvorschlag: das Auto in der Buchung wird getauscht, danach läuft die normale Freigabe
    mit Reservierung über decide. Die Reisende liest im Chat, welches Auto es statt ihres Wunsches geworden ist und warum."""
    with LOCK:
        a = c.get("approval") or {}
        k = a.get("counter")
        if c["status"] != "pending" or not k:
            raise ValueError("There's no counter-proposal for this booking.")
        b = c["booking"]
        pool = (_safe(lambda: offers_for(b, full=True)) or []) + _loaded(b)[0]
        o = (next((x for x in pool if x["id"] == k["offer"]["id"]), None)
             or next((x for x in pool if x["title"] == k["offer"]["title"] and x["acriss"] == k["offer"]["acriss"]), None))
        if not o:
            raise ValueError(f"The {k['offer']['title']} is no longer available at SIXT. You can approve or decline the request.")
        old, before = b["offer"], _snap(b)
        b["offer"] = o
        _finish(c)
        after = _snap(b)
        b["changed"] = [x for x in after if after[x] != before[x]]
        saving = round(k["requested"]["price_total"] - b["price_total"], 2)
        need = k["needs"]
        fits = " and ".join(x for x in (f"{o['passengers']} seats" if need["seats"] else "", f"{o['bags']} bags" if need["bags"] else "") if x)
        why = ("It fits the company rules" + (f", has everything your trip needs with {fits}," if fits else "")
               + f" and costs {eur(saving)} less." + (f" His comment: \"{comment}\"." if comment else ""))
        a["countered"] = {"from": old["title"], "from_total": k["requested"]["price_total"], "to": o["title"], "saving": saving, "why": why}
        a["counter"], a["alternative"] = None, None
        c["seq"] += 1
    return decide(c, True, comment)


# ---------- Demo-Ereignis: Flug fällt aus, der Agent plant von selbst um ----------

def flight_cancelled() -> dict | None:
    """Der Flug zur nächsten Flug-Fahrt fällt aus (Demo-Meldung). Der Agent rechnet die Anfahrt mit dem Mietwagen
    ab dem Firmenstandort, holt echte Angebote und meldet sich ungefragt im Chat."""
    with LOCK:
        c = next((x for x in CASES.values() if x.get("flight") and x.get("flight_event") and x.get("booking")
                  and x["status"] in ("open", "pending", "approved", "declined") and (x.get("replan") or {}).get("state") != "open"), None)
    if not c:
        return None
    home = find_station(COMPANY["home_branch_query"])
    if not home:
        return None
    dest = c.get("dest")
    km = _km((home["lat"], home["lon"]), PLACES[dest]) if dest and home.get("lat") else None
    drive = int(km / 85 * 60) + 10 if km else 120
    e, m = c["event"], c.get("merge")
    also = m if m and m["state"] != "no" else None  # zweiter Termin derselben Fahrt zählt mit, solange er nicht abgewählt ist
    start = _dt(e["start"])
    end = max(_dt(e["end"]), _dt(also["end"])) if also else _dt(e["end"])
    want = start - timedelta(minutes=drive + 15)
    want = want.replace(minute=want.minute - want.minute % 15)
    pickup = _fit(home, _iso(want), "pickup")
    eve = None
    if _dt(pickup) + timedelta(minutes=drive) > start + timedelta(minutes=5):  # Station öffnet zu spät: Vorabend
        prev = _open_day(home, _dt(pickup), -1) if home["hours"] else None
        if prev:
            eve = prev[1]
            pickup = f"{prev[0]:%Y-%m-%d}T{_before(prev[1][1])}"
    back = end + timedelta(minutes=drive + 15)
    back += timedelta(minutes=(15 - back.minute % 15) % 15)
    ret = _fit(home, _iso(back), "return")
    morning = False
    if _dt(ret) < end + timedelta(minutes=drive):  # Station schließt vor der Rückkehr: nächster Morgen
        nxt = _open_day(home, _dt(ret), 1) if home["hours"] else None
        if nxt:
            ret, morning = f"{nxt[0]:%Y-%m-%d}T{nxt[1][0]}", True
    trial = {"station": home, "pickup": pickup, "return": ret}
    offers = offers_for(trial)
    cur = c["booking"]["offer"] or {}
    same = next((x for x in offers if x["title"] == cur.get("title")), None)
    o = same or _choose(offers, {**c, "oneway_km": km})
    if not o:
        return None
    with LOCK:
        old = c["booking"]
        c["replan"] = {"station": home, "pickup": pickup, "return": ret, "offer": o, "state": "open", "oneway_km": km,
                       "old_total": old["price_total"], "merge": bool(also)}
        title = c["flight_event"]["title"]
        text = (f"**{title} is cancelled** (demo notice). I replanned right away so your meeting still works: "
                f"you drive from **{home['title']}** instead of flying, about {_dur(drive)} of driving. ")
        if eve:
            text += f"Pickup already on {_when(pickup)}, because the station only opens at {_window(home, start)[0] if _window(home, start) else 'a later time'} in the morning and you'd be late otherwise. "
        else:
            text += f"Pickup {_when(pickup)}, so you're on time. "
        if morning:
            text += f"Return {_when(ret)}, because the station is already closed when you get back. "
        car = f"**{o['title']}**" if same else f"The {cur.get('title')} isn't available there, so **{o['title']}** instead"
        text += f"{car} for {eur(o['price_total'])}, it was {eur(old['price_total'])} before."
        stops = [{"kind": "pickup", "time": _when(pickup), "label": "Pickup", "sub": home["title"]},
                 {"kind": "meeting", "time": _when(e["start"]), "label": e["title"], "sub": e.get("location") or ""}]
        if also:
            stops.append({"kind": "meeting", "time": _when(also["start"]), "label": also["title"], "sub": ""})
        stops.append({"kind": "return", "time": _when(ret), "label": "Return", "sub": home["title"]})
        widget = {"type": "trip", "stops": stops, "distance_km": round(km / 5) * 5 if km else None}
        chips = [{"label": "Apply the new plan", "action": {"type": "apply_replan"}},
                 {"label": "Keep the old plan", "action": {"type": "answer", "key": "replan", "value": "no"}}]
        c["messages"].append(_msg("agent", text, [widget], chips))
        _voice(c, c["messages"][-1], "the flight to this meeting is cancelled, you have already replanned the journey with the rental car")  # das Modell formuliert, die Fakten bleiben die des Codes
        c["alert"] = True
        c["seq"] += 1
    return c



# ---------- Fragen pro Fahrt und Ad-hoc-Buchung ----------
# Einmalige Dinge (Führerschein, Zahlung, Kostenstelle, Firmenregeln) stehen im Profil und werden nie gefragt.
# Pro Fahrt neu zu klären: Mitfahrer und Gepäck, Projekt oder Kunde, Begründung bei Regelverstoß. Gefragt wird nur,
# wenn Termin oder Regeln die Antwort nicht schon liefern. Zeit und Station klären _questions oben.

from datetime import time as _time  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402

TZ = ZoneInfo("Europe/Berlin")
TRIP_KEYS = ("passengers", "project", "reason")
CUSTOMERS = re.compile(r"\b(audi|bmw|bosch|siemens(?: healthineers)?|zf|mercedes|daimler|porsche|vw|volkswagen|sap|allianz|continental|infineon|airbus|man|knorr-bremse)\b", re.I)
_NUM = {"einem": 1, "einer": 1, "zwei": 2, "drei": 3, "vier": 4, "one": 1, "two": 2, "three": 3, "four": 4, "1": 1, "2": 2, "3": 3, "4": 4}


def _customer(title: str) -> str | None:
    m = CUSTOMERS.search(title or "")
    return m.group(1).upper() if m and len(m.group(1)) <= 3 else m.group(1).title() if m else None


def _pax_question(text: str = "Are you travelling alone?") -> dict:
    return {"key": "passengers", "label": "Passengers and luggage", "soft": True, "text": text,
            "chips": [{"label": label, "action": {"type": "answer", "key": "passengers", "value": v}}
                      for label, v in (("Alone", "1"), ("Two of us", "2"), ("Three or more", "4"), ("Lots of luggage", "bags"))]}


def _trip_questions(c: dict) -> list[dict]:
    b, info, qs = c["booking"], c.setdefault("trip_info", {}), []
    if "project" not in info and _customer(c["event"].get("title", "")):
        info["project"] = f"Client {_customer(c['event']['title'])}"  # steht im Termin, keine Frage nötig
    b["project"] = info.get("project")
    if "passengers" not in info:
        # soft: Orca nimmt "allein, normales Gepäck" an. Die Frage steht im Chat, sperrt aber den Buchen-Knopf nicht.
        qs.append(_pax_question())
    if "project" not in info:
        qs.append({"key": "project", "label": "Project or client", "soft": True,
                   "text": "Which project is this trip for?",
                   "chips": [{"label": "Cost center only", "action": {"type": "answer", "key": "project", "value": ""}},
                             {"label": "Internal trip", "action": {"type": "answer", "key": "project", "value": "Internal"}}]})
    a = c.get("approval") or {}
    if c.get("status") == "declined" and a.get("snap") and a["snap"] == _snap(b):  # abgelehnt und seitdem nichts geändert
        qs.append({"key": "reason", "label": "Change something after the decline",
                   "text": f"Change the booking or tell {EMP['approver']} in one sentence why it is needed exactly like this. Then I'll ask again.",
                   "chips": [{"label": label, "action": {"type": "answer", "key": "reason", "value": label}}
                             for label in ("Important client meeting", "The train doesn't fit the schedule", "Lots of luggage or equipment")]})
    elif b.get("offer") and not b["check"]["compliant"] and not c.get("note"):
        qs.append({"key": "reason", "label": "Reason for approval",
                   "text": f"This car is over the company rules. Why do you need exactly this one? {EMP['approver']} will see the reason.",
                   "chips": [{"label": label, "action": {"type": "answer", "key": "reason", "value": label}}
                             for label in ("Important client meeting", "Lots of luggage or equipment", "Nothing else available")]})
    return qs


def _trip_answer(c: dict, key: str, value: str) -> tuple[str, list]:
    info, b = c.setdefault("trip_info", {}), c["booking"]
    if key == "project":
        info["project"] = value.strip()[:80] or None
        _finish(c)
        return (f"Good, the trip is billed to **{info['project']}**." if info["project"] else f"Good, it's billed to cost center {EMP['cost_center']} only."), []
    if key == "reason":
        out = tool_note(c, value)
        _finish(c)  # die Begründung steht: die offene Frage danach fällt weg, der Knopf wird frei
        return out
    n = 2 if value == "bags" else max(1, _NUM.get(value, 1))
    for k in ("from_event", "label", "bulky"):  # ihre Antwort gilt jetzt statt der Lesart aus dem Termin
        info.pop(k, None)
    info["passengers"], info["bags"] = n, value == "bags" or n >= 4
    seats, bags = (5 if n >= 4 else n), (3 if info["bags"] else 0)
    need = _need(c)  # gemerkte Vorlieben zählen mit (Automatik, Koffer, Sitze)
    seats, bags = max(seats, need["seats"]), max(bags, need["bags"])
    o = b["offer"]
    fits = lambda x: (x["passengers"] or 0) >= seats and (x["bags"] or 0) >= bags and (x["automatic"] or not need["automatic"])  # noqa: E731
    if o and fits(o):
        _finish(c)
        return f"Fits, the **{o['title']}** has {o['passengers']} seats and {o['bags']} bags, that's enough.", []
    pool = [x for x in (_safe(lambda: offers_for(b, full=True)) or offers_for(b)) if fits(x)]
    pick = _choose([x for x in pool if x["compliant"]] or pool, c) if pool else None
    if not pick:
        _finish(c)
        return f"There's no bigger car available at {b['station']['title']} right now, so the {o['title'] if o else 'suggestion'} stays in.", []
    b["offer"] = pick
    _finish(c)
    return f"Then I'll take the **{pick['title']}** with {pick['passengers']} seats and {pick['bags']} bags, {eur(b['price_total'])} in total.", []


def _passengers_in(t: str) -> tuple[int | None, bool]:
    t = t.lower()
    bags = bool(re.search(r"gepäck|koffer|material|messestand|muster|luggage|baggage|suitcase|\bbags\b|equipment|samples|trade fair|booth", t) and not re.search(r"\bnur (laptop|handgepäck)|\b(?:just|only) (?:a |my )?laptop", t))
    m = re.search(r"mit\s+(einem|einer|zwei|drei|vier|\d)\s+kolleg|with\s+(a|an|one|two|three|four|\d)\s+(?:colleague|coworker|co-worker)", t)
    en = re.search(r"\b(two|three|four|five)\s+of\s+us\b|\b(two|three|four|five|\d)\s+(?:people|persons)\b", t)
    if m:
        w = m.group(1) or m.group(2)
        n = ({"a": 1, "an": 1}.get(w) or _NUM.get(w, 1)) + 1
    elif re.search(r"\ballein|\balone\b|by myself|on my own|just me", t):
        n = 1
    elif en:
        w = en.group(1) or en.group(2)
        n = int(w) if w.isdigit() else _GROUP[w]
    else:
        n = next((v for w, v in (("zu zweit", 2), ("zu dritt", 3), ("zu viert", 4), ("zu fünft", 5)) if w in t), None)
    return n, bags


def _who(n: int) -> str:
    return "alone" if n == 1 else f"{n} people"


def _event_trip_info(e: dict) -> dict | None:
    """Mitfahrer und Gepäck aus Titel und Beschreibung des Termins. None, wenn dort nichts dazu steht."""
    raw = f"{e.get('title') or ''}. {e.get('description') or ''}"
    n, bags = _passengers_in(raw)
    # "Thomas fährt mit", "Anna und Jan kommen mit", "Thomas is coming along", "Anna and Jan are joining"
    m = (re.search(r"\b([A-ZÄÖÜ][a-zäöüß]+(?:(?:,\s*|\s+und\s+)[A-ZÄÖÜ][a-zäöüß]+)*)\s+(?:fährt|fahren|kommt|kommen)\s+(?:auch\s+)?mit\b", raw)
         or re.search(r"\b([A-Z][a-z]+(?:(?:,\s*|\s+and\s+)[A-Z][a-z]+)*)\s+(?:is|are)\s+(?:also\s+)?(?:coming(?:\s+along|\s+with\s+me)?|joining)\b", raw))
    if n is None and m:
        n = 1 + len(re.split(r",\s*|\s+und\s+|\s+and\s+", m.group(1)))
    if n is None and not bags:
        return None
    bulky = bool(re.search(r"messestand|rollbanner|theke|musterkoffer|material|booth|roll-?up|banner|sample case|equipment", raw.lower()))
    n = n or 1
    who = _who(n)
    return {"passengers": n, "bags": bags or n >= 4, "bulky": bulky, "from_event": True,
            "label": f"From the meeting: {who}" + (", with equipment" if bulky else ", with luggage" if bags else "")}


# "eine Stunde früher abholen", "30 Minuten später zurückgeben", "pick up an hour earlier", "return 30 minutes later"
SHIFT = re.compile(r"(\d+|eine?r?|halbe|an?|half an?)\s*(stunden?|std|minuten|min|hours?|minutes?|mins?)\s+(früher|später|earlier|later)\s+(ab\w*|zurück\w*|rückgabe|bringen)"
                   r"|(pick(?:\s*up|\s+it\s+up)?|return|drop\s+off|bring\s+it\s+back)\s+(?:the car\s+|it\s+)?(\d+|an?|half an?)\s*(hours?|minutes?|mins?)\s+(earlier|later)")
AGREE = re.compile(r"\b(passt|ok|okay|in ordnung|reicht|geht klar|kein problem|komme (?:\w+ )?später|bin (?:\w+ )?zurück"
                   r"|fine|that works|no problem|i'?ll (?:be|arrive) (?:a bit |a little )?late|i'?ll be back)\b")


def _typed_answer(c: dict, text: str) -> tuple[str, list] | None:
    """Freitext als Antwort auf die gerade offene Frage pro Fahrt. Sonst None, dann übernimmt der Agent."""
    keys = [x["key"] for x in c.get("questions") or []]
    q = keys[0] if keys else None
    low = text.lower()
    m = SHIFT.search(low)
    if m:
        amount, unit, way, what = (m.group(1), m.group(2), m.group(3), m.group(4)) if m.group(1) else (m.group(6), m.group(7), m.group(8), m.group(5))
        half = amount in ("halbe", "half a", "half an")
        n = 30 if half else int(amount) if amount.isdigit() else 1
        mins = n * (60 if unit.startswith(("stunde", "std", "hour")) and not half else 1) * (-1 if way in ("früher", "earlier") else 1)
        b = c["booking"]
        if what.startswith(("ab", "pick")):
            return tool_times(c, _iso(_dt(b["pickup"]) + timedelta(minutes=mins)), None)
        return tool_times(c, None, _iso(_dt(b["return"]) + timedelta(minutes=mins)))
    if q in ("pickup_late", "return_early") and "?" not in text and AGREE.search(low):
        return _ack(c, q), []
    if "passengers" in keys:  # Mitfahrer werden erkannt, egal welche Frage gerade oben steht
        n, bags = _passengers_in(text)
        if n or bags:
            return _trip_answer(c, "passengers", "bags" if bags and (n or 1) < 4 else str(n or 2))
    if q == "project" and "?" not in text and len(text) <= 80:
        return _trip_answer(c, "project", "" if re.search(r"\b(keins|kein projekt|nur kostenstelle|none|no project|cost center only|just the cost center|only the cost center)\b", text.lower()) else text)
    if q == "reason" and "?" not in text:
        return _trip_answer(c, "reason", text)
    return None


# ---------- Ad-hoc: Buchung ohne Termin, alles im Chat ----------

WEEKDAYS = ["montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag"]
WEEKDAYS_EN = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS_DE = {m: i + 1 for i, m in enumerate(["januar", "februar", "märz", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "dezember"])}
MONTHS_EN = {**{m.lower(): i + 1 for i, m in enumerate(MONTH_NAMES)}, **{m.lower(): i + 1 for i, m in enumerate(MONTHS) if m.lower() != "may"}}
KIND_EN = {"kundentermin": "Client meeting", "kundenbesuch": "Client visit", "messe": "Trade fair", "schulung": "Training", "termin": "Meeting",
           "workshop": "Workshop", "meeting": "Meeting", "appointment": "Meeting"}
GREETING = ("Where are you going and when? Just write it in your own words, for example: "
            "**Thursday 10am client meeting at Bosch in Stuttgart, back around 4pm, two of us.**")


def create_adhoc() -> dict:
    with LOCK:  # ein leerer Entwurf liegt schon da: den nehmen statt einen zweiten anzulegen
        empty = next((c for c in CASES.values() if c.get("adhoc") and c["status"] == "draft" and not any(m["role"] == "user" for m in c["messages"])), None)
    if empty:
        return empty
    cid = "adhoc-" + uuid.uuid4().hex[:6]
    today = datetime.now(TZ).date().isoformat()
    c = {"id": cid, "adhoc": True, "draft": {}, "status": "draft", "flight_event": None, "booking": None, "merge": None,
         "linked_to": None, "error": None, "approval": None, "seq": 0,
         "event": {"id": cid, "title": "New booking", "start": today, "end": today, "all_day": True, "location": None},
         "plan": {"pickup_query": "", "pickup": "", "return": "", "note": ""},
         "messages": [_msg("agent", GREETING)]}
    with LOCK:
        CASES[cid] = c
    return c


def _hm2(h: str, m: str | None) -> str:
    return f"{int(h):02d}:{int(m or 0):02d}"


def _hm3(h: str, m: str | None, suffix: str | None) -> str:
    """Wie _hm2, dazu englisch "am"/"pm" ("5pm" ist 17:00)."""
    hh = int(h)
    if suffix and suffix.strip().startswith("p") and hh < 12:
        hh += 12
    return _hm2(str(hh), m)


def _fix_typos(t: str) -> str:
    """Vertipper bei Wochentagen und Monaten geradeziehen ("donnersetag", "freitga", "dezmber"), damit der Regel-Parser sie findet."""
    words = WEEKDAYS + WEEKDAYS_EN + list(MONTHS_DE) + list(MONTHS_EN)

    def fix(m):
        w = m.group(0)
        if len(w) < 5 or w in words:
            return w
        hit = difflib.get_close_matches(w, words, n=1, cutoff=0.8)
        return hit[0] if hit else w
    return re.sub(r"[a-zäöüß]+", fix, t)


def _extract_rules(text: str, now: datetime) -> dict:
    """Regel-Parser für die Ad-hoc-Buchung, Deutsch und Englisch ("Donnerstag 10 Uhr bei Bosch in Stuttgart, zu zweit",
    "Thursday 10am at Bosch in Stuttgart, two of us")."""
    t, out = _fix_typos(_en_places(text.lower())), {}
    today = now.date()
    if re.search(r"\b(vor)?gestern\b|letzte woche|\byesterday\b|last week", t):
        out["past"] = True  # eine Fahrt in der Vergangenheit lässt sich nicht buchen: _adhoc_chat fragt nach einem neuen Tag
    if re.search(r"nächste[nr]? woche|next week", t):
        out["week"] = today + timedelta(days=7 - today.weekday())  # Montag der nächsten Woche: die Tagesauswahl zeigt diese Woche
    if re.search(r"übermorgen|day after tomorrow", t):
        out["date"] = today + timedelta(days=2)
    elif re.search(r"\b(?:morgen|tomorrow)\b", t):
        out["date"] = today + timedelta(days=1)
    elif re.search(r"\b(?:heute|today)\b", t):
        out["date"] = today
    m = re.search(r"\b(\d{1,2})\.\s?(\d{1,2})\.(\d{2,4})?", t)
    m2 = (re.search(r"\b(\d{1,2})\.?\s*(" + "|".join(MONTHS_DE) + r")\b", t)
          or re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(" + "|".join(MONTHS_EN) + r")\b", t))
    m3 = re.search(r"\b(" + "|".join(MONTHS_EN) + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b", t)  # "December 3"
    wd = re.search(r"\b(" + "|".join(WEEKDAYS + WEEKDAYS_EN) + r")\b", t)
    if m or m2 or m3:
        if m:
            day, month = int(m.group(1)), int(m.group(2))
        elif m2:
            day, month = int(m2.group(1)), MONTHS_DE.get(m2.group(2)) or MONTHS_EN[m2.group(2)]
        else:
            day, month = int(m3.group(2)), MONTHS_EN[m3.group(1)]
        year = int(m.group(3)) if m and m.group(3) else today.year
        year += 2000 if year < 100 else 0
        try:
            d = datetime(year, month, day).date()
            out["date"] = d if d >= today or (m and m.group(3)) else d.replace(year=d.year + 1)
        except ValueError:
            pass
    elif wd:
        w = wd.group(1)
        idx = WEEKDAYS.index(w) if w in WEEKDAYS else WEEKDAYS_EN.index(w)
        ahead = (idx - today.weekday()) % 7 or 7
        out["date"] = today + timedelta(days=ahead)
    ampm = r"(uhr|[ap]\.?m\.?|o'?clock)"
    rng = re.search(r"(?:von\s+|from\s+)?\b(\d{1,2})(?::(\d{2}))?\s*(?:uhr\s*|([ap])\.?m\.?\s*)?(?:bis|-|to|until|till)\s*(\d{1,2})(?::(\d{2}))?\s*" + ampm, t)
    if rng:
        end_sfx = rng.group(6)
        start_sfx = rng.group(3) or ("p" if end_sfx.startswith("p") and int(rng.group(1)) < int(rng.group(4)) else None)
        out["start"], out["end"] = _hm3(rng.group(1), rng.group(2), start_sfx), _hm3(rng.group(4), rng.group(5), end_sfx)
    else:
        st = re.search(r"\b(?:um|gegen|at|around)\s+(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\b)?(?!\s*(?:km|tage|days|leute|people|personen))|\b(\d{1,2})(?::(\d{2}))?\s*" + ampm, t)
        back = re.search(r"(?:zurück|bis|ende|endet|back|until|till|ends?|finish\w*)\D{0,12}(\d{1,2})(?::(\d{2}))?\s*" + ampm, t)
        if st and (not back or st.start() < back.start()):
            out["start"] = _hm3(st.group(1) or st.group(4), st.group(2) or st.group(5), st.group(3) or st.group(6))
        if back and re.match(r"zurück|back", back.group(0)):  # "zurück gegen 16 Uhr": dann ist das Auto wieder an der Station, nicht das Terminende
            out["back"] = _hm3(back.group(1), back.group(2), back.group(3))
        elif back:
            out["end"] = _hm3(back.group(1), back.group(2), back.group(3))
    if re.search(r"ganztägig|ganzen tag|den tag über|all day|whole day|full day", t):
        out.setdefault("start", "09:00")
        out.setdefault("end", "17:00")
    days = re.search(r"(\d+|zwei|drei|vier|two|three|four)\s+(?:tage|days)", t)
    if days:
        out["days"] = _NUM.get(days.group(1), int(days.group(1)) if days.group(1).isdigit() else 1)
    pick = re.search(r"\b(?:ab|von|abholung in|abholen in|abholung am|from|pick ?up (?:in|at|from)|pickup (?:in|at|from))\s+(?:dem\s+|the\s+)?"
                     r"(flughafen\s+|airport\s+)?([a-zäöüß]+)(\s+flughafen|\s+hauptbahnhof|\s+hbf|\s+airport|\s+central station|\s+train station)?", t)
    if pick and pick.group(2) in PLACES:
        suffix = " Flughafen" if (pick.group(1) or "").strip() or re.search(r"flughafen|airport", pick.group(3) or "") else " Hauptbahnhof" if pick.group(3) else ""
        out["pickup"] = pick.group(2).title() + suffix
    skip = pick.group(2) if pick and pick.group(2) in PLACES else ""
    cities = [w for w in re.findall(r"[a-zäöüß]+", t) if w in PLACES and w != skip]
    near = re.search(r"\b(?:nach|in|zu|to)\s+([a-zäöüß]+)", t)
    if near and near.group(1) in PLACES and (near.group(1) != skip or re.search(r"\b(?:nach|to)\s+" + re.escape(skip) + r"\b", t)):  # "nach Stuttgart, Abholung am Flughafen Stuttgart": Ziel und Abholort dürfen dieselbe Stadt sein
        out["dest"] = near.group(1)
    elif cities:
        out["dest"] = cities[0]
    n, bags = _passengers_in(t)
    if n:
        out["passengers"] = n
    if bags:
        out["bags"] = True
    cust = _customer(text)
    kind = re.search(r"\b(kundentermin|kundenbesuch|workshop|messe|schulung|meeting|termin|client meeting|customer meeting|client visit|customer visit|"
                     r"trade fair|training|appointment)\b", t)
    # Ein Firmenname allein ist kein Anlass ("kann ich einen Porsche haben"): Zweck nur mit "bei", "zu" oder einem Wort für den Termin davor
    if cust and not kind and not re.search(r"\b(bei|zu|zum|zur|at|with|to|visit|visiting)\s+(?:de[rnm]\s+|die\s+|the\s+)?" + re.escape(cust.lower()), t):
        cust = None
    car = re.search(r"\b(porsche|bmw|audi|mercedes|tesla|vw|volkswagen|skoda|mini|cupra|kombi|suv|cabrio|van|limousine|estate|convertible|sedan)\b", t)
    if car and not cust and re.search(r"\b(ein|einen|nen|den|im|als|mit einem|mit dem|a|an|the)\s+(?:\w+\s+)?" + car.group(1), t):
        out["car_wish"] = car.group(1).upper() if len(car.group(1)) <= 3 else car.group(1).title()  # Autowunsch, kein Kunde: geht in den Vorschlag (_apply_wish)
    if re.search(r"\belektrisch|\be-auto|\belektroauto|\belectric|\bevs?\b", t):
        out["electric"] = True
    if (not kind and not cust and out.get("start") and not out.get("end") and re.search(r"\b(?:ab|from)\s+\d{1,2}\b", t)
            and re.search(r"\b(?:fahrzeug|auto|wagen|mietwagen|car|vehicle)\b|\bvon\s+\S+\s+nach\b|\bfrom\s+\S+\s+to\b", t)):
        out["depart"] = True  # "Auto ab 12 Uhr", "von München nach Berlin ab 12": das ist die Abholzeit, kein Terminbeginn am Ziel
    label = KIND_EN.get(kind.group(1), kind.group(1).capitalize()) if kind else None
    if cust:
        out["purpose"] = f"{label or 'Meeting'} at {cust}"
    elif kind and kind.group(1) not in ("termin", "appointment"):
        out["purpose"] = label
    return out


def _extract_llm(text: str, now: datetime, draft: dict) -> dict:
    prompt = (f"Today is {WEEKDAYS_EN[now.weekday()].title()}, {now:%Y-%m-%d}. Known so far: {json.dumps({k: str(v) for k, v in draft.items()}, ensure_ascii=False)}. "
              "Read a rental car trip from the message (it may be German or English). Answer only with JSON with the fields date (YYYY-MM-DD), start (HH:MM, meeting start), "
              "end (HH:MM, meeting end), days (number of days, only if several), dest (destination city, lowercase, German spelling as in 'münchen'), pickup (pickup station, e.g. 'München Flughafen'), "
              "passengers (number including the person), bags (true for lots of luggage or equipment), purpose (short English title, e.g. 'Client meeting at Bosch'). "
              "Leave out anything unknown.\n\nMessage: " + text)
    if _claude:
        r = _claude.messages.create(model=CLAUDE_MODEL, max_tokens=300, messages=[{"role": "user", "content": prompt}])
        raw = "".join(getattr(x, "text", "") for x in r.content)
    else:
        r = httpx.post(f"{LLM_BASE}/chat/completions", timeout=25, headers={"Authorization": f"Bearer {LLM_KEY}"},
                       json={"model": LLM_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 300, "temperature": 0})
        r.raise_for_status()
        raw = r.json()["choices"][0]["message"]["content"]
    data = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
    out = {k: v for k, v in data.items() if v not in (None, "", [])}
    if "date" in out:
        out["date"] = datetime.strptime(out["date"], "%Y-%m-%d").date()
    if "dest" in out:
        out["dest"] = str(out["dest"]).lower()
    return out


def _extract(text: str, draft: dict) -> dict:
    now = datetime.now(TZ)
    found = _extract_rules(text, now)
    if (_claude and time.time() > _pause["claude_until"]) or (LLM_KEY and not MOCK_LLM):
        model = _safe(lambda: _extract_llm(text, now, draft))
        if model:
            found.update(model)  # Modell versteht mehr, der Regel-Parser bleibt das Netz darunter
    return found


def _draft_text(d: dict) -> str:
    parts = []
    if d.get("purpose"):
        parts.append(d["purpose"])
    if d.get("dest"):
        parts.append(f"to {d['dest'].title()}")
    if d.get("date"):
        parts.append(f"on {_day(datetime.combine(d['date'], _time(9)))}")
    if d.get("start"):
        parts.append(f"from {d['start']}" + (f" to {d['end']}" if d.get("end") else ""))
    if d.get("passengers"):
        parts.append(_who(d["passengers"]))
    if d.get("car_wish"):
        parts.append(f"ideally a {d['car_wish']}")
    return ", ".join(parts)


def adhoc_chat(c: dict, text: str) -> dict:
    """Sammelt im Chat Ziel, Tag und Uhrzeit. Sobald alles da ist, entsteht ein Termin und der normale Ablauf startet."""
    with LOCK:
        c["messages"].append(_msg("user", text))
    found, reply = _adhoc_found(c, text)  # mit Claude ein Gespräch (Felder und eigene Antwort), sonst der Regel-Parser und die Vorlagen unten
    with LOCK:
        d = c["draft"]
        past = found.pop("past", None)
        if past and not found.get("date"):
            d.pop("date", None)
        d.update({k: v for k, v in found.items() if v not in (None, "")})
        if d.get("date") and d["date"] < datetime.now(TZ).date():  # Tag liegt in der Vergangenheit: neu fragen statt still umdeuten
            d.pop("date")
            past = True
        missing = [k for k in ("dest", "date", "start") if not d.get(k)]
        got = _draft_text(d)
        if missing:
            week = d.get("week")
            days = [week + timedelta(days=i) for i in range(5)] if week else None
            ask, chips = {
                "dest": ("Where are you going? A city is enough, for example Stuttgart.", []),
                "date": (("That date is in the past. " if past else "") + "Which day?",
                         [{"label": _day(datetime.combine(x, _time(9))), "action": {"type": "draft", "text": f"{x:%d.%m.%Y}"}} for x in days] if days else
                         [{"label": x, "action": {"type": "draft", "text": x.lower()}} for x in ("Today", "Tomorrow", "Day after tomorrow")]),
                "start": ("What time does the meeting start, and roughly when does it end?",
                          [{"label": x, "action": {"type": "draft", "text": y}} for x, y in (("9:00 to 17:00", "from 9 to 5pm"), ("All day", "all day"))]),
            }[missing[0]]
            # Mit Modell: seine Antwort. Fragt es nicht selbst nach dem, was fehlt, hängt die Frage des Codes an.
            c["messages"].append(_msg("agent", (reply if "?" in reply else f"{reply} {ask}") if reply else (f"Got it: {got}. " if got else "") + ask, chips=chips))
            if reply:
                c["messages"][-1]["by"] = "model"
            c["seq"] += 1
            return c
        start = datetime.combine(d["date"], datetime.strptime(d["start"], "%H:%M").time(), TZ)
        end_t = datetime.strptime(d["end"], "%H:%M").time() if d.get("end") else (start + timedelta(hours=2)).time()
        end = datetime.combine(d["date"] + timedelta(days=max(1, d.get("days") or 1) - 1), end_t, TZ)
        if end <= start:
            end = start + timedelta(hours=2)
        dest = d["dest"].title()
        e = {"id": c["id"], "title": d.get("purpose") or f"Trip to {dest}", "start": start.isoformat(), "end": end.isoformat(),
             "all_day": False, "location": dest, "online": False, "attendees": 0, "link": None,
             "description": " ".join(m["text"] for m in c["messages"] if m["role"] == "user")[:600]}  # ihre eigenen Worte: Kontext für das Modell beim Vorschlag
        c["event"] = e
        plan = trips.plan(e, [e], COMPANY)
        if d.get("pickup"):
            plan["pickup_query"], plan["note"] = d["pickup"], f"Pickup in {d['pickup']}, as requested."
            c["own_pickup"] = True
        if d.get("depart"):  # "ab 12 Uhr" ist die Abholung: _fit_drive zieht sie nicht vor, und die Frage "zu spät am Termin" entfällt
            plan["pickup"] = f"{start:%Y-%m-%dT%H:%M}"
            c["depart_fixed"] = True
            e["end"] = e["start"]  # kein Termin am Ziel: die Rückfahrt startet bei der Ankunft
        if d.get("back"):  # "zurück gegen 16 Uhr": die Rückgabe steht, _fit_drive schiebt sie nicht
            plan["return"] = f"{end:%Y-%m-%d}T{d['back']}"
            c["back_fixed"] = True
        c["plan"] = plan
        if d.get("passengers") or d.get("bags"):
            n = int(d.get("passengers") or 2)
            c["trip_info"] = {"passengers": n, "bags": bool(d.get("bags")) or n >= 4}
        if d.get("car_wish") or isinstance(d.get("electric"), bool):  # der Wunsch geht in den Vorschlag: _build löst ihn mit echten Angeboten ein (_apply_wish)
            c["wish"] = {"car": d.get("car_wish") or "", "electric": d.get("electric")}
        # Alles steht: eine Rückfrage des Modells passt jetzt nicht mehr, seine Sätze davor bleiben
        mine = " ".join(s for s in re.split(r"(?<=[.!?])\s+", reply) if s and not s.endswith("?"))
        c["messages"].append(_msg("agent", mine or f"All right: {got}. I'm building your suggestion now: finding a station, getting offers, checking the company rules."))
        if mine:
            c["messages"][-1]["by"] = "model"
        c["status"] = "preparing"
        c["seq"] += 1
    _pool.submit(_build, c)
    return c


# ---------- Ausgabe für die API ----------

def summary(c: dict) -> dict:
    b = c["booking"] or {}
    o = b.get("offer") or {}
    return {"id": c["id"], "status": c["status"], "title": c["event"]["title"], "start": c["event"]["start"], "end": c["event"]["end"],
            "all_day": c["event"].get("all_day", False), "location": c["event"].get("location"), "linked_to": c["linked_to"],
            "car": o.get("title"), "image": o.get("image"), "price_total": b.get("price_total"),
            "open_questions": len(b.get("missing") or []), "compliant": (b.get("check") or {}).get("compliant"), "seq": c["seq"], "error": c["error"],
            "alert": bool(c.get("alert")), "done": bool(c.get("returned")),  # done: Auto zurück, der Buchungsbeleg liegt im Chat
            "updates": memory.counts(c["id"]), "sources": memory.sources_for(c["id"])}  # Punkt in der Liste (engine.py)


def detail(c: dict) -> dict:
    b = c["booking"] if c["status"] != "preparing" else None  # während _build ist die Buchung noch unvollständig
    if b:
        b = {k: v for k, v in b.items() if k != "station"}
        b["station"] = {k: v for k, v in c["booking"]["station"].items() if not k.startswith("_")}
        rs = c["booking"].get("return_station")  # nur bei Einweg gesetzt, sonst None: Rückgabe an der Abholstation
        b["return_station"] = {k: v for k, v in rs.items() if not k.startswith("_")} if rs else None
        total = b.get("price_total") or 0  # self_approve: mit Vollmacht reserviert Orca diese Buchung selbst (gleiche Bedingung wie in checkout)
        b["self_approve"] = bool(MANDATE["on"] and (b.get("check") or {}).get("compliant") and total <= MANDATE["per_trip"] and MANDATE["used"] + total <= MANDATE["per_month"])
    return {**summary(c), "event": c["event"], "plan_note": c["plan"]["note"], "booking": b, "messages": c["messages"],
            "approval": c["approval"], "employee": EMP, "note": c.get("note"), "adjustments": c.get("adjustments") or [], "tolerance": TOLERANCE,
            "agent": "claude" if _claude else "gateway" if LLM_KEY and not MOCK_LLM else "regeln", "agent_error": c.get("llm_error"),
            "preferences": preferences(), "update_list": memory.updates_for(c["id"]), "facts": memory.facts_for(c["id"])}


def recheck(what: str):
    """Nach geänderten Firmenregeln: Angebote neu prüfen und offene Fahrten im Chat informieren."""
    told = 0
    with LOCK:
        for _, lst in list(_offers.values()):
            for o in lst:
                o.update(trips.check(o, G))
        for c in CASES.values():
            b = c.get("booking")
            if not b or c["status"] not in ("open", "declined"):
                continue
            if b.get("offer"):
                b["offer"].update(trips.check(b["offer"], G))
            before = b["check"]["compliant"]
            _finish(c)
            o = b["offer"]
            if o and before != b["check"]["compliant"]:
                text = (f"{EMP['approver']} changed the company rules ({what}). "
                        + (f"Your suggestion **{o['title']}** fits now: {b['check']['reason']}." if b["check"]["compliant"]
                           else f"Your suggestion **{o['title']}** no longer fits: {b['check']['reason']}."))
                chips = [] if b["check"]["compliant"] else [{"label": "Show cars within budget", "action": {"type": "show", "what": "offers"}}]
                c["messages"].append(_msg("agent", text, chips=chips))
                told += 1
                if told <= 3:  # das Modell formuliert die Meldung, bei vielen betroffenen Fahrten nur die ersten drei (Kosten)
                    _voice(c, c["messages"][-1], f"{EMP['approver']} just changed the company rules, which affects the suggestion for this trip")
            c["seq"] += 1


rules.ON_CHANGE.append(recheck)


def protection_overview() -> dict:
    """Für den Chef: wie die anstehenden Fahrten geschützt sind und was jede Stufe kostet (echte SIXT-Preise aus den Entwürfen)."""
    with LOCK:
        live = [c for c in CASES.values() if c.get("booking") and c["status"] in ("open", "declined") and (c["booking"].get("options") or {}).get("real")]
        names = {"none": "No extra protection", "basic": "Basic protection", "smart": "Smart protection", "all": "All Inclusive protection"}
        rows = {k: {"key": k, "title": names[k], "text": "", "total": 0.0, "days": 0} for k in names}
        days = uncovered = 0
        current = set()
        for c in live:
            b = c["booking"]
            days += b["days"]
            uncovered += 1 if not (b["protection_info"] or {}).get("per_day") else 0
            current.add(_level((b["protection_info"] or {}).get("title")))
            for p in b["options"]["protection"]:
                k = _level(p["title"])
                if k in rows:
                    rows[k]["total"] += p["per_day"] * b["days"]
                    rows[k]["days"] += b["days"]
                    rows[k]["text"] = p["text"]
        opts = [{**r, "total": round(r["total"], 2), "per_day": round(r["total"] / r["days"], 2) if r["days"] else 0} for r in rows.values() if r["days"]]
        return {"trips": len(live), "days": days, "uncovered": uncovered, "options": opts, "approver": EMP["approver"], "real": True,
                "current": PROTECT["level"] or (current.pop() if len(current) == 1 else None)}


def set_protection_level(level: str) -> dict:
    """Der Chef legt den Schutz für alle Fahrten fest: gilt für offene Fahrten sofort und für neue als Standard."""
    if level not in ("none", "basic", "smart", "all"):
        raise ValueError("Unknown protection level")
    with LOCK:
        PROTECT["level"] = level
        for c in CASES.values():
            b = c.get("booking")
            if not b or c["status"] not in ("open", "declined") or not (b.get("options") or {}).get("real"):
                continue
            hit = next((p for p in b["options"]["protection"] if _level(p["title"]) == level), None)
            if not hit or hit["id"] == b["protection"]:
                continue
            before = _snap(b)
            b["protection"] = hit["id"]
            _finish(c)
            after = _snap(b)
            b["changed"] = [k for k in after if after[k] != before[k]]
            extra = f" That's {eur(hit['per_day'])} per day, new total {eur(b['price_total'])}." if hit["per_day"] else f" New total {eur(b['price_total'])}."
            c["messages"].append(_msg("agent", f"**{EMP['approver']}** set the protection for all company trips: **{hit['title']}** ({hit['text']}).{extra}"))
            c["seq"] += 1
    return protection_overview()


def mandate() -> dict:
    """Vollmacht: was Orca ohne den Chef buchen darf, und was davon diesen Monat schon genutzt ist."""
    with LOCK:
        ready = [c for c in CASES.values() if c.get("booking") and c["status"] in ("open", "declined") and c["booking"]["check"]["compliant"]
                 and c["booking"]["price_total"] <= MANDATE["per_trip"]]
        # Der Monatsbetrag deckelt mit: in Reihenfolge der Termine, bis der Rest dieses Monats aufgebraucht ist
        left, fits = MANDATE["per_month"] - MANDATE["used"], []
        for c in sorted(ready, key=lambda c: c["event"]["start"]):
            if c["booking"]["price_total"] <= left + 0.005:
                fits.append(c)
                left -= c["booking"]["price_total"]
        todo = [c["booking"] for c in CASES.values() if c.get("booking") and c["status"] in ("open", "declined")]
        rest = {"exceptions": sum(1 for b in todo if not b["check"]["compliant"]),  # Ausnahme von den Firmenregeln
                "over_trip": sum(1 for b in todo if b["check"]["compliant"] and b["price_total"] > MANDATE["per_trip"]),
                "over_month": len(ready) - len(fits)}
        ready = fits
        by_orca = [c for c in CASES.values() if (c.get("approval") or {}).get("by") == "orca"]
        return {**MANDATE, **rest, "covered": len(ready), "covered_total": round(sum(c["booking"]["price_total"] for c in ready), 2),
                "open": len([c for c in CASES.values() if c.get("booking") and c["status"] in ("open", "declined")]),
                "booked_by_orca": len(by_orca), "approver": EMP["approver"]}


def set_mandate(on: bool | None = None, per_trip: float | None = None, per_month: float | None = None) -> dict:
    with LOCK:
        if on is not None:
            MANDATE["on"] = bool(on)
        if per_trip is not None and 0 < per_trip <= 5000:
            MANDATE["per_trip"] = float(per_trip)
        if per_month is not None and 0 < per_month <= 100000:
            MANDATE["per_month"] = float(per_month)
    return mandate()


def limit_preview(mx: float, scope: str = "company") -> dict:
    """Limit-Spiegel für das Budgetfeld der Firmenregeln: was ein Tagesbudget von mx Euro an echten SIXT-Angeboten erlaubt.
    Gerechnet wird über die anstehenden Fahrten, nur mit bereits geladenen Angeboten (_loaded). Ob ein Auto passt, prüft trips.check
    mit den übrigen Firmenregeln. keep: die Fahrt behält ihr Auto, switch: sie braucht ein anderes, none: kein passendes Auto."""
    own = next((r["value"] for r in rules.RULES if r["scope"] == scope and r["kind"] == "max_price_per_day"), None)
    mine = scope == EMP["id"] or (scope == "company" and not any(r["scope"] == EMP["id"] and r["kind"] == "max_price_per_day" for r in rules.RULES))
    with LOCK:
        live = [c for c in CASES.values() if c.get("booking") and c["status"] in ("open", "declined") and c["booking"].get("offer")]
    pools, complete = {}, True
    for c in live:  # ohne die Sperre: fehlt eine Liste ganz, holt _loaded die günstigsten Angebote nach (zwei Aufrufe)
        got = _safe(lambda: _loaded(c["booking"])) or ([], False)
        pools[c["id"]], complete = got[0], complete and got[1]

    def view(limit) -> dict:
        g = {**G, "max_price_per_day": limit}
        out, top = {"max": limit, "trips": len(live) if mine else 0, "keep": 0, "switch": 0, "none": 0, "top": None}, None
        for c in live:
            b, want = c["booking"], _wants(c)
            ok = [o for o in pools[c["id"]] if trips.check(o, g)["compliant"]]
            best = max(ok, key=lambda o: o["price_day"], default=None)
            if best and (not top or best["price_day"] > top["price_day"]):
                top = best
            if not mine:
                continue
            fine = trips.check(b["offer"], g)["compliant"] and (not limit or b["price_total"] / max(1, b["days"]) <= limit + 0.005)
            out["keep" if fine else "switch" if any(_pref_ok(o, want) for o in ok) else "none"] += 1
        out["top"] = {"title": top["title"], "price_day": top["price_day"]} if top else None
        return out

    today = own if own is not None else G.get("max_price_per_day")
    return {**view(mx), "scope": scope, "today": view(today) if today and abs(today - mx) > 0.005 else None, "today_max": today,
            "offers": sum(len(p) for p in pools.values()), "complete": complete}


def cancel_reservations() -> dict:
    """Storniert alle noch offenen echten Testreservierungen (läuft im Hintergrund, mit Wiederholung)."""
    todo = [r["id"] for r in RESERVATIONS if not r["cancelled"]]
    for rid in todo:
        _cancel_real(rid)
    return {"cancelling": todo, "total": len(RESERVATIONS)}


DISMISSED: set[str] = set()  # aus Orca gelöschte Termine: der Kalender-Abgleich legt sie nicht neu an


def dismiss(c: dict):
    """Eintrag aus der Liste löschen. Der Kalender bleibt unverändert, eine echte Testreservierung wird storniert,
    ein Termin, der über diese Fahrt lief, bekommt wieder einen eigenen Vorschlag."""
    rebuild = []
    with LOCK:
        CASES.pop(c["id"], None)
        if not c.get("adhoc"):
            DISMISSED.add(c["id"])
        for r in RESERVATIONS:
            if r["case"] == c["id"] and not r["cancelled"]:
                _cancel_real(r["id"])
        for o in CASES.values():
            if o.get("linked_to") == c["id"]:
                o["linked_to"], o["status"] = None, "preparing"
                rebuild.append(o)
    for o in rebuild:
        _pool.submit(_build, o)


def reset():
    cancel_reservations()  # echte Testreservierungen wieder stornieren, wie im Briefing verlangt
    with LOCK:
        DISMISSED.clear()
        CASES.clear()
        _offers.clear()
        MANDATE["used"] = 0.0
        PREFS.clear()


# ---------- Entscheidungs-Stapel: die offenen Grundfragen aller Fahrten auf einmal ----------
# Statt jede Fahrt einzeln zu öffnen, bekommt die Reisende einen Stapel mit genau den Fragen, die Orca nicht selbst
# entscheiden darf. Der Stapel liest nur: beantwortet wird über die vorhandenen Aktionen (act), gebucht über checkout.

def _stack_cases(ids=None) -> list[dict]:
    """Fahrten mit fertigem Vorschlag in Reihenfolge der Termine. ids: Termine aus dem Kalender, Ad-hoc-Fahrten zählen immer."""
    return sorted((c for c in list(CASES.values()) if c.get("booking") and c["status"] == "open"
                   and (ids is None or c["id"] in ids or c.get("adhoc"))), key=lambda c: c["event"]["start"])


def _decision_text(c: dict, q: dict, rec: dict | None) -> tuple[str, str]:
    """Für die Karte im Stapel: die Lage in einem Satz und Orcas Empfehlung als eigener Satz (leer, wenn es keine gibt)."""
    b, e, key = c["booking"], c["event"], q["key"]
    would = ""
    a = (rec or {}).get("action") or {}
    if a.get("type") == "set_times" and (a.get("return") or a.get("pickup")):
        d = _dt(a.get("return") or a["pickup"])
        day = "the evening before" if "the evening before" in rec["label"] else f"on {WEEKDAYS_EN[d.weekday()].capitalize()}"
        would = f"I'd {'return' if a.get('return') else 'pick up'} {day} at {d:%H:%M}."
    try:
        drive = _drive(c)
        if key == "merge":
            m = c["merge"]
            return f"On the same day you also have {m['title']} at {_dt(m['start']):%H:%M}.", "I'd keep the car for that too."
        if key == "pickup_late":
            pick = _dt(b["pickup"])
            return (f"With pickup at {pick:%H:%M} you'd only get there around {pick + timedelta(minutes=drive):%H:%M}, "
                    f"but the meeting starts at {_dt(e['start']):%H:%M}."), would
        if key == "return_early":
            m, end, ret = c.get("merge"), _dt(e["end"]), _dt(b["return"])
            if m and m["state"] == "yes":
                end = max(end, _dt(m["end"]))
            w = _window(b["station"], ret)
            head = f"The station closes at {ret:%H:%M}" if w and ret.strftime("%H:%M") >= _hm(w[1]) else f"The return is set for {ret:%H:%M}"
            return f"{head}, but you'll only be back around {end + timedelta(minutes=drive):%H:%M}.", would
    except (KeyError, TypeError, ValueError):
        pass  # unerwartete Daten: der Fragetext aus dem Chat trägt auch
    plain = re.sub(r"\*\*(.+?)\*\*", r"\1", q["text"])
    return (plain.split("?")[0] + "?" if "?" in plain else plain), would


def decisions(ids=None) -> dict:
    """Offene Grundfragen aller Fahrten in Reihenfolge der Termine, je mit Antwortmöglichkeiten und Orcas Empfehlung.
    Dazu: wie viele Fahrten danach buchbar sind (trips, total) und welche es jetzt schon sind (ready)."""
    out, after, ready = [], [], []
    for c in _stack_cases(ids):
        b, qs = c["booking"], [q for q in c.get("questions") or [] if not q.get("soft")]
        o = b.get("offer")
        if not o:
            continue  # ohne Angebot gibt es nichts zu buchen: das klärt der Chat der Fahrt
        after.append(c)
        if b.get("can_checkout"):
            ready.append(c)
        for q in qs:
            # Empfehlung: die erste Antwort, die wirklich entscheidet. "show" öffnet nur eine Auswahl im Chat der Fahrt.
            opts = [{"label": ch["label"], "action": ch["action"], "chat": ch["action"].get("type") == "show"} for ch in q["chips"]]
            rec = next((i for i, x in enumerate(opts) if not x["chat"]), 0)
            text, advice = _decision_text(c, q, opts[rec] if opts else None)
            out.append({"case_id": c["id"], "title": c["event"]["title"], "start": c["event"]["start"], "all_day": c["event"].get("all_day", False),
                        "location": c["event"].get("location"), "car": o["title"], "image": o.get("image"), "price_total": b["price_total"],
                        "key": q["key"], "label": q["label"], "text": text, "advice": advice, "question": q["text"],
                        "options": opts, "recommended": rec})
    total = lambda cs: round(sum(c["booking"]["price_total"] for c in cs), 2)  # noqa: E731
    return {"decisions": out, "trips": len(after), "total": total(after),
            "ready": {"count": len(ready), "total": total(ready), "cases": [summary(c) for c in ready]},
            "preparing": sum(1 for c in list(CASES.values()) if c["status"] == "preparing" and (ids is None or c["id"] in ids or c.get("adhoc")))}


def checkout_all(ids=None) -> list[dict]:
    """Bucht alle fertigen Fahrten (Status open, can_checkout) über checkout, in Reihenfolge der Termine."""
    done = []
    for c in _stack_cases(ids):
        if not c["booking"].get("can_checkout"):
            continue
        try:
            checkout(c)
        except ValueError:
            continue  # inzwischen gebucht oder wieder offen: diese Fahrt bleibt, wie sie ist
        done.append(c)
    return done


# ---------- Wie immer: Gedächtnis für Gewohnheiten der Reisenden ----------
# Was die Reisende einmal sagt ("ich fahre nur Automatik"), gilt für alle Fahrten: es steht im Systemprompt jeder Fahrt,
# und was der Code auswerten kann (Getriebe, Koffer, Sitze, Vorabend), wirkt in _choose und in den Rückfragen.
# Firmenregeln gehen immer vor: gewählt wird nur unter Autos, die trips.check besteht. State im Speicher wie die Cases.

PREFS: list[dict] = []
PREF_KINDS = ("automatic", "min_bags", "min_seats", "no_evening_pickup", "note")
HABIT = re.compile(r"\b(immer|nie|niemals|grundsätzlich|generell|jedes ?mal|ab jetzt|in zukunft|künftig"
                   r"|always|never|generally|every time|from now on|in (?:the )?future)\b", re.I)
MORE_TOOLS: dict = {}  # Modell-Tools aus den Abschnitten hier unten: Name auf Funktion (c, Argumente)
MORE_ACTS: dict = {}   # Aktionen aus den Widgets hier unten: Typ auf Funktion (c, Aktion)


def preferences() -> list[dict]:
    """Gemerkte Vorlieben für die Oberfläche: [{ id, text, kind, value, why, from, at }]."""
    return [{k: p.get(k) for k in ("id", "text", "kind", "value", "why", "from", "at")} for p in PREFS]


def _need(c: dict) -> dict:
    """Was die gemerkten Vorlieben von Auto und Ablauf verlangen. Vorlieben nur für diese Fahrt stehen in c['own_prefs']."""
    need = {"automatic": False, "bags": 0, "seats": 0, "no_eve": False}
    for p in [*PREFS, *(c.get("own_prefs") or [])]:
        if p["kind"] == "automatic":
            need["automatic"] = True
        elif p["kind"] == "min_bags":
            need["bags"] = max(need["bags"], p.get("value") or 0)
        elif p["kind"] == "min_seats":
            need["seats"] = max(need["seats"], p.get("value") or 0)
        elif p["kind"] == "no_evening_pickup":
            need["no_eve"] = True
    return need


def _pref_ok(o: dict, need: dict) -> bool:
    return bool((o.get("automatic") or not need["automatic"]) and (o.get("bags") or 0) >= need["bags"] and (o.get("passengers") or 0) >= need["seats"])


def _wants(c: dict) -> dict:
    """Vorlieben plus das, was für diese Fahrt schon beantwortet ist (Mitfahrer, Gepäck)."""
    need, info = _need(c), c.get("trip_info") or {}
    n = info.get("passengers") or 0
    need["seats"] = max(need["seats"], 5 if n >= 4 else n)
    need["bags"] = max(need["bags"], 4 if info.get("bulky") else 3 if info.get("bags") else 0)  # Messestand oder Musterkoffer: Kombi
    return need


def _prefs_line(c: dict) -> str:
    """Zeilen für den Systemprompt jeder Fahrt: was die Reisende schon einmal gesagt hat, und ob die Fahrt schon abgeschlossen ist."""
    items = [p["text"] + (f" (reason: {p['why']})" if p.get("why") else "") for p in PREFS]
    own = [p["text"] for p in c.get("own_prefs") or []]
    done = "The car has been returned, the trip is complete. The booking receipt with cost center is in the chat, the invoice with the final amount comes from SIXT.\n" if c.get("returned") else ""
    if not items and not own:
        return "Remembered preferences of the traveller: none yet.\n" + done
    return done + ("Remembered preferences of the traveller (apply to all trips, she has said them before: stick to them and don't ask again, "
            "company rules come first): " + "; ".join(items or ["none"]) + "." + (f" Only for this trip: {'; '.join(own)}." if own else "") + "\n")


def _rechoose(c: dict) -> dict | None:
    """Vorschlag passend zu Vorlieben und Fahrt neu wählen, nur unter Autos innerhalb der Firmenregeln. Erst die schnelle Liste, dann alle der Station."""
    b, want = c["booking"], _wants(c)
    for pool in (lambda: offers_for(b), lambda: offers_for(b, full=True)):
        fits = [o for o in _safe(pool) or [] if o["compliant"] and _pref_ok(o, want)]
        if fits:
            return _choose(fits, c)
    return None


def _eve_chip(c: dict) -> bool:
    """Steht in der offenen Frage zur Abholzeit gerade der Vorschlag, früher (am Vorabend) abzuholen?"""
    return any(ch["action"].get("type") == "set_times" and ch["action"].get("pickup")
               for q in c.get("questions") or [] if q["key"] == "pickup_late" for ch in q["chips"])


def _apply_pref(c: dict, p: dict) -> dict | None:
    """Wendet eine neue Vorliebe auf eine offene Fahrt an. Liefert, was sich geändert hat ({old, to} oder {eve}), sonst None.
    Die Spur bleibt in c['pref_marks'], damit 'nur diesmal' und Löschen die Änderung zurücknehmen können."""
    b = c.get("booking")
    if not b or c["status"] not in ("open", "declined") or not b.get("offer"):
        return None
    o, mark, had_eve = b["offer"], {}, _eve_chip(c)
    if not _pref_ok(o, _need(c)):
        pick = _rechoose(c)
        if pick and pick["id"] != o["id"]:
            before = _snap(b)
            b["offer"] = pick
            mark = {"old": o, "to": pick["id"]}
    if not mark and p["kind"] != "no_evening_pickup":
        return None
    _finish(c)
    if mark:
        after = _snap(b)
        b["changed"] = [k for k in after if after[k] != before[k]]
    elif had_eve and not _eve_chip(c):
        mark = {"eve": True}
    if mark:
        c.setdefault("pref_marks", {})[p["id"]] = mark
    return mark or None


def _tell(c: dict, text: str):
    """Orca meldet sich in einer Fahrt, die gerade nicht offen sein muss. Die nächste offene Frage hängt an, damit ihre Antwortknöpfe am Ende bleiben."""
    b, qs = c["booking"], [q for q in c.get("questions") or [] if not q.get("soft")]
    chips = []
    if qs:
        text += "\n\n" + qs[0]["text"]
        chips, c["asked"] = qs[0]["chips"], qs[0]["key"]
    elif b.get("can_checkout") and c["status"] == "open":
        chips = [{"label": "Book now", "action": {"type": "checkout"}}]
    c["messages"].append(_msg("agent", text, chips=chips))
    c["alert"] = True
    c["seq"] += 1


def tool_remember(c: dict, text: str, kind: str = "note", value=None, why: str = "") -> tuple[str, list]:
    """Merkt sich eine Gewohnheit für alle Fahrten, passt diese Fahrt an und meldet sich in den anderen offenen Fahrten, deren Vorschlag sich ändert."""
    text = " ".join(str(text or "").split()).strip(" .!")[:80]
    if not text:
        return "Please tell me in one sentence what I should remember for all trips.", []
    kind = kind if kind in PREF_KINDS else "note"
    val = None
    if kind in ("min_bags", "min_seats"):
        low = 3 if kind == "min_bags" else 2  # wer sich Gepäck merken lässt, braucht Platz: wie "Mit viel Gepäck" mindestens 3 Koffer
        try:
            val = min(9, max(low, int(value)))
        except (TypeError, ValueError):
            val = 3 if kind == "min_bags" else 5
    PREFS[:] = [x for x in PREFS if not ((x["kind"] == kind and kind != "note") or x["text"].lower() == text.lower())]  # eine Vorliebe je Art, die neue ersetzt die alte
    why = " ".join(str(why or "").split()).strip(" .")[:80]
    p = {"id": uuid.uuid4().hex[:8], "text": text, "kind": kind, "value": val, "why": "" if any(w in text.lower() for w in re.findall(r"\w{5,}", why.lower())) else why,  # ein Grund, der nur die Vorliebe wiederholt, sagt nichts
         "from": c["event"]["title"], "case": c["id"], "at": time.time()}
    PREFS.append(p)
    _step(f"Remembered for all trips: {text}")
    here = _apply_pref(c, p)
    moved = []
    for o in list(CASES.values()):
        if o is c or not o.get("booking"):
            continue
        saved = _save(o)
        try:
            mark = _apply_pref(o, p)
        except (httpx.HTTPError, RuntimeError):  # SIXT antwortet für diese Fahrt nicht: sie bleibt, wie sie war
            o["booking"].update(saved)
            continue
        if not mark:
            continue
        ob = o["booking"]
        if mark.get("to"):
            _tell(o, f"I adjusted your suggestion to \"{text}\": **{ob['offer']['title']}** instead of the {mark['old']['title']}, {eur(ob['price_total'])} in total.")
            moved.append({"id": o["id"], "title": o["event"]["title"], "text": f"{ob['offer']['title']} instead of {mark['old']['title']}"})
        else:
            _tell(o, f"Remembered for all trips: \"{text}\". I won't offer you pickup the evening before here any more.")
            moved.append({"id": o["id"], "title": o["event"]["title"], "text": "no pickup the evening before"})
    if moved:
        _step(f"Adjusted {len(moved)} more {'trip' if len(moved) == 1 else 'trips'}")
    b = c.get("booking") or {}
    parts = [f"Got it: **{text}**. That now applies to all your trips, you don't need to say it again."]
    if here and here.get("to"):
        parts.append(f"So here I'm switching to the **{b['offer']['title']}** instead of the {here['old']['title']}, {eur(b['price_total'])} in total.")
    elif here:
        parts.append("I won't offer you pickup the evening before on this trip any more.")
    elif c["status"] in ("pending", "approved"):
        parts.append("I won't change anything on this trip, it's already booked.")
    elif b.get("offer") and not _pref_ok(b["offer"], _need(c)):
        parts.append("For this trip I can't find a car for that within the company rules, the suggestion stays.")
    elif b.get("offer") and kind in ("automatic", "min_bags", "min_seats"):
        parts.append(f"The {b['offer']['title']} on this trip already fits, nothing changes here.")
    if moved:
        parts.append(f"I've also adjusted {'one more trip' if len(moved) == 1 else f'{len(moved)} more trips'} right away.")
    return " ".join(parts), [{"type": "memory", "id": p["id"], "text": text, "why": p["why"], "trips": moved}]


def forget(pid: str, keep: dict | None = None) -> dict | None:
    """Löscht eine Vorliebe. keep: die Fahrt, in der sie trotzdem weiter gilt ('nur diesmal').
    Was die Vorliebe an anderen offenen Fahrten geändert hat, wird zurückgenommen, mit kurzer Nachricht dort."""
    with LOCK:
        p = next((x for x in PREFS if x["id"] == pid), None)
        if not p:
            return None
        PREFS.remove(p)
        if keep is not None:
            keep.setdefault("own_prefs", []).append(p)
        for c in list(CASES.values()):
            mark = (c.get("pref_marks") or {}).pop(pid, None)
            b = c.get("booking")
            if c is keep or not mark or not b or c["status"] not in ("open", "declined"):
                continue
            back = None
            if mark.get("to") and (b.get("offer") or {}).get("id") == mark["to"]:  # nur zurück, wenn seither niemand ein anderes Auto gewählt hat
                old = mark["old"]
                back = (next((x for x in _safe(lambda: offers_for(b)) or [] if x["id"] == old["id"]), None)
                        or _same_car(_safe(lambda: offers_for(b, full=True)) or [], old) or old)
                b["offer"] = back
            _finish(c)
            if back:
                _tell(c, f"\"{p['text']}\" no longer applies to all trips. Your suggestion is the **{back['title']}** again, {eur(b['price_total'])} in total.")
            elif mark.get("eve"):
                _tell(c, f"\"{p['text']}\" no longer applies to all trips.")
        return p


def _act_pref_once(c: dict, action: dict) -> tuple[str, list]:
    c.pop("_chips", None)  # Antwortvorschläge des Modells aus dem Zug davor gelten nicht für diese Antwort
    p = forget(str(action.get("id", "")), keep=c)
    if not p:
        return "I've already forgotten that, it no longer applies to any other trip.", []
    return f"Okay, **{p['text']}** only applies to this trip. I've forgotten it for all the others.", []


def _habit(text: str) -> tuple | None:
    """Einfache Erkennung einer Gewohnheit im Satz (Plan B ohne Modell): (Vorliebe, Art, Wert) oder None."""
    t = text.lower()
    if (("automatik" in t and re.search(r"\b(nur|immer|ausschließlich|grundsätzlich)\b", t)) or re.search(r"\b(kein\w*|nie) schalt", t)
            or ("automatic" in t and re.search(r"\b(only|always|exclusively)\b", t)) or re.search(r"\b(?:no|never|can't drive|don't drive)\s+(?:a\s+)?manual", t)):
        return "Automatic only", "automatic", None
    if (re.search(r"vorabend|abend vorher|am vortag|evening before|night before|day before", t)
            and re.search(r"geht nicht|geht nie|\bnie\b|\bkein|\bnicht\b|doesn't work|does not work|\bnever\b|can't|cannot|\bnot\b|\bno\b", t)):
        return "No pickup the evening before", "no_evening_pickup", None
    if not HABIT.search(t):
        return None
    m = re.search(r"\b(\w*koffer|messestand|material|gepäck|muster|trade fair case|sample case|\w*case|luggage|equipment|samples|booth)\b", t)
    if m:
        w = m.group(1)
        thing = {"messekoffer": "the trade fair case", "musterkoffer": "the sample case", "koffer": "a suitcase", "messestand": "the trade fair booth",
                 "material": "equipment", "gepäck": "luggage", "muster": "samples"}.get(w, w if w in ("luggage", "equipment", "samples") else f"the {w}")
        return f"Always travels with {thing}", "min_bags", 4 if re.search(r"messe|muster|material|trade fair|sample|equipment|booth", t) else 3
    n = next((v for w, v in (("zu zweit", 2), ("zu dritt", 3), ("zu viert", 4), ("zu fünft", 5), ("two of us", 2), ("three of us", 3), ("four of us", 4), ("five of us", 5)) if w in t), None)
    if n:
        return f"Always travels in a group of {n}", "min_seats", n
    return " ".join(text.split()).strip(" .!")[:80], "note", None


def _rules_pre(c: dict, text: str) -> tuple | None:
    """Vorab-Erkennung im Regel-Agenten für das, was hier unten gebaut ist. None: der Regel-Agent macht weiter wie bisher."""
    h = _habit(text)
    if h:
        with LOCK:  # ändert auch andere Fahrten
            return tool_remember(c, *h)
    return _counter_said(c, text)  # Angebot am Schalter: der Vergleich, bevor die Autosuche unten das genannte Auto einfach übernimmt


TOOLS.append(
    {"name": "remember", "description": "Remember a habit of the traveller for ALL her trips, so she never has to say it again. Use it right away and without asking "
     "when she says something that generally applies to her ('I only drive automatic', 'we always bring the trade fair case', 'the evening before doesn't work, I have a child in the evenings'). "
     "Not for one-off wishes for this one trip. The code then adjusts the suggestions of all open trips, company rules come first: "
     "take from the result what changed, and don't change the car yourself again for it.",
     "parameters": {"type": "object", "properties": {
         "text": {"type": "string", "description": "The preference as a short English note, at most six words, e.g. 'Automatic only', 'No pickup the evening before', 'Always travels with the trade fair case'"},
         "kind": {"type": "string", "enum": list(PREF_KINDS), "description": "automatic: only drives automatic. min_bags: always needs room for luggage or equipment (value = how many bags the car must hold at least: "
                  "3 for lots of luggage, 4 for a trade fair case, sample case, booth or equipment). "
                  "min_seats: always travels with passengers (value = seats). no_evening_pickup: never picks up the evening before. note: anything else, it is then available to you on every trip as a note."},
         "value": {"type": "integer", "description": "Only for min_bags and min_seats"},
         "because": {"type": "string", "description": "The reason in a few words, if she gives one, e.g. 'child in the evenings'"}},
         "required": ["text", "kind"]}})
MORE_TOOLS["remember"] = lambda c, a: tool_remember(c, a.get("text", ""), a.get("kind", "note"), a.get("value"), a.get("because", ""))
MORE_ACTS["pref_once"] = _act_pref_once
STEP_LABELS["remember"] = "Remembering for all trips"


# ---------- Fahrtbeleg von selbst: nach der Rückgabe liegt der Beleg mit Kostenstelle bereit ----------
# Auslöser: der Demo-Endpunkt (returned) oder der Satz "Auto ist zurück" bei einer reservierten Fahrt (_said_returned).
# Der Beleg ist ein Buchungsbeleg, keine Rechnung von SIXT: Endbetrag, gefahrene Kilometer und Rückgabezeit kennt Orca nicht.

RETURNED = re.compile(r"\b(auto|wagen|mietwagen|fahrzeug|schlüssel)\b[^.!?]{0,30}\b(ist|sind|steht)\s+(wieder\s+)?(zurück|abgegeben|da|an der station)\b"
                      r"|\b(zurückgegeben|abgegeben|zurückgebracht)\b"
                      r"|\b(car|vehicle|keys?)\b[^.!?]{0,30}\b(is|are|'s)\s+(?:now\s+)?(back|returned|dropped off)\b|\b(i|we)\s+(?:have\s+|'ve\s+|just\s+)*(returned|dropped off|brought back)\b", re.I)


def _sixt_breakdown(c: dict) -> dict | None:
    """Echte Preisaufschlüsselung von SIXT für die gebuchte Fahrt: ein frischer, unverbindlicher Entwurf des gebuchten Angebots
    (CreateBooking, wird nie bestätigt), konfiguriert wie die Buchung, dann GetBookingSummary. Liefert { lines, total }.
    None, wenn SIXT nicht antwortet oder die Summe weder zum freigegebenen noch zum von SIXT bestätigten Preis passt: dann gelten die lokalen Positionen."""
    b = c["booking"]
    o = b["offer"]
    agreed = [b["price_total"], (c.get("approval") or {}).get("confirmed_total")]  # freigegeben, und was SIXT bei der echten Reservierung bestätigt hat

    def draft(off: dict) -> dict:
        dr = sixt.call("CreateBooking", {"offer_matrix_id": off["matrix"], "offer_id": off["id"]})
        bid = dr["booking_id"]
        plan = b.get("mileage_info")
        if plan and not plan.get("default"):
            hit = next((x for x in dr.get("mileage_plans") or [] if x.get("title") == plan["title"]), None)
            if hit:
                sixt.call("ConfigureMileagePlan", {"booking_id": bid, "plan_number": hit["plan_number"]})
        prot = b.get("protection_info") or {}
        pkg = next((x for x in dr.get("packages") or [] if x.get("name") == prot.get("title") and (x.get("price") or 0) > 0), None)
        extras = [{"charge_code": x["id"], "quantity": 1} for x in b.get("extras_info") or []]
        if pkg or extras:
            sixt.call("ConfigureAddOns", {"booking_id": bid, **({"packages": [str(pkg["id"])]} if pkg else {}), **({"product_options": extras} if extras else {})})
        return sixt.call("GetBookingSummary", {"booking_id": bid})

    if not o or not o.get("matrix"):
        return None
    sm = _safe(lambda: draft(o))
    if not sm:  # Angebote verfallen nach etwa einer Stunde: dasselbe Auto aus den aktuellen Angeboten nehmen
        fresh = _safe(lambda: offers_for(b, full=True)) or []
        same = next((x for x in fresh if x["id"] == o["id"]), None) or _same_car(fresh, o)
        sm = _safe(lambda: draft(same)) if same else None
    total = _num(sm.get("total_price")) if sm else 0
    if not sm or not any(x and abs(total - x) <= 0.5 for x in agreed):
        return None
    lines = [{"group": g.get("title") or "", "label": ln.get("description") or "", "amount": round(ln.get("amount") or 0, 2)}
             for g in sm.get("price_breakdown") or [] if g.get("type") != "TOTAL" for ln in g.get("lines") or []]
    return {"lines": lines, "total": round(total, 2)} if lines else None


def _receipt_widget(c: dict) -> dict:
    """Buchungsbeleg: Termin, Kostenstelle, Reservierung (echt oder simuliert), Preiszeilen, Freigabe-Spur, Änderungen im Spielraum,
    geplante Strecke gegen Inklusiv-Kilometer."""
    b, e, a = c["booking"], c["event"], c.get("approval") or {}
    o = b["offer"] or {}
    days = b["days"]
    plan, prot = b.get("mileage_info") or {}, b.get("protection_info") or {}
    real = _sixt_breakdown(c)
    _step("Got the price breakdown from SIXT" if real else "Put the price lines together from the booking")
    local = [{"group": "", "label": f"{o.get('title')}, {days} {'day' if days == 1 else 'days'}", "amount": o.get("price_total") or 0},
             {"group": "", "label": f"Mileage package {plan.get('title')}", "amount": plan.get("price_total") or 0},
             {"group": "", "label": f"Protection {prot.get('title')}", "amount": round((prot.get("per_day") or 0) * days, 2)},
             *[{"group": "", "label": x["title"], "amount": round(x["price"] * (days if x["per_day"] else 1), 2)} for x in b.get("extras_info") or []]]
    return {"type": "receipt", "event": e["title"], "location": e.get("location"), "traveler": EMP["name"], "company": COMPANY["company"],
            "cost_center": b["cost_center"], "project": b.get("project"), "car": o.get("title"), "station": b["station"]["title"],
            "pickup": b["pickup"], "return": b["return"], "days": days,
            "reservation": a.get("reservation"), "real": bool(a.get("real")),
            "lines": real["lines"] if real else [x for i, x in enumerate(local) if i == 0 or x["amount"] >= 0.005], "lines_real": bool(real),
            "total": real["total"] if real else b["price_total"],  # mit echten Zeilen die Summe von SIXT, sonst der Preis der Buchung
            "approved_total": b["price_total"] if real and abs(real["total"] - b["price_total"]) > 0.005 else None,
            "approval": {"by": a.get("by") or "chef", "who": EMP["approver"], "at": a.get("decided_at"), "comment": a.get("comment"),
                         "note": a.get("note") or c.get("note")},
            "adjustments": c.get("adjustments") or [], "tolerance": TOLERANCE,
            "trip_km": b.get("trip_km"), "included_km": plan.get("included_km"), "mileage": plan.get("title"), "issued_at": time.time()}


def _returned_text(c: dict, w: dict, lead: str = "") -> str:
    return (f"{lead}Trip complete, the receipt is ready for accounting: cost center {c['booking']['cost_center']}, {eur(w['total'])} as agreed. "
            "You don't need to submit anything. The SIXT invoice confirms the final amount.")


def _close_questions(c: dict):
    """Die Fahrt ist gefahren: was nie beantwortet wurde, gilt wie angenommen (allein, nur Kostenstelle) und wird nicht mehr gefragt."""
    info = c.setdefault("trip_info", {})
    info.setdefault("passengers", 1)
    info.setdefault("project", None)
    c["questions"] = []  # eine abgeschlossene Fahrt hat keine offene Frage mehr


def _said_returned(c: dict, text: str) -> tuple[str, list] | None:
    """'Auto ist zurück' bei einer reservierten Fahrt: der Beleg kommt sofort, ohne Modell."""
    if c["status"] != "approved" or "?" in text or not RETURNED.search(text):
        return None
    again = bool(c.get("returned"))
    w = _receipt_widget(c)
    c["returned"] = c.get("returned") or {"at": time.time()}
    _close_questions(c)
    return ("The receipt is already there, here it is again." if again else _returned_text(c, w)), [w]


def returned(case_id: str = "") -> dict | None:
    """Demo-Auslöser: das Auto ist zurück. Orca meldet sich in der Fahrt von selbst mit dem Beleg.
    case_id: die gewünschte Fahrt, sonst die reservierte Fahrt mit der frühesten Abholung, die noch keinen Beleg hat."""
    with LOCK:
        pool = [x for x in CASES.values() if x["status"] == "approved" and x.get("booking") and not x.get("returned")]
        c = next((x for x in pool if x["id"] == case_id), None) or min(pool, key=lambda x: x["booking"]["pickup"], default=None)
    if not c:
        return None
    w = _receipt_widget(c)  # fragt SIXT: ohne die Sperre, damit die Oberfläche nicht wartet
    with LOCK:
        if c.get("returned") or c["status"] != "approved":
            return c
        c["returned"] = {"at": time.time()}
        _close_questions(c)
        c["messages"].append(_msg("agent", _returned_text(c, w, "**Car returned** (demo notice). "), [w]))
        c["alert"] = True
        c["seq"] += 1
    return c


# ---------- Schalter-Check: am Schalter wird ein anderes Auto oder ein Aufpreis angeboten ----------
# Orca sagt in fünf Sekunden: nehmen oder nicht. Das Urteil fällt der Code (Sitze und Koffer gegen den Bedarf, Getriebe, Firmenregel über
# trips.check, Antrieb, Spielraum nach der Freigabe), nie das Modell. Das angebotene Auto kommt aus den echten Angeboten der Station.

COUNTER_SAID = re.compile(r"am schalter|aufpreis|upgrade|geben mir|gibt mir|bieten mir|bietet mir|angeboten|bekomme\b"
                          r"|at the (?:counter|desk)|surcharge|\b(?:they|he|she)(?:'re| are| is|'s)? (?:giving|give|gives|offering|offer|offers) me|offered|i'm getting|i am getting", re.I)
CAR_KINDS = (("suv", "SUV"), ("kombi", "STATION_WAGON"), ("estate", "STATION_WAGON"), ("cabrio", "CONVERTIBLE"), ("convertible", "CONVERTIBLE"),
             ("coup", "COUPE"), ("van", "VAN"), ("bus", "VAN"), ("limousine", "SEDAN"), ("sedan", "SEDAN"))
CAR_FILLER = {"den", "dem", "der", "die", "das", "ein", "eine", "einen", "einem", "statt", "auto", "wagen", "und", "oder", "mit", "für", "fuer", "euro", "eur",
              "aufpreis", "pro", "tag", "am", "schalter", "mir", "geben", "gibt", "bieten", "bietet", "darf", "ich", "es", "ist", "nicht", "da", "an", "upgrade",
              "diesel", "benziner", "benzin", "verbrenner", "automatik", "elektro", "elektrisch", "suv", "kombi", "van", "bus", "cabrio", "limousine", "neuen", "anderen",
              # englisch
              "the", "a", "an", "instead", "of", "car", "and", "or", "with", "for", "per", "day", "at", "counter", "desk", "me", "they", "they're", "re",
              "give", "giving", "offer", "offering", "offered", "can", "may", "it", "is", "not", "surcharge", "extra", "petrol", "gasoline", "automatic",
              "electric", "estate", "convertible", "sedan", "new", "other", "getting", "are", "my", "booked", "i'm", "am", "should", "take", "this", "that"}
_lowfirst = lambda s: s[:1].lower() + s[1:] if s[1:2].islower() else s  # noqa: E731  ("Über dem Budget" ja, "SUVs sind" nein)


def _counter_find(c: dict, car: str) -> tuple[dict | None, bool, bool]:
    """Das am Schalter genannte Auto in den echten Angeboten von SIXT: (Angebot, geraten, im Zeitraum der Buchung).
    Erst nach dem Namen: im Zeitraum der Buchung, dann in den Angeboten derselben Station für andere Tage, dann an anderen Stationen
    (Sitze, Koffer, Antrieb und Getriebe gelten unabhängig vom Tag). Sonst nach der Art (SUV, Kombi, elektrisch): das günstigste dieser Art, als Beispiel gekennzeichnet."""
    b = c["booking"]
    cur = b["offer"]
    # Was nach "statt" steht, ist das gebuchte Auto ("einen Kona statt dem Octavia"): es zählt nicht als Name des angebotenen
    # englisch genauso: "a Kona instead of the Octavia"
    raw = re.sub(r"(?i:\b(?:statt|instead of)\s+(?:(?:dem|den|der|des|einem|einen|meinem|meinen|the|my|a|an)\s+)?(?:gebuchten\s+|booked\s+)?)(?:[A-ZÄÖÜ0-9][\wäöüß\-]*\s*){1,3}", " ", car or "")
    t = raw.lower().replace("volkswagen", "vw")
    # klein geschrieben: der Teil vor "statt", und steht "statt" vorn, fällt das Wort danach weg
    t = (re.split(r"\b(?:statt|instead of)\b", t, maxsplit=1)[0].strip()
         or re.sub(r"\b(?:statt|instead of)\s+(?:(?:dem|den|der|des|einem|einen|meinem|meinen|the|my|a|an)\s+)?(?:gebuchten\s+|booked\s+)?[a-zäöüß0-9\-]+", " ", t))
    other = lambda o: o["title"] != cur["title"]  # noqa: E731
    here = [o for o in (_safe(lambda: offers_for(b, full=True)) or offers_for(b)) if other(o)]
    cached = sorted(_offers.items(), key=lambda kv: not kv[0].startswith(b["station"]["id"] + "|"))  # dieselbe Station zuerst
    elsewhere = [o for _, (_, lst) in cached for o in lst if other(o)]
    own = set(re.findall(r"[a-zäöüß0-9]+", cur["title"].lower()))
    words = [w for w in re.findall(r"[a-zäöüß0-9]+", t) if len(w) >= 2 and w not in CAR_FILLER and w not in own]

    def score(o: dict) -> int:
        title = o["title"].lower()
        return sum(1 for w in words if re.search(rf"\b{re.escape(w)}\b", title))

    for pool, slot in ((here, True), (elsewhere, False)):
        best = max((score(o) for o in pool), default=0)
        if best:
            hits = [o for o in pool if score(o) == best]
            named = [o for o in hits if all(w in words for w in re.findall(r"[a-zäöüß0-9]+", o["title"].lower()))]  # ganz genannt: "BMW 520", nicht "BMW 520 Touring"
            hits = named or hits
            return hits[0], len({o["title"] for o in hits}) > 1, slot
    group = next((g for k, g in CAR_KINDS if k in t), "")
    electric = True if re.search(r"elektr|e-?auto|stromer|electric|\bev\b", t) else False if re.search(r"diesel|benzin|verbrenner|petrol|gasoline|combustion", t) else None
    if group or electric is not None:
        for pool, slot in ((here, True), (elsewhere, False)):
            hits = [o for o in pool if (not group or group in o["group"]) and (electric is None or o["electric"] == electric)]
            if hits:
                return hits[0], True, slot
    return None, False, True


def tool_counter(c: dict, car: str, per_day=None, total=None, reason: str = "") -> tuple[str, list]:
    """Schalter-Check: vergleicht das gebuchte Auto mit dem am Schalter angebotenen und fällt das Urteil aus Code-Regeln. Ändert nichts an der Buchung."""
    b = c["booking"]
    cur = b.get("offer")
    if not cur:
        return "For that I need a car in the booking first.", []
    num = lambda x: max(0.0, float(x)) if isinstance(x, (int, float)) and not isinstance(x, bool) else 0.0  # noqa: E731
    days = b["days"]
    up_day = round(num(per_day) or num(total) / days, 2)  # Aufpreis pro Tag
    up = round(up_day * days, 2)
    new_day = round(cur["price_day"] + up_day, 2)  # ohne genannten Aufpreis gilt der reservierte Preis
    st, limit, want = b["station"]["title"], G.get("max_price_per_day"), _wants(c)
    need_seats, need_bags = max(want["seats"], 1), want["bags"]
    booked = c["status"] in ("pending", "approved")
    nr = (c.get("approval") or {}).get("reservation") if booked else None
    off, guess, slot = _counter_find(c, car)
    if not off:
        chk = trips.check({**cur, "price_day": new_day}, G)
        money = "" if not up_day else (f" With a {eur(up_day)} surcharge the daily price would be {eur(new_day)}: "
                                        + ("that fits the company rules." if chk["compliant"] else f"{_lowfirst(chk['reason'])}."))
        needs = (f"at least {need_seats} {'seat' if need_seats == 1 else 'seats'}" + (f" and {need_bags} bags" if need_bags else "")
                 + (" and automatic" if want["automatic"] else ""))
        name = f"\"{car.strip()}\"" if 0 < len(car.strip()) <= 30 else "The offered car"
        return (f"I can't find {name} in the SIXT offers, so I can't check seats and bags. "
                f"Ask at the counter: you need {needs}.{money} If in doubt, stay with the **{cur['title']}**."), []
    _step(f"Checked the {off['title']} against the {cur['title']}")
    chk = trips.check({**off, "price_day": new_day}, G)  # Firmenregel: Budget mit Aufpreis, E-Auto, ausgeschlossene Fahrzeuggruppen
    seats, bags = off.get("passengers") or 0, off.get("bags") or 0
    had_seats, had_bags = cur.get("passengers") or 0, cur.get("bags") or 0
    over_total = chk["compliant"] and bool(limit) and (b["price_total"] + up) / days > limit + 0.005
    no: list[tuple[str, str]] = []  # (Grund fürs Urteil, Grund für den Satz am Schalter)
    if seats < need_seats:
        n = need_seats - seats
        no.append((f"{n} {'seat' if n == 1 else 'seats'} short", f"it only has {seats} seats, I need {need_seats}"))
    if bags < need_bags:
        no.append((f"{need_bags - bags} {'bag' if need_bags - bags == 1 else 'bags'} short", f"it only fits {bags} bags, I need room for {need_bags}"))
    if want["automatic"] and not off.get("automatic"):
        no.append(("not automatic", "I only drive automatic"))
    if not chk["compliant"]:
        over = bool(limit) and new_day > limit
        no.append((_lowfirst(chk["reason"]), f"{eur(new_day)} per day is over my company's budget of €{limit:g}" if over else _lowfirst(chk["reason"])))
    elif over_total:
        no.append(("over budget with the surcharge", f"with protection and extras that's over my company's budget of €{limit:g} per day"))
    if bool(off["electric"]) != bool(cur["electric"]):
        if off["electric"]:
            far = bool(c.get("oneway_km")) and not _ev_ok(off, c)
            no.append(("electric instead of combustion", "I booked a combustion car" + (", and my route doesn't work electric without charging" if far else "")))
        else:
            no.append(("combustion instead of electric", "I booked an electric car"))
    if c["status"] == "approved" and chk["compliant"] and not over_total and up > TOLERANCE:
        no.append((f"surcharge over your leeway of €{TOLERANCE:.0f}", f"{EMP['approver']} has to approve a {eur(up)} surcharge first"))
    ok = not no
    if ok:
        smaller = seats < had_seats or bags < had_bags
        bigger = not smaller and (seats > had_seats or bags > had_bags)
        size = "smaller, but enough for you" if smaller else "more space" if bigger else "same class" if off["acriss"][:1] == cur["acriss"][:1] else "same amount of space"
        verdict = f"Fits: {size}, {'within budget' if limit else 'no surcharge' if not up_day else 'fits the company rules'}"
        say = (f"Fine, I'll take the {off['title']} "
               + (f"for a {eur(up_day)} surcharge per day, so {eur(new_day)} per day." if up_day else f"with no surcharge, at the reserved price of {eur(cur['price_day'])} per day.")
               + " Please note the swap in the rental agreement.")
        text = f"**{verdict}.** You can take the **{off['title']}**. Below are the comparison and a sentence for the counter."
    else:
        verdict = "Don't take it: " + ", ".join(x[0] for x in no[:2])
        say = ((f"Thanks, I'll stick with my reservation{' ' + nr if nr else ''}: {cur['title']}. " if booked else f"Thanks, I'll stick with the {cur['title']}. ")
               + f"The {off['title']} doesn't work for me: {' and '.join(x[1] for x in no[:2])}.")
        text = f"**{verdict}.** Stay with the **{cur['title']}**. Below are the comparison and a sentence for the counter."
    notes = []
    if guess:
        notes.append(f"I don't know exactly which car is meant: I compared with the cheapest matching one at the station, the {off['title']}.")
    diff = round(off["price_day"] - cur["price_day"], 2)  # Unterschied der regulären Tagespreise von SIXT heute
    if not slot:  # Preise eines anderen Tages sagen nichts über heute: nur Sitze, Koffer, Antrieb und Getriebe zählen
        notes.append(f"The {off['title']} isn't in the offers at {st} for your dates. Seats, bags, drive and transmission come from SIXT offers for another day.")
    elif not up_day and diff <= -1:
        notes.append(f"The {off['title']} normally costs {eur(off['price_day'])} per day for your dates, {eur(-diff)} less than your car. If you take it, ask for the lower price.")
    elif up_day > max(diff, 0) + 1:
        notes.append(f"Normally the {off['title']} costs " + (f"only {eur(diff)} more per day than your car" if diff > 0 else "no more than your car")
                     + f" for your dates. A {eur(up_day)} surcharge per day is negotiable.")
    flag = lambda a, z: "worse" if z < a else "better" if z > a else ""  # noqa: E731
    drive = lambda o: "Electric" if o["electric"] else "Combustion"  # noqa: E731
    rows = [
        {"label": "Seats", "booked": str(had_seats or "?"), "offered": str(seats or "?"), "flag": flag(had_seats, seats), "hint": f"you need {need_seats}" if seats < need_seats else ""},
        {"label": "Bags", "booked": str(had_bags or "?"), "offered": str(bags or "?"), "flag": flag(had_bags, bags), "hint": f"you need {need_bags}" if bags < need_bags else ""},
        {"label": "Drive", "booked": drive(cur), "offered": drive(off), "flag": "worse" if off["electric"] != cur["electric"] else "", "hint": ""},
        {"label": "Transmission", "booked": cur.get("transmission") or "?", "offered": off.get("transmission") or "?",
         "flag": "worse" if cur.get("automatic") and not off.get("automatic") else "better" if off.get("automatic") and not cur.get("automatic") else "", "hint": ""},
        {"label": "Per day", "booked": eur(cur["price_day"]), "offered": eur(new_day), "flag": "worse" if up_day else "",
         "hint": f"with {eur(up_day)} surcharge" if up_day else "no surcharge mentioned"},
        {"label": "Company rule", "booked": b["check"]["reason"], "offered": "With protection and extras over the budget" if over_total else chk["reason"],
         "flag": "" if chk["compliant"] and not over_total else "worse", "hint": ""},
    ]
    reopen = booked and (c["status"] == "pending" or not chk["compliant"] or over_total or up > TOLERANCE)  # dann braucht der Tausch eine neue Freigabe
    w = {"type": "compare", "ok": ok, "verdict": verdict, "say": say, "notes": notes, "station": st, "guess": guess, "in_slot": slot,
         "booked_label": "Booked" if booked else "Selected",
         "booked": {"title": cur["title"], "image": cur.get("image"), "sub": f"Reservation {nr}" if nr else ""},
         "offered": {"title": off["title"], "image": off.get("image"), "sub": "Example of this type" if guess else ""},
         "rows": rows,
         "keep": {"label": "Stay with the booked car" if booked else f"Stay with the {cur['title']}", "action": {"type": "counter_keep"}},
         "take": {"label": ("Take the offer" if ok else "Take it anyway") + (", with new approval" if reopen else ""),
                  "action": {"type": "counter_take", "offer_id": off["id"], "title": off["title"], "surcharge_day": up_day, "verdict": verdict,
                             "reason": " ".join(str(reason or "").split())[:140]}}}
    return text, [w]


def _act_counter_keep(c: dict, action: dict) -> tuple[str, list]:
    c.pop("_chips", None)  # Antwortvorschläge des Modells aus dem Zug davor gelten nicht für diese Antwort
    cur = c["booking"].get("offer") or {}
    nr = (c.get("approval") or {}).get("reservation")
    return f"Good, you stay with the **{cur.get('title')}**" + (f", reservation {nr}" if nr else "") + ". Nothing changes in the booking.", []


def _act_counter_take(c: dict, action: dict) -> tuple[str, list]:
    """'Trotzdem nehmen': der Tausch am Schalter steht in der Buchung, zum reservierten Preis plus Aufpreis. Die Abweichung geht mit Grund an den Chef:
    im Spielraum als Änderung ohne neue Freigabe (Regel wie in _reply, die Reservierung bleibt, den Wagen tauscht der Schalter), sonst als Notiz in der neuen Anfrage."""
    c.pop("_chips", None)  # Antwortvorschläge des Modells aus dem Zug davor gelten nicht für diese Antwort
    b = c["booking"]
    cur = b.get("offer")
    oid = action.get("offer_id")
    pool = (_safe(lambda: offers_for(b, full=True)) or []) + (_safe(lambda: offers_for(b)) or [])
    off = next((x for x in pool if x["id"] == oid), None)  # im Zeitraum der Buchung bei SIXT buchbar
    seen = off or next((x for _, lst in list(_offers.values()) for x in lst if x["id"] == oid), None)  # sonst nur aus Angeboten für einen anderen Tag bekannt
    name = (seen or {}).get("title") or " ".join(str(action.get("title") or "").split())[:60]
    if not cur or not name or name == cur["title"]:
        return "I can't find that offer any more. Tell me again which car you're being offered.", []
    try:
        up_day = max(0.0, float(action.get("surcharge_day") or 0))
    except (TypeError, ValueError):
        up_day = 0.0
    price = f", {eur(up_day)} surcharge per day" if up_day else ", no surcharge"
    why = " ".join(str(action.get("reason") or "").split())[:140]
    verdict = " ".join(str(action.get("verdict") or "").split())[:140]
    note = f"Swapped at the counter: {name} instead of {cur['title']}{price}" + (f". Reason: {why}" if why else "") + (f". Orca's verdict: {verdict}" if verdict else "")
    before = _snap(b)
    base = {"price_day": round(cur["price_day"] + up_day, 2), "price_total": round(cur["price_total"] + up_day * b["days"], 2), "counter": name}  # reservierter Preis plus Aufpreis
    if off and c["status"] not in ("pending", "approved"):
        swap = {**off, **base}  # noch nichts gebucht: das Angebot wechselt ganz
    else:
        # Gebucht (oder das Auto ist im Zeitraum nicht buchbar): Reservierung, Kilometer und Schutz bleiben die des gebuchten Angebots,
        # gezeigt und geprüft wird das Auto, das sie am Schalter nimmt.
        look = {k: seen[k] for k in ("title", "subtitle", "image", "image_large", "electric", "passengers", "bags", "transmission", "automatic", "group", "acriss")
                if k in seen} if seen else {"title": name}
        swap = {**cur, **look, **base}
    swap.update(trips.check(swap, G))  # Firmenregel für das Auto, das sie nimmt, zum Preis mit Aufpreis
    b["offer"] = swap
    _finish(c)
    a = c.get("approval") or {}
    delta = round(b["price_total"] - (a.get("total") or b["price_total"]), 2)
    if c["status"] == "approved" and b["check"]["compliant"] and delta <= TOLERANCE:  # dieselbe Regel wie der Spielraum in _reply
        text = f"Noted: **{name}** instead of the {cur['title']}{price}. Reservation {a.get('reservation')} stays, the counter swaps the car."
        after = _snap(b)
        if any(after[k] != before[k] for k in after if k != "note"):
            c["_counter"] = note  # _reply trägt die Änderung im Spielraum ein und informiert den Chef
            return text, []
        # nichts an Preis oder Auto in den Daten geändert: _reply sieht keine Änderung, die Abweichung steht trotzdem für den Chef fest
        c.setdefault("adjustments", []).append({"at": time.time(), "text": note, "delta": 0.0})
        return f"{text} That's within your leeway of €{TOLERANCE:.0f} (no extra cost), {EMP['approver']} is informed and doesn't need to do anything.", []
    c["note"] = b["note"] = (f"{c['note']} " if c.get("note") else "") + note
    _finish(c)  # die Notiz steht: eine Begründung wird nicht noch einmal gefragt
    return f"The **{name}** is now in the booking, {eur(b['price_total'])} in total. The change is in the request as a note for {EMP['approver']}.", []


def _counter_said(c: dict, text: str) -> tuple | None:
    """Einfache Erkennung im Regel-Agenten: 'die geben mir einen Kona statt dem Octavia', 'Diesel-SUV für 15 Euro Aufpreis, darf ich das?'."""
    t = text.lower()
    if not (COUNTER_SAID.search(t) or (re.search(r"\b(?:statt|instead of)\b", t) and c["status"] in ("pending", "approved"))) or not c["booking"].get("offer"):
        return None
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:€|euros?|eur)(?!\w)|€\s*(\d+(?:[.,]\d+)?)", t)
    amount = float((m.group(1) or m.group(2)).replace(",", ".")) if m else None
    whole = bool(m and re.search(r"insgesamt|gesamt|einmalig|für die ganze|in total|total|one-off|for the whole", t))
    if not amount and not _counter_find(c, text)[0]:
        return None  # weder Auto noch Aufpreis erkannt: der Regel-Agent macht weiter wie bisher
    return tool_counter(c, text, None if whole else amount, amount if whole else None)


TOOLS.append(
    {"name": "counter_check", "description": "Counter check: at the SIXT counter she is offered a different car than the booked one or an upgrade with a surcharge "
     "('they're giving me a Kona instead of the Octavia', 'diesel SUV for a 15 euro surcharge, can I take it?'). The code compares booked against offered "
     "(seats, bags, drive, transmission, price, company rule) and gives the verdict. Call it right away, without asking, and don't guess yourself: "
     "take the verdict from the result in one short sentence. Changes nothing in the booking, she decides afterwards with the buttons under the comparison. "
     "Don't pick another car yourself afterwards.",
     "parameters": {"type": "object", "properties": {
         "car": {"type": "string", "description": "The offered car as she calls it: model ('Hyundai Kona') or type ('diesel SUV', 'estate', 'electric car')"},
         "surcharge_per_day": {"type": "number", "description": "Surcharge per day in euros, if mentioned"},
         "surcharge_total": {"type": "number", "description": "Surcharge for the whole rental in euros, if she puts it that way"},
         "reason": {"type": "string", "description": "Only if she herself says why the car should be swapped: her words, add nothing. Otherwise leave out."}},
         "required": ["car"]}})


def _own_words(c: dict, reason: str) -> str:
    """Der Grund für den Chef zählt nur, wenn er aus ihrer letzten Nachricht stammt: ein vom Modell ergänzter Grund fällt weg."""
    said = next((m["text"].lower() for m in reversed(c["messages"]) if m["role"] == "user"), "")
    words = re.findall(r"[a-zäöüß]{5,}", reason.lower())
    return reason if words and any(w in said for w in words) else ""


MORE_TOOLS["counter_check"] = lambda c, a: tool_counter(c, str(a.get("car") or ""), a.get("surcharge_per_day"), a.get("surcharge_total"), _own_words(c, str(a.get("reason") or "")))
MORE_ACTS["counter_keep"] = _act_counter_keep
MORE_ACTS["counter_take"] = _act_counter_take
STEP_LABELS["counter_check"] = "Checking the counter offer against your booking"


# ---------- LLM-first: das Modell denkt beim Vorschlag mit und schreibt, was Orca von sich aus sagt ----------
# Drei Wege neben dem Chat, jeder mit Zeitlimit und der Code-Vorlage als Rückfall (ohne Schlüssel und mit MOCK_LLM=1 läuft nichts davon):
# 1. Eröffnung (_think_intro): Nach _build schaut das Modell einmal auf Termin, Vorlieben, Regeln und Vorschlag, darf ihn mit
#    den Tools anpassen und schreibt die erste Nachricht. Das Ergebnis liegt in .llm_cache.json: ein Neustart kostet keinen Aufruf.
# 2. Antworten auf Klicks und proaktive Meldungen (_voice): Der Code führt aus und liefert sofort, das Modell formuliert den Text
#    danach (Streaming über activity().voices). Die Fakten kommen aus der Vorlage des Codes, _grounded prüft Beträge und Uhrzeiten.
# 3. Zwei Tools für Freitext: trip_details (Mitfahrende, Gepäck, Projekt) und ask_open_question (Antwortknöpfe des Codes).
# Ob eine Buchung zu den Firmenregeln passt, entscheidet weiter nur trips.check.

import hashlib  # noqa: E402

_minds = ThreadPoolExecutor(max_workers=12)  # Modellaufrufe im Hintergrund, parallel über die Fahrten (dazu das Vorladen der Angebotslisten, _warm)
MIND_VERSION = "6"  # hochzählen, wenn sich die Aufgaben unten ändern: alte Cache-Einträge gelten dann nicht mehr
INTRO_LIMIT = float(os.environ.get("ORCA_INTRO_LIMIT", "15"))  # Sekunden je Vorschlag, danach gilt die Vorlage
VOICE_LIMIT = float(os.environ.get("ORCA_VOICE_LIMIT", "6"))   # Sekunden je Antworttext, danach gilt die Vorlage
VOICE_FIRST = 3.0  # kommt bis dahin kein erstes Wort, gilt die Vorlage: niemand wartet auf einen Satz
LLM_CACHE = Path(__file__).with_name(".llm_cache.json")
_cache_lock = threading.Lock()
_cache_mem: dict = {}
_cache_read = False
STATS = {"eroeffnung_modell": 0, "eroeffnung_cache": 0, "eroeffnung_vorlage": 0, "text_modell": 0, "text_vorlage": 0}  # Zähler seit dem Start, für GET /api/llm
UI_TOOLS = ("quick_replies", "ask_open_question")  # setzen nur Antwortknöpfe, das Modell erfährt daraus nichts Neues
INTRO_TOOLS = ("trip_details", "find_cars", "select_car", "change_trip", "set_mileage", *UI_TOOLS)
VOICED = {"select_offer", "set_times", "set_station", "set_return", "set_protection", "set_mileage", "set_extra", "answer", "apply_replan"}


_mind_trouble = {"fails": 0, "until": 0.0}  # Sicherung für die Hintergrundläufe: nach drei Fehlern in Folge eine Minute nur Vorlagen


def _mind_on() -> bool:
    return bool(_claude) and time.time() > max(_pause["claude_until"], _mind_trouble["until"])


_full_jobs: dict = {}  # Schlüssel der Angebotsanfrage auf den laufenden Abruf der ganzen Liste


def _warm(b: dict):
    """Startet den Abruf aller Angebote für Station und Zeitraum im Hintergrund (wie _prefetch), merkt sich aber den Auftrag, damit man darauf warten kann."""
    key = _okey(b)
    job = _full_jobs.get(key)
    if job is None or (job.done() and not _offers.get(key + "|full")):
        snap = {"station": b["station"], "return_station": b.get("return_station"), "pickup": b["pickup"], "return": b["return"]}
        _full_jobs[key] = _minds.submit(lambda: _safe(lambda: offers_for(snap, full=True)))


def _warm_wait(b: dict, limit: float = 12.0):
    job = _full_jobs.get(_okey(b))
    if job is not None:
        _safe(lambda: job.result(timeout=limit))


def _mind_failed(err: Exception):
    """Schlüssel abgelehnt oder Limit erreicht: dieselbe Pause wie im Chat, damit nicht jeder Hintergrundlauf erneut anklopft.
    Jeder andere Fehler zählt: nach drei in Folge (Netz weg, Modell nicht erreichbar) gelten eine Minute lang sofort die Vorlagen."""
    code = getattr(err, "status_code", 0)
    limit = "usage limits" in str(err)
    if code in (401, 403, 429) or limit:
        _pause["claude_until"] = time.time() + (600 if code in (401, 403) or limit else 30)
    _mind_trouble["fails"] += 1
    if _mind_trouble["fails"] >= 3:
        _mind_trouble.update(fails=0, until=time.time() + 60)


def _cache_get(key: str) -> dict | None:
    global _cache_read
    with _cache_lock:
        if not _cache_read:
            _cache_read = True
            try:
                _cache_mem.update(json.loads(LLM_CACHE.read_text()))
            except (OSError, ValueError):
                pass
        return _cache_mem.get(key)


def _cache_put(key: str, value: dict):
    _cache_get(key)  # Datei einmal lesen, bevor sie überschrieben wird
    with _cache_lock:
        _cache_mem[key] = {**value, "at": time.time()}
        for old in sorted(_cache_mem, key=lambda k: _cache_mem[k].get("at", 0))[:-400]:
            _cache_mem.pop(old)
        try:  # erst daneben schreiben, dann tauschen: ein Neustart mitten im Schreiben hinterlässt keine halbe Datei
            tmp = LLM_CACHE.with_suffix(".tmp")
            tmp.write_text(json.dumps(_cache_mem, ensure_ascii=False))
            tmp.replace(LLM_CACHE)
        except OSError:
            pass


def _figures(s: str) -> set[float]:
    """Alle Zahlen eines Textes, deutsch (1.234,50), englisch (1,234.50) und wie Python sie schreibt (142.5)."""
    out = set()
    for raw in re.findall(r"\d[\d.,]*\d|\d", s):
        for form in (raw.replace(",", ""), raw.replace(".", "").replace(",", ".")):
            try:
                out.add(float(form))
            except ValueError:
                pass
    return out


def _clocks(s: str) -> set[str]:
    return {f"{int(h):02d}:{m}" for h, m in re.findall(r"(?<![\d:])(\d{1,2}):(\d{2})(?![\d:])", s)}


def _grounded(text: str, facts: str) -> bool:
    """Das Modell erfindet nichts: jeder Eurobetrag und jede Uhrzeit in seinem Text muss in den Fakten des Codes stehen
    (Stand der Buchung, Vorlage, Tool-Ergebnisse). Glatte Beträge dürfen gerundet sein. Sonst gilt die Vorlage."""
    have = _figures(facts)
    amounts = re.findall(r"(\d[\d.,]*\d|\d)\s*(?:€|Euros?\b|EUR\b)", text, re.I) + re.findall(r"€\s*(\d[\d.,]*\d|\d)", text)  # "57,99 €" und "€57.99"
    for raw in amounts:
        if not any(abs(v - f) < 0.006 or (v.is_integer() and abs(v - f) <= 0.5) for v in _figures(raw) for f in have):
            return False
    # Wochentage rechnet das Modell nicht selbst aus: genannt werden dürfen nur die Tage, die als Datum in den Fakten stehen
    days = {d.weekday() for d in (_safe(lambda x=x: datetime.fromisoformat(x)) for x in re.findall(r"\d{4}-\d{2}-\d{2}", facts)) if d}
    days |= {i for i, ab in enumerate(DAYS) if re.search(rf"\b{ab}, \d", facts)}  # so schreibt _day den Wochentag in die Vorlagen
    said = {i for names in (WEEKDAYS, WEEKDAYS_EN) for i, w in enumerate(names) if re.search(rf"\b{w}s?\b", text.lower())}
    return _clocks(text) <= _clocks(facts) and said <= days


def _tidy(text: str) -> str:
    """Hausregeln für Modelltext: keine langen Gedankenstriche, keine Pfeile."""
    text = re.sub(r"\s*[\u2014\u2013]\s*", ", ", text or "")
    return re.sub(r"[ \t]{2,}", " ", re.sub(r"\s*(?:\u2192|->|=>)\s*", " ", text)).strip()


def _state(c: dict) -> str:
    return _system(c).split("\n\nCompany rules:", 1)[1]


def _mind(c: dict, msgs: list, allowed: tuple = (), rounds: int = 3, limit: float = 10.0, live=None, first: float = 0, think: bool = True) -> tuple[str, list, str]:
    """Begrenzter Modelllauf neben dem Chat: derselbe Systemblock und dieselbe Tool-Liste wie im Chat (ein gemeinsamer Prompt-Cache),
    ausgeführt werden aber nur die Tools aus allowed. live(text) bekommt den wachsenden Text. Liefert (Text, Tool-Aufrufe, Tool-Ergebnisse).
    Wirft bei Zeitlimit, Fehler oder Ablehnung: der Aufrufer nimmt dann die Vorlage des Codes."""
    tools = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in TOOLS]
    t0, ops, seen, text, nudged = time.time(), [], [], "", False
    for _ in range(rounds + 1):
        left = limit - (time.time() - t0)
        if left < 1.5:
            break
        rules_part, state_part = _system(c).split("\n\nCompany rules:", 1)
        args = dict(model=CLAUDE_MODEL, max_tokens=3000, tools=tools, messages=msgs, output_config={"effort": CLAUDE_EFFORT},
                    system=[{"type": "text", "text": rules_part, "cache_control": {"type": "ephemeral"}},
                            {"type": "text", "text": "Company rules:" + state_part}])
        if not allowed:
            args["tool_choice"] = {"type": "none"}  # nur formulieren: ändert den Cache von Tools und Systemblock nicht
        if not think:
            args["thinking"] = {"type": "disabled"}  # ein Satz zum Umformulieren braucht kein Nachdenken: das erste Wort kommt früher
        part = ""
        with _claude.with_options(timeout=left, max_retries=0).messages.stream(**args) as stream:
            for ev in stream:
                if time.time() - t0 > limit or (first and not part and not text and time.time() - t0 > first):
                    raise TimeoutError("model time limit exceeded")
                if ev.type == "text":
                    part += ev.text
                    if live:
                        live(_join(text, part))
            r = stream.get_final_message()
        if r.stop_reason == "refusal":
            raise RuntimeError("model refused")
        _mind_trouble["fails"] = 0  # das Modell antwortet
        said = "".join(blk.text for blk in r.content if blk.type == "text").strip()
        text = _join(text, said)
        calls = [blk for blk in r.content if blk.type == "tool_use"]
        if r.stop_reason != "tool_use" or not calls:
            if text or nudged or not ops:
                return text, ops, " ".join(seen)
            nudged = True  # Tools gelaufen, aber kein Satz dazu: einmal nachfassen, wie im Chat
            msgs = msgs + [{"role": "assistant", "content": r.content or "(done)"}, {"role": "user", "content": "(Now write your message to the traveller, in English.)"}]
            continue
        results = []
        if any(blk.name in ("find_cars", "select_car") for blk in calls):
            _warm_wait(c["booking"], max(1.0, limit - (time.time() - t0) - 3))  # die ganze Angebotsliste lädt seit _build: kurz darauf warten statt doppelt holen
        for blk in calls:
            a = blk.input if isinstance(blk.input, dict) else {}
            if blk.name not in allowed:
                results.append({"type": "tool_result", "tool_use_id": blk.id, "is_error": True, "content": "This tool isn't available here."})
                continue
            with LOCK:
                saved = _save(c)
                try:
                    res, _ = _run_tool(c, blk.name, a)
                    ops.append([blk.name, a])
                    seen.append(res or "")
                    results.append({"type": "tool_result", "tool_use_id": blk.id, "content": res or "ok"})
                except Exception as err:  # auch falsche Argumenttypen vom Modell
                    results.append({"type": "tool_result", "tool_use_id": blk.id, "is_error": True, "content": _restore(c, saved, err)})
        if said and all(blk.name in UI_TOOLS for blk in calls):
            return text, ops, " ".join(seen)  # Text steht, dazu kamen nur Antwortknöpfe: keine weitere Runde
        msgs = msgs + [{"role": "assistant", "content": r.content}, {"role": "user", "content": results}]
    raise TimeoutError("model time limit exceeded")


# ----- 1. Eröffnung: das Modell schaut auf Termin und Vorschlag -----

def _event_brief(c: dict) -> str:
    e = c["event"]
    last = (_dt(e["end"][:10] + "T00:00") - timedelta(days=1)) if e.get("all_day") else None  # ganztägig: das Ende im Kalender ist der Tag danach
    when = (f"all day, {_day(_dt(e['start'][:10] + 'T00:00'))}" + (f" up to and including {_day(last)}" if last and f"{last:%Y-%m-%d}" > e["start"][:10] else "")
            if e.get("all_day") else f"{_when(e['start'])} to {_dt(e['end']):%H:%M}")
    lines = [f"Title: {e['title']}", f"Time: {when}", f"Location: {e.get('location') or 'unknown'}",
             f"Attendees per calendar: {e.get('attendees') or 'not given'} (these are invitees, not automatically passengers)"]
    if e.get("description"):
        lines.append(f"Description: {' '.join(str(e['description']).split())[:600]}")
    day = [f"{x['title']} ({'all day' if len(x['start']) <= 10 else x['start'][11:16]}{', ' + x['location'] if x.get('location') else ''})" for x in c.get("day") or []]
    lines.append("Other events on the same day: " + ("; ".join(day) if day else "none"))
    w, b = c.get("wish") or {}, c.get("booking") or {}
    if w.get("done"):
        lines.append(f"Explicit wish of the traveller: {_wish_text(c)}. The code has already chosen the {(b.get('offer') or {}).get('title')} for it: leave this car. "
                     + ("It fits the company rules." if b["check"]["compliant"] else
                        f"The code's rule check says: {b['check']['reason']}. Say that in half a sentence and that {EMP['approver']} then decides, "
                        "and make your one question the one about the reason (ask_open_question with key reason)."))
    elif w.get("done") is False and _wish_text(c):
        lines.append(f"Explicit wish of the traveller: {_wish_text(c)}. There's no offer for it at this station: say so honestly in half a sentence. "
                     "As your one question you may offer to show the sportiest or most similar cars at this station (quick_replies).")
    return "\n".join(lines)


def _mark(b: dict) -> list:
    return [(b.get("offer") or {}).get("title"), b["pickup"], b["return"], round(b.get("price_total") or 0, 2)]


def _think_intro(c: dict) -> dict | None:
    """Das Modell schaut einmal auf Termin, Vorlieben, Firmenregeln und den fertigen Vorschlag, darf ihn mit den Tools aus INTRO_TOOLS anpassen
    und schreibt die Eröffnungsnachricht. Liefert {text, chips} für _intro oder None, dann gilt die Vorlage.
    Der Code behält das letzte Wort: Beträge und Uhrzeiten müssen in den Fakten stehen (_grounded), und ein Vorschlag, der
    vorher zu den Firmenregeln gepasst hat, darf danach nicht dagegen verstoßen. Sonst wird alles zurückgestellt."""
    b = c["booking"]
    if not _mind_on() or not b.get("offer"):
        return None
    with LOCK:
        draft, state, saved, was_ok = _intro(c)["text"], _state(c), _save(c), b["check"]["compliant"]
        c.pop("_chips", None)
    user = ("(New calendar event detected. The code has built the suggestion for it that is in the state below. Take one look at event and suggestion "
            "and write the opening message to the traveller, in English.)\n"
            f"{_event_brief(c)}\n"
            f"The code's draft, all numbers in it are correct: {draft}\n\n"
            "First: does the suggestion fit exactly this event? If the event or its description mentions passengers, lots of luggage or equipment "
            "or the project, record that first with trip_details ('I'm driving alone' is people=1 too): the code then sizes the car accordingly, "
            "and the question about it goes away. For bulky equipment (trade fair booth, roll-up banner, counter, tool boxes) the bag count is no measure: "
            "then additionally pick an estate with find_cars (group STATION_WAGON, budget_only=true, select=true). "
            "If the event clearly needs more beyond that (very long distance, different car needed), you may adjust it: find_cars with budget_only=true and select=true for another car (for equipment group STATION_WAGON), "
            "set_mileage for the kilometres, change_trip for the times. Only within the company rules and the remembered preferences and only with a reason "
            "that is in the event. If in doubt, change nothing and ask instead. If you need several tools, call them together in one turn.\n"
            "Second the message, at most 30 words, in the short tone of the draft: car and total price, then the one point she needs to know for exactly "
            "this event (your reason for an adjustment, otherwise the most important thing from the draft), then at most one question. Pick the question "
            "whose answer changes the booking most. If it's under 'Open questions', ask it in your own words and call "
            "ask_open_question with its key in the same turn. If it's your own question, set quick_replies in the same turn. If nothing is open, ask no question.\n"
            "Invent nothing: amounts, times and kilometres only from the state, the draft or tool results. Write prices like '€57.99', times like '10:00', dates like 'Tue, 1 Dec'. "
            "The code detects problems with times and opening hours: only mention what is in the draft or under 'Open questions', and don't work out weekdays or times yourself. "
            "Don't list figures (seats, driving time, kilometres), unless exactly one of them is the reason or the problem. "
            "No filler like 'that fits your meeting', no greeting, no pointer to the book button. Don't talk about your check or "
            "your sources ('according to the description', 'according to the check', 'I'm not changing anything', 'the suggestion fits'): just say what applies and why.")
    # Schlüssel aus allem, was das Modell sieht (Termin, Vorschlag, Regeln, Vorlieben, Aufgabe): gleiche Eingaben nach einem Neustart kosten keinen
    # neuen Aufruf. Die Liste der buchbaren Extras bleibt draußen: SIXT Stage liefert sie bei jedem Entwurf in anderer Auswahl und Reihenfolge.
    seen_by_model = re.sub(r"\nExtras: \[.*?\]\.\n", "\n", _system(c), flags=re.S)
    key = hashlib.sha256(json.dumps([MIND_VERSION, CLAUDE_MODEL, CLAUDE_EFFORT, seen_by_model, user], ensure_ascii=False).encode()).hexdigest()[:32]

    def undo():
        with LOCK:
            c["booking"].update(saved)
            c.pop("_chips", None)
            _finish(c)

    hit = _cache_get(key)
    if hit and not hit.get("text"):  # beim letzten Mal hat der Code den Modelltext verworfen: gleiche Eingaben, gleiche Vorlage, kein neuer Aufruf
        STATS["eroeffnung_cache"] += 1
        return None
    if hit:  # schon einmal gedacht (z. B. vor dem Neustart): dieselben Tool-Aufrufe noch einmal ausführen, kein Modellaufruf
        try:
            with LOCK:
                for name, a in hit.get("ops") or []:
                    _run_tool(c, name, a)
                if _mark(b) == hit.get("after") and (b["check"]["compliant"] or not was_ok):
                    STATS["eroeffnung_cache"] += 1
                    return {"text": hit["text"], "chips": c.pop("_chips", None), "cached": True}
        except Exception:
            pass
        undo()  # SIXT liefert inzwischen etwas anderes: neu denken
    began = time.time()
    try:
        text, ops, seen = _mind(c, [{"role": "user", "content": user}], INTRO_TOOLS, rounds=3, limit=INTRO_LIMIT)
        text = _tidy(text)
        with LOCK:
            facts = " ".join([state, draft, seen, _state(c), _intro(c)["text"]])
            why = ("no text" if not text else "too long" if len(text) > 700 else "amount, time or weekday not grounded" if not _grounded(text, facts)
                   else "no offer any more" if not b.get("offer") else "breaks the company rules" if was_ok and not b["check"]["compliant"]
                   else "wished car swapped" if (c.get("wish") or {}).get("done") and b["offer"]["title"] != saved["offer"]["title"] else "")
        if why:
            _cache_put(key, {"text": "", "why": why})  # verworfen ist auch ein Ergebnis: der Neustart fragt nicht noch einmal
    except Exception as err:  # Zeitlimit, Netz, Limit: nicht merken, beim nächsten Mal neu versuchen
        _mind_failed(err)
        why = type(err).__name__
    if why:
        print(f"[orca] Eröffnung {c['id']}: Vorlage statt Modell ({why})")  # nur der Grund, nie Inhalte oder Schlüssel
        STATS["eroeffnung_vorlage"] += 1
        undo()
        return None
    STATS["eroeffnung_modell"] += 1
    STATS["eroeffnung_sekunden"] = (STATS.get("eroeffnung_sekunden") or [])[-19:] + [round(time.time() - began, 1)]  # Dauer der letzten Modellläufe
    _cache_put(key, {"text": text, "ops": ops, "after": _mark(b)})
    return {"text": text, "chips": c.pop("_chips", None)}


def _open(c: dict):
    """Zweiter Teil von _build, wenn ein Modell da ist: erst denkt das Modell mit, dann steht die Fahrt offen. Läuft im Pool _minds,
    damit die Vorschläge der anderen Fahrten währenddessen weitergebaut werden."""
    try:
        c.setdefault("activity", []).append({"at": time.time(), "text": "Orca is looking at the event, rules and suggestion"})  # letzter Schritt im Live-Protokoll des Bauens
        said = _safe(lambda: _think_intro(c))
        with LOCK:
            try:
                m = _intro(c, said)
            except Exception:
                m = _intro(c)
            c["messages"].append(m)
            _soft_seen(c, m["chips"])
            c["status"] = "open"
        _prefetch(c["booking"])
    except Exception as err:
        with LOCK:
            c["status"], c["error"] = "error", _human_error(err)


# ----- 2. Antworten auf Klicks und proaktive Meldungen: der Code liefert sofort, das Modell formuliert danach -----

def _voice(c: dict, m: dict, why: str, label: str = "", more: str = ""):
    """Lässt das Modell den Text einer Nachricht schreiben, die der Code schon mit Widgets, Chips und Vorlagentext angehängt hat.
    Die Nachricht geht sofort raus (text leer, draft = Vorlage, writing = true), der Text wächst danach in activity().voices[id].
    Am Ende steht in text der Modelltext oder, bei Zeitlimit, Fehler oder erfundenen Zahlen, die Vorlage."""
    if not _mind_on() or not (m.get("text") or "").strip():
        return
    m["draft"], m["text"], m["writing"] = m["text"], "", True
    c.setdefault("voices", {})[m["id"]] = ""
    _minds.submit(_voice_run, c, m, why, label, more)


def _voice_run(c: dict, m: dict, why: str, label: str, more: str = ""):
    draft, text = m["draft"], ""
    try:
        with LOCK:
            state, chips = _state(c), m.get("chips") or []
            upto = next((i for i, x in enumerate(c["messages"]) if x is m), len(c["messages"]))
            msgs = [{"role": "assistant" if x["role"] == "agent" else "user", "content": x["text"] or x.get("draft") or ""}
                    for x in c["messages"][max(0, upto - 8):upto] if x["text"] or x.get("draft")]
        if not msgs or msgs[0]["role"] != "user":
            msgs.insert(0, {"role": "user", "content": f"(New calendar event detected: {c['event']['title']})"})
        if why == "click":
            task = (f"(She just tapped \"{label}\". The code has already carried it out, the booking on the right shows it. Result according to the code: \"{draft}\" {more}\n"
                    "Now write your reply to her in English, at most two short sentences: what changed and what follows from it for exactly this trip. "
                    "If the result ends with a question, exactly that question stays your last sentence, in your own words. If there's no question, don't ask one either "
                    "and don't offer anything new. "
                    "Amounts and times only from the result or the state, written like '€57.99' and '10:00', invent nothing, no tool.)")
        else:
            task = (f"(You're reaching out on your own, she didn't ask anything. Occasion: {why}. The code's notice with all facts: \"{draft}\"\n"
                    "Write this notice in your own words in English, at most three short sentences: first what happened, then what you've already done or suggest. "
                    "If the notice contains a question, it stays your last sentence. "
                    + (f"Under your notice are the reply buttons {', '.join(chr(34) + ch['label'] + chr(34) for ch in chips)}: you may end with the one question that fits them exactly. "
                       if chips else "Don't ask a question. ")
                    + "Amounts, times and names only from the notice, invent nothing, no tool.)")
        msgs.append({"role": "user", "content": task})
        said, _, _ = _mind(c, msgs, (), rounds=1, limit=VOICE_LIMIT, first=VOICE_FIRST, think=False, live=lambda t: c["voices"].__setitem__(m["id"], t) if m["id"] in c.get("voices", {}) else None)
        said = _tidy(said)
        # Der Code behält das letzte Wort: belegte Zahlen, und genau dann eine Frage, wenn auch die Vorlage eine stellt (an ihr hängen die Antwortknöpfe)
        bad = ("no text" if not said else "too long" if len(said) > max(420, 2 * len(draft)) else "amount, time or weekday not grounded" if not _grounded(said, " ".join([draft, more, state]))
               else "question dropped" if "?" in draft and "?" not in said
               else "question invented" if "?" in said and "?" not in draft and (why == "click" or not chips) else "")
        if bad:
            print(f"[orca] Antworttext {c['id']}: Vorlage statt Modell ({bad})")  # nur der Grund, nie Inhalte oder Schlüssel
        else:
            text = said
    except Exception as err:
        print(f"[orca] Antworttext {c['id']}: Vorlage statt Modell ({type(err).__name__})")
        _mind_failed(err)
    finally:
        with LOCK:
            m["text"] = text or draft
            STATS["text_modell" if text else "text_vorlage"] += 1
            if text:
                m["by"] = "model"
            m.pop("writing", None)
            m.pop("draft", None)
            (c.get("voices") or {}).pop(m["id"], None)
            c["seq"] += 1


# ----- 3. Tools für Freitext -----

def tool_trip_details(c: dict, a: dict) -> tuple[str, list]:
    """Mitfahrende, Gepäck und Projekt aus einem frei formulierten Satz. Die Größe des Autos richtet der Code danach (_trip_answer)."""
    info, out = c.setdefault("trip_info", {}), []
    if a.get("people") is not None or a.get("luggage") is not None:
        try:
            n = min(9, max(1, int(a["people"]))) if a.get("people") is not None else int(info.get("passengers") or 1)
        except (TypeError, ValueError):
            n = 1
        bags = bool(a["luggage"]) if a.get("luggage") is not None else bool(info.get("bags"))
        out.append(_trip_answer(c, "passengers", "bags" if bags and n < 4 else str(min(n, 4)))[0])
        info["passengers"], info["bags"] = n, bags or n >= 4  # die genaue Zahl bleibt stehen (Schalter-Check, Gegenvorschlag)
    if isinstance(a.get("project"), str):
        out.append(_trip_answer(c, "project", a["project"])[0])
    return " ".join(out) or "Nothing recorded.", []


def tool_ask(c: dict, a: dict) -> tuple[str, list]:
    q = next((x for x in c.get("questions") or [] if x["key"] == a.get("key")), None)
    if not q:
        return "That question isn't open.", []
    c["_chips"], c["asked"] = q["chips"], q["key"]
    return "The reply buttons for this question are attached to your message. Ask the question in one sentence.", []


TOOLS.append(
    {"name": "trip_details", "description": "Record what the traveller says about exactly this trip: how many people travel in total (counting herself, "
     "'Thomas is coming along' means people=2, 'two colleagues' means people=3), whether there's lots of luggage or equipment (trade fair booth, sample case, tools) "
     "and which project or client the trip is for. The code then checks whether the car is big enough and otherwise switches to a suitable one "
     "within the company rules: take from the result what changed. Use it right away when she mentions something like that, even in the middle of a "
     "longer sentence. Only set the fields she said something about.",
     "parameters": {"type": "object", "properties": {
         "people": {"type": "integer", "description": "People in the car in total, counting the traveller"},
         "luggage": {"type": "boolean", "description": "true for lots of luggage or equipment"},
         "project": {"type": "string", "description": "Project or client, empty for 'cost center only'"}}}})
TOOLS.append(
    {"name": "ask_open_question", "description": "You ask one of the questions from 'Open questions' in your message in your own words: "
     "the code then attaches the matching reply buttons (they act immediately). Call it in the same turn as your text, instead of quick_replies.",
     "parameters": {"type": "object", "properties": {"key": {"type": "string", "description": "key of the question from 'Open questions'"}}, "required": ["key"]}})
MORE_TOOLS["trip_details"] = tool_trip_details
MORE_TOOLS["ask_open_question"] = tool_ask
STEP_LABELS["trip_details"] = "Taking passengers and luggage"


# ----- 4. Ad-hoc-Buchung ("Buchung erstellen") als Gespräch -----
# Mit Modell führt Claude das Gespräch: es liest aus dem Verlauf die Felder der Fahrt UND schreibt die Antwort selbst (JSON nach striktem Schema,
# die Antwort wird live gestreamt). Wünsche wie "einen Porsche" gehen nicht verloren: sie stehen im Entwurf und werden beim Bauen des Vorschlags
# mit echten Angeboten eingelöst (_apply_wish), die Regelprüfung bleibt trips.check. Ohne Modell bleibt der Formular-Automat in adhoc_chat.

ADHOC_LIMIT = 12.0  # Sekunden für einen Gesprächszug, danach antwortet der Automat
_NULL_STR, _NULL_INT, _NULL_BOOL = {"type": ["string", "null"]}, {"type": ["integer", "null"]}, {"type": ["boolean", "null"]}
ADHOC_SCHEMA = {"type": "object", "additionalProperties": False,
                "required": ["date", "start", "end", "days", "dest", "pickup", "passengers", "bags", "purpose", "car_wish", "electric", "complete", "reply"],
                "properties": {"date": _NULL_STR, "start": _NULL_STR, "end": _NULL_STR, "days": _NULL_INT, "dest": _NULL_STR, "pickup": _NULL_STR,
                               "passengers": _NULL_INT, "bags": _NULL_BOOL, "purpose": _NULL_STR, "car_wish": _NULL_STR, "electric": _NULL_BOOL,
                               "complete": {"type": "boolean"}, "reply": {"type": "string"}}}


def _json_tail(raw: str, key: str) -> str:
    """Der Wert eines String-Feldes aus JSON, das gerade noch geschrieben wird: so erscheint die Antwort schon, während das Modell sie schreibt."""
    i = raw.find(f'"{key}"')
    colon = raw.find(":", i) if i >= 0 else -1
    j = raw.find('"', colon) if colon >= 0 else -1
    if j < 0:
        return ""
    s, out, k = raw[j + 1:], [], 0
    while k < len(s) and s[k] != '"':
        if s[k] != "\\":
            out.append(s[k])
            k += 1
            continue
        if k + 1 >= len(s) or (s[k + 1] == "u" and k + 6 > len(s)):
            break  # die Maskierung ist noch nicht vollständig angekommen
        if s[k + 1] == "u":
            out.append(_safe(lambda: chr(int(s[k + 2:k + 6], 16))) or "")
            k += 6
        else:
            out.append({"n": "\n", "t": " ", "r": ""}.get(s[k + 1], s[k + 1]))
            k += 2
    return "".join(out)


def _adhoc_talk(c: dict, now: datetime) -> tuple[dict, str]:
    """Ein Gesprächszug mit Claude für eine Buchung ohne Termin. Liefert (erkannte Felder, Antwort an die Reisende). Wirft bei Fehler oder Zeitlimit."""
    known = {k: str(v) for k, v in c["draft"].items() if v not in (None, "")}
    limit = f"€{G['max_price_per_day']:g} per day" if G.get("max_price_per_day") else "no fixed daily rate"
    system = (
        f"You are Orca, the SIXT business travel assistant for {EMP['name']} at {COMPANY['company']} (based in {COMPANY['home_city']}). "
        "She chose 'Create booking': there's no calendar event yet. You lead the conversation until it's clear where the trip goes (city), "
        "on which day and at what time her meeting there starts. As soon as that's clear, the code builds the suggestion with real SIXT offers.\n\n"
        "You answer as JSON following the schema. The fields only get what she said or what is clear from the conversation, everything else is null:\n"
        "date YYYY-MM-DD (counted from today), start and end HH:MM (start and end of her meeting; 'tomorrow morning' or 'in the afternoon' is not a time: null and ask), "
        "days (only for several days), dest (destination city, lowercase, German spelling as in the list below, e.g. 'münchen'), pickup (where she starts and picks up the car, if she says so: a city or a station, German spelling, e.g. 'München' for 'from Munich' or 'München Flughafen'; null if she doesn't say, then the code uses the office in " f"{COMPANY['home_city']}), "
        "passengers (people in the car, counting her), bags (true for lots of luggage or equipment), purpose (short English title, only if she names an occasion, "
        "e.g. 'Client meeting at Bosch'; a car wish is not an occasion), car_wish (brand, model or type she wants, e.g. 'Porsche' or 'estate'), "
        "electric (true: she wants to drive electric, false: explicitly not), complete (true when destination, day and start time are clear).\n\n"
        "reply is your answer to her: at most two short sentences and then exactly one question about what's still missing (if several things are missing, ask them together). "
        "First respond to what she said or asked instead of just acknowledging it. "
        "If she wants a particular car, say you'll find it as soon as destination and time are clear. If you say anything about rules, only from the 'Company rules' block below: "
        f"For a wish that is clearly expensive (Porsche, sports car, luxury class), say honestly that it will probably be over the company budget ({limit}) and then {EMP['approver']} decides. "
        "Don't name prices and don't promise a specific car: offers only exist once destination and time are set. "
        "If complete is true, confirm in one sentence what you understood and say you're building the suggestion now: then no question. "
        "Always write reply in English, informal, friendly and direct. Write times like '10:00'. No lists, no dashes as punctuation, no arrows, no emojis.\n\n"
        f"Today is {WEEKDAYS_EN[now.weekday()].title()}, {now:%Y-%m-%d}, {now:%H:%M}.\n"
        f"Company rules: {G['text']} {EMP['approver']} approves every booking. Cost center {EMP['cost_center']}.\n"
        f"{_prefs_line(c)}"
        f"Known so far: {json.dumps(known, ensure_ascii=False) if known else 'nothing yet'}.\n"
        f"Cities the code knows as destinations: {', '.join(sorted(PLACES))}.")
    msgs = [{"role": "assistant" if m["role"] == "agent" else "user", "content": m["text"]} for m in c["messages"][-12:] if m["text"]]
    if not msgs or msgs[0]["role"] != "user":
        msgs.insert(0, {"role": "user", "content": "(She chose \"Create booking\".)"})
    t0, raw = time.time(), ""
    with _claude.with_options(timeout=ADHOC_LIMIT, max_retries=0).messages.stream(
            model=CLAUDE_MODEL, max_tokens=2000, system=system, messages=msgs,
            output_config={"effort": CLAUDE_EFFORT, "format": {"type": "json_schema", "schema": ADHOC_SCHEMA}}) as stream:
        for ev in stream:
            if time.time() - t0 > ADHOC_LIMIT:
                raise TimeoutError("model time limit exceeded")
            if ev.type == "text":
                raw += ev.text
                live = _json_tail(raw, "reply")
                if live:
                    c["say"], c["saying"] = _tidy(live), True
        r = stream.get_final_message()
    c["saying"] = False
    if r.stop_reason != "end_turn":
        raise RuntimeError(f"model didn't finish ({r.stop_reason})")
    data = json.loads(next(blk.text for blk in r.content if blk.type == "text"))
    _mind_trouble["fails"] = 0
    out: dict = {}
    day = _safe(lambda: datetime.strptime(data["date"], "%Y-%m-%d").date()) if data.get("date") else None
    if day and now.date() <= day <= now.date() + timedelta(days=365):
        out["date"] = day
    for k in ("start", "end"):
        hm = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(data.get(k) or ""))
        if hm:
            out[k] = _hm2(hm.group(1), hm.group(2))
    for k, lo, hi in (("days", 1, 14), ("passengers", 1, 9)):
        if isinstance(data.get(k), int) and lo <= data[k] <= hi:
            out[k] = data[k]
    for k, n in (("dest", 40), ("pickup", 60), ("purpose", 60), ("car_wish", 40)):
        v = " ".join(str(data.get(k) or "").split())[:n]
        if v:
            out[k] = v.lower() if k == "dest" else v
    if data.get("bags") is True:
        out["bags"] = True
    if isinstance(data.get("electric"), bool):
        out["electric"] = data["electric"]
    reply = _tidy(str(data.get("reply") or ""))[:600]
    # Der Code prüft die Antwort gegen das, was feststeht: Beträge nur aus den Firmenregeln, Uhrzeiten und Wochentage nur aus dem Gesagten und den erkannten Feldern
    said = " ".join(m["text"] for m in c["messages"] if m["role"] == "user")
    facts = " ".join([G["text"], said, json.dumps(known, ensure_ascii=False), f"{now:%Y-%m-%d}", str(out.get("date") or ""), out.get("start", ""), out.get("end", "")])
    if not _grounded(reply, facts):
        print(f"[orca] Ad-hoc {c['id']}: Vorlage statt Modell (Betrag, Uhrzeit oder Wochentag nicht belegt)")
        reply = ""
    return out, reply


def _adhoc_found(c: dict, text: str) -> tuple[dict, str]:
    """Was die Nachricht zur Fahrt sagt, und (mit Claude) die Antwort darauf. Ohne Modell oder bei Fehler: Felder aus dem Regel-Parser, keine Antwort,
    dann fragt der Formular-Automat in adhoc_chat weiter."""
    now = datetime.now(TZ)
    found = _extract_rules(text, now)
    if _mind_on():
        _begin(c, "Read your message")
        _step("Orca is thinking")
        try:
            fields, reply = _adhoc_talk(c, now)
            if found.get("pickup") and not fields.get("pickup"):
                fields["pickup"] = found["pickup"]  # "von München nach Berlin": den Startort erkennt auch der Regel-Parser, er geht nicht verloren
            if found.get("date"):
                fields["date"] = found["date"]  # ein ausdrücklich genannter Tag ("Donnerstag", "morgen", "3.12.") wird vom Code gerechnet, nicht vom Modell
            STATS["text_modell" if reply else "text_vorlage"] += 1
            return fields, reply
        except Exception as err:
            print(f"[orca] Ad-hoc {c['id']}: Automat statt Modell ({type(err).__name__})")
            _mind_failed(err)
            c["say"] = ""
        finally:
            _end(c)
    elif LLM_KEY and not MOCK_LLM:  # SIXT-Gateway: das Modell liest nur die Felder, die Antwort bleibt die Vorlage
        found.update(_safe(lambda: _extract_llm(text, now, c["draft"])) or {})
    return found, ""


def _apply_wish(c: dict):
    """Löst den ausdrücklichen Autowunsch aus dem Gespräch mit echten Angeboten der Station ein (c['wish'] = {car, electric}): unter den passenden
    zuerst eines innerhalb der Firmenregeln, sonst das günstigste. Ob es zu den Regeln passt, sagt danach trips.check über _finish."""
    w, b = c["wish"], c["booking"]
    car = (w.get("car") or "").lower()
    group = next((g for k, g in CAR_KINDS if k in car), "")
    words = " ".join(x for x in re.findall(r"[a-zäöüß0-9\-]+", car) if x not in CAR_FILLER and not any(k in x for k, _ in CAR_KINDS))
    w["done"] = False
    if not (words or group or isinstance(w.get("electric"), bool)):
        return
    found = _search(c, words, w["electric"] if isinstance(w.get("electric"), bool) else None, 0, group)
    if found:
        b["offer"] = next((o for o in found if o["compliant"]), found[0])
        _finish(c)
        w["done"] = True


def _wish_text(c: dict) -> str:
    w = c.get("wish") or {}
    return " and ".join(x for x in (w.get("car"), "electric" if w.get("electric") else "not electric" if w.get("electric") is False else "") if x)
