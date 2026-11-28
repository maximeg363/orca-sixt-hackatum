"""Backend: Google-Kalender-Login, Termine als JSON, passende SIXT-Angebote pro Termin. Kein HTML-Rendering."""

import base64
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo
import json

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

import rules
import sixt
import trips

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
MAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"  # für den E-Mail-Sync, Token liegt in SESSIONS[sid]
# MOCK_CALENDAR=1: Demo-Kalender aus demo/calendar.json statt Google (gleicher API-Vertrag)
MOCK_CALENDAR = os.environ.get("MOCK_CALENDAR") == "1"
BERLIN = ZoneInfo("Europe/Berlin")
COMPANY = json.loads(Path(__file__).with_name("demo").joinpath("company.json").read_text())

# ponytail: Tokens im Speicher, pro Browser-Session. Neustart = neu verbinden. DB, wenn es mehr als eine Demo wird.
SESSIONS: dict[str, dict] = {}
# Sessions überleben Neustarts (uvicorn --reload startet bei jeder Python-Änderung neu): sonst wäre nach jedem Pull der Google-Login weg.
# ponytail: Tokens im Klartext in .sessions.json (gitignored, nur lokal). Für echten Betrieb verschlüsselt oder in einer DB.
SESSION_FILE = Path(__file__).with_name(".sessions.json")
if SESSION_FILE.exists():
    try:
        SESSIONS.update({k: {**v, "scopes": set(v.get("scopes", []))} for k, v in json.loads(SESSION_FILE.read_text()).items()})
    except (ValueError, AttributeError):
        pass
_saved_sessions = ""
LIVE_RELOAD = os.environ.get("ORCA_LIVE_RELOAD", "1") == "1"  # vor der Demo auf 0 setzen, damit ein Push die Bühne nicht neu lädt

app = FastAPI()
app.mount("/static", StaticFiles(directory=Path(__file__).with_name("static")), name="static")


@app.middleware("http")
async def dev_middleware(request: Request, call_next):
    """Frische Dateien ohne Cache (sonst zeigt v. a. Firefox nach einem Pull die alte Oberfläche) und Sessions sichern."""
    global _saved_sessions
    resp = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"
    data = json.dumps(SESSIONS, default=sorted, sort_keys=True)
    if data != _saved_sessions:
        SESSION_FILE.write_text(data)
        _saved_sessions = data
    return resp


@app.get("/api/dev/version")
def dev_version():
    """Live-Reload: neuester Änderungszeitpunkt in static/. Die Seite lädt neu, sobald er sich ändert."""
    if not LIVE_RELOAD:
        return {"v": None}
    return {"v": max(f.stat().st_mtime for f in Path(__file__).with_name("static").rglob("*") if f.is_file())}


def session_id(request: Request) -> str | None:
    sid = request.cookies.get("sid")
    return sid if sid in SESSIONS else None


@app.get("/")
def index():
    return FileResponse(Path(__file__).with_name("static") / "index.html")


@app.get("/auth/google")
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


@app.get("/auth/callback")
def auth_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    nxt = request.cookies.get("oauth_next") or "/"
    if error:
        return RedirectResponse(f"{nxt}{'&' if '?' in nxt else '?'}error={error}")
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
        "description": (e.get("description") or "")[:600],  # Kontext für das Modell beim Vorschlag (cases._think_intro)
        "link": e.get("htmlLink"),
    }


def mock_events() -> list[dict]:
    """Demo-Termine relativ zu heute, damit sie immer in den nächsten 4 Wochen liegen."""
    today = datetime.now(BERLIN).date()
    out = []
    for i, m in enumerate(json.loads(Path(__file__).with_name("demo").joinpath("calendar.json").read_text())):
        day = today + timedelta(days=m["day"])
        if m.get("all_day"):
            start, end = day.isoformat(), (today + timedelta(days=m.get("end_day", m["day"]) + 1)).isoformat()
        else:
            at = lambda hhmm: datetime.combine(day, datetime.strptime(hhmm, "%H:%M").time(), BERLIN).isoformat()
            start, end = at(m["start"]), at(m["end"])
        out.append({
            "id": f"demo-{i}",
            "title": m["title"],
            "start": start,
            "end": end,
            "all_day": bool(m.get("all_day")),
            "location": m.get("location"),
            "online": bool(m.get("online")),
            "attendees": m.get("attendees", 0),
            "description": m.get("description", ""),
            "link": None,
        })
    return out


