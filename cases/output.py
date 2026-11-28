"""Ausgabe für die API (summary, detail), Neuprüfung bei Regeländerung (recheck), Löschen, Reset."""

import memory
import rules
import trips

from .config import EMP, G, LLM_KEY, _claude
from .state import CASES, LOCK, _offers, _pool


# ---------- Ausgabe für die API ----------

def summary(c: dict) -> dict:
    b = c["booking"] or {}
    o = b.get("offer") or {}
    return {"id": c["id"], "status": c["status"], "title": c["event"]["title"], "start": c["event"]["start"], "end": c["event"]["end"],
            "all_day": c["event"].get("all_day", False), "location": c["event"].get("location"), "linked_to": c["linked_to"],
            "city": ((c["event"].get("ai") or {}).get("destination") or {}).get("city"),  # Ziel laut Modell (trip_ai), nicht aus der Adresse geraten
            "car": o.get("title"), "image": o.get("image"), "price_total": b.get("price_total"),
            "open_questions": len(b.get("missing") or []), "compliant": (b.get("check") or {}).get("compliant"), "seq": c["seq"], "error": c["error"],
            "alert": bool(c.get("alert")), "done": bool(c.get("returned")),  # done: Auto zurück, der Buchungsbeleg liegt im Chat
            "updates": memory.counts(c["id"]), "sources": memory.sources_for(c["id"])}  # Punkt in der Liste (engine.py)


def detail(c: dict) -> dict:
    b = c["booking"] if c["status"] != "preparing" else None  # während _build ist die Buchung noch unvollständig
    if b:
        b = {k: v for k, v in b.items() if k != "station"}
        b["station"] = {k: v for k, v in c["booking"]["station"].items() if not k.startswith("_")}
        rs = c["booking"].get("return_station")  # nur bei Einweg gesetzt, sonst None: Rückgabe an der Abholstation
        b["return_station"] = {k: v for k, v in rs.items() if not k.startswith("_")} if rs else None
        total = b.get("price_total") or 0  # self_approve: mit Vollmacht reserviert Orca diese Buchung selbst (gleiche Bedingung wie in checkout)
        b["self_approve"] = bool(MANDATE["on"] and (b.get("check") or {}).get("compliant") and total <= MANDATE["per_trip"] and MANDATE["used"] + total <= MANDATE["per_month"])
    return {**summary(c), "event": c["event"], "plan_note": c["plan"]["note"], "booking": b, "messages": c["messages"],
            "approval": c["approval"], "employee": EMP, "note": c.get("note"), "adjustments": c.get("adjustments") or [], "tolerance": TOLERANCE,
            "agent": "claude" if _claude else "gateway" if LLM_KEY else "none", "agent_error": c.get("llm_error"),
            "preferences": preferences(), "update_list": memory.updates_for(c["id"]), "facts": memory.facts_for(c["id"])}


def recheck(what: str):
    """Nach geänderten Firmenregeln: Angebote neu prüfen und offene Fahrten im Chat informieren."""
    told = 0
    with LOCK:
        for _, lst in list(_offers.values()):
            for o in lst:
                o.update(trips.check(o, G))
        for c in CASES.values():
            b = c.get("booking")
            if not b or c["status"] not in ("open", "declined"):
                continue
            if b.get("offer"):
                b["offer"].update(trips.check(b["offer"], G))
            before = b["check"]["compliant"]
            _finish(c)
            o = b["offer"]
            if o and before != b["check"]["compliant"]:
                text = (f"{EMP['approver']} changed the company rules ({what}). "
                        + (f"Your suggestion **{o['title']}** fits now: {b['check']['reason']}." if b["check"]["compliant"]
                           else f"Your suggestion **{o['title']}** no longer fits: {b['check']['reason']}."))
                chips = [] if b["check"]["compliant"] else [{"label": "Show cars within budget", "action": {"type": "show", "what": "offers"}}]
                c["messages"].append(_msg("agent", text, chips=chips))
                told += 1
                if told <= 3:  # das Modell formuliert die Meldung, bei vielen betroffenen Fahrten nur die ersten drei (Kosten)
                    _voice(c, c["messages"][-1], f"{EMP['approver']} just changed the company rules, which affects the suggestion for this trip")
            c["seq"] += 1


rules.ON_CHANGE.append(recheck)


def cancel_reservations() -> dict:
    """Storniert alle noch offenen echten Testreservierungen (läuft im Hintergrund, mit Wiederholung)."""
    todo = [r["id"] for r in RESERVATIONS if not r["cancelled"]]
    for rid in todo:
        _cancel_real(rid)
    return {"cancelling": todo, "total": len(RESERVATIONS)}


DISMISSED: set[str] = set()  # aus Orca gelöschte Termine: der Kalender-Abgleich legt sie nicht neu an


def dismiss(c: dict):
    """Eintrag aus der Liste löschen. Der Kalender bleibt unverändert, eine echte Testreservierung wird storniert,
    ein Termin, der über diese Fahrt lief, bekommt wieder einen eigenen Vorschlag."""
    rebuild = []
    with LOCK:
        CASES.pop(c["id"], None)
        if not c.get("adhoc"):
            DISMISSED.add(c["id"])
        for r in RESERVATIONS:
            if r["case"] == c["id"] and not r["cancelled"]:
                _cancel_real(r["id"])
        for o in CASES.values():
            if o.get("linked_to") == c["id"]:
                o["linked_to"], o["status"] = None, "preparing"
                rebuild.append(o)
    for o in rebuild:
        _pool.submit(_build, o)


def reset():
    cancel_reservations()  # echte Testreservierungen wieder stornieren, wie im Briefing verlangt
    with LOCK:
        DISMISSED.clear()
        CASES.clear()
        _offers.clear()
        MANDATE["used"] = 0.0
        PREFS.clear()


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .util import _msg  # noqa: E402
from .build import _build  # noqa: E402
from .finish import _finish  # noqa: E402
from .booking import MANDATE, RESERVATIONS, TOLERANCE, _cancel_real  # noqa: E402
from .prefs import PREFS, preferences  # noqa: E402
from .llm import _voice  # noqa: E402
