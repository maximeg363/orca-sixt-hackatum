"""Werkzeuge an der Buchung: Autosuche und Wunsch-Abgleich, Auto wählen, Chef-Brief, Notiz, Zeiten, Station."""

import json
import os
import re
import time
from datetime import timedelta
import httpx

from .config import CLAUDE_MODEL, EMP, G, LLM_BASE, LLM_KEY, LLM_MODEL, _claude
from .state import DEMO_MODE, _queries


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
        if words and not all(w in t for w in words):  # "VW Golf" heißt VW und Golf, nicht jeder VW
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
    (dann bleibt die Liste ungefiltert nach Preis). Das Modell wählt nur aus der Liste, über die Firmenregeln entscheidet weiter trips.check."""
    if not need or not found:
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


def tool_select(c: dict, offer_id: str) -> tuple[str, list]:
    b = c["booking"]
    pool = (_safe(lambda: offers_for(b, full=True)) or []) + offers_for(b)
    o = next((x for x in pool if x["id"] == offer_id), None)
    if not o:
        return "This offer is no longer available. Here are the current ones.", [_offers_widget(c, offers_for(b), "Current offers")]
    old = b["offer"] or {}
    b["offer"] = o
    _finish(c)
    km_text = _refit_mileage(c)  # die Kilometerpakete gelten je Auto: für die Strecke passend halten
    km_text = "" if DEMO_MODE["on"] else km_text  # Demo-Modus: Paket passt sich an, der Satz dazu bleibt weg (kürzer im Pitch)
    ev_text, ev_w = _ev_switch(c)
    ev_text = km_text + ev_text
    # eindeutig für das Modell und die Vorlage: was vorher drin war und was jetzt gilt (sonst liest es den neuen Stand als "war schon so")
    gear = lambda x: (x.get("transmission") or "").lower()  # noqa: E731
    was = (f"Switched from the {old['title']}{f' ({gear(old)})' if gear(old) else ''} to " if old.get("id") and old.get("id") != o["id"] else "")
    head = f"{was}**{o['title']}**{f' ({gear(o)})' if was and gear(o) else ''}"
    if o["compliant"]:
        return f"{head}, {eur(b['price_total'])} in total. Within the company budget.{ev_text}", ev_w
    alt = _safe(lambda: _alt_in_budget(c))
    w = {"type": "policy", "offer": o, "reason": o["reason"], "rule": G["text"], "alternative": alt,
         "saving": round(o["price_total"] - alt["price_total"], 2) if alt else None, "approver": EMP["approver"]}
    return (f"{head}{'. It is' if was else ' is in, but'} {o['reason'][:1].lower() + o['reason'][1:]}.{ev_text} You can still book it, "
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
    """Ladepausen verlängern Hin- und Rückweg: die Abholung rückt so weit vor, dass sie pünktlich ankommt, und die Rückgabe so weit
    nach hinten, dass sie mit den Ladepausen auf dem Rückweg noch passt. Abholung nur am selben Tag und zu Öffnungszeiten,
    sonst bleibt es bei der Frage nach der Abholzeit (_questions). Liefert den Satz für den Chat oder ""."""
    b, e = c["booking"], c["event"]
    if e.get("all_day") or c.get("flight_event") or c.get("depart_fixed") or not _charge_out(c):
        return ""
    said, moved = [], False
    go = _dt(e["start"]) - timedelta(minutes=_drive(c) + 15)
    go -= timedelta(minutes=go.minute % 15)
    new = _fit(b["station"], _iso(go), "pickup")
    if new < b["pickup"] and new[:10] == b["pickup"][:10] and _dt(new) <= go + timedelta(minutes=5):
        b["pickup"], moved = new, True
        said.append(f"the pickup to {_dt(new):%H:%M}")
    if not c.get("back_fixed"):
        back = _dt(e["end"]) + timedelta(minutes=_drive(c, back=True) + 15)
        back += timedelta(minutes=-back.minute % 15)
        new = _fit(_rst(b), _iso(back), "return")
        if new > b["return"] and _dt(new) >= back - timedelta(minutes=5):  # schließt die Station vorher, fragt _questions nach der Rückgabe
            b["return"], moved = new, True
            said.append(f"the return to {_when(new)}")
    if not moved:
        return ""
    _refresh(c)
    _finish(c)
    return f" With the charging stops I moved {' and '.join(said)}."


def _charge_text(ch: dict) -> str:
    """Ein Satz zu den Ladestopps, getrennt nach Hin- und Rückweg, mit denselben Zahlen wie Karte und Zeitleiste."""
    n_out, n_dest = ch.get("outbound_stops", 0), ch.get("dest_stops", 0)
    m_out, m_dest = ch.get("outbound_min", 0), ch.get("dest_min", 0)
    return _charge_say((n_out, m_out), (n_dest, m_dest), (ch["stops"] - n_out - n_dest, ch["minutes"] - m_out - m_dest), ch.get("place", ""))


def _alt_in_budget(c: dict) -> dict | None:
    """Das Auto im Budget, das Orca statt des gewählten nennen darf: es erfüllt den erkennbaren Bedarf der Fahrt (Angaben zur Fahrt,
    gemerkte Vorlieben), wie beim Gegenvorschlag (_counter). None, wenn keines passt: dann wird keine Alternative genannt."""
    want = _wants(c)
    pool = [o for o in _loaded(c["booking"])[0] if o["compliant"] and _pref_ok(o, want)]
    return _choose(pool, c) if pool else None


def _brief_reasons(c: dict) -> list[str]:
    """Begründungen für den Chef zum Antippen, aus Termin und Auto abgeleitet (Vorschläge des Codes, das Modell formuliert mit approval_brief eigene)."""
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
    km_text = _refit_mileage(c)
    return f"Changed: pickup {_when(b['pickup'])}, return {_when(b['return'])}.{moved} New price {eur(b['price_total'])}.{km_text}", [_trip_view(c)]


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


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .live import _pause  # noqa: E402
from .util import _dt, _iso, _when, eur  # noqa: E402
from .offers import _charge_say, _fit, _rst, _safe, _station, find_station, offers_for  # noqa: E402
from .build import _charge_out, _choose, _drive, _refit_mileage  # noqa: E402
from .finish import _finish, _refresh  # noqa: E402
from .returns import _trip_view  # noqa: E402
from .booking import _loaded  # noqa: E402
from .prefs import _pref_ok, _wants  # noqa: E402