def fetch_events(request: Request) -> tuple[str, list[dict]]:
    """(source, events) der nächsten 12 Wochen. Wirft 401, wenn kein Kalender verbunden ist."""
    if MOCK_CALENDAR:
        evs = trips.annotate(mock_events())
        CALENDAR.observe(evs, lambda e: trips.classify(e, COMPANY))
        return "demo", evs
    sid = session_id(request)
    if not sid:
        raise HTTPException(401, "Nicht verbunden")
    now = datetime.now(timezone.utc)
    r = httpx.get(
        "https://www.googleapis.com/calendar/v3/calendars/primary/events",
        headers={"Authorization": f"Bearer {access_token(sid)}"},
        params={
            "timeMin": now.isoformat(),
            "timeMax": (now + timedelta(weeks=12)).isoformat(),
            "singleEvents": "true",
            "orderBy": "startTime",
            "maxResults": 250,
        },
    )
    if r.status_code == 401:
        SESSIONS.pop(sid, None)
        raise HTTPException(401, "Verbindung abgelaufen")
    r.raise_for_status()
    evs = [simplify(e) for e in r.json().get("items", []) if e.get("status") != "cancelled"]
    trips.annotate(evs)  # Ort aus dem Titel ("Dienstreise Paris"), Termine innerhalb einer Dienstreise gehören zu ihr
    CALENDAR.observe(evs, lambda e: trips.classify(e, COMPANY))  # Änderungen seit dem letzten Abruf werden Signale
    return "google", evs


@app.get("/api/events")
def events(request: Request):
    source, evs = fetch_events(request)
    return {"source": source, "events": [{**e, "trip": trips.classify(e, COMPANY)} for e in evs]}


def simplify_offer(o: dict) -> dict:
    img = (o.get("vehicle_images_v2") or [{}])[0].get("images", [{}])[0]
    return {
        "id": o["offer_id"],
        "acriss": o["offer_id"][:4],
        "title": o["title"],
        "subtitle": o.get("subtitle"),
        "image": img.get("medium_url"),
        "price_day": o["price_per_day"]["display_amount"]["value"],
        "price_total": o["price_total"]["display_amount"]["value"],
        "currency": o["price_total"]["display_amount"]["currency_code"],
        "electric": o.get("is_electric", False),
        "passengers": o.get("passengers_count"),
        "bags": o.get("bags_count"),
        "transmission": o.get("transmission_display"),
        "group": o.get("group_type", ""),
    }


def opening_hours(loc: dict) -> tuple[str, str] | None:
    """(öffnet, schließt) als 'HH:MM'. ponytail: nimmt das erste Zeitfenster, Wochentage ignoriert."""
    segs = [seg for s in loc.get("opening_hours", {}).get("summaries", []) for seg in s.get("opening_hours_segments", [])]
    return (segs[0]["start"][:5], segs[0]["end"][:5]) if segs else None


# ponytail: Angebote 10 min im Speicher, weil SIXT-Angebote schnell verfallen und der MCP nicht für Last gedacht ist
OFFER_CACHE: dict[str, tuple[float, dict]] = {}


@app.get("/api/events/{event_id}/offer")
def event_offer(event_id: str, request: Request):
    _, evs = fetch_events(request)
    e = next((x for x in evs if x["id"] == event_id), None)
    if not e:
        raise HTTPException(404, "Termin nicht gefunden")
    if not trips.classify(e, COMPANY)["needs_car"]:
        raise HTTPException(400, "Für diesen Termin ist kein Mietwagen nötig")
    key = f"{event_id}|{e['start']}"
    if key in OFFER_CACHE and time.time() - OFFER_CACHE[key][0] < 600:
        return OFFER_CACHE[key][1]
    p = trips.plan(e, evs, COMPANY)
    try:
        branch = sixt.find_branch(p["pickup_query"])
        if not branch:
            raise HTTPException(502, f"Keine SIXT-Station gefunden für {p['pickup_query']}")
        hours = opening_hours(branch)
        p = trips.fit_hours(p, *(hours or (None, None)))
        raw = sixt.offers(branch["location_id"], p["pickup"], p["return"])
    except (httpx.HTTPError, RuntimeError) as err:
        raise HTTPException(502, f"SIXT nicht erreichbar: {err}")
    g = rules.guidelines(COMPANY["employee"]["id"])
    all_offers = [{**o, **trips.check(o, g)} for o in map(simplify_offer, raw)]
    compliant = sorted((o for o in all_offers if o["compliant"]), key=lambda o: o["price_day"])
    result = {
        "event_id": event_id,
        "station": {"id": branch["location_id"], "title": branch["title"], "type": branch.get("type"), "hours": f"{hours[0]} bis {hours[1]} Uhr" if hours else None},
        "pickup": p["pickup"],
        "return": p["return"],
        "note": p["note"],
        "suggestion": (compliant or all_offers or [None])[0],
        "alternatives": compliant[1:4],
        "guidelines": g,
        "employee": COMPANY["employee"],
    }
    OFFER_CACHE[key] = (time.time(), result)
    return result


