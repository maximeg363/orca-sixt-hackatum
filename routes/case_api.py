"""Buchungs-Chats: Fahrten-Liste, ein Case, Nachrichten und Aktionen, Live-Protokoll, Freigaben, Entscheidungs-Stapel."""

import httpx
from fastapi import APIRouter, Body, HTTPException, Request

import cases
import rules

from .common import COMPANY, get_case
from .events import fetch_events

router = APIRouter()


@router.get("/api/cases")
def list_cases(request: Request):
    source, evs = fetch_events(request)
    cases.ensure(evs)
    order = {e["id"]: i for i, e in enumerate(evs)}
    items = [c for c in cases.CASES.values() if c["id"] in order or c.get("adhoc")]
    # Entwürfe (noch ohne Tag) oben, danach alle Fahrten nach Datum, Ad-hoc und Kalender gemischt
    items.sort(key=lambda c: (c["status"] != "draft", c["event"]["start"][:16], order.get(c["id"], -1)))
    return {"source": source, "events": len(evs), "employee": COMPANY["employee"], "company": COMPANY["company"],
            "cases": [cases.summary(c) for c in items], "preferences": cases.preferences(),
            "unread": sum((e.get("ai") or {}).get("kind") == "unknown" for e in evs)}  # Termine, die das Modell nicht lesen konnte


@router.post("/api/cases/new")
def new_case():
    """Neue Buchung ohne Termin. Ziel, Tag und Uhrzeit sammelt der Chat."""
    return cases.detail(cases.create_adhoc())


@router.delete("/api/cases/{case_id}")
def delete_case(case_id: str):
    """Eintrag aus der Fahrten-Liste löschen (Kalender bleibt unverändert)."""
    cases.dismiss(get_case(case_id))
    return {"ok": True}


@router.get("/api/cases/{case_id}")
def read_case(case_id: str):
    return cases.detail(get_case(case_id))


@router.post("/api/cases/{case_id}/messages")
def post_message(case_id: str, body: dict = Body(...)):
    """Body: { text } für eine Chatnachricht oder { action: {type, ...}, label, voice? } für Chip und Widget.
    voice: true (der Chat): die Aktion wirkt sofort, den Antworttext schreibt das Modell danach (Nachricht mit writing, Text über /activity)."""
    c = get_case(case_id)
    if c["status"] == "draft":  # Ad-hoc-Buchung: erst Ziel, Tag und Uhrzeit im Chat sammeln
        text = (body.get("text") or (body.get("action") or {}).get("text") or body.get("label") or "").strip()
        if not text:
            raise HTTPException(400, "Empty message")
        return cases.detail(cases.adhoc_chat(c, text[:1000]))
    if c["status"] == "linked":  # läuft über eine andere Fahrt: hier gibt es nichts zu ändern
        return cases.detail(cases.linked_reply(c, str(body.get("text") or body.get("label") or "").strip()[:1000]))
    if not c["booking"] or c["status"] == "preparing":  # preparing mit Buchung: das Modell schaut gerade noch auf den Vorschlag
        raise HTTPException(409, "The proposal is still being prepared")
    action = body.get("action")
    if action is not None and not isinstance(action, dict):
        raise HTTPException(400, "Invalid action")
    label = body.get("label") if isinstance(body.get("label"), str) else ""
    try:
        if action and action.get("type") == "checkout":
            cases.checkout(c)
        elif action and action.get("type") == "say":  # Antwortvorschlag des Agenten: wie eine getippte Nachricht
            said = str(action.get("text") or label or "").strip()[:1000]
            if not said:
                raise HTTPException(400, "Empty message")
            cases.chat(c, said)
        elif action:
            if label:
                c["messages"].append(cases._msg("user", label[:200]))
            cases.act(c, action, say=label[:200] if body.get("voice") is True else None)
        elif str(body.get("text") or "").strip():
            cases.chat(c, str(body["text"]).strip()[:1000])
        else:
            raise HTTPException(400, "Empty message")
    except ValueError as err:
        raise HTTPException(400, str(err))
    except (httpx.HTTPError, RuntimeError) as err:
        raise HTTPException(502, f"SIXT is not reachable: {err}")
    except (TypeError, AttributeError, KeyError) as err:
        raise HTTPException(400, f"Invalid input: {err}")
    return cases.detail(c)


@router.post("/api/cases/{case_id}/retry")
def retry_case(case_id: str):
    c = get_case(case_id)
    if c["status"] == "error":
        cases.retry(c)
    return cases.summary(c)


@router.get("/api/approvals")
def list_approvals():
    items = [c for c in cases.CASES.values() if c["approval"]]
    items.sort(key=lambda c: -c["approval"]["requested_at"])
    return {"approver": COMPANY["employee"]["approver"], "guidelines": rules.guidelines(COMPANY["employee"]["id"]), "approvals": [cases.detail(c) for c in items]}


@router.post("/api/approvals/{case_id}")
def decide_approval(case_id: str, body: dict = Body(...)):
    """Body: { decision: 'approve' | 'decline' | 'counter', comment? }. counter: der Chef gibt den Gegenvorschlag
    (approval.counter) statt des gewünschten Autos frei."""
    decision, comment = body.get("decision"), str(body.get("comment") or "")[:300]
    if decision not in ("approve", "decline", "counter"):
        raise HTTPException(400, "decision must be approve, decline or counter")
    try:
        if decision == "counter":
            return cases.detail(cases.counter(get_case(case_id), comment))
        return cases.detail(cases.decide(get_case(case_id), decision == "approve", comment))
    except ValueError as err:
        raise HTTPException(400, str(err))


@router.get("/api/cases/{case_id}/activity")
def case_activity(case_id: str):
    """Live-Protokoll: was der Agent im laufenden Zug gerade tut. { busy, steps: [Text] }"""
    return cases.activity(get_case(case_id))


# ---------- Entscheidungs-Stapel: offene Grundfragen aller Fahrten auf einmal ----------

def current_ids(request: Request) -> set | None:
    """Termine aus dem Kalender, wie /api/cases sie zeigt. Ohne Kalender zählen die Cases, die es schon gibt."""
    try:
        _, evs = fetch_events(request)
    except (HTTPException, httpx.HTTPError):
        return None
    cases.ensure(evs)
    return {e["id"] for e in evs}


@router.get("/api/decisions")
def list_decisions(request: Request):
    """Die Fragen, die Orca nicht selbst entscheiden darf, quer über alle Fahrten. Beantwortet wird über /api/cases/{id}/messages."""
    return cases.decisions(current_ids(request))


@router.post("/api/checkout-all")
def checkout_all(request: Request):
    """Bucht alle fertigen Fahrten (Status open, can_checkout) auf einmal. Antwort: die gebuchten Fahrten."""
    done = cases.checkout_all(current_ids(request))
    return {"booked": [cases.summary(c) for c in done], "count": len(done),
            "total": round(sum(c["booking"]["price_total"] for c in done), 2)}

