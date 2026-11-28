"""Schutz, Kilometer, Extras, weitere Ziele, Sparhebel, Anzeigen (tool_show) und E-Auto-Wechsel."""

import re
from datetime import timedelta
import sixt

from .config import COMPANY, EMP, G, MONTH_NAMES, PLACES, SNOW
from .state import BAD_STATION, _vars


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
    verdict, cur = "", k["current"]
    if k["trip_km"] and cur:
        if cur.get("included_km") is None:
            verdict = f"Unlimited: the roughly {k['trip_km']} km are covered"
        elif not cur["over_km"]:
            verdict = f"Fits: about {k['trip_km']} of {cur['included_km']} km"
        elif best and best["id"] != cur["id"]:
            verdict = f"About {eur(cur['surcharge'])} extra to pay or {eur(best['price_total'])} for {best['title']}"
        else:
            verdict = f"About {cur['over_km']} km more than included"
    elif k["trip_km"] and base:
        verdict = f"Fits: about {k['trip_km']} of {base['included_km']} km" if not base["over_km"] else f"About {base['over_km']} km more than included"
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

    d = (e.get("ai") or {}).get("destination") or {}  # Land aus dem Urteil des Modells (trip_ai), nicht aus einer Ortsliste
    if d.get("country") and d["country"].lower() not in ("germany", "deutschland"):
        add(_extra(c, "auslandsfahrt", "cross-border", "cross border", "foreign"), f"You're driving to {d['city']}, which is in {d['country']}.")
    month = _dt(b["pickup"]).month
    snow = next((p for p in places if p in SNOW), None)
    if snow and month in (11, 12, 1, 2, 3):
        add(_extra(c, "schneeketten", "snow chain"), f"{snow.title()} is {SNOW[snow]}, there can be snow there in {MONTH_NAMES[month - 1]}.")
    riders, drive = int((c.get("trip_info") or {}).get("passengers") or 0), _drive(c)  # Mitfahrende aus den Angaben zur Fahrt (trip_details, Antwortknöpfe)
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
        if _dt(ret) >= end + timedelta(minutes=_drive(c, back=True)) and _fit(st, ret, "return") == ret:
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
            found, title = [o for o in _search(c, electric=False) if o["compliant"] and (o["passengers"] or 0) >= 4], "Combustion cars within budget"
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
    dest = (_city(city) if city else None) or c.get("dest")  # jede Stadt: Geocoding
    evs = _search(c, electric=True)
    if not G.get("allow_electric", True):
        return "Electric cars are excluded by the company rules.", []
    if not evs:
        return f"There's no electric car available at {st['title']} for these dates.", []
    # Beispielauto: das E-Auto, das Orca für diese Fahrt wählen würde (Bedarf, Platz, Firmenregeln), nicht einfach das kleinste
    car = b["offer"] if b["offer"] and b["offer"]["electric"] else _choose([o for o in evs if o["compliant"]] or evs, c)
    widgets = []
    if dest and st.get("lat") and (b["offer"] or {}).get("electric"):  # schon elektrisch: die Karte der Fahrt zeigt Strecke und Ladestopps, keine zweite Karte
        w = _trip_view(c)
        ch = (w.get("map") or {}).get("charge") or {}
        text = (f"Yes, the **{car['title']}** makes it without charging." if not ch.get("stops") else
                f"Yes, the **{car['title']}** works. {_charge_text(ch)}")
        return text, [w]
    if dest and st.get("lat"):
        w = ev_plan(car["title"], (st["lat"], st["lon"]), PLACES[dest], st["title"], dest.title(), c["event"]["start"], not c.get("depart_fixed"))
        widgets.append(w)
        text = f"{w['verdict']} Calculated with the **{car['title']}** and a range of about {w['range_km']} km."
    else:
        text = "I don't know the destination for the route, but these electric cars are available at the station."
    widgets.append(_offers_widget(c, evs, "Electric at this station"))
    return text, widgets


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .live import _step  # noqa: E402
from .util import _city, _dt, _iso, _km, _when, eur  # noqa: E402
from .offers import _fit, _hours, _hours_text, _safe, _station, ev_plan, find_stations, offers_for  # noqa: E402
from .build import _choose, _drive, _ev_ok  # noqa: E402
from .finish import _finish  # noqa: E402
from .tools import _charge_text, _offers_widget, _search, tool_brief  # noqa: E402
from .returns import _trip_view, tool_returns  # noqa: E402
