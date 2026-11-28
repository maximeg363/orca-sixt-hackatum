"""MVP: Google Kalender verbinden und Termine der nächsten 4 Wochen anzeigen."""

import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

# ponytail: Mini-.env-Loader statt python-dotenv
env = Path(__file__).with_name(".env")
if env.exists():
    for line in env.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
BASE_URL = os.environ.get("BASE_URL", "http://localhost:8000")
REDIRECT_URI = f"{BASE_URL}/auth/callback"
SCOPE = "https://www.googleapis.com/auth/calendar.readonly"

# ponytail: Tokens im Speicher, pro Browser-Session. Neustart = neu verbinden. DB, wenn es mehr als eine Demo wird.
SESSIONS: dict[str, dict] = {}

app = FastAPI()
app.mount("/static", StaticFiles(directory=Path(__file__).with_name("static")), name="static")


def session_id(request: Request) -> str | None:
    sid = request.cookies.get("sid")
    return sid if sid in SESSIONS else None


@app.get("/")
def index():
    return FileResponse(Path(__file__).with_name("static") / "index.html")


@app.get("/auth/google")
def auth_google():
    if not CLIENT_ID or not CLIENT_SECRET:
        return RedirectResponse("/?error=setup")
    state = secrets.token_urlsafe(24)
    params = {
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    resp = RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params))
    resp.set_cookie("oauth_state", state, httponly=True, samesite="lax", max_age=600)
    return resp


@app.get("/auth/callback")
def auth_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    if error:
        return RedirectResponse(f"/?error={error}")
    if not state or state != request.cookies.get("oauth_state"):
        raise HTTPException(400, "Ungültiger OAuth-State")
    r = httpx.post("https://oauth2.googleapis.com/token", data={
        "code": code,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "redirect_uri": REDIRECT_URI,
        "grant_type": "authorization_code",
    })
    if r.status_code != 200:
        raise HTTPException(502, f"Token-Tausch fehlgeschlagen: {r.text}")
    tok = r.json()
    sid = secrets.token_urlsafe(24)
    SESSIONS[sid] = {
        "access_token": tok["access_token"],
        "refresh_token": tok.get("refresh_token"),
        "expires_at": time.time() + tok.get("expires_in", 3600) - 60,
    }
    resp = RedirectResponse("/")
    resp.set_cookie("sid", sid, httponly=True, samesite="lax")
    resp.delete_cookie("oauth_state")
    return resp


@app.post("/auth/logout")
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


def simplify(e: dict) -> dict:
    start, end = e.get("start", {}), e.get("end", {})
    return {
        "id": e["id"],
        "title": e.get("summary") or "(ohne Titel)",
        "start": start.get("dateTime") or start.get("date"),
        "end": end.get("dateTime") or end.get("date"),
        "all_day": "date" in start,
        "location": e.get("location"),
        "online": bool(e.get("hangoutLink") or e.get("conferenceData")),
        "attendees": len(e.get("attendees", [])),
        "link": e.get("htmlLink"),
    }


@app.get("/api/events")
def events(request: Request):
    sid = session_id(request)
    if not sid:
        raise HTTPException(401, "Nicht verbunden")
    now = datetime.now(timezone.utc)
    r = httpx.get(
        "https://www.googleapis.com/calendar/v3/calendars/primary/events",
        headers={"Authorization": f"Bearer {access_token(sid)}"},
        params={
            "timeMin": now.isoformat(),
            "timeMax": (now + timedelta(weeks=4)).isoformat(),
            "singleEvents": "true",
            "orderBy": "startTime",
            "maxResults": 250,
        },
    )
    if r.status_code == 401:
        SESSIONS.pop(sid, None)
        raise HTTPException(401, "Verbindung abgelaufen")
    r.raise_for_status()
    return {"events": [simplify(e) for e in r.json().get("items", []) if e.get("status") != "cancelled"]}
