"""Quellen und Zuordnungs-Engine: Quellen-Objekte, Poller-Start, Eingang /api/signals, Demo-Signale."""

import secrets

from fastapi import APIRouter, Body, HTTPException

import engine
import memory
import sources

from .auth import gmail_token
from .common import get_case

router = APIRouter()

CALENDAR = sources.CalendarSource()
DEMO_SIGNALS = sources.DemoSource()
API_SOURCE = sources.Source()  # Signale von außen (POST /api/signals), Text steht schon im Signal
API_SOURCE.name = "api"
API_SOURCE.body = lambda sig: sig.get("text") or sig.get("snippet") or ""
sources.start_poller([CALENDAR, DEMO_SIGNALS, sources.GmailSource(gmail_token)], engine.sink)


@router.get("/api/signals")
def list_signals():
    """Eingang: alle Signale mit Status new | irrelevant | unassigned | assigned | dismissed | error, neueste zuerst."""
    return {"signals": memory.signals(), "stats": engine.STATS}


@router.post("/api/signals")
def post_signal(body: dict = Body(...)):
    """Signal von außen, z. B. Slack-Bot: { source, text, author?, title?, ts?, link? }"""
    text = str(body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "text is missing")
    sig = {"id": f"{body.get('source') or 'api'}:{secrets.token_hex(4)}", "source": str(body.get("source") or "api")[:20],
           "author": body.get("author"), "title": body.get("title") or text[:80], "ts": body.get("ts"), "link": body.get("link"),
           "snippet": text[:200], "text": text[:6000]}
    engine.sink(API_SOURCE, [sig])
    return {"id": sig["id"]}


@router.post("/api/signals/{signal_id}/assign")
def assign_signal(signal_id: str, body: dict = Body(...)):
    """Nicht zugeordnetes Signal von Hand einer Fahrt geben: { case_id }"""
    try:
        return engine.assign(signal_id, str(body.get("case_id") or ""))
    except KeyError as err:
        raise HTTPException(404, str(err))


@router.post("/api/cases/{case_id}/seen")
def case_seen(case_id: str):
    """Fahrt wurde angesehen: neue Infos gelten als gelesen. Offene Entscheidungen bleiben markiert."""
    get_case(case_id)
    memory.mark_seen(case_id)
    return {"updates": memory.counts(case_id)}


@router.get("/api/demo/signals")
def demo_signals():
    return {"signals": [{"key": s["key"], "source": s["source"], "title": s["title"]} for s in DEMO_SIGNALS.items()],
            "played": sorted(DEMO_SIGNALS.played)}


@router.post("/api/demo/signals")
def demo_play(key: str = ""):
    """Demo-Auslöser (Strg+Umschalt+M): das nächste oder das genannte aufgezeichnete Signal kommt herein."""
    s = DEMO_SIGNALS.play(key or None)
    if not s:
        raise HTTPException(404, "No more demo signals")
    return {"key": s["key"], "source": s["source"], "title": s["title"]}

