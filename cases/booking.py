"""Checkout und Freigabe: echte Testreservierung bei SIXT, Spielraum, Vollmacht-Zustand, Gegenvorschlag des Chefs."""

import json
import os
import random
import re
import threading
import time
from pathlib import Path
import sixt

from .config import EMP, G
from .state import CASES, LOCK, _offers


# ---------- Checkout und Freigabe ----------

def checkout(c: dict) -> dict:
    with LOCK:
        b = c["booking"]
        if not b or not b["can_checkout"] or c["status"] not in ("open", "declined"):
            raise ValueError("The booking isn't complete yet.")
        c["status"] = "pending"
        alt = None
        if not b["check"]["compliant"]:  # für die Karte des Chefs: was hätte das Auto im Budget gekostet
            best = _safe(lambda: _alt_in_budget(c))  # nur ein Auto, das den Bedarf der Fahrt erfüllt: sonst steht keine Alternative auf der Karte
            if best and best["id"] != (b["offer"] or {}).get("id"):
                alt = {"title": best["title"], "price_total": best["price_total"],
                       "extra": round(b["offer"]["price_total"] - best["price_total"], 2)}
        counter = _safe(lambda: _counter(c)) if not b["check"]["compliant"] else None  # Gegenvorschlag: der Chef gibt ihn mit einem Tipp frei
        if counter:  # Hinweis und Knopf auf der Karte nennen dasselbe Auto
            alt = {"title": counter["offer"]["title"], "price_total": counter["price_total"], "extra": counter["saving"]}
        c["approval"] = {"requested_at": time.time(), "note": c.get("note"), "decided_at": None, "decision": None, "comment": None,
                         "reservation": None, "alternative": alt, "counter": counter}
        b["changed"] = []
        c["seq"] += 1
        total = b["price_total"]
        auto = (MANDATE["on"] and b["check"]["compliant"] and total <= MANDATE["per_trip"] and MANDATE["used"] + total <= MANDATE["per_month"])
        if not auto:
            c["messages"].append(_msg("agent", f"Requested. Approval is now with **{EMP['approver']}**, I'll let you know as soon as he has decided.",
                                      [{"type": "status", "state": "pending", "approver": EMP["approver"]}]))
            return c
        MANDATE["used"] = round(MANDATE["used"] + total, 2)
    out = decide(c, True, by="orca")  # im Budget und innerhalb der Vollmacht: Orca reserviert selbst, der Chef wird nur informiert
    if c["status"] != "approved":  # SIXT hat den Preis erhöht, die Fahrt wartet wieder: der Betrag zählt nicht zur Vollmacht
        MANDATE["used"] = round(max(0.0, MANDATE["used"] - total), 2)
    return out


REAL_BOOKING = os.environ.get("SIXT_REAL_BOOKING", "1") == "1"  # echte TEST-Reservierung auf SIXT Stage, 0 = simulierte Nummer
TOLERANCE = float(os.environ.get("ORCA_TOLERANCE", "30"))     # Spielraum in Euro für Änderungen nach der Freigabe
DRIVER = {"first_name": EMP["name"].split()[0], "last_name": EMP["name"].split()[-1], "email": "lena.hoffmann@example.com",
          "phone_number": "+4915112345678", "date_of_birth": "1992-04-18"}  # erfundene Fahrerdaten, wie im Briefing verlangt
RES_FILE = Path(__file__).parent.parent.joinpath(".reservations.json")  # überlebt Neustarts, damit keine Testreservierung verwaist
RESERVATIONS: list[dict] = json.loads(RES_FILE.read_text()) if RES_FILE.exists() else []


def _save_reservations():
    _safe(lambda: RES_FILE.write_text(json.dumps(RESERVATIONS)))
MANDATE = {"on": False, "per_trip": 150.0, "per_month": 1000.0, "used": 0.0}  # Vollmacht: Orca bucht im Rahmen selbst
PROTECT = {"level": None}       # Firmenstandard für den Schutz: none, basic, smart, all


class PriceChanged(Exception):
    def __init__(self, now: float):
        self.now = now


