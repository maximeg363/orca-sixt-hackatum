"""Fahrtbeleg nach der Rückgabe (Buchungsbeleg mit Kostenstelle, keine SIXT-Rechnung)."""

import time
import sixt

from .config import COMPANY, EMP
from .state import CASES, LOCK, MORE_TOOLS, STEP_LABELS
from .tool_schema import TOOLS


# ---------- Fahrtbeleg von selbst: nach der Rückgabe liegt der Beleg mit Kostenstelle bereit ----------
# Auslöser: der Demo-Endpunkt (returned) oder das Modell mit dem Tool car_returned, wenn sie sagt, dass das Auto zurück ist.
# Der Beleg ist ein Buchungsbeleg, keine Rechnung von SIXT: Endbetrag, gefahrene Kilometer und Rückgabezeit kennt Orca nicht.


def _sixt_breakdown(c: dict) -> dict | None:
    """Echte Preisaufschlüsselung von SIXT für die gebuchte Fahrt: ein frischer, unverbindlicher Entwurf des gebuchten Angebots
    (CreateBooking, wird nie bestätigt), konfiguriert wie die Buchung, dann GetBookingSummary. Liefert { lines, total }.
    None, wenn SIXT nicht antwortet oder die Summe weder zum freigegebenen noch zum von SIXT bestätigten Preis passt: dann gelten die lokalen Positionen."""
    b = c["booking"]
    o = b["offer"]
    agreed = [b["price_total"], (c.get("approval") or {}).get("confirmed_total")]  # freigegeben, und was SIXT bei der echten Reservierung bestätigt hat

    def draft(off: dict) -> dict:
        dr = sixt.call("CreateBooking", {"offer_matrix_id": off["matrix"], "offer_id": off["id"]})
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
        return sixt.call("GetBookingSummary", {"booking_id": bid})

    if not o or not o.get("matrix"):
        return None
    sm = _safe(lambda: draft(o))
    if not sm:  # Angebote verfallen nach etwa einer Stunde: dasselbe Auto aus den aktuellen Angeboten nehmen
        fresh = _safe(lambda: offers_for(b, full=True)) or []
        same = next((x for x in fresh if x["id"] == o["id"]), None) or _same_car(fresh, o)
        sm = _safe(lambda: draft(same)) if same else None
    total = _num(sm.get("total_price")) if sm else 0
    if not sm or not any(x and abs(total - x) <= 0.5 for x in agreed):
        return None
    lines = [{"group": g.get("title") or "", "label": ln.get("description") or "", "amount": round(ln.get("amount") or 0, 2)}
             for g in sm.get("price_breakdown") or [] if g.get("type") != "TOTAL" for ln in g.get("lines") or []]
    return {"lines": lines, "total": round(total, 2)} if lines else None


def _receipt_widget(c: dict) -> dict:
    """Buchungsbeleg: Termin, Kostenstelle, Reservierung (echt oder simuliert), Preiszeilen, Freigabe-Spur, Änderungen im Spielraum,
    geplante Strecke gegen Inklusiv-Kilometer."""
    b, e, a = c["booking"], c["event"], c.get("approval") or {}
    o = b["offer"] or {}
    days = b["days"]
    plan, prot = b.get("mileage_info") or {}, b.get("protection_info") or {}
    real = _sixt_breakdown(c)
    _step("Got the price breakdown from SIXT" if real else "Put the price lines together from the booking")
    local = [{"group": "", "label": f"{o.get('title')}, {days} {'day' if days == 1 else 'days'}", "amount": o.get("price_total") or 0},
             {"group": "", "label": f"Mileage package {plan.get('title')}", "amount": plan.get("price_total") or 0},
             {"group": "", "label": f"Protection {prot.get('title')}", "amount": round((prot.get("per_day") or 0) * days, 2)},
             *[{"group": "", "label": x["title"], "amount": round(x["price"] * (days if x["per_day"] else 1), 2)} for x in b.get("extras_info") or []]]
    return {"type": "receipt", "event": e["title"], "location": e.get("location"), "traveler": EMP["name"], "company": COMPANY["company"],
            "cost_center": b["cost_center"], "project": b.get("project"), "car": o.get("title"), "station": b["station"]["title"],
            "pickup": b["pickup"], "return": b["return"], "days": days,
            "reservation": a.get("reservation"), "real": bool(a.get("real")),
            "lines": real["lines"] if real else [x for i, x in enumerate(local) if i == 0 or abs(x["amount"]) >= 0.005], "lines_real": bool(real),  # auch Abzüge (SIXT nennt manche Kilometerpakete mit Minusbetrag): die Zeilen ergeben die Summe
            "total": real["total"] if real else b["price_total"],  # mit echten Zeilen die Summe von SIXT, sonst der Preis der Buchung
            "approved_total": b["price_total"] if real and abs(real["total"] - b["price_total"]) > 0.005 else None,
            "approval": {"by": a.get("by") or "chef", "who": EMP["approver"], "at": a.get("decided_at"), "comment": a.get("comment"),
                         "note": a.get("note") or c.get("note")},
            "adjustments": c.get("adjustments") or [], "tolerance": TOLERANCE,
            "trip_km": b.get("trip_km"), "included_km": plan.get("included_km"), "mileage": plan.get("title"), "issued_at": time.time()}


