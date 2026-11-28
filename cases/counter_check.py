"""Schalter-Check: am Schalter angebotenes Auto oder Aufpreis prüfen."""

import re
import time
import trips

from .config import EMP, G
from .state import MORE_ACTS, MORE_TOOLS, STEP_LABELS, _offers
from .tool_schema import TOOLS


# ---------- Schalter-Check: am Schalter wird ein anderes Auto oder ein Aufpreis angeboten ----------
# Orca sagt in fünf Sekunden: nehmen oder nicht. Das Urteil fällt der Code (Sitze und Koffer gegen den Bedarf, Getriebe, Firmenregel über
# trips.check, Antrieb, Spielraum nach der Freigabe), nie das Modell. Das angebotene Auto kommt aus den echten Angeboten der Station.

COUNTER_SAID = re.compile(r"am schalter|aufpreis|upgrade|geben mir|gibt mir|bieten mir|bietet mir|angeboten|bekomme\b"
                          r"|at the (?:counter|desk)|surcharge|\b(?:they|he|she)(?:'re| are| is|'s)? (?:giving|give|gives|offering|offer|offers) me|offered|i'm getting|i am getting", re.I)
CAR_KINDS = (("suv", "SUV"), ("kombi", "STATION_WAGON"), ("estate", "STATION_WAGON"), ("cabrio", "CONVERTIBLE"), ("convertible", "CONVERTIBLE"),
             ("coup", "COUPE"), ("van", "VAN"), ("bus", "VAN"), ("limousine", "SEDAN"), ("sedan", "SEDAN"))
CAR_FILLER = {"den", "dem", "der", "die", "das", "ein", "eine", "einen", "einem", "statt", "auto", "wagen", "und", "oder", "mit", "für", "fuer", "euro", "eur",
              "aufpreis", "pro", "tag", "am", "schalter", "mir", "geben", "gibt", "bieten", "bietet", "darf", "ich", "es", "ist", "nicht", "da", "an", "upgrade",
              "diesel", "benziner", "benzin", "verbrenner", "automatik", "elektro", "elektrisch", "suv", "kombi", "van", "bus", "cabrio", "limousine", "neuen", "anderen",
              # englisch
              "the", "a", "an", "instead", "of", "car", "and", "or", "with", "for", "per", "day", "at", "counter", "desk", "me", "they", "they're", "re",
              "give", "giving", "offer", "offering", "offered", "can", "may", "it", "is", "not", "surcharge", "extra", "petrol", "gasoline", "automatic",
              "electric", "estate", "convertible", "sedan", "new", "other", "getting", "are", "my", "booked", "i'm", "am", "should", "take", "this", "that"}
_lowfirst = lambda s: s[:1].lower() + s[1:] if s[1:2].islower() else s  # noqa: E731  ("Über dem Budget" ja, "SUVs sind" nein)