def _book_real(c: dict) -> dict:
    """Bucht die Fahrt als echte Testreservierung auf SIXT Stage, nur zum freigegebenen Preis. Nichts wird berechnet."""
    b = c["booking"]
    o = b["offer"]
    key = _okey(b)  # mit der Rückgabestation: eine Einwegmiete wird mit ihrem eigenen Angebot gebucht
    _offers.pop(key + "|full", None)  # Angebote verfallen nach etwa einer Stunde: frisch holen
    _offers.pop(key + "|quick", None)
    fresh = offers_for(b, full=True)
    m = next((x for x in fresh if x["id"] == o["id"]), None) or next((x for x in fresh if x["title"] == o["title"] and x["acriss"] == o["acriss"]), None)
    if not m:
        raise RuntimeError("The offer is no longer available at SIXT")
    _step("Created the booking at SIXT")
    dr = sixt.call("CreateBooking", {"offer_matrix_id": m["matrix"], "offer_id": m["id"]})
    bid = dr["booking_id"]
    plan = b.get("mileage_info")
    if plan and not plan.get("default"):
        hit = next((x for x in dr.get("mileage_plans") or [] if x.get("title") == plan["title"]), None)
        if hit:
            sixt.call("ConfigureMileagePlan", {"booking_id": bid, "plan_number": hit["plan_number"]})
    prot = b.get("protection_info") or {}
    pkg = next((x for x in dr.get("packages") or [] if x.get("name") == prot.get("title") and (x.get("price") or 0) > 0), None)
    extras = [{"charge_code": x["id"], "quantity": 1} for x in b.get("extras_info") or []]
    if pkg or extras:
        sixt.call("ConfigureAddOns", {"booking_id": bid, **({"packages": [str(pkg["id"])]} if pkg else {}), **({"product_options": extras} if extras else {})})
    sixt.call("ConfigureDriver", {"booking_id": bid, **DRIVER})
    sm = sixt.call("GetBookingSummary", {"booking_id": bid})
    now = _num(sm.get("total_price"))
    if now > b["price_total"] + 0.5:  # nie mehr bestätigen, als freigegeben wurde
        raise PriceChanged(now)
    consents = [t["consent_id"] for t in sm.get("terms") or [] if t.get("required")] + ["NO_SMS"]
    done = sixt.call("ConfirmBooking", {"booking_id": bid, "confirmed": True, "agreed_total_price": sm["total_price"], "consent_ids": consents})
    rid = str(done.get("reservation_id") or "")
    if not rid:
        raise RuntimeError("SIXT didn't return a reservation number")
    RESERVATIONS.append({"id": rid, "case": c["id"], "at": time.time(), "cancelled": False})
    _save_reservations()
    return {"reservation": rid, "confirmed_total": now}


def _cancel_real(rid: str):
    """Storniert eine Testreservierung. Eine frische Reservierung ist erst nach bis zu einer Minute sichtbar: mit Wiederholung."""
    def work():
        for _ in range(10):
            try:
                c1 = sixt.call("CancelBooking", {"reservation_id": rid, "last_name": DRIVER["last_name"], "email": DRIVER["email"], "confirmed": False})
                cost = c1.get("cancellation_cost") or {}
                sixt.call("CancelBooking", {"reservation_id": rid, "last_name": DRIVER["last_name"], "email": DRIVER["email"], "confirmed": True,
                                            "agreed_amount": cost.get("amount", 0), "agreed_currency": cost.get("currency", "EUR")})
                for r in RESERVATIONS:
                    if r["id"] == rid:
                        r["cancelled"] = True
                _save_reservations()
                return
            except Exception:
                time.sleep(12)
    threading.Thread(target=work, daemon=True).start()


def _reserve(c: dict, a: dict):
    """Reserviert echt, wenn möglich, sonst mit simulierter Nummer. Setzt a['reservation'] und a['real']."""
    if REAL_BOOKING:
        try:
            got = _book_real(c)
            a["reservation"], a["real"], a["confirmed_total"] = got["reservation"], True, got["confirmed_total"]
            return
        except PriceChanged:
            raise
        except Exception as err:  # SIXT hängt oder lehnt ab: die Demo läuft mit simulierter Nummer weiter
            a["book_error"] = str(err)[:200]
    a["reservation"], a["real"] = f"TEST-{random.randint(10_000_000, 99_999_999)}", False