def _returned_text(c: dict, w: dict, lead: str = "") -> str:
    return (f"{lead}Trip complete, the receipt is ready for accounting: cost center {c['booking']['cost_center']}, {eur(w['total'])} as agreed. "
            "You don't need to submit anything. The SIXT invoice confirms the final amount.")


def _close_questions(c: dict):
    """Die Fahrt ist gefahren: was nie beantwortet wurde, gilt wie angenommen (allein, nur Kostenstelle) und wird nicht mehr gefragt."""
    info = c.setdefault("trip_info", {})
    info.setdefault("passengers", 1)
    info.setdefault("project", None)
    c["questions"] = []  # eine abgeschlossene Fahrt hat keine offene Frage mehr


def tool_car_returned(c: dict, a: dict | None = None) -> tuple[str, list]:
    """Das Modell hat verstanden: das Auto ist zurück. Bei einer reservierten Fahrt kommt der Beleg sofort."""
    if c["status"] != "approved":
        return "This trip isn't reserved yet, so there's no rental to close and no receipt.", []
    again = bool(c.get("returned"))
    w = _receipt_widget(c)
    c["returned"] = c.get("returned") or {"at": time.time()}
    _close_questions(c)
    return ("The receipt was already there, it is shown again." if again else _returned_text(c, w)), [w]


def returned(case_id: str = "") -> dict | None:
    """Demo-Auslöser: das Auto ist zurück. Orca meldet sich in der Fahrt von selbst mit dem Beleg.
    case_id: die gewünschte Fahrt, sonst die reservierte Fahrt mit der frühesten Abholung, die noch keinen Beleg hat."""
    with LOCK:
        pool = [x for x in CASES.values() if x["status"] == "approved" and x.get("booking") and not x.get("returned")]
        c = next((x for x in pool if x["id"] == case_id), None) or min(pool, key=lambda x: x["booking"]["pickup"], default=None)
    if not c:
        return None
    w = _receipt_widget(c)  # fragt SIXT: ohne die Sperre, damit die Oberfläche nicht wartet
    with LOCK:
        if c.get("returned") or c["status"] != "approved":
            return c
        c["returned"] = {"at": time.time()}
        _close_questions(c)
        c["messages"].append(_msg("agent", _returned_text(c, w, "**Car returned** (demo notice). "), [w]))
        c["alert"] = True
        c["seq"] += 1
    return c


TOOLS.append(
    {"name": "car_returned", "description": "The traveller says the rental car is back at the station ('car is returned', 'I dropped it off', 'Auto ist zurück'). "
     "Only for a reserved (approved) trip: the code closes the rental and shows the receipt with the final cost. Not for questions about the return.",
     "parameters": {"type": "object", "properties": {}}})
MORE_TOOLS["car_returned"] = tool_car_returned
STEP_LABELS["car_returned"] = "Closing the rental and getting the receipt"


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .live import _step  # noqa: E402
from .util import _msg, eur  # noqa: E402
from .offers import _safe, offers_for  # noqa: E402
from .finish import _num  # noqa: E402
from .options import _same_car  # noqa: E402
from .booking import TOLERANCE  # noqa: E402