# ---------- Buchungs-Chats: ein Case pro Auswärtstermin (Logik in cases.py) ----------

from fastapi import Body  # noqa: E402

import cases  # noqa: E402  (nach dem .env-Loader, liest LLM_GW_API_KEY)
import engine  # noqa: E402
import memory  # noqa: E402
import sources  # noqa: E402


# ---------- Quellen und Zuordnungs-Engine: Quelle -> Signal -> Engine -> Fahrt ----------

def gmail_token() -> str | None:
    """Token irgendeiner Browser-Session mit Gmail-Zugriff (Demo: eine Person). None = nicht verbunden."""
    for sid, s in list(SESSIONS.items()):
        if MAIL_SCOPE in s.get("scopes", set()) and not s.get("mail_off"):
            try:
                return access_token(sid)
            except httpx.HTTPError:
                return None
    return None


CALENDAR = sources.CalendarSource()
DEMO_SIGNALS = sources.DemoSource()
API_SOURCE = sources.Source()  # Signale von außen (POST /api/signals), Text steht schon im Signal
API_SOURCE.name = "api"
API_SOURCE.body = lambda sig: sig.get("text") or sig.get("snippet") or ""
sources.start_poller([CALENDAR, DEMO_SIGNALS, sources.GmailSource(gmail_token)], engine.sink)


@app.get("/api/signals")
def list_signals():
    """Eingang: alle Signale mit Status new | irrelevant | unassigned | assigned | dismissed | error, neueste zuerst."""
    return {"signals": memory.signals(), "stats": engine.STATS}


@app.post("/api/signals")
def post_signal(body: dict = Body(...)):
    """Signal von außen, z. B. Slack-Bot: { source, text, author?, title?, ts?, link? }"""
    text = str(body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "text fehlt")
    sig = {"id": f"{body.get('source') or 'api'}:{secrets.token_hex(4)}", "source": str(body.get("source") or "api")[:20],
           "author": body.get("author"), "title": body.get("title") or text[:80], "ts": body.get("ts"), "link": body.get("link"),
           "snippet": text[:200], "text": text[:6000]}
    engine.sink(API_SOURCE, [sig])
    return {"id": sig["id"]}


@app.post("/api/signals/{signal_id}/assign")
def assign_signal(signal_id: str, body: dict = Body(...)):
    """Nicht zugeordnetes Signal von Hand einer Fahrt geben: { case_id }"""
    try:
        return engine.assign(signal_id, str(body.get("case_id") or ""))
    except KeyError as err:
        raise HTTPException(404, str(err))


@app.post("/api/cases/{case_id}/seen")
def case_seen(case_id: str):
    """Fahrt wurde angesehen: neue Infos gelten als gelesen. Offene Entscheidungen bleiben markiert."""
    get_case(case_id)
    memory.mark_seen(case_id)
    return {"updates": memory.counts(case_id)}


@app.get("/api/demo/signals")
def demo_signals():
    return {"signals": [{"key": s["key"], "source": s["source"], "title": s["title"]} for s in DEMO_SIGNALS.items()],
            "played": sorted(DEMO_SIGNALS.played)}


@app.post("/api/demo/signals")
def demo_play(key: str = ""):
    """Demo-Auslöser (Strg+Umschalt+M): das nächste oder das genannte aufgezeichnete Signal kommt herein."""
    s = DEMO_SIGNALS.play(key or None)
    if not s:
        raise HTTPException(404, "Keine weiteren Demo-Signale")
    return {"key": s["key"], "source": s["source"], "title": s["title"]}


def get_case(case_id: str) -> dict:
    c = cases.CASES.get(case_id)
    if not c:
        raise HTTPException(404, "Fahrt nicht gefunden")
    return c