def _counter_find(c: dict, car: str) -> tuple[dict | None, bool, bool]:
    """Das am Schalter genannte Auto in den echten Angeboten von SIXT: (Angebot, geraten, im Zeitraum der Buchung).
    Erst nach dem Namen: im Zeitraum der Buchung, dann in den Angeboten derselben Station für andere Tage, dann an anderen Stationen
    (Sitze, Koffer, Antrieb und Getriebe gelten unabhängig vom Tag). Sonst nach der Art (SUV, Kombi, elektrisch): das günstigste dieser Art, als Beispiel gekennzeichnet."""
    b = c["booking"]
    cur = b["offer"]
    # Was nach "statt" steht, ist das gebuchte Auto ("einen Kona statt dem Octavia"): es zählt nicht als Name des angebotenen
    # englisch genauso: "a Kona instead of the Octavia"
    raw = re.sub(r"(?i:\b(?:statt|instead of)\s+(?:(?:dem|den|der|des|einem|einen|meinem|meinen|the|my|a|an)\s+)?(?:gebuchten\s+|booked\s+)?)(?:[A-ZÄÖÜ0-9][\wäöüß\-]*\s*){1,3}", " ", car or "")
    t = raw.lower().replace("volkswagen", "vw")
    # klein geschrieben: der Teil vor "statt", und steht "statt" vorn, fällt das Wort danach weg
    t = (re.split(r"\b(?:statt|instead of)\b", t, maxsplit=1)[0].strip()
         or re.sub(r"\b(?:statt|instead of)\s+(?:(?:dem|den|der|des|einem|einen|meinem|meinen|the|my|a|an)\s+)?(?:gebuchten\s+|booked\s+)?[a-zäöüß0-9\-]+", " ", t))
    other = lambda o: o["title"] != cur["title"]  # noqa: E731
    here = [o for o in (_safe(lambda: offers_for(b, full=True)) or offers_for(b)) if other(o)]
    cached = sorted(_offers.items(), key=lambda kv: not kv[0].startswith(b["station"]["id"] + "|"))  # dieselbe Station zuerst
    elsewhere = [o for _, (_, lst) in cached for o in lst if other(o)]
    own = set(re.findall(r"[a-zäöüß0-9]+", cur["title"].lower()))
    words = [w for w in re.findall(r"[a-zäöüß0-9]+", t) if len(w) >= 2 and w not in CAR_FILLER and w not in own]

    def score(o: dict) -> int:
        title = o["title"].lower()
        return sum(1 for w in words if re.search(rf"\b{re.escape(w)}\b", title))

    for pool, slot in ((here, True), (elsewhere, False)):
        best = max((score(o) for o in pool), default=0)
        if best:
            hits = [o for o in pool if score(o) == best]
            named = [o for o in hits if all(w in words for w in re.findall(r"[a-zäöüß0-9]+", o["title"].lower()))]  # ganz genannt: "BMW 520", nicht "BMW 520 Touring"
            hits = named or hits
            return hits[0], len({o["title"] for o in hits}) > 1, slot
    group = next((g for k, g in CAR_KINDS if k in t), "")
    electric = True if re.search(r"elektr|e-?auto|stromer|electric|\bev\b", t) else False if re.search(r"diesel|benzin|verbrenner|petrol|gasoline|combustion", t) else None
    if group or electric is not None:
        for pool, slot in ((here, True), (elsewhere, False)):
            hits = [o for o in pool if (not group or group in o["group"]) and (electric is None or o["electric"] == electric)]
            if hits:
                return hits[0], True, slot
    return None, False, True


