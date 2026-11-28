"""Durchmieten statt Doppelmiete: zwei Fahrten ab derselben Station zu einer Miete verbinden."""

import time
from datetime import datetime, timedelta

from .state import CASES, LOCK, _pool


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
    ez, dz, dz_back = z["event"], _drive(z), _drive(z, back=True)
    start, end = ((_iso(_dt(bz["pickup"]) + timedelta(minutes=dz)), _iso(_dt(bz["return"]) - timedelta(minutes=dz_back))) if ez.get("all_day")
                  else (ez["start"], ez["end"]))
    ch["state"] = "yes"
    c["merge"] = {"event_id": z["id"], "title": ez["title"], "return": bz["return"], "start": start, "end": end, "state": "yes",
                  "chain": True, "drive": dz_back, "km": bz.get("trip_km")}
    z["linked_to"], z["status"] = c["id"], "linked"
    z["alert"] = False
    z["seq"] += 1
    (c.get("acks") or {}).pop("return_early", None)  # die Rückgabe ist neu: gegen den zweiten Termin frisch prüfen
    _finish(c)
    km_text = _refit_mileage(c)  # zwei Fahrten in einer Miete: das Kilometerpaket muss für beide reichen
    return (f"Done: one rental from {_when(b['pickup'])} to {_when(b['return'])}, **{b['offer']['title']}** for {eur(b['price_total'])} in total. "
            f"**{ez['title']}** now runs on this trip. The return on {_when(old_ret)} and the pickup on {_when(old_pick)} are no longer needed.{km_text}"), [_trip_view(c)]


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


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .util import _days, _dt, _iso, _msg, _when, eur  # noqa: E402
from .offers import _fit, _window, offers_for  # noqa: E402
from .build import _build, _drive, _refit_mileage  # noqa: E402
from .finish import _finish, _refresh  # noqa: E402
from .returns import _trip_view  # noqa: E402
from .options import _same_car  # noqa: E402
from .llm import _voice  # noqa: E402
