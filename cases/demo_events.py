"""Demo-Ereignis Flugausfall: Orca plant von selbst um und meldet sich im Chat."""

from datetime import timedelta

from .config import COMPANY, PLACES
from .state import CASES, LOCK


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


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .util import _dt, _iso, _km, _msg, _when, eur  # noqa: E402
from .offers import _before, _fit, _open_day, _window, find_station, offers_for  # noqa: E402
from .build import _choose, _dur  # noqa: E402
from .llm import _voice  # noqa: E402
