"""Rückgabe-Retter: echte Auswege mit Preis, wenn die Rückgabe nicht zu den Öffnungszeiten passt."""

import re
from datetime import datetime, timedelta

from .config import EMP, PLACES
from .state import BAD_STATION, _vars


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
    calc = end + timedelta(minutes=_drive(c, back=True)) if end else None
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
    leave = want - timedelta(minutes=_drive(c, back=True)) if dest else want  # so spät fährt sie am Termin los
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
        t = _up15((_dt(b["return"]) - timedelta(minutes=_drive(c, back=True)) if assumed else leave) + timedelta(minutes=30))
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


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .live import _step  # noqa: E402
from .util import _day, _dt, _iso, _km, _when, eur  # noqa: E402
from .offers import (
    _fit, _hm, _hours, _is_open, _leg, _open_day, _rst, _safe, _station, _station_by_id, _window, find_station, find_stations, offers_for,
)  # noqa: E402
from .build import _choose, _drive  # noqa: E402
from .finish import _finish, _refresh, _trip_widget  # noqa: E402
from .options import _same_car  # noqa: E402
