"""Versteckte Demo-Steuerung: Flugausfall, Auto zurück, Testreservierungen, Reset."""

import httpx
from fastapi import APIRouter, Body, HTTPException

import cases
import engine
import rules

from .events import OFFER_CACHE
from .signals import CALENDAR, DEMO_SIGNALS

router = APIRouter()


@router.post("/api/demo/flight-cancelled")
def demo_flight_cancelled():
    """Demo-Auslöser: Flug fällt aus, der Agent plant die betroffene Fahrt von selbst um und meldet sich im Chat."""
    try:
        c = cases.flight_cancelled()
    except (httpx.HTTPError, RuntimeError) as err:
        raise HTTPException(502, f"SIXT is not reachable: {err}")
    if not c:
        raise HTTPException(404, "No trip with a flight found")
    return cases.summary(c)


@router.post("/api/demo/returned")
def demo_returned(body: dict = Body(default={})):
    """Demo-Auslöser: das Auto ist zurück. Orca meldet sich in der reservierten Fahrt von selbst mit dem Buchungsbeleg.
    Body (optional): { case_id }. Ohne Angabe die reservierte Fahrt mit der frühesten Abholung, die noch keinen Beleg hat."""
    c = cases.returned(str(body.get("case_id") or ""))
    if not c:
        raise HTTPException(404, "No reserved trip without a receipt found")
    return cases.summary(c)


@router.get("/api/demo/reservations")
def demo_reservations():
    """Echte Testreservierungen dieser Installation (SIXT Stage) und ob sie schon storniert sind."""
    return {"reservations": cases.RESERVATIONS}


@router.post("/api/demo/reservations/cancel")
def demo_cancel_reservations():
    return cases.cancel_reservations()


@router.post("/api/demo/reset")
def demo_reset():
    rules.reset()
    cases.reset()
    engine.reset()
    DEMO_SIGNALS.reset()
    CALENDAR.reset()
    OFFER_CACHE.clear()
    return {"ok": True}



@router.get("/api/demo/mode")
def demo_mode():
    return cases.DEMO_MODE


@router.post("/api/demo/mode")
def set_demo_mode(body: dict = Body(...)):
    """Demo-Modus an oder aus: { on }. Danach frischer Start wie beim Reset, damit jede Fahrt ihre Eröffnung neu schreibt."""
    cases.DEMO_MODE["on"] = bool(body.get("on"))
    demo_reset()
    return cases.DEMO_MODE
