"""SIXT: Stationen und Angebote (gecacht), Öffnungszeiten, E-Auto-Reichweite und Ladestopps."""

import time
from datetime import datetime, timedelta
from urllib.parse import quote
import charging
import sixt
import trips

from .config import CHAT, DAYS, G, PLACES
from .state import _offers, _pages, _pool, _queries, _stations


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
    if url and url.startswith("/static/"):  # eigene Bilder der Offline-Demo liegen schon auf unserem Server
        return url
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


def _charge_say(out: tuple, dest: tuple, back: tuple, place: str = "") -> str:
    """Ein Satz zu den Ladestopps, getrennt nach Hinweg, Ziel (lädt, während sie dort ist) und Rückweg. Je (Anzahl, Minuten)."""
    num = lambda k: {1: "one", 2: "two", 3: "three"}.get(k, str(k))  # noqa: E731
    stops = lambda n: f"{num(n)} charging stop{'s' if n > 1 else ''}"  # noqa: E731
    parts = ([f"{stops(out[0])} on the way there (about {out[1]} min)"] if out[0] else []) + \
            ([f"charging{' near ' + place if place else ' at the destination'} while you're there (about {dest[1]} min, no time lost)"] if dest[0] else []) + \
            ([f"{stops(back[0])} on the way back (about {back[1]} min)"] if back[0] else [])
    if not out[0] and dest[0]:
        parts.insert(0, "no charging on the way there")
    text = (", ".join(parts[:-1]) + " and " + parts[-1]) if len(parts) > 1 else (parts[0] if parts else "")
    return (text[:1].upper() + text[1:] + ".") if text else ""


def ev_plan(title: str, a, b, from_label: str, to_label: str, when: str | None = None, dwell: bool = True) -> dict:
    """Geht die Fahrt mit diesem E-Auto? Gerechnet wird hin und zurück (Station, Termin, Station), wie im Ladeplan der gebuchten Fahrt.
    Die Karte zeigt den Hinweg mit dessen Ladestopps und dem Laden am Ziel, Zahlen und Urteil gelten für die ganze Fahrt.
    dwell: am Ziel steht das Auto während des Termins, dort darf es laden (False, wenn sie gleich umdreht)."""
    r = road(a, b)  # echte Route für Strecke, Fahrzeit und Karte, sonst Luftlinie mal 1,25
    dist = r["km"] if r else _km(a, b)
    line = r["line"] if r else [list(a), list(b)]
    p = charging.plan(line + line[::-1], dist * 2, _range(title), _winter(when), [(0, "Outbound"), (dist, "Return trip")], dist if dwell else None)
    stops = [_stop_out(s) for s in p["stops"]]
    out = [s for s in stops if s["km"] < dist and not s.get("at_dest")]
    dest = [s for s in stops if s.get("at_dest")]
    back = [s for s in stops if s not in out and s not in dest]
    shown = [{**s, "at": min(1.0, round(s["km"] / dist, 3))} for s in out + dest]  # die Karte zeigt den Hinweg: Lage auf dieser Linie
    drive = (r["min"] if r else dist / 85 * 60) * 2
    en_route = sum(s["minutes"] for s in out + back)  # Laden am Ziel kostet keine Fahrzeit, sie ist ohnehin dort
    total = round(dist * 2 / 10) * 10
    if not stops:
        verdict = f"Yes. The car covers the roughly {total} km there and back without charging and returns with about {p['arrive_pct']} percent."
    else:
        sm = lambda xs: (len(xs), sum(x["minutes"] for x in xs))  # noqa: E731
        verdict = f"Yes, for the roughly {total} km there and back. " + _charge_say(sm(out), sm(dest), sm(back), to_label)
    return {"type": "ev", "from": from_label, "to": to_label, "car": title, "distance_km": total, "range_km": p["range_km"],
            "stops": stops, "drive_min": round(drive + en_route), "verdict": verdict, "arrive_pct": p["arrive_pct"], "source": p["source"],
            "map": {"line": line, "real": bool(r), "km": total, "minutes": round(drive + en_route), "stops": shown, "oneway": True,
                    "places": _map_places([line], [tuple(a), tuple(b)]),
                    "points": [{"kind": "pickup", "label": from_label, "lat": a[0], "lon": a[1]},
                               {"kind": "meeting", "label": to_label, "lat": b[0], "lon": b[1]}]}}


_charge_cache: dict = {}


def _dwell(c: dict) -> float | None:
    """Streckenkilometer, an dem das Auto am Termin steht (dort lädt es, während sie drin ist). None ohne Termin am Ziel
    ("Auto ab 12 Uhr nach Berlin": dort dreht sie gleich um)."""
    return None if c.get("depart_fixed") else c.get("oneway_km")


def _trip_charge(c: dict, line: list, total_km: float, marks: list) -> dict | None:
    """Ladeplan für die ganze Fahrt mit dem gebuchten E-Auto. None bei Verbrenner."""
    o = c["booking"].get("offer") or {}
    if not o.get("electric") or not total_km or len(line) < 2:
        return None
    dwell = _dwell(c)
    key = (o["title"], c["event"]["start"][:10], round(total_km), len(line), tuple(line[0]), tuple(line[-1]), round(dwell or 0))
    if key not in _charge_cache:
        _charge_cache[key] = charging.plan(line, total_km, _range(o["title"]), _winter(c["event"]["start"]), marks, dwell)
    return _charge_cache[key]


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .live import _step  # noqa: E402
from .util import _dt, _km, _map_places, road  # noqa: E402