def tool_counter(c: dict, car: str, per_day=None, total=None, reason: str = "") -> tuple[str, list]:
    """Schalter-Check: vergleicht das gebuchte Auto mit dem am Schalter angebotenen und fällt das Urteil aus Code-Regeln. Ändert nichts an der Buchung."""
    b = c["booking"]
    cur = b.get("offer")
    if not cur:
        return "For that I need a car in the booking first.", []
    num = lambda x: max(0.0, float(x)) if isinstance(x, (int, float)) and not isinstance(x, bool) else 0.0  # noqa: E731
    days = b["days"]
    up_day = round(num(per_day) or num(total) / days, 2)  # Aufpreis pro Tag
    up = round(up_day * days, 2)
    new_day = round(cur["price_day"] + up_day, 2)  # ohne genannten Aufpreis gilt der reservierte Preis
    st, limit, want = b["station"]["title"], G.get("max_price_per_day"), _wants(c)
    need_seats, need_bags = max(want["seats"], 1), want["bags"]
    booked = c["status"] in ("pending", "approved")
    nr = (c.get("approval") or {}).get("reservation") if booked else None
    off, guess, slot = _counter_find(c, car)
    if not off:
        chk = trips.check({**cur, "price_day": new_day}, G)
        money = "" if not up_day else (f" With a {eur(up_day)} surcharge the daily price would be {eur(new_day)}: "
                                        + ("that fits the company rules." if chk["compliant"] else f"{_lowfirst(chk['reason'])}."))
        needs = (f"at least {need_seats} {'seat' if need_seats == 1 else 'seats'}" + (f" and {need_bags} bags" if need_bags else "")
                 + (" and automatic" if want["automatic"] else ""))
        name = f"\"{car.strip()}\"" if 0 < len(car.strip()) <= 30 else "The offered car"
        return (f"I can't find {name} in the SIXT offers, so I can't check seats and bags. "
                f"Ask at the counter: you need {needs}.{money} If in doubt, stay with the **{cur['title']}**."), []
    _step(f"Checked the {off['title']} against the {cur['title']}")
    chk = trips.check({**off, "price_day": new_day}, G)  # Firmenregel: Budget mit Aufpreis, E-Auto, ausgeschlossene Fahrzeuggruppen
    seats, bags = off.get("passengers") or 0, off.get("bags") or 0
    had_seats, had_bags = cur.get("passengers") or 0, cur.get("bags") or 0
    over_total = chk["compliant"] and bool(limit) and (b["price_total"] + up) / days > limit + 0.005
    no: list[tuple[str, str]] = []  # (Grund fürs Urteil, Grund für den Satz am Schalter)
    if seats < need_seats:
        n = need_seats - seats
        no.append((f"{n} {'seat' if n == 1 else 'seats'} short", f"it only has {seats} seats, I need {need_seats}"))
    if bags < need_bags:
        no.append((f"{need_bags - bags} {'bag' if need_bags - bags == 1 else 'bags'} short", f"it only fits {bags} bags, I need room for {need_bags}"))
    if want["automatic"] and not off.get("automatic"):
        no.append(("not automatic", "I only drive automatic"))
    if not chk["compliant"]:
        over = bool(limit) and new_day > limit
        no.append((_lowfirst(chk["reason"]), f"{eur(new_day)} per day is over my company's budget of €{limit:g}" if over else _lowfirst(chk["reason"])))
    elif over_total:
        no.append(("over budget with the surcharge", f"with protection and extras that's over my company's budget of €{limit:g} per day"))
    if bool(off["electric"]) != bool(cur["electric"]):
        if off["electric"]:
            far = bool(c.get("oneway_km")) and not _ev_ok(off, c)
            no.append(("electric instead of combustion", "I booked a combustion car" + (", and my route doesn't work electric without charging" if far else "")))
        else:
            no.append(("combustion instead of electric", "I booked an electric car"))
    if c["status"] == "approved" and chk["compliant"] and not over_total and up > TOLERANCE:
        no.append((f"surcharge over your leeway of €{TOLERANCE:.0f}", f"{EMP['approver']} has to approve a {eur(up)} surcharge first"))
    ok = not no
    if ok:
        smaller = seats < had_seats or bags < had_bags
        bigger = not smaller and (seats > had_seats or bags > had_bags)
        size = "smaller, but enough for you" if smaller else "more space" if bigger else "same class" if off["acriss"][:1] == cur["acriss"][:1] else "same amount of space"
        verdict = f"Fits: {size}, {'within budget' if limit else 'no surcharge' if not up_day else 'fits the company rules'}"
        say = (f"Fine, I'll take the {off['title']} "
               + (f"for a {eur(up_day)} surcharge per day, so {eur(new_day)} per day." if up_day else f"with no surcharge, at the reserved price of {eur(cur['price_day'])} per day.")
               + " Please note the swap in the rental agreement.")
        text = f"**{verdict}.** You can take the **{off['title']}**. Below are the comparison and a sentence for the counter."
    else:
        verdict = "Don't take it: " + ", ".join(x[0] for x in no[:2])
        say = ((f"Thanks, I'll stick with my reservation{' ' + nr if nr else ''}: {cur['title']}. " if booked else f"Thanks, I'll stick with the {cur['title']}. ")
               + f"The {off['title']} doesn't work for me: {' and '.join(x[1] for x in no[:2])}.")
        text = f"**{verdict}.** Stay with the **{cur['title']}**. Below are the comparison and a sentence for the counter."
    notes = []
    if guess:
        notes.append(f"I don't know exactly which car is meant: I compared with the cheapest matching one at the station, the {off['title']}.")
    diff = round(off["price_day"] - cur["price_day"], 2)  # Unterschied der regulären Tagespreise von SIXT heute
    if not slot:  # Preise eines anderen Tages sagen nichts über heute: nur Sitze, Koffer, Antrieb und Getriebe zählen
        notes.append(f"The {off['title']} isn't in the offers at {st} for your dates. Seats, bags, drive and transmission come from SIXT offers for another day.")
    elif not up_day and diff <= -1:
        notes.append(f"The {off['title']} normally costs {eur(off['price_day'])} per day for your dates, {eur(-diff)} less than your car. If you take it, ask for the lower price.")
    elif up_day > max(diff, 0) + 1:
        notes.append(f"Normally the {off['title']} costs " + (f"only {eur(diff)} more per day than your car" if diff > 0 else "no more than your car")
                     + f" for your dates. A {eur(up_day)} surcharge per day is negotiable.")
    flag = lambda a, z: "worse" if z < a else "better" if z > a else ""  # noqa: E731
    drive = lambda o: "Electric" if o["electric"] else "Combustion"  # noqa: E731
    rows = [
        {"label": "Seats", "booked": str(had_seats or "?"), "offered": str(seats or "?"), "flag": flag(had_seats, seats), "hint": f"you need {need_seats}" if seats < need_seats else ""},
        {"label": "Bags", "booked": str(had_bags or "?"), "offered": str(bags or "?"), "flag": flag(had_bags, bags), "hint": f"you need {need_bags}" if bags < need_bags else ""},
        {"label": "Drive", "booked": drive(cur), "offered": drive(off), "flag": "worse" if off["electric"] != cur["electric"] else "", "hint": ""},
        {"label": "Transmission", "booked": cur.get("transmission") or "?", "offered": off.get("transmission") or "?",
         "flag": "worse" if cur.get("automatic") and not off.get("automatic") else "better" if off.get("automatic") and not cur.get("automatic") else "", "hint": ""},
        {"label": "Per day", "booked": eur(cur["price_day"]), "offered": eur(new_day), "flag": "worse" if up_day else "",
         "hint": f"with {eur(up_day)} surcharge" if up_day else "no surcharge mentioned"},
        {"label": "Company rule", "booked": b["check"]["reason"], "offered": "With protection and extras over the budget" if over_total else chk["reason"],
         "flag": "" if chk["compliant"] and not over_total else "worse", "hint": ""},
    ]
    reopen = booked and (c["status"] == "pending" or not chk["compliant"] or over_total or up > TOLERANCE)  # dann braucht der Tausch eine neue Freigabe
    w = {"type": "compare", "ok": ok, "verdict": verdict, "say": say, "notes": notes, "station": st, "guess": guess, "in_slot": slot,
         "booked_label": "Booked" if booked else "Selected",
         "booked": {"title": cur["title"], "image": cur.get("image"), "sub": f"Reservation {nr}" if nr else ""},
         "offered": {"title": off["title"], "image": off.get("image"), "sub": "Example of this type" if guess else ""},
         "rows": rows,
         "keep": {"label": "Stay with the booked car" if booked else f"Stay with the {cur['title']}", "action": {"type": "counter_keep"}},
         "take": {"label": ("Take the offer" if ok else "Take it anyway") + (", with new approval" if reopen else ""),
                  "action": {"type": "counter_take", "offer_id": off["id"], "title": off["title"], "surcharge_day": up_day, "verdict": verdict,
                             "reason": " ".join(str(reason or "").split())[:140]}}}
    return text, [w]