@app.get("/api/cases")
def list_cases(request: Request):
    source, evs = fetch_events(request)
    cases.ensure(evs)
    order = {e["id"]: i for i, e in enumerate(evs)}
    items = sorted((c for c in cases.CASES.values() if c["id"] in order), key=lambda c: order[c["id"]])
    adhoc = sorted((c for c in cases.CASES.values() if c.get("adhoc")), key=lambda c: (c["status"] != "draft", c["event"]["start"]))
    items = adhoc + items  # Ad-hoc-Buchungen oben, Entwürfe zuerst
    return {"source": source, "events": len(evs), "employee": COMPANY["employee"], "company": COMPANY["company"],
            "cases": [cases.summary(c) for c in items], "preferences": cases.preferences()}


@app.post("/api/cases/new")
def new_case():
    """Neue Buchung ohne Termin. Ziel, Tag und Uhrzeit sammelt der Chat."""
    return cases.detail(cases.create_adhoc())


@app.delete("/api/cases/{case_id}")
def delete_case(case_id: str):
    """Eintrag aus der Fahrten-Liste löschen (Kalender bleibt unverändert)."""
    cases.dismiss(get_case(case_id))
    return {"ok": True}


@app.get("/api/cases/{case_id}")
def read_case(case_id: str):
    return cases.detail(get_case(case_id))


@app.post("/api/cases/{case_id}/messages")
def post_message(case_id: str, body: dict = Body(...)):
    """Body: { text } für eine Chatnachricht oder { action: {type, ...}, label, voice? } für Chip und Widget.
    voice: true (der Chat): die Aktion wirkt sofort, den Antworttext schreibt das Modell danach (Nachricht mit writing, Text über /activity)."""
    c = get_case(case_id)
    if c["status"] == "draft":  # Ad-hoc-Buchung: erst Ziel, Tag und Uhrzeit im Chat sammeln
        text = (body.get("text") or (body.get("action") or {}).get("text") or body.get("label") or "").strip()
        if not text:
            raise HTTPException(400, "Leere Nachricht")
        return cases.detail(cases.adhoc_chat(c, text[:1000]))
    if not c["booking"] or c["status"] == "preparing":  # preparing mit Buchung: das Modell schaut gerade noch auf den Vorschlag
        raise HTTPException(409, "Der Vorschlag wird noch vorbereitet")
    action = body.get("action")
    if action is not None and not isinstance(action, dict):
        raise HTTPException(400, "Ungültige Aktion")
    label = body.get("label") if isinstance(body.get("label"), str) else ""
    try:
        if action and action.get("type") == "checkout":
            cases.checkout(c)
        elif action and action.get("type") == "say":  # Antwortvorschlag des Agenten: wie eine getippte Nachricht
            said = str(action.get("text") or label or "").strip()[:1000]
            if not said:
                raise HTTPException(400, "Leere Nachricht")
            cases.chat(c, said)
        elif action:
            if label:
                c["messages"].append(cases._msg("user", label[:200]))
            cases.act(c, action, say=label[:200] if body.get("voice") is True else None)
        elif str(body.get("text") or "").strip():
            cases.chat(c, str(body["text"]).strip()[:1000])
        else:
            raise HTTPException(400, "Leere Nachricht")
    except ValueError as err:
        raise HTTPException(400, str(err))
    except (httpx.HTTPError, RuntimeError) as err:
        raise HTTPException(502, f"SIXT nicht erreichbar: {err}")
    except (TypeError, AttributeError, KeyError) as err:
        raise HTTPException(400, f"Ungültige Eingabe: {err}")
    return cases.detail(c)


@app.post("/api/cases/{case_id}/retry")
def retry_case(case_id: str):
    c = get_case(case_id)
    if c["status"] == "error":
        cases.retry(c)
    return cases.summary(c)


@app.get("/api/approvals")
def list_approvals():
    items = [c for c in cases.CASES.values() if c["approval"]]
    items.sort(key=lambda c: -c["approval"]["requested_at"])
    return {"approver": COMPANY["employee"]["approver"], "guidelines": rules.guidelines(COMPANY["employee"]["id"]), "approvals": [cases.detail(c) for c in items]}


@app.post("/api/approvals/{case_id}")
def decide_approval(case_id: str, body: dict = Body(...)):
    """Body: { decision: 'approve' | 'decline' | 'counter', comment? }. counter: der Chef gibt den Gegenvorschlag
    (approval.counter) statt des gewünschten Autos frei."""
    try:
        if body.get("decision") == "counter":
            return cases.detail(cases.counter(get_case(case_id), (body.get("comment") or "")[:300]))
        return cases.detail(cases.decide(get_case(case_id), body.get("decision") == "approve", (body.get("comment") or "")[:300]))
    except ValueError as err:
        raise HTTPException(400, str(err))


