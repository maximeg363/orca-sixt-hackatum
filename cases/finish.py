"""Vorschlag fertig rechnen: offene Fragen (_questions), Strecke, Optionen, _finish, Eröffnungsnachricht (_intro)."""

import re
from datetime import timedelta
import sixt
import trips

from .config import CHAT, COMPANY, EMP, G, PLACES
from .state import CASES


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
    if not e.get("all_day") and not chain:
        end = max(end, arrive + timedelta(minutes=_charge_dest(c)))  # Laden am Ziel dauert länger als der Termin: los geht es danach
    rst = _rst(b)  # Einweg: Öffnungszeiten und Rückweg zählen für die Rückgabestation
    drive = _drive(c, back=True)  # Rückweg: beim E-Auto mit den Ladepausen des Rückwegs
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
        ev = (CASES.get(m.get("event_id")) or {}).get("event") or {}
        k = ev.get("dest") or _city(ev.get("location") or "")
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
        km = re.match(r"\s*(\d{1,3}(?:[.,]\d{3})+|\d+)\s*km", m.get("title", ""))  # SIXT schreibt "1,200 km" (oder "1.200 km"): Tausenderpunkt mitlesen
        mileage.append({"id": m["plan_number"], "title": m.get("title", ""), "text": m.get("description", ""),
                        "included_km": int(re.sub(r"[.,]", "", km.group(1))) if km else None, "price_total": _num(m.get("price_label")),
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
    if b.get("mileage") and prev.get("id") == b["mileage"] and plans and prev not in plans:
        # Auto, Station oder Zeitraum gewechselt: die Paketnummern von SIXT bedeuten dann etwas anderes ("2" war 900 km, ist jetzt unbegrenzt).
        # Darum nach Kilometern wiederfinden: dasselbe Paket, sonst das kleinste, das mindestens so viel enthält, sonst unbegrenzt
        want = prev.get("included_km")
        if prev.get("default"):  # nie selbst gewählt: es gilt das Inklusivpaket des neuen Angebots (_refit_mileage prüft danach die Strecke)
            plan = next((m for m in plans if m["default"]), None)
        elif want is None:
            plan = next((m for m in plans if m["included_km"] is None), None)
        else:
            plan = (next((m for m in plans if m["included_km"] == want), None)
                    or min((m for m in plans if m["included_km"] and m["included_km"] >= want), key=lambda m: m["included_km"], default=None)
                    or next((m for m in plans if m["included_km"] is None), None))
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
    days_plan = _allday_plan(c)
    if days_plan:  # mehrtägig ohne Uhrzeiten: Orca nimmt Ankunft und Abfahrt an, rechts sichtbar, per Klick erklärt (Aktion ask)
        b["assumed"].append({"key": "return_time", "label": f"Assumed: there around {days_plan['arrive']:%H:%M}, leaving {_day(days_plan['leave'])} at {days_plan['leave']:%H:%M}"})
    b["can_checkout"] = bool(o) and not hard


def _allday_plan(c: dict) -> dict | None:
    """Ganztägiger Termin ohne Uhrzeiten: wann sie mit dieser Abholung am Ziel wäre und wann sie am letzten Tag losfahren muss,
    damit die Rückgabe passt. None ohne bekannte Strecke, beim Durchmieten (dort zählt der zweite Termin) und bei Einweg."""
    b, e, m = c["booking"], c["event"], c.get("merge") or {}
    if not e.get("all_day") or not c.get("oneway_km") or (m.get("state") == "yes" and m.get("chain")) or b.get("return_station"):
        return None
    return {"arrive": _dt(b["pickup"]) + timedelta(minutes=_drive(c)), "leave": _dt(b["return"]) - timedelta(minutes=_drive(c, back=True))}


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
        why += f" Room for {n} {'people' if n > 1 else 'person'} and {o['bags']} bags."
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
    sch = _schedule(c)
    if sch:  # die Zeitleiste zeigt, was wirklich passiert: kommt sie zu spät an oder zu spät zurück, steht die echte Uhrzeit da und der Plan darunter
        meet, ret = stops[1], stops[-1]
        if sch["late"]:
            meet["time"] = _when(_iso(sch["arrive"]))
            meet["sub"] = f"Starts at {_dt(e['start']):%H:%M}, you'd be about {_dur(sch['late'])} late"
        if sch["back"] > _dt(b["return"]) + timedelta(minutes=5):
            ret["time"] = _when(_iso(sch["back"]))
            ret["sub"] = f"Booked until {_dt(b['return']):%H:%M}, {b['station']['title']}"
    km = c.get("oneway_km")
    out = {"type": "trip", "stops": stops, "distance_km": round(km / 5) * 5 if km else None}
    rt = c.get("route")
    if rt and b["station"].get("lat") and abs(rt["from"][0] - b["station"]["lat"]) < 0.01:
        home = rt["from"]
        points = [{"kind": "pickup", "label": b["station"]["title"], "lat": home[0], "lon": home[1], "time": b["pickup"][11:16], "until": b["return"][11:16]},
                  {"kind": "meeting", "label": (c.get("dest") or "").title(), "lat": rt["to"][0], "lon": rt["to"][1],
                   "time": "" if e.get("all_day") else e["start"][11:16]}]
        # Weitere Ziele derselben Fahrt (zweiter Termin am selben Tag, Ziele aus dem Chat): je ein Abschnitt, am Ende der Rückweg zur Station.
        # Durchgemietet (zwei Fahrten an verschiedenen Tagen): dazwischen geht es zurück zur Station, wie in den Kilometern der Buchung (_finish)
        mg, more = c.get("merge") or {}, _trip_more(c)
        merge_k = None  # Ziel des mitlaufenden zweiten Termins (steht in der Zeitleiste), wenn es auf der Strecke liegt
        if mg.get("state") == "yes":
            ev = (CASES.get(mg.get("event_id")) or {}).get("event") or {}
            k = ev.get("dest") or _city(ev.get("location") or "")
            merge_k = k if more and more[0][0] == k else None
        chain_k = merge_k if mg.get("chain") else None
        legs, last = [], rt["to"]
        for k, at in more:
            if k == chain_k and last != home:
                legs.append((last, home, b["station"]["title"], False))
                last = home
            legs.append((last, list(PLACES[k]), k.title(), k == merge_k))
            last = list(PLACES[k])
            points.append({"kind": "meeting", "label": k.title(), "lat": last[0], "lon": last[1], "time": at})
        if legs:
            legs.append((last, home, "", False))
        legs = [{"line": r["line"] if r else [p, q], "real": bool(r), "km": round(r["km"] if r else _km(p, q)),
                 "minutes": round(r["min"]) if r else None, "to": to, "meet": meet}
                for p, q, to, meet in legs for r in [road(p, q)]]
        out["map"] = {"line": rt["line"], "real": rt["real"], "km": round(km) if km else None,
                      "minutes": int(c["drive_min"]) if c.get("drive_min") else None, "points": points, "legs": legs,
                      # ganze Fahrt: dieselbe Zahl wie rechts in der Buchung (booking.trip_km aus _trip_km, auf 10 km gerundet)
                      "total_km": b.get("trip_km") or (round(km) + sum(g["km"] for g in legs) if legs else round(km) * 2 if km else None),
                      "places": _map_places([rt["line"], *[g["line"] for g in legs]], [(p["lat"], p["lon"]) for p in points])}
        _add_charging(c, out, rt, legs, points)
    return out


def _schedule(c: dict) -> dict | None:
    """Der echte Ablauf einer einfachen Fahrt (ein Termin, hin und zurück), aus derselben Fahrzeit wie Abholfrage und Rückgabefrage (_drive,
    beim E-Auto mit Ladepausen): Ankunft, Abfahrt am Ziel, Rückkehr zur Station, Verspätung in Minuten. None, wenn das nicht so einfach ist."""
    b, e = c["booking"], c["event"]
    if e.get("all_day") or (c.get("merge") or {}).get("state") == "yes" or _trip_more(c) or not c.get("oneway_km") or b.get("return_station"):
        return None
    start, end = _dt(e["start"]), _dt(e["end"])
    arrive = _dt(b["pickup"]) + timedelta(minutes=_drive(c))
    leave = max(end, arrive + timedelta(minutes=_charge_dest(c)))  # zu spät angekommen oder noch am Laden: los geht es frühestens danach
    late = max(0, int((arrive - start).total_seconds() // 60)) if arrive > start + timedelta(minutes=5) else 0
    return {"arrive": arrive, "leave": leave, "back": leave + timedelta(minutes=_drive(c, back=True)), "late": late}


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
        marks.append((at, "Return trip" if i == len(legs) - 1 else f"On to {g['to']}"))
        at += g["km"]
    if not legs:
        marks.append((km, "Return trip"))
    p = _trip_charge(c, full, total, marks)
    if not p:
        return
    stops = [_stop_out(s) for s in p["stops"]]
    before = [s for s in stops if s["km"] < km and not s.get("at_dest")]
    at_dest = [s for s in stops if s.get("at_dest")]  # lädt am Ziel, während sie beim Termin ist: keine Fahrzeit
    after = [s for s in stops if s not in before and s not in at_dest]
    out_min, dest_min = sum(s["minutes"] for s in before), sum(s["minutes"] for s in at_dest)
    m["charge"] = {"needed": p["needed"], "stops": len(stops), "minutes": sum(s["minutes"] for s in stops), "outbound_min": out_min,
                   "outbound_stops": len(before), "dest_stops": len(at_dest), "dest_min": dest_min, "place": (c.get("dest") or "").title(),
                   "arrive_pct": p["arrive_pct"], "range_km": p["range_km"], "source": p["source"]}
    if not stops:
        return
    if not legs:  # einfaches Hin und Zurück: die Karte zeigt den Hinweg mit dem Laden am Ziel; der Rückweg ist eine Zeile in der Zeitleiste
        m["charge"]["fig"] = (["Charging on the way", out_min] if before else ["Charging at the destination", dest_min] if at_dest
                              else ["Charging on the way back", sum(s["minutes"] for s in after)])
        stops = before + at_dest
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
    if at_dest:  # direkt nach dem ersten Termin in der Zeitleiste: geladen wird, während sie dort ist
        first = next((i for i, x in enumerate(line) if x["kind"] == "meeting"), len(line) - 1)
        for j, s in enumerate(at_dest):
            sch0 = _schedule(c)
            when = "All day" if e.get("all_day") else f"From {max(_dt(e['start']), sch0['arrive'] if sch0 else _dt(e['start'])):%H:%M}"
            sub = f"{s['minutes']} min while you're there, {s['arrive_pct']} to {s['leave_pct']} %" + (f", {s['detour_km']:g} km from the meeting" if s.get("detour_km") else "")
            line.insert(first + 1 + j, {"kind": "charge", "time": when, "label": s["label"], "sub": sub})
    sch = _schedule(c)
    t1 = (sch["leave"] if sch else _dt(e["end"])) if e.get("end") and not e.get("all_day") and not legs else None
    if after and not legs:
        n, mins = len(after), sum(s["minutes"] for s in after)
        line.append({"kind": "charge", "time": _when(_iso(t1 + timedelta(minutes=(after[0]["km"] - km) * per_km))) if t1 else "On the way back",
                     "label": "Charging on the way back", "sub": f"{'One stop' if n == 1 else f'{n} stops'}, about {mins} min"})
        after = []
    # Mehrere Ziele: Ladestopps vor dem zweiten Termin stehen vor ihm in der Zeitleiste, die übrigen danach. Uhrzeiten nur am selben Tag
    # (zweiter Termin am selben Tag), beim Durchmieten über mehrere Tage steht "On the way".
    mg = c.get("merge") or {}
    meet_at, run = None, km
    for g in legs:
        run += g["km"]
        if g.get("meet"):
            meet_at = run
            break
    pos = next((i for i, x in enumerate(line) if x["kind"] == "meeting" and x["label"] == mg.get("title")), None) if meet_at else None
    same_day = bool(legs) and not mg.get("chain") and not e.get("all_day")
    t_first, t_second, w1, w2 = (_dt(e["end"]) if same_day else None), (_dt(mg["end"]) if same_day and mg.get("end") else None), 0, 0
    for s in after:
        if pos is not None and s["km"] < meet_at:
            when = _when(_iso(t_first + timedelta(minutes=(s["km"] - km) * per_km + w1))) if t_first else "On the way"
            line.insert(pos, item(s, when))
            pos += 1
            w1 += s["minutes"]
            continue
        if legs:
            base, start_km = (t_second, meet_at) if pos is not None else (t_first, km)
            when = _when(_iso(base + timedelta(minutes=(s["km"] - start_km) * per_km + w2))) if base else "On the way"
        else:
            when = _when(_iso(t1 + timedelta(minutes=(s["km"] - km) * per_km + w2))) if t1 else "On the way"
        line.append(item(s, when))
        w2 += s["minutes"]
    line.append(ret)


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .live import _step  # noqa: E402
from .util import _city, _day, _days, _dt, _iso, _km, _map_places, _measure, _msg, _when, eur, road  # noqa: E402
from .offers import _before, _fit, _hm, _open_day, _prefetch, _rst, _safe, _stop_out, _trip_charge, _window, offers_for  # noqa: E402
from .build import _charge_dest, _choose, _drive, _dur  # noqa: E402
from .tools import _charge_text  # noqa: E402
from .options import _mileage_widget  # noqa: E402
from .booking import PROTECT  # noqa: E402
from .questions import _trip_questions  # noqa: E402
from .adhoc import _wish_text  # noqa: E402
from .prefs import _need  # noqa: E402