def _act_counter_keep(c: dict, action: dict) -> tuple[str, list]:
    c.pop("_chips", None)  # Antwortvorschläge des Modells aus dem Zug davor gelten nicht für diese Antwort
    cur = c["booking"].get("offer") or {}
    nr = (c.get("approval") or {}).get("reservation")
    return f"Good, you stay with the **{cur.get('title')}**" + (f", reservation {nr}" if nr else "") + ". Nothing changes in the booking.", []


def _act_counter_take(c: dict, action: dict) -> tuple[str, list]:
    """'Trotzdem nehmen': der Tausch am Schalter steht in der Buchung, zum reservierten Preis plus Aufpreis. Die Abweichung geht mit Grund an den Chef:
    im Spielraum als Änderung ohne neue Freigabe (Regel wie in _reply, die Reservierung bleibt, den Wagen tauscht der Schalter), sonst als Notiz in der neuen Anfrage."""
    c.pop("_chips", None)  # Antwortvorschläge des Modells aus dem Zug davor gelten nicht für diese Antwort
    b = c["booking"]
    cur = b.get("offer")
    oid = action.get("offer_id")
    pool = (_safe(lambda: offers_for(b, full=True)) or []) + (_safe(lambda: offers_for(b)) or [])
    off = next((x for x in pool if x["id"] == oid), None)  # im Zeitraum der Buchung bei SIXT buchbar
    seen = off or next((x for _, lst in list(_offers.values()) for x in lst if x["id"] == oid), None)  # sonst nur aus Angeboten für einen anderen Tag bekannt
    name = (seen or {}).get("title") or " ".join(str(action.get("title") or "").split())[:60]
    if not cur or not name or name == cur["title"]:
        return "I can't find that offer any more. Tell me again which car you're being offered.", []
    try:
        up_day = max(0.0, float(action.get("surcharge_day") or 0))
    except (TypeError, ValueError):
        up_day = 0.0
    price = f", {eur(up_day)} surcharge per day" if up_day else ", no surcharge"
    why = " ".join(str(action.get("reason") or "").split())[:140]
    verdict = " ".join(str(action.get("verdict") or "").split())[:140]
    note = f"Swapped at the counter: {name} instead of {cur['title']}{price}" + (f". Reason: {why}" if why else "") + (f". Orca's verdict: {verdict}" if verdict else "")
    before = _snap(b)
    base = {"price_day": round(cur["price_day"] + up_day, 2), "price_total": round(cur["price_total"] + up_day * b["days"], 2), "counter": name}  # reservierter Preis plus Aufpreis
    if off and c["status"] not in ("pending", "approved"):
        swap = {**off, **base}  # noch nichts gebucht: das Angebot wechselt ganz
    else:
        # Gebucht (oder das Auto ist im Zeitraum nicht buchbar): Reservierung, Kilometer und Schutz bleiben die des gebuchten Angebots,
        # gezeigt und geprüft wird das Auto, das sie am Schalter nimmt.
        look = {k: seen[k] for k in ("title", "subtitle", "image", "image_large", "electric", "passengers", "bags", "transmission", "automatic", "group", "acriss")
                if k in seen} if seen else {"title": name}
        swap = {**cur, **look, **base}
    swap.update(trips.check(swap, G))  # Firmenregel für das Auto, das sie nimmt, zum Preis mit Aufpreis
    b["offer"] = swap
    _finish(c)
    a = c.get("approval") or {}
    delta = round(b["price_total"] - (a.get("total") or b["price_total"]), 2)
    if c["status"] == "approved" and b["check"]["compliant"] and delta <= TOLERANCE:  # dieselbe Regel wie der Spielraum in _reply
        text = f"Noted: **{name}** instead of the {cur['title']}{price}. Reservation {a.get('reservation')} stays, the counter swaps the car."
        after = _snap(b)
        if any(after[k] != before[k] for k in after if k != "note"):
            c["_counter"] = note  # _reply trägt die Änderung im Spielraum ein und informiert den Chef
            return text, []
        # nichts an Preis oder Auto in den Daten geändert: _reply sieht keine Änderung, die Abweichung steht trotzdem für den Chef fest
        c.setdefault("adjustments", []).append({"at": time.time(), "text": note, "delta": 0.0})
        return f"{text} That's within your leeway of €{TOLERANCE:.0f} (no extra cost), {EMP['approver']} is informed and doesn't need to do anything.", []
    c["note"] = b["note"] = (f"{c['note']} " if c.get("note") else "") + note
    _finish(c)  # die Notiz steht: eine Begründung wird nicht noch einmal gefragt
    return f"The **{name}** is now in the booking, {eur(b['price_total'])} in total. The change is in the request as a note for {EMP['approver']}.", []