# ---------- Konnektoren: welche Quellen verbunden sind ----------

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


def llm_tile() -> dict:
    """Kachel "Sprachmodell" bei den Konnektoren: ehrlicher Status, label ersetzt den Standardtext des Status."""
    m = llm_mode()
    base = {"id": "llm", "name": "Sprachmodell", "kind": "Orcas Gehirn", "connect": None}
    setup = "Einrichten: ORCA_ANTHROPIC_API_KEY oder LLM_GW_API_KEY in die .env eintragen (siehe .env.example und README), dann den Server neu starten."
    if m["mode"] == "claude":
        return {**base, "status": "connected", "label": "Claude verbunden", "account": m["model"],
                "text": "Claude versteht, was du schreibst, denkt bei jedem Vorschlag mit und formuliert Orcas Antworten. Ob eine Buchung zu den Firmenregeln passt, entscheidet immer der Code.",
                "note": "Anthropic API. Prüfseite: /api/llm"}
    if m["mode"] == "paused":
        return {**base, "status": "demo", "label": "Claude pausiert", "account": m["model"],
                "text": f"Der Schlüssel wurde abgelehnt oder das Limit ist erreicht. Bis {m['until']} Uhr antwortet Orca nach festen Regeln, danach versucht es Claude wieder.",
                "note": "Prüfseite: /api/llm"}
    if m["mode"] == "gateway":
        return {**base, "status": "connected", "label": "SIXT-Gateway", "account": m["model"],
                "text": "Ein Modell über den SIXT-LLM-Gateway versteht freie Sätze im Chat und liest Firmenregeln aus Satz und PDF. Vorschläge und Antworten auf Klicks kommen aus festen Vorlagen.",
                "note": "Mit ORCA_ANTHROPIC_API_KEY in der .env denkt Claude auch bei den Vorschlägen mit."}
    how = "MOCK_LLM=1 erzwingt das (Plan B für die Bühne)." if m["mode"] == "mock" else setup
    return {**base, "status": "setup", "label": "Kein Modell", "account": None,  # die Kachel zeigt nur text: der Weg zum Modell steht deshalb dort
            "text": f"Orca antwortet nach festen Regeln. Vorschläge, Preise und Reservierungen sind trotzdem echt. {how}", "note": how}


def connector_list(request: Request) -> list[dict]:
    sess = SESSIONS.get(session_id(request) or "", {})
    google = bool(sess)
    mail = MAIL_SCOPE in sess.get("scopes", set()) and not sess.get("mail_off")
    ready = bool(CLIENT_ID and CLIENT_SECRET)
    cal = "demo" if MOCK_CALENDAR else "connected" if google else "available" if ready else "setup"
    return [
        {"id": "calendar", "name": "Google Kalender", "kind": "Kalender", "status": cal, "account": sess.get("email") if google else None,
         "text": "Orca liest deine Termine der nächsten zwölf Wochen und erkennt, wann du ein Auto brauchst.",
         "note": "Demo-Kalender aktiv (MOCK_CALENDAR=1)." if MOCK_CALENDAR else None, "connect": "/auth/google?scope=calendar"},
        {"id": "mail", "name": "Gmail", "kind": "E-Mail", "status": "connected" if mail else "available" if ready else "setup", "account": sess.get("email") if mail else None,
         "text": "Buchungsbestätigungen, Einladungen und Absprachen aus deinem Postfach fließen als Kontext in deine Fahrten ein.",
         "note": "Nur Lesezugriff.", "connect": "/auth/google?scope=mail"},
        {"id": "sixt", "name": "SIXT", "kind": "Mietwagen", "status": "connected", "account": "Stage-Server (Hackathon)",
         "text": "Stationen, Öffnungszeiten, Fahrzeuge und Preise kommen live über den SIXT MCP-Server.", "note": None, "connect": None},
        llm_tile(),  # welches Sprachmodell gerade arbeitet (oder keins)
        {"id": "slack", "name": "Slack", "kind": "Chat", "status": "soon", "account": None,
         "text": "Absprachen aus Channels wie „Thomas kommt mit“ landen direkt in der passenden Buchung.", "note": None, "connect": None},
        {"id": "microsoft", "name": "Microsoft 365", "kind": "Kalender und E-Mail", "status": "soon", "account": None,
         "text": "Outlook-Kalender und -Postfach für Firmen, die nicht mit Google arbeiten.", "note": None, "connect": None},
    ]


