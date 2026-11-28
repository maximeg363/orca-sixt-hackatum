"""Ladeplanung für E-Autos: echte Schnelllader entlang der Route, nur dort, wo sie gebraucht werden.

Datenbasis ist demo/chargers.json, ein Auszug aus OpenStreetMap (alle Ladesäulen in Deutschland mit CCS-Stecker
und mindestens 50 kW, soweit eingetragen). Der Auszug liegt im Repo, damit die Demo nicht an einem überlasteten
Kartendienst hängt.

Rechenweg in plan():
1. Die Fahrt ist eine Linie aus Punkten (Hinweg, weitere Ziele, Rückweg). Jede Ladesäule bis 2,5 km neben der
   Linie bekommt ihren Streckenkilometer und den Umweg dorthin.
2. Echte Reichweite = Herstellerwert, im Winter 20 Prozent weniger, auf der Autobahn nochmals 15 Prozent weniger.
   Start mit vollem Akku, Ankunft an jeder Säule unterwegs mit mindestens 15 Prozent Reserve, an der Rückgabe und an der Säule am Ziel
   mit mindestens 10 Prozent (dort ist Schluss, ein Stopp kurz davor wäre Zeitverschwendung).
3. Reicht der Akku für die ganze Fahrt, gibt es keinen Stopp. Sonst wird so spät wie möglich geladen (wenige Stopps,
   und Stopps rutschen auf den Rückweg, wo sie den Termin nicht gefährden). Gewählt wird der letzte erreichbare Schnelllader
   (ab 100 kW, sonst jeder); Leistung und Umweg entscheiden nur zwischen nahezu gleich weit entfernten Säulen.
4. Am Ziel steht das Auto während des Termins ohnehin (dwell): ist die Säule am Ziel mit 10 Prozent Reserve erreichbar und läge der nächste Stopp
   nur kurz vor oder nach dem Ziel, wird stattdessen an einer Säule beim Ziel geladen, während sie dort ist. Kein Umweg, keine Wartezeit auf dem Hinweg.
5. Geladen wird nur so viel wie nötig, höchstens bis 80 Prozent (darüber lädt jedes Auto langsam). Die Ladezeit
   folgt aus Energie und Ladeleistung.
"""

import json
import math
from pathlib import Path

_DATA = json.loads((Path(__file__).with_name("demo") / "chargers.json").read_text())
CHARGERS = _DATA["chargers"]  # [lat, lon, name, operator, kw, points]
SOURCE = _DATA["source"]

RESERVE = 0.15   # Mindestladung bei jeder Ankunft
CHARGE_TO = 0.80  # bis hierhin lädt ein Schnelllader zügig
KWH_PER_KM = 0.20  # Autobahn, eher vorsichtig
CORRIDOR_KM = 2.5  # wie weit eine Säule neben der Route liegen darf
DEST_NEAR_KM = 25  # ein Stopp so nah am Ziel wird zum Laden am Ziel
DEST_CHARGER_KM = 6  # so weit darf die Säule am Ziel vom Termin entfernt sein
DEST_RESERVE = 0.10  # Ankunft am Ziel oder an der Rückgabe: dort ist Schluss (Säule am Ziel, Station), darum genügt eine kleinere Reserve als unterwegs
FAST_BRANDS = ("ionity", "tesla", "enbw", "fastned", "aral pulse", "allego", "ewe go", "e.on drive")


def _dist(a, b) -> float:
    """Luftlinie in km."""
    la1, lo1, la2, lo2 = map(math.radians, [a[0], a[1], b[0], b[1]])
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def real_range(nominal_km: float, winter: bool) -> float:
    return nominal_km * (0.8 if winter else 1.0) * 0.85