def decide(c: dict, approve: bool, comment: str = "", by: str = "chef") -> dict:
    with LOCK:
        if c["status"] != "pending":
            raise ValueError("There's no open approval for this booking.")
        a = c["approval"]
        if not approve:
            a["decided_at"], a["decision"], a["comment"] = time.time(), "declined", comment or None
            a["snap"] = _snap(c["booking"])  # so wie abgelehnt: "Erneut buchen" geht erst nach einer Änderung oder Begründung
            c["seq"] += 1
            c["status"] = "declined"
            _finish(c)
            why = f" His comment: \"{comment}\"." if comment else ""
            b = c["booking"]
            if b["check"]["compliant"]:  # im Budget abgelehnt: ein Auto im Budget hilft nicht, es geht um die Fahrt selbst
                ask, chips = (" Shall I look for something cheaper, or do you want to tell him why this trip is needed?",
                              [{"label": "Find something cheaper", "action": {"type": "show", "what": "savings"}}])
            else:
                ask, chips = " Shall I find you a car within budget?", [{"label": "Show cars within budget", "action": {"type": "show", "what": "offers"}}]
            linked = [o for o in CASES.values() if o.get("linked_to") == c["id"] and (c.get("merge") or {}).get("chain")]
            if linked:  # durchgemietet: der zweite Termin hängt an dieser Fahrt und hat sonst kein Auto
                ask += f" **{linked[0]['event']['title']}** runs on this trip, so it is open again too."
                chips.append({"label": "Book separately again", "action": {"type": "unchain"}})
            c["messages"].append(_msg("agent", f"**{EMP['approver']}** declined the booking.{why}{ask}",
                                      [{"type": "status", "state": "declined", "approver": EMP["approver"]}], chips))
            return c
    try:  # die Buchung bei SIXT dauert einige Sekunden: ohne die Sperre, damit die Oberfläche nicht wartet
        _reserve(c, a)
    except PriceChanged as pc:
        with LOCK:
            old = c["booking"]["price_total"]
            _offers.pop(f"{c['booking']['station']['id']}|{c['booking']['pickup']}|{c['booking']['return']}|full", None)
            _safe(lambda: _refresh(c))
            _finish(c)
            a["price_changed"] = {"approved": old, "now": c["booking"]["price_total"]}
            c["seq"] += 1
        return c
    with LOCK:
        a["decided_at"], a["decision"], a["comment"], a["by"] = time.time(), "approved", comment or None, by
        a["total"] = c["booking"]["price_total"]
        a.pop("price_changed", None)
        c["status"] = "approved"
        c["seq"] += 1
        who = f"**{EMP['approver']}** approved it." if by == "chef" else f"Booked within the authority from **{EMP['approver']}**, he doesn't need to do anything."
        if by == "chef" and a.get("countered"):  # Gegenvorschlag: ein anderes Auto als das gewünschte, mit dem Grund dazu
            k = a["countered"]
            who = f"**{EMP['approver']}** approved the **{k['to']}** instead of the {k['from']}. {k['why']}"
        kind = "This is a real test reservation at SIXT" if a["real"] else "The reservation number is simulated"
        c["messages"].append(_msg("agent", f"{who} Your car is reserved, number **{a['reservation']}**. {kind}, payment is at pickup.",
                                  [{"type": "status", "state": "approved", "approver": EMP["approver"], "reservation": a["reservation"], "real": a["real"]}]))
        return c


# ---------- Gegenvorschlag: statt Ja oder Nein gibt der Chef das günstigste Auto frei, das zur Anfrage passt ----------

def _loaded(b: dict) -> tuple[list[dict], bool]:
    """Bereits geladene Angebote zur Buchung, ohne neue große Abfrage bei SIXT: (Liste, vollständig).
    Die ganze Liste der Station, wenn sie im Speicher liegt (auch älter als zehn Minuten), sonst der schnelle Abruf."""
    hit = _offers.get(_okey(b) + "|full")
    if hit:
        return hit[1], True
    hit = _offers.get(_okey(b) + "|quick")
    return (hit[1], False) if hit else (offers_for(b), False)


def _note_needs(text: str) -> tuple[int, int]:
    """Sitze und Koffer, die eine Begründung nennt ("wir sind zu fünft", "mit zwei Kollegen und drei Koffern", "viel Material",
    englisch "there are five of us", "three big suitcases")."""
    t = (text or "").lower()
    num = {**_NUM, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "five": 5, "six": 6, "seven": 7, "eight": 8, "5": 5, "6": 6, "7": 7, "8": 8, "9": 9}
    words = "|".join(sorted(num, key=len, reverse=True))
    n, many = _passengers_in(t)
    m = (re.search(rf"\b({words})\s*(?:sitze|sitzplätze|plätze|personen|leute|mann|fahrgäste|seats|people|persons|passengers)", t)
         or re.search(rf"\bzu\s+({words})\b", t) or re.search(rf"\b({words})\s+of\s+us\b", t))
    n = max(n or 0, num[m.group(1)] if m else 0, next((v for w, v in (("zu sechst", 6), ("zu siebt", 7), ("zu acht", 8)) if w in t), 0))
    k = re.search(rf"\b({words})\s*(?:große[nr]?\s+|schwere[nr]?\s+|big\s+|large\s+|heavy\s+)?(?:koffer|taschen|kisten|kartons|suitcases|bags|cases|boxes)", t)
    return (5 if n == 4 else n), (num[k.group(1)] if k else 3 if many else 0)


