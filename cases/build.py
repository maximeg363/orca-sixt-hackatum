"""Case anlegen und Vorschlag bauen: ensure (Cases aus Terminen), _build, retry, Autowahl (_choose)."""

import time
from datetime import datetime, timedelta
import charging
import trips

from .config import COMPANY, G
from .state import CASES, LOCK, _cur, _pool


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
            # neu bauen, wenn sich Zeit oder Ort des Termins geändert haben (ein neuer Titel allein ändert an der Fahrt nichts)
            if old and (old["event"]["start"], old["event"]["end"], old["event"].get("location")) == (e["start"], e["end"], e.get("location")):
                continue
            flight = None if e.get("all_day") else next((f for f in events if trips.is_flight(f) and not f.get("all_day")
                                                         and f["start"][:10] == e["start"][:10] and f["end"] <= e["start"]), None)
            c = CASES[e["id"]] = {"id": e["id"], "event": e, "status": "preparing", "plan": trips.plan(e, events, COMPANY), "flight_event": flight,
                                  "booking": None, "messages": [], "merge": None, "linked_to": None, "error": None,
                                  "approval": None, "seq": 0}
            c["day"] = [{k: x.get(k) for k in ("title", "start", "end", "location")} for x in events
                        if x is not e and x["start"][:10] == e["start"][:10]][:6]  # weitere Termine am selben Tag: Kontext für das Modell (_think_intro)
            c["built_for"], c["built_at"] = (e["start"], e["end"], e.get("location")), time.time()  # engine.py erkennt daran, ob die Meldung "neu berechnet" stimmt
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
        dest = c["event"].get("dest") or _city(c["event"].get("location") or "")  # Ziel aus dem Urteil des Modells, sonst Geocoding der Adresse
        c["dest"] = dest
        if dest and st.get("lat"):
            _step(f"Calculating the route to {dest.title()}")
            _measure(c, st)
        _fit_drive(c, b, st)
        c.setdefault("trip_info", {})  # Mitfahrer, Gepäck und Projekt aus dem Termin liest das Modell in der Eröffnung (trip_details)
        _step("Getting offers from SIXT")
        offers = offers_for(b)
        b["offer"] = _choose(offers, c)
        if _long_miss(b["offer"], c):  # die schnelle Liste hat nur die günstigste Seite: für lange Strecken alle Angebote der Station ansehen
            full = _safe(lambda: offers_for(b, full=True))
            if full:
                b["offer"] = _choose(full, c)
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
            _safe(lambda: _early_for_charging(c))  # E-Auto: Ladepausen gleich in Abholung und Rückgabe einrechnen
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
        back = _dt(e["end"]) + timedelta(minutes=_drive(c, back=True) + 15)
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


def _refit_mileage(c: dict) -> str:
    """Nach Autowechsel, neuen Zeiten oder Durchmieten: reicht das Kilometerpaket für die Strecke nicht, gilt das günstigste passende
    (wie beim ersten Vorschlag, _fit_mileage). Liefert den Halbsatz für den Chat oder "", wenn alles passt."""
    b = c["booking"]
    before = b.get("mileage")
    _fit_mileage(c)
    k = _km_check(c)
    cur = k["current"] or {}
    if b.get("mileage") != before and not cur.get("over_km"):
        inc = cur.get("included_km")
        pr = cur.get("price_total") or 0
        cost = f"{eur(pr)} extra" if pr > 0.005 else f"{eur(-pr)} cheaper" if pr < -0.005 else "no extra cost"  # SIXT nennt manche Pakete mit Abzug
        return (f" The trip is about {b['trip_km']} km, so I switched the mileage to {'unlimited' if inc is None else f'{inc} km'}"
                f" ({cost}) to avoid extra charges.")
    if cur.get("over_km"):
        return f" The trip is about {b['trip_km']} km, {cur['over_km']} km more than included: about {eur(cur['surcharge'])} extra at return."
    return ""


def _ev_ok(o: dict, c: dict) -> bool:
    """E-Auto nur vorschlagen, wenn Hin- und Rückweg ohne Laden drin sind. Dieselbe Grenze wie im Ladeplan (charging.plan):
    echte Reichweite (Winter, Autobahn) abzüglich der Reserve bei der Rückgabe."""
    km = c.get("oneway_km")
    return bool(km) and km * 2 <= charging.real_range(_range(o["title"]), _winter(c["event"]["start"])) * (1 - charging.DEST_RESERVE)


def _long_miss(o: dict | None, c: dict) -> bool:
    """Passt die erste Wahl auf langer Strecke nicht ganz (E-Auto mit Ladestopp, kein Automatik, zu klein)? Dann lohnt die ganze Liste."""
    if not o or (c.get("oneway_km") or 0) * 2 <= 250:
        return False
    roomy = (o["passengers"] or 0) >= 5 and (o["bags"] or 0) >= 3
    return bool((o["electric"] and not _ev_ok(o, c)) or not roomy or (not o["automatic"] and not _need(c).get("manual")))