def _along(line: list, total_km: float) -> list[tuple]:
    """Ladesäulen nahe der Linie: (Streckenkilometer, Umweg in km, Säule). Die Linie wird auf total_km geeicht."""
    cum = [0.0]
    for p, q in zip(line, line[1:]):
        cum.append(cum[-1] + _dist(p, q))
    scale = total_km / cum[-1] if cum[-1] else 1.0
    pad = CORRIDOR_KM / 111
    la0, la1 = min(p[0] for p in line) - pad, max(p[0] for p in line) + pad
    lo0, lo1 = min(p[1] for p in line) - pad * 1.5, max(p[1] for p in line) + pad * 1.5
    # Stützpunkte etwa jeden Kilometer, damit auch lange gerade Abschnitte ohne Punkte zählen
    pts = []
    for (p, q), c0, c1 in zip(zip(line, line[1:]), cum, cum[1:]):
        n = max(1, int(c1 - c0))
        pts += [((p[0] + (q[0] - p[0]) * i / n, p[1] + (q[1] - p[1]) * i / n), c0 + (c1 - c0) * i / n) for i in range(n)]
    pts.append((tuple(line[-1]), cum[-1]))
    out = {}
    for ch in CHARGERS:
        if not (la0 <= ch[0] <= la1 and lo0 <= ch[1] <= lo1):
            continue
        k = math.cos(math.radians(ch[0]))
        # schnelle Näherung für den kleinsten Abstand, nur für Kandidaten genau rechnen
        best = min(pts, key=lambda s: (s[0][0] - ch[0]) ** 2 + ((s[0][1] - ch[1]) * k) ** 2)
        off = _dist(best[0], ch)
        if off > CORRIDOR_KM:
            continue
        # Säulen, die auf Hin- und Rückweg liegen, kommen pro Richtung einmal vor: dafür alle Stellen nahe der Säule prüfen
        for s in pts:
            if abs(s[0][0] - ch[0]) < 0.03 and abs(s[0][1] - ch[1]) < 0.05 and _dist(s[0], ch) <= CORRIDOR_KM:
                km = round(s[1] * scale)
                key = (ch[0], ch[1], km // 20)
                if key not in out or _dist(s[0], ch) < out[key][1]:
                    out[key] = (s[1] * scale, _dist(s[0], ch), ch)
    return sorted(out.values(), key=lambda x: x[0])


def _power(ch) -> int:
    return ch[4] or 50  # ohne Angabe: CCS heißt in der Regel mindestens 50 kW


def _score(c) -> float:
    km, off, ch = c
    brand = f"{ch[2]} {ch[3]}".lower()
    return min(_power(ch), 300) + (40 if any(b in brand for b in FAST_BRANDS) else 0) + min(ch[5], 12) * 3 - off * 40


def _minutes(kwh: float, kw: int) -> int:
    """Ladezeit: im Mittel etwa 70 Prozent der Spitzenleistung, höchstens 150 kW, plus Anfahrt und Anstecken. Auf 5 Minuten gerundet."""
    eff = min(kw, 150) * 0.7
    m = kwh / eff * 60 + 4
    return int(max(10, math.ceil(m / 5) * 5))


def _at_dest(pt: tuple) -> tuple[float, tuple] | None:
    """Schnelllader beim Ziel: (Entfernung in km, Säule), am liebsten ab 100 kW, sonst der nächste. None, wenn keiner nah genug ist."""
    pad = DEST_CHARGER_KM / 111
    near = [(_dist(pt, ch), ch) for ch in CHARGERS if abs(ch[0] - pt[0]) <= pad and abs(ch[1] - pt[1]) <= pad * 1.6]
    near = [x for x in near if x[0] <= DEST_CHARGER_KM]
    if not near:
        return None
    fast = [x for x in near if _power(x[1]) >= 100] or near
    return min(fast, key=lambda x: x[0] - min(_power(x[1]), 300) / 100)


def plan(line: list, total_km: float, nominal_km: float, winter: bool, marks: list[tuple] | None = None, dwell: float | None = None) -> dict:
    """Ladestopps für eine Fahrt entlang line (Punkte [lat, lon] in Fahrtrichtung, total_km echte Strecke).
    marks: [(Streckenkilometer, Name)] zum Einordnen der Stopps, z. B. [(81, "Termin München")].
    dwell: Streckenkilometer des Ziels, an dem das Auto während des Termins steht (dort lädt es ohne Zeitverlust, Stopp mit at_dest).
    Liefert { needed, range_km, stops: [...], arrive_pct, source }."""
    rr = real_range(nominal_km, winter)
    res = {"range_km": round(rr), "needed": False, "stops": [], "source": SOURCE, "total_km": round(total_km)}
    if total_km <= rr * (1 - DEST_RESERVE):  # Rückgabe mit mindestens 10 Prozent: kein Ladestopp kurz vor der Station
        res["arrive_pct"] = round(100 * (1 - total_km / rr))
        return res
    res["needed"] = True
    cands = _along(line, total_km)
    pos, soc = 0.0, rr  # Streckenkilometer und Reichweite im Akku (in km)
    for _ in range(14):
        reach = pos + soc - rr * RESERVE
        if pos + soc - rr * DEST_RESERVE >= total_km:  # die Station ist mit 10 Prozent erreichbar: kein Stopp kurz vor der Rückgabe
            break
        window = [c for c in cands if pos + 10 < c[0] <= reach - c[1]]
        dest = None
        if dwell is not None and pos < dwell:
            spot = _at_dest(_point(line, dwell / total_km))
            if spot and dwell + spot[0] <= pos + soc - rr * DEST_RESERVE:  # Ziel und Säule dort erreichbar, Säule in der Nähe
                dest = spot
        if window:
            # so spät wie möglich laden, das spart ganze Stopps. Nur echte Schnelllader (ab 100 kW), wenn es im Abschnitt welche gibt;
            # Leistung, Marke und Umweg entscheiden nur zwischen fast gleich weit entfernten Säulen (ein Punkt Score etwa 50 m Strecke).
            fast = [c for c in window if _power(c[2]) >= 100] or window
            pick = max(fast, key=lambda c: c[0] - c[1] * 2 + _score(c) * 0.05)
            km, off, ch = pick
            stop = {"lat": ch[0], "lon": ch[1], "name": ch[2] or ch[3] or "Fast charger", "operator": ch[3], "kw": ch[4],
                    "points": ch[5], "detour_km": round(off, 1), "estimate": False}
        if dest and (not window or km <= dwell + DEST_NEAR_KM):  # der Stopp läge kurz vor oder nach dem Ziel: dann am Ziel laden, während sie dort ist
            off, ch = dest
            km = dwell
            stop = {"lat": ch[0], "lon": ch[1], "name": ch[2] or ch[3] or "Fast charger", "operator": ch[3], "kw": ch[4],
                    "points": ch[5], "detour_km": round(off, 1), "estimate": False, "at_dest": True}
        elif not window:  # keine eingetragene Säule im Abschnitt: geschätzter Punkt auf der Linie, ehrlich als Schätzung markiert
            km, off = pos + (reach - pos) * 0.85, 0.0
            p = _point(line, km / total_km)
            stop = {"lat": p[0], "lon": p[1], "name": "Fast charger", "operator": "", "kw": 0, "points": 0, "detour_km": 0, "estimate": True}
        arrive = soc - (km - pos) - off
        rest = total_km - km
        # nur so viel laden wie nötig (Rest plus Reserve plus kleiner Puffer), höchstens bis 80 Prozent
        need = rest + off + rr * RESERVE + 10
        if rr * CHARGE_TO < need <= rr * 0.95:
            want = need  # etwas über 80 Prozent laden ist langsamer, spart aber einen ganzen weiteren Stopp
        else:
            want = min(rr * CHARGE_TO, need + 5)
        want = max(want, arrive)
        kw = stop["kw"] or 50
        slow = max(0.0, want - max(arrive, rr * CHARGE_TO))  # über 80 Prozent nur noch etwa ein Drittel der Leistung
        mins = _minutes((want - arrive - slow) * KWH_PER_KM, kw) + (math.ceil(slow * KWH_PER_KM / (min(kw, 150) * 0.25) * 12) * 5 if slow else 0)
        stop.update({"km": round(km), "at": round(km / total_km, 3), "arrive_pct": max(0, round(100 * arrive / rr)),
                     "leave_pct": round(100 * want / rr), "minutes": mins})
        stop["leg"] = next((name for at, name in reversed(marks or []) if km >= at), "")
        res["stops"].append(stop)
        pos, soc = km, want - off
    res["arrive_pct"] = max(0, round(100 * (soc - (total_km - pos)) / rr))
    res["charge_min"] = sum(s["minutes"] for s in res["stops"])
    return res


def _point(line: list, f: float) -> tuple:
    seg = [_dist(p, q) for p, q in zip(line, line[1:])]
    want, done = f * sum(seg), 0.0
    for p, q, s in zip(line, line[1:], seg):
        if s and done + s >= want:
            t = (want - done) / s
            return (round(p[0] + (q[0] - p[0]) * t, 5), round(p[1] + (q[1] - p[1]) * t, 5))
        done += s
    return tuple(line[-1])