@app.get("/api/connectors")
def connectors(request: Request):
    return {"connectors": connector_list(request)}


@app.get("/api/llm")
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
        chat = f"Claude über die Anthropic API ({cases.CLAUDE_MODEL}), Schlüssel aus {'ORCA_ANTHROPIC_API_KEY' if keys['ORCA_ANTHROPIC_API_KEY'] else 'ANTHROPIC_API_KEY'}"
    elif cases.LLM_KEY:
        chat = f"SIXT-Gateway ({cases.LLM_MODEL})"
    else:
        chat = "Regel-Agent, kein Schlüssel gefunden"
    return {"chat": chat, **llm_mode(), "regeln_aus_text_und_pdf": {"claude": "Claude über die Anthropic API", "gateway": "SIXT-Gateway"}.get(rules.engine(), "Regel-Parser ohne Modell"),
            "schluessel": {n: (o or "nicht gesetzt") for n, o in keys.items()},
            "modell_seit_start": cases.STATS}  # wie oft das Modell Eröffnungen und Antworttexte geschrieben hat, aus dem Cache kam oder die Vorlage galt


@app.post("/api/connectors/{cid}/disconnect")
def disconnect(cid: str, request: Request):
    sid = session_id(request)
    if cid == "mail" and sid:
        SESSIONS[sid]["mail_off"] = True
    elif cid == "calendar" and sid:
        SESSIONS.pop(sid, None)
    elif cid not in ("mail", "calendar"):
        raise HTTPException(400, "Diese Quelle lässt sich hier nicht trennen")
    return {"connectors": connector_list(request)}


# ---------- Firmenregeln (Chef): firmenweit oder pro Person, einzeln, als Satz oder per PDF ----------

def rules_state() -> dict:
    people = [{"id": "company", "name": "Ganze Firma", "role": "Gilt für alle"}] + COMPANY["team"]
    for p in people:
        p["count"] = sum(1 for r in rules.RULES if r["scope"] == p["id"])
    return {"company": COMPANY["company"], "approver": COMPANY["employee"]["approver"], "people": people, "rules": rules.RULES,
            "effective": {p["id"]: rules.effective(p["id"])["lines"] for p in COMPANY["team"]},
            "groups": trips.GROUPS, "parser": "llm" if rules.engine() != "regeln" else "regeln"}


@app.get("/api/rules")
def list_rules():
    return rules_state()


@app.post("/api/rules")
def add_rule(body: dict = Body(...)):
    """Body: { scope, kind, value } für eine Regel oder { scope, text } für einen Satz in eigenen Worten."""
    scope = body.get("scope") or "company"
    understood = 1
    try:
        if (body.get("text") or "").strip():
            items, how = rules.parse(body["text"].strip()[:2000])
            understood = len(items)  # 0: der Satz ergab keine Regel. Größer als added: die Regel gilt schon
            added = rules.add_many(scope, items, "text")
        else:
            added, how = rules.add_many(scope, [(body.get("kind"), body.get("value"))]), "manuell"
    except (ValueError, TypeError) as err:
        raise HTTPException(400, str(err))
    return {**rules_state(), "added": added, "how": how, "understood": understood}


@app.post("/api/rules/pdf")
async def add_rules_pdf(request: Request, scope: str = "company", name: str = "Richtlinie.pdf"):
    """Body: die PDF-Datei als Rohdaten (kein Multipart). Regeln werden extrahiert und sofort übernommen."""
    data = await request.body()
    if not data.startswith(b"%PDF"):
        raise HTTPException(400, "Das ist keine PDF-Datei")
    if len(data) > 10_000_000:
        raise HTTPException(400, "PDF ist größer als 10 MB")
    try:
        text = rules.pdf_text(data)
    except Exception:
        raise HTTPException(400, "Die PDF konnte nicht gelesen werden")
    if len(text.strip()) < 20:
        raise HTTPException(400, "In der PDF steht kein lesbarer Text (eingescannt?)")
    items, how = rules.parse(text)
    try:
        added = rules.add_many(scope, items, "pdf")
    except ValueError as err:
        raise HTTPException(400, str(err))
    return {**rules_state(), "added": added, "how": how, "file": name[:120]}


@app.delete("/api/rules/{rule_id}")
def delete_rule(rule_id: str):
    try:
        rules.remove(rule_id)
    except ValueError as err:
        raise HTTPException(404, str(err))
    return rules_state()