def _choose(offers: list[dict], c: dict) -> dict | None:
    ok = [o for o in offers if o["compliant"] and (o["passengers"] or 0) >= 4]
    need = _wants(c)  # gemerkte Vorlieben und Mitfahrer/Gepäck der Fahrt: nur innerhalb der Firmenregeln, sonst bleibt es beim Auto im Budget
    ok = [o for o in ok if _pref_ok(o, need)] or ok
    if G.get("allow_electric", True) and not G.get("electric_only"):  # E-Autos, die laden müssten, nur, wenn sonst nichts bleibt (Ladestopps kosten Zeit am Termin)
        ok = [o for o in ok if not o["electric"] or _ev_ok(o, c)] or ok
    if (c.get("oneway_km") or 0) * 2 > 250:  # lange Strecke: kein Kleinstwagen, lieber fünf Sitze, Kofferraum und Automatik
        roomy = [o for o in ok if (o["passengers"] or 0) >= 5 and (o["bags"] or 0) >= 3]
        ok = ([o for o in roomy if o["automatic"]] if not need.get("manual") else []) or roomy or ok  # ausdrücklich Schaltwagen: kein Automatik-Vorrang
    if G.get("allow_electric", True):
        ev = [o for o in ok if o["electric"] and _ev_ok(o, c)]
        if ev:
            return ev[0]
    plain = [o for o in ok if not o["electric"]]
    return (plain or ok or offers or [None])[0]


def _drive(c: dict, back: bool = False) -> int:
    """Fahrzeit einfache Strecke in Minuten, grob. Ohne bekanntes Ziel zwei Stunden. Beim E-Auto zählen die Ladestopps dazu:
    auf dem Hinweg die des Hinwegs, mit back=True die des Rückwegs (beide aus demselben Plan wie auf der Karte)."""
    charge = _charge_back(c) if back else _charge_out(c)
    if c.get("drive_min"):
        return int(c["drive_min"]) + 10 + charge  # echte Fahrzeit plus Puffer fürs Parken
    km = c.get("oneway_km")
    return int(km / 85 * 60) + 10 + charge if km else 120


def _charge_split(c: dict) -> tuple[int, int]:
    """Ladezeit auf Hin- und Rückweg in Minuten (0 beim Verbrenner oder wenn der Akku reicht). Gleicher Plan wie auf der Karte."""
    b, km, line = c.get("booking") or {}, c.get("oneway_km"), (c.get("route") or {}).get("line")
    if not (b.get("offer") or {}).get("electric") or not km or not line:
        return 0, 0
    p = _safe(lambda: _trip_charge(c, line + line[::-1], km * 2, [(0, "Outbound"), (km, "Return trip")]))
    stops = [x for x in (p or {}).get("stops", []) if not x.get("at_dest")]  # Laden am Ziel kostet keine Fahrzeit: sie ist ohnehin dort
    return sum(x["minutes"] for x in stops if x["km"] < km), sum(x["minutes"] for x in stops if x["km"] >= km)


def _charge_dest(c: dict) -> int:
    """Ladezeit am Ziel in Minuten (das Auto lädt, während sie beim Termin ist). Zählt nur, wenn der Termin kürzer ist als das Laden."""
    b, km, line = c.get("booking") or {}, c.get("oneway_km"), (c.get("route") or {}).get("line")
    if not (b.get("offer") or {}).get("electric") or not km or not line:
        return 0
    p = _safe(lambda: _trip_charge(c, line + line[::-1], km * 2, [(0, "Outbound"), (km, "Return trip")]))
    return sum(x["minutes"] for x in (p or {}).get("stops", []) if x.get("at_dest"))


def _charge_out(c: dict) -> int:
    return _charge_split(c)[0]


def _charge_back(c: dict) -> int:
    return _charge_split(c)[1]


def _dur(minutes: float) -> str:
    """Fahrzeit im Format der Karte im Chat: "2 h 46 min", unter einer Stunde "56 min"."""
    n = int(minutes)
    return f"{n // 60} h {n % 60:02d} min" if n >= 60 else f"{n} min"


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .live import _step  # noqa: E402
from .util import _city, _dt, _iso, _measure, eur  # noqa: E402
from .offers import _fit, _open_day, _prefetch, _range, _safe, _trip_charge, _winter, find_station, offers_for  # noqa: E402
from .finish import _finish, _intro  # noqa: E402
from .chain import _chain_offer, _chain_pairs  # noqa: E402
from .options import _km_check  # noqa: E402
from .actions import _soft_seen  # noqa: E402
from .questions import TZ  # noqa: E402
from .adhoc import _apply_wish  # noqa: E402
from .output import DISMISSED  # noqa: E402
from .prefs import _need, _pref_ok, _wants  # noqa: E402
from .llm import _mind_on, _minds, _open, _warm, _warm_wait  # noqa: E402
from .tools import _early_for_charging  # noqa: E402
