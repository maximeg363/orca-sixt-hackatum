"""Kleine Helfer: Datum und Zeit, Euro, Straßenroute (road), Ortsnamen für die Karte, Nachricht bauen (_msg)."""

import json
import math
import re
import time
import uuid
from datetime import datetime
import httpx

from .config import DAYS, DEMO, MONTHS, PLACES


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


# Englische Ortsnamen auf die Schlüssel aus demo/chat.json abbilden ("Munich" ist "münchen")
EN_PLACES = {"munich": "münchen", "nuremberg": "nürnberg", "cologne": "köln", "vienna": "wien", "zurich": "zürich",
             "hanover": "hannover", "dusseldorf": "düsseldorf", "wurzburg": "würzburg"}


def _en_places(t: str) -> str:
    return re.sub(r"\b(" + "|".join(EN_PLACES) + r")\b", lambda m: EN_PLACES[m.group(1)], t)


def _city(text: str, skip: str = "") -> str | None:
    """Erster bekannter Ort im Text (Schlüssel aus demo/chat.json)."""
    t = _en_places((text or "").lower())
    # ganze Wörter: "Hauptbahnhof" ist nicht die Stadt Hof
    hits = [(m[-1].start(), k) for k in PLACES if k != skip and k in t and (m := list(re.finditer(rf"\b{re.escape(k)}\b", t)))]
    return max(hits)[1] if hits else None


def _msg(role: str, text: str, widgets: list | None = None, chips: list | None = None) -> dict:
    return {"id": uuid.uuid4().hex[:10], "role": role, "text": text, "widgets": widgets or [], "chips": chips or [], "at": time.time()}