def _counter_said(c: dict, text: str) -> tuple | None:
    """Einfache Erkennung im Regel-Agenten: 'die geben mir einen Kona statt dem Octavia', 'Diesel-SUV für 15 Euro Aufpreis, darf ich das?'."""
    t = text.lower()
    if not (COUNTER_SAID.search(t) or (re.search(r"\b(?:statt|instead of)\b", t) and c["status"] in ("pending", "approved"))) or not c["booking"].get("offer"):
        return None
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:€|euros?|eur)(?!\w)|€\s*(\d+(?:[.,]\d+)?)", t)
    amount = float((m.group(1) or m.group(2)).replace(",", ".")) if m else None
    whole = bool(m and re.search(r"insgesamt|gesamt|einmalig|für die ganze|in total|total|one-off|for the whole", t))
    if not amount and not _counter_find(c, text)[0]:
        return None  # weder Auto noch Aufpreis erkannt: der Regel-Agent macht weiter wie bisher
    return tool_counter(c, text, None if whole else amount, amount if whole else None)


TOOLS.append(
    {"name": "counter_check", "description": "Counter check: at the SIXT counter she is offered a different car than the booked one or an upgrade with a surcharge "
     "('they're giving me a Kona instead of the Octavia', 'diesel SUV for a 15 euro surcharge, can I take it?'). The code compares booked against offered "
     "(seats, bags, drive, transmission, price, company rule) and gives the verdict. Call it right away, without asking, and don't guess yourself: "
     "take the verdict from the result in one short sentence. Changes nothing in the booking, she decides afterwards with the buttons under the comparison. "
     "Don't pick another car yourself afterwards.",
     "parameters": {"type": "object", "properties": {
         "car": {"type": "string", "description": "The offered car as she calls it: model ('Hyundai Kona') or type ('diesel SUV', 'estate', 'electric car')"},
         "surcharge_per_day": {"type": "number", "description": "Surcharge per day in euros, if mentioned"},
         "surcharge_total": {"type": "number", "description": "Surcharge for the whole rental in euros, if she puts it that way"},
         "reason": {"type": "string", "description": "Only if she herself says why the car should be swapped: her words, add nothing. Otherwise leave out."}},
         "required": ["car"]}})


def _own_words(c: dict, reason: str) -> str:
    """Der Grund für den Chef zählt nur, wenn er aus ihrer letzten Nachricht stammt: ein vom Modell ergänzter Grund fällt weg."""
    said = next((m["text"].lower() for m in reversed(c["messages"]) if m["role"] == "user"), "")
    words = re.findall(r"[a-zäöüß]{5,}", reason.lower())
    return reason if words and any(w in said for w in words) else ""


MORE_TOOLS["counter_check"] = lambda c, a: tool_counter(c, str(a.get("car") or ""), a.get("surcharge_per_day"), a.get("surcharge_total"), _own_words(c, str(a.get("reason") or "")))
MORE_ACTS["counter_keep"] = _act_counter_keep
MORE_ACTS["counter_take"] = _act_counter_take
STEP_LABELS["counter_check"] = "Checking the counter offer against your booking"


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .live import _step  # noqa: E402
from .util import eur  # noqa: E402
from .offers import _safe, offers_for  # noqa: E402
from .build import _ev_ok  # noqa: E402
from .finish import _finish, _snap  # noqa: E402
from .booking import TOLERANCE  # noqa: E402
from .prefs import _wants  # noqa: E402
