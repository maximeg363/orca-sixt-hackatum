"""Einstellungen der Reisenden: Konnektoren, welches Sprachmodell arbeitet (/api/llm), Gewohnheiten (Wie immer)."""

import os
import time
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request

import cases
import rules

from .auth import CLIENT_ID, CLIENT_SECRET, MAIL_SCOPE, MOCK_CALENDAR, SESSIONS, session_id
from .common import BERLIN, ENV_FILE as env

router = APIRouter()


def llm_mode() -> dict:
    """Welches Gehirn arbeitet gerade: { mode: claude | paused | gateway | mock | none, model, until }. Nie ein Schlüsselwert."""
    if cases.MOCK_LLM:
        return {"mode": "mock", "model": None, "until": None}
    if cases._claude:
        until = cases._pause["claude_until"]
        if until > time.time():  # Schlüssel abgelehnt oder Limit erreicht: solange antwortet der Regel-Agent (oder der Gateway)
            return {"mode": "paused", "model": cases.CLAUDE_MODEL, "until": datetime.fromtimestamp(until, BERLIN).strftime("%H:%M")}
        return {"mode": "claude", "model": cases.CLAUDE_MODEL, "until": None}
    if cases.LLM_KEY:
        return {"mode": "gateway", "model": cases.LLM_MODEL, "until": None}
    return {"mode": "none", "model": None, "until": None}


def connector_list(request: Request) -> list[dict]:
    sess = SESSIONS.get(session_id(request) or "", {})
    google = bool(sess)
    mail = MAIL_SCOPE in sess.get("scopes", set()) and not sess.get("mail_off")
    ready = bool(CLIENT_ID and CLIENT_SECRET)
    cal = "demo" if MOCK_CALENDAR else "connected" if google else "available" if ready else "setup"
    return [
        {"id": "calendar", "name": "Google Calendar", "kind": "Calendar", "status": cal, "account": sess.get("email") if google else None,
         "text": "Orca reads your events for the next twelve weeks and spots when you need a car.",
         "note": "Demo calendar active (MOCK_CALENDAR=1)." if MOCK_CALENDAR else None, "connect": "/auth/google?scope=calendar"},
        {"id": "mail", "name": "Gmail", "kind": "Email", "status": "connected" if mail else "available" if ready else "setup", "account": sess.get("email") if mail else None,
         "text": "Booking confirmations, invitations and plans from your inbox flow into your trips as context.",
         "note": "Read-only access.", "connect": "/auth/google?scope=mail"},
        {"id": "sixt", "name": "SIXT", "kind": "Rental cars", "status": "connected", "account": "Stage server (hackathon)",
         "text": "Branches, opening hours, cars and prices come live from the SIXT MCP server.", "note": None, "connect": None},
        {"id": "slack", "name": "Slack", "kind": "Chat", "status": "soon", "account": None,
         "text": "Plans from channels like \"Thomas is coming along\" go straight into the right booking.", "note": None, "connect": None},
        {"id": "microsoft", "name": "Microsoft 365", "kind": "Calendar and email", "status": "soon", "account": None,
         "text": "Outlook calendar and inbox for companies that do not use Google.", "note": None, "connect": None},
    ]


@router.get("/api/connectors")
def connectors(request: Request):
    return {"connectors": connector_list(request)}


@router.get("/api/llm")
def llm_status():
    """Diagnose: welches Sprachmodell antwortet auf diesem Rechner und woher der Schlüssel kommt. Zeigt nie einen Wert."""
    in_file = {}
    if env.exists():
        for line in env.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                in_file[k.strip()] = v.strip()

    def origin(name: str) -> str | None:
        v = os.environ.get(name)
        if not v:
            return None
        return ".env in diesem Ordner" if in_file.get(name) == v else "Umgebung (Shell, Terminal oder das Programm, das den Server gestartet hat)"
    keys = {n: origin(n) for n in ("ORCA_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY", "LLM_GW_API_KEY")}
    if cases.MOCK_LLM:
        chat = "Regel-Agent (MOCK_LLM=1)"
    elif cases._claude:
        chat = f"Claude via the Anthropic API ({cases.CLAUDE_MODEL}), key from {'ORCA_ANTHROPIC_API_KEY' if keys['ORCA_ANTHROPIC_API_KEY'] else 'ANTHROPIC_API_KEY'}"
    elif cases.LLM_KEY:
        chat = f"SIXT gateway ({cases.LLM_MODEL})"
    else:
        chat = "Rule agent, no key found"
    return {"chat": chat, **llm_mode(), "regeln_aus_text_und_pdf": {"claude": "Claude via the Anthropic API", "gateway": "SIXT gateway"}.get(rules.engine(), "Rule parser without a model"),
            "schluessel": {n: (o or "nicht gesetzt") for n, o in keys.items()},
            "modell_seit_start": cases.STATS}  # wie oft das Modell Eröffnungen und Antworttexte geschrieben hat, aus dem Cache kam oder die Vorlage galt


@router.post("/api/connectors/{cid}/disconnect")
def disconnect(cid: str, request: Request):
    sid = session_id(request)
    if cid == "mail" and sid:
        SESSIONS[sid]["mail_off"] = True
    elif cid == "calendar" and sid:
        SESSIONS.pop(sid, None)
    elif cid not in ("mail", "calendar"):
        raise HTTPException(400, "This source cannot be disconnected here")
    return {"connectors": connector_list(request)}


@router.get("/api/preferences")
def list_preferences():
    """Wie immer: was sich Orca für alle Fahrten gemerkt hat. { preferences: [{ id, text, kind, value, why, from, at }] }"""
    return {"preferences": cases.preferences()}


@router.delete("/api/preferences/{pref_id}")
def delete_preference(pref_id: str):
    """Vergisst eine Vorliebe. Offene Fahrten, die sie angepasst hat, gehen auf ihren Vorschlag davor zurück."""
    if not cases.forget(pref_id):
        raise HTTPException(404, "This preference no longer exists")
    return {"preferences": cases.preferences()}