def _counter(c: dict) -> dict | None:
    """Gegenvorschlag zu einer Anfrage über den Firmenregeln: das Auto, das Orca innerhalb der Regeln vorschlagen würde und das
    die erkennbaren Anforderungen der Fahrt erfüllt (Sitze und Koffer aus den Antworten zur Fahrt, aus gemerkten Vorlieben und
    aus der Begründung). Der Preis rechnet Schutz, Kilometer und Extras der Anfrage mit. None, wenn es kein sinnvolles gibt."""
    b = c["booking"]
    cur, days = b["offer"], max(1, b["days"])
    want, info, src = _wants(c), c.get("trip_info") or {}, []
    if info.get("passengers") or info.get("bags"):
        src.append("trip answers")
    if any(_need(c)[k] for k in ("automatic", "bags", "seats")):
        src.append("remembered preferences")
    seats, bags = _note_needs(c.get("note") or "")
    if seats > want["seats"] or bags > want["bags"]:
        src.append("reason")
        want["seats"], want["bags"] = max(want["seats"], seats), max(want["bags"], bags)
    rest = b["price_total"] - cur["price_total"]  # Schutz, Kilometerpaket und Extras bleiben, wie sie angefragt sind
    limit = G.get("max_price_per_day")
    pool = [o for o in _loaded(b)[0] if o["compliant"] and o["id"] != cur["id"] and _pref_ok(o, want)
            and (not limit or (o["price_total"] + rest) / days <= limit + 0.005)]
    best = _choose(pool, c) if pool else None
    if not best:
        return None
    total = round(best["price_total"] + rest, 2)
    saving = round(b["price_total"] - total, 2)
    if saving < 1:  # kein Gegenvorschlag, wenn er nichts spart
        return None
    keep = ("id", "acriss", "title", "subtitle", "image", "price_day", "price_total", "passengers", "bags", "transmission", "automatic", "electric", "group")
    return {"offer": {k: best.get(k) for k in keep}, "price_total": total, "saving": saving,
            "requested": {"title": cur["title"], "price_total": b["price_total"]},
            "needs": {"seats": want["seats"], "bags": want["bags"], "automatic": want["automatic"], "from": src}}


def counter(c: dict, comment: str = "") -> dict:
    """Der Chef nimmt den Gegenvorschlag: das Auto in der Buchung wird getauscht, danach läuft die normale Freigabe
    mit Reservierung über decide. Die Reisende liest im Chat, welches Auto es statt ihres Wunsches geworden ist und warum."""
    with LOCK:
        a = c.get("approval") or {}
        k = a.get("counter")
        if c["status"] != "pending" or not k:
            raise ValueError("There's no counter-proposal for this booking.")
        b = c["booking"]
        pool = (_safe(lambda: offers_for(b, full=True)) or []) + _loaded(b)[0]
        o = (next((x for x in pool if x["id"] == k["offer"]["id"]), None)
             or next((x for x in pool if x["title"] == k["offer"]["title"] and x["acriss"] == k["offer"]["acriss"]), None))
        if not o:
            raise ValueError(f"The {k['offer']['title']} is no longer available at SIXT. You can approve or decline the request.")
        old, before = b["offer"], _snap(b)
        b["offer"] = o
        _finish(c)
        after = _snap(b)
        b["changed"] = [x for x in after if after[x] != before[x]]
        saving = round(k["requested"]["price_total"] - b["price_total"], 2)
        need = k["needs"]
        fits = " and ".join(x for x in (f"{o['passengers']} seats" if need["seats"] else "", f"{o['bags']} bags" if need["bags"] else "") if x)
        why = ("It fits the company rules" + (f", has everything your trip needs with {fits}," if fits else "")
               + f" and costs {eur(saving)} less." + (f" His comment: \"{comment}\"." if comment else ""))
        a["countered"] = {"from": old["title"], "from_total": k["requested"]["price_total"], "to": o["title"], "saving": saving, "why": why}
        a["counter"], a["alternative"] = None, None
        c["seq"] += 1
    return decide(c, True, comment)


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .live import _step  # noqa: E402
from .util import _msg, eur  # noqa: E402
from .offers import _okey, _safe, offers_for  # noqa: E402
from .build import _choose  # noqa: E402
from .finish import _finish, _num, _refresh, _snap  # noqa: E402
from .tools import _alt_in_budget  # noqa: E402
from .questions import _NUM, _passengers_in  # noqa: E402
from .prefs import _need, _pref_ok, _wants  # noqa: E402