@app.get("/api/cases/{case_id}/activity")
def case_activity(case_id: str):
    """Live-Protokoll: was der Agent im laufenden Zug gerade tut. { busy, steps: [Text] }"""
    return cases.activity(get_case(case_id))


@app.get("/api/preferences")
def list_preferences():
    """Wie immer: was sich Orca für alle Fahrten gemerkt hat. { preferences: [{ id, text, kind, value, why, from, at }] }"""
    return {"preferences": cases.preferences()}


@app.delete("/api/preferences/{pref_id}")
def delete_preference(pref_id: str):
    """Vergisst eine Vorliebe. Offene Fahrten, die sie angepasst hat, gehen auf ihren Vorschlag davor zurück."""
    if not cases.forget(pref_id):
        raise HTTPException(404, "Diese Vorliebe gibt es nicht mehr")
    return {"preferences": cases.preferences()}


@app.post("/api/demo/flight-cancelled")
def demo_flight_cancelled():
    """Demo-Auslöser: Flug fällt aus, der Agent plant die betroffene Fahrt von selbst um und meldet sich im Chat."""
    try:
        c = cases.flight_cancelled()
    except (httpx.HTTPError, RuntimeError) as err:
        raise HTTPException(502, f"SIXT nicht erreichbar: {err}")
    if not c:
        raise HTTPException(404, "Keine Fahrt mit Flug gefunden")
    return cases.summary(c)


@app.post("/api/demo/returned")
def demo_returned(body: dict = Body(default={})):
    """Demo-Auslöser: das Auto ist zurück. Orca meldet sich in der reservierten Fahrt von selbst mit dem Buchungsbeleg.
    Body (optional): { case_id }. Ohne Angabe die reservierte Fahrt mit der frühesten Abholung, die noch keinen Beleg hat."""
    c = cases.returned(str(body.get("case_id") or ""))
    if not c:
        raise HTTPException(404, "Keine reservierte Fahrt ohne Beleg gefunden")
    return cases.summary(c)


@app.get("/api/protection")
def protection():
    """Schutz-Entscheid des Chefs: { trips, days, uncovered, current, options: [{ key, title, text, per_day, total }] }"""
    return cases.protection_overview()


@app.post("/api/protection")
def set_protection(body: dict = Body(...)):
    """Body: { level: 'none' | 'basic' | 'smart' | 'all' }. Gilt für alle offenen Fahrten und als Standard für neue."""
    try:
        return cases.set_protection_level(str(body.get("level")))
    except ValueError as err:
        raise HTTPException(400, str(err))


@app.get("/api/mandate")
def get_mandate():
    """Vollmacht: { on, per_trip, per_month, used, covered, covered_total, open, booked_by_orca }"""
    return cases.mandate()


@app.post("/api/mandate")
def post_mandate(body: dict = Body(...)):
    """Body: { on?, per_trip?, per_month? }. Mit Vollmacht reserviert Orca regelkonforme Fahrten im Rahmen selbst."""
    num = lambda k: float(body[k]) if isinstance(body.get(k), (int, float)) else None
    return cases.set_mandate(body.get("on") if isinstance(body.get("on"), bool) else None, num("per_trip"), num("per_month"))


@app.get("/api/limit-preview")
def limit_preview(request: Request, scope: str = "company"):
    """Limit-Spiegel: was ein Tagesbudget (?max=60) für die anstehenden Fahrten bedeutet, aus den bereits geladenen SIXT-Angeboten.
    { max, trips, keep, switch, none, top: { title, price_day }, today: dasselbe für das heutige Limit oder null, today_max, offers, complete }"""
    try:
        mx = float(request.query_params.get("max", ""))
    except ValueError:
        raise HTTPException(400, "Bitte ein Budget pro Tag als Zahl angeben")
    if not 10 <= mx <= 2000:
        raise HTTPException(400, "Budget pro Tag bitte zwischen 10 und 2000 €")
    if scope != "company" and scope not in rules.TEAM:
        raise HTTPException(400, "Unbekannte Person")
    return cases.limit_preview(mx, scope)


@app.get("/api/demo/reservations")
def demo_reservations():
    """Echte Testreservierungen dieser Installation (SIXT Stage) und ob sie schon storniert sind."""
    return {"reservations": cases.RESERVATIONS}


@app.post("/api/demo/reservations/cancel")
def demo_cancel_reservations():
    return cases.cancel_reservations()


