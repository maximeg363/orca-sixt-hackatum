"""Google-Login (OAuth): Sessions im Speicher und in .sessions.json, Zugriffstoken für Kalender und Gmail."""

import base64
import json
import os
import secrets
import time
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from .common import ROOT

router = APIRouter()

CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
BASE_URL = os.environ.get("BASE_URL", "http://localhost:8000")
REDIRECT_URI = f"{BASE_URL}/auth/callback"
SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
MAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"  # für den E-Mail-Sync, Token liegt in SESSIONS[sid]
# MOCK_CALENDAR=1: Demo-Kalender aus demo/calendar.json statt Google (gleicher API-Vertrag)
MOCK_CALENDAR = os.environ.get("MOCK_CALENDAR") == "1"

# ponytail: Tokens im Speicher, pro Browser-Session. Neustart = neu verbinden. DB, wenn es mehr als eine Demo wird.
SESSIONS: dict[str, dict] = {}
# Sessions überleben Neustarts (uvicorn --reload startet bei jeder Python-Änderung neu): sonst wäre nach jedem Pull der Google-Login weg.
# ponytail: Tokens im Klartext in .sessions.json (gitignored, nur lokal). Für echten Betrieb verschlüsselt oder in einer DB.
SESSION_FILE = ROOT / ".sessions.json"
if SESSION_FILE.exists():
    try:
        SESSIONS.update({k: {**v, "scopes": set(v.get("scopes", []))} for k, v in json.loads(SESSION_FILE.read_text()).items()})
    except (ValueError, AttributeError):
        pass
_saved_sessions = ""


def persist_sessions():
    """Sessions sichern, wenn sie sich geändert haben (ruft die Middleware in app.py nach jedem Request)."""
    global _saved_sessions
    data = json.dumps(SESSIONS, default=sorted, sort_keys=True)
    if data != _saved_sessions:
        SESSION_FILE.write_text(data)
        _saved_sessions = data


def session_id(request: Request) -> str | None:
    sid = request.cookies.get("sid")
    return sid if sid in SESSIONS else None


@router.get("/auth/google")
def auth_google(scope: str = ""):
    """Ohne scope: Kalender (Startbildschirm). scope=calendar oder scope=mail: aus der Konnektoren-Seite, zurück dorthin."""
    if MOCK_CALENDAR and not scope:
        return RedirectResponse("/")
    if not CLIENT_ID or not CLIENT_SECRET:
        return RedirectResponse("/?settings=connectors&error=setup" if scope else "/?error=setup")
    state = secrets.token_urlsafe(24)
    params = {
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": " ".join(["openid", "email", SCOPE] + ([MAIL_SCOPE] if scope == "mail" else [])),
        "include_granted_scopes": "true",  # bereits erteilte Zugriffe bleiben erhalten
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    resp = RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params))
    resp.set_cookie("oauth_state", state, httponly=True, samesite="lax", max_age=600)
    resp.set_cookie("oauth_next", "/?settings=connectors" if scope else "/", httponly=True, samesite="lax", max_age=600)
    return resp


@router.get("/auth/callback")
def auth_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    nxt = request.cookies.get("oauth_next") or "/"
    if error:
        return RedirectResponse(f"{nxt}{'&' if '?' in nxt else '?'}error={error}")
    if not state or state != request.cookies.get("oauth_state"):
        raise HTTPException(400, "Invalid OAuth state")
    r = httpx.post("https://oauth2.googleapis.com/token", data={
        "code": code,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "redirect_uri": REDIRECT_URI,
        "grant_type": "authorization_code",
    })
    if r.status_code != 200:
        raise HTTPException(502, f"Token exchange failed: {r.text}")
    tok = r.json()
    sid = session_id(request) or secrets.token_urlsafe(24)  # vorhandene Verbindung erweitern statt ersetzen
    SESSIONS[sid] = {
        "access_token": tok["access_token"],
        "refresh_token": tok.get("refresh_token") or SESSIONS.get(sid, {}).get("refresh_token"),
        "expires_at": time.time() + tok.get("expires_in", 3600) - 60,
        "scopes": set(tok.get("scope", "").split()),
        "email": id_email(tok.get("id_token", "")),
    }
    resp = RedirectResponse(nxt)
    resp.delete_cookie("oauth_next")
    resp.set_cookie("sid", sid, httponly=True, samesite="lax")
    resp.delete_cookie("oauth_state")
    return resp


def id_email(id_token: str) -> str | None:
    """E-Mail aus dem ID-Token, nur zur Anzeige auf der Konnektoren-Seite (Token kommt direkt von Google, keine Prüfung nötig)."""
    try:
        part = id_token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("email")
    except (IndexError, ValueError):
        return None


@router.post("/auth/logout")
def logout(request: Request):
    SESSIONS.pop(request.cookies.get("sid", ""), None)
    resp = RedirectResponse("/", status_code=303)
    resp.delete_cookie("sid")
    return resp


def access_token(sid: str) -> str:
    s = SESSIONS[sid]
    if time.time() >= s["expires_at"] and s.get("refresh_token"):
        r = httpx.post("https://oauth2.googleapis.com/token", data={
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "refresh_token": s["refresh_token"],
            "grant_type": "refresh_token",
        })
        r.raise_for_status()
        tok = r.json()
        s["access_token"] = tok["access_token"]
        s["expires_at"] = time.time() + tok.get("expires_in", 3600) - 60
    return s["access_token"]


def gmail_token() -> str | None:
    """Token irgendeiner Browser-Session mit Gmail-Zugriff (Demo: eine Person). None = nicht verbunden."""
    for sid, s in list(SESSIONS.items()):
        if MAIL_SCOPE in s.get("scopes", set()) and not s.get("mail_off"):
            try:
                return access_token(sid)
            except httpx.HTTPError:
                return None
    return None