@app.post("/api/demo/reset")
def demo_reset():
    rules.reset()
    cases.reset()
    engine.reset()
    DEMO_SIGNALS.reset()
    CALENDAR.reset()
    return {"ok": True}


# ---------- Entscheidungs-Stapel: offene Grundfragen aller Fahrten auf einmal ----------

def current_ids(request: Request) -> set | None:
    """Termine aus dem Kalender, wie /api/cases sie zeigt. Ohne Kalender zählen die Cases, die es schon gibt."""
    try:
        _, evs = fetch_events(request)
    except (HTTPException, httpx.HTTPError):
        return None
    cases.ensure(evs)
    return {e["id"] for e in evs}


@app.get("/api/decisions")
def list_decisions(request: Request):
    """Die Fragen, die Orca nicht selbst entscheiden darf, quer über alle Fahrten. Beantwortet wird über /api/cases/{id}/messages."""
    return cases.decisions(current_ids(request))


@app.post("/api/checkout-all")
def checkout_all(request: Request):
    """Bucht alle fertigen Fahrten (Status open, can_checkout) auf einmal. Antwort: die gebuchten Fahrten."""
    done = cases.checkout_all(current_ids(request))
    return {"booked": [cases.summary(c) for c in done], "count": len(done),
            "total": round(sum(c["booking"]["price_total"] for c in done), 2)}


# ---------- Nachfrage-Vorschau (Sicht von SIXT) ----------

@app.get("/api/demand")
def demand(request: Request, days: int = 28):
    """Was SIXT aus den Firmen-Agenten sieht: Fahrten je Station und Abholtag, bevor sie gebucht sind.
    Echt sind die Fahrten der eigenen Firma (live aus den Cases), weitere Firmenkunden sind simuliert (simulated: true).
    Keine Namen von Personen: nur Firma, Station, Zeitraum, Fahrzeugklasse, Zustand und Wert."""
    ids = None
    try:  # wie /api/cases: Cases zu den aktuellen Terminen sicherstellen. Ohne Kalender zählen die Cases, die es schon gibt.
        _, evs = fetch_events(request)
        cases.ensure(evs)
        ids = {e["id"] for e in evs}
    except (HTTPException, httpx.HTTPError):
        pass
    return cases.demand(datetime.now(BERLIN).date(), max(7, min(days, 28)), ids)


# ponytail: Fahrzeugbilder über den eigenen Server, im Speicher gecacht. SIXT blockt manche Clients (Hotlink),
# und so bleiben die Autos sichtbar, wenn das WLAN am Demo-Tag hakt.
IMAGE_CACHE: dict[str, tuple[bytes, str]] = {}


@app.get("/api/image")
def image(u: str):
    from urllib.parse import urlparse
    from fastapi.responses import Response
    parts = urlparse(u)
    if parts.scheme != "https" or parts.hostname != "www.sixt.com" or not parts.path.startswith("/fileadmin"):
        raise HTTPException(400, "Nur Fahrzeugbilder von sixt.com")
    if u not in IMAGE_CACHE:
        try:
            r = httpx.get(u, timeout=6, follow_redirects=False)
        except httpx.HTTPError:
            raise HTTPException(502, "Bild nicht verfügbar")
        if r.status_code != 200 or not r.headers.get("content-type", "").startswith("image/"):
            raise HTTPException(502, "Bild nicht verfügbar")
        IMAGE_CACHE[u] = (r.content, r.headers["content-type"])
    body, ctype = IMAGE_CACHE[u]
    return Response(body, media_type=ctype, headers={"Cache-Control": "public, max-age=86400"})


# Kartenkacheln von OpenStreetMap über den eigenen Server: gecacht, damit die Karte im Chat auch bei schwachem WLAN steht.
TILE_CACHE: dict[str, bytes] = {}


@app.get("/api/tile/{z}/{x}/{y}.png")
def tile(z: int, x: int, y: int):
    from fastapi.responses import Response
    if not (0 <= z <= 14 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(400, "Ungültige Kachel")
    key = f"{z}/{x}/{y}"
    if key not in TILE_CACHE:
        try:
            r = httpx.get(f"https://tile.openstreetmap.org/{key}.png", timeout=6, headers={"User-Agent": "orca-hackathon-demo"})
        except httpx.HTTPError:
            raise HTTPException(502, "Karte nicht verfügbar")
        if r.status_code != 200:
            raise HTTPException(502, "Karte nicht verfügbar")
        TILE_CACHE[key] = r.content
    return Response(TILE_CACHE[key], media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})
