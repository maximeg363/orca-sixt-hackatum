"""Zuordnungs-Engine: Signal aus irgendeiner Quelle -> Triage -> Zuordnung zu einer Fahrt -> Fakt + Update + Nachricht.

Die Engine kennt keine Quelle, nur das Signal-Format aus sources.py. Ablauf pro Signal:
1. Vorfilter (Code): Duplikate.
2. Triage (kleines Modell, nur Kopfdaten): relevant für eine Dienstreise, ja oder nein.
3. Zuordnung (Modell sieht alle offenen Fahrten, erst jetzt mit vollem Text): welche Fahrt, wie sicher, welche Fakten.
4. Anhängen (Code): Fakt mit Quelle und Zitat, Update mit Punkt in der Liste, Agenten-Nachricht im Chat.
   info = still übernommen, action = Vorschlag mit Chips, confirm = Zuordnung unsicher, Frage im Chat.

Das Modell ordnet zu und extrahiert. Was eine Änderung an Auto, Zeit und Preis bedeutet und ob sie zur Richtlinie passt,
rechnet der Code (cases.*, trips.check). Ohne Modell wird nichts zugeordnet: das Signal bleibt sichtbar "nicht zugeordnet", geraten wird nicht.
"""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import httpx

import cases
import memory
import sources
import trips

LABEL = {"gmail": "Gmail", "calendar": "Calendar", "slack": "Slack", "demo": "Demo", "api": "Inbox"}
HIGH, LOW = 0.75, 0.45          # ab HIGH direkt zuordnen, zwischen LOW und HIGH nachfragen, darunter "nicht zugeordnet"
KEYS = ("passengers", "bags", "flight", "hotel", "pickup_hint", "return_hint", "project", "note")

_work = ThreadPoolExecutor(max_workers=1)  # ein Signal nach dem anderen: schont die 60 Requests/min und hält die Reihenfolge
_llm_lock = threading.Lock()
_llm_last = [0.0]
ADAPTERS: dict[str, sources.Source] = {}   # Signal-ID -> Quelle, für body()
STATS = {"llm_calls": 0, "llm_errors": 0}


# ---------- Eingang ----------

def sink(adapter: sources.Source, sigs: list[dict]):
    """Eingang für alle Quellen. Merkt sich jedes Signal und arbeitet es im Hintergrund ab."""
    fresh = []
    for s in sigs:
        if memory.known(s["id"]):
            continue
        memory.log_signal(s)
        ADAPTERS[s["id"]] = adapter
        fresh.append(s)
    if fresh:
        _work.submit(_safe_batch, adapter, fresh)


def _wait_for_trips(limit: float = 120.0):
    """Nach einem Neustart fragt Gmail oft ab, bevor der Kalender die Fahrten wieder aufgebaut hat. Ohne Kandidaten
    würde jede Mail eine neue Fahrt anlegen. Darum warten, bis Kalenderfahrten da und fertig sind (höchstens `limit` Sekunden)."""
    end = time.time() + limit
    while time.time() < end:
        cal = [c for c in list(cases.CASES.values()) if c.get("event") and not c.get("adhoc")]
        if cal and not any(c["status"] == "preparing" for c in cal):
            return
        time.sleep(1)


def _safe_batch(adapter, sigs):
    try:
        _wait_for_trips()
        _batch(adapter, sigs)
    except Exception as err:  # die Engine darf nie den Poller oder die App mitreißen
        print(f"[engine] {type(err).__name__}: {err}")
        for s in sigs:
            if memory.SIGNALS.get(s["id"], {}).get("status") == "new":
                memory.set_signal(s["id"], status="error", why=str(err)[:160])


def _batch(adapter, sigs):
    rest = []
    for s in sigs:
        cal = (s.get("structured") or {}).get("calendar") if isinstance(s.get("structured"), dict) else None
        if cal and _calendar(s, cal):
            continue
        rest.append(s)
    if not rest:
        return
    verdicts = _triage(rest)
    for s in rest:
        v = verdicts.get(s["id"]) or {"relevant": False, "why": "no assessment"}
        if not v.get("relevant"):
            memory.set_signal(s["id"], status="irrelevant", why=v.get("why") or "not about travel")
            continue
        memory.set_signal(s["id"], why=v.get("why"), kind=v.get("kind"))
        _route(adapter, s)


# ---------- Modell ----------

def _ask(prompt: str, max_tokens: int = 600) -> dict | None:
    """Ein Aufruf an das kleine Modell, Antwort als JSON. None, wenn kein Modell da ist oder es scheitert."""
    use_claude = bool(cases._claude) and time.time() > cases._pause["claude_until"]
    if not use_claude and not cases.LLM_KEY:
        return None
    with _llm_lock:  # Abstand zwischen Aufrufen, wegen 60 Requests/min am Gateway
        wait = 1.0 - (time.time() - _llm_last[0])
        if wait > 0:
            time.sleep(wait)
        _llm_last[0] = time.time()
    STATS["llm_calls"] += 1
    try:
        if use_claude:
            # ohne Nachdenken: sonst verbraucht Haiku das Token-Budget vorher und das JSON bricht ab (stop_reason max_tokens)
            r = cases._claude.messages.create(model=cases.CLAUDE_MODEL, max_tokens=max_tokens, messages=[{"role": "user", "content": prompt}],
                                              thinking={"type": "disabled"})
            raw = "".join(getattr(x, "text", "") for x in r.content)
        else:
            r = httpx.post(f"{cases.LLM_BASE}/chat/completions", timeout=25, headers={"Authorization": f"Bearer {cases.LLM_KEY}"},
                           json={"model": cases.LLM_MODEL, "messages": [{"role": "user", "content": prompt}],
                                 "max_tokens": max_tokens, "temperature": 0})
            r.raise_for_status()
            raw = r.json()["choices"][0]["message"]["content"]
        return json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
    except Exception as err:
        STATS["llm_errors"] += 1
        print(f"[engine] Modell: {type(err).__name__}: {str(err)[:160]}")
        return None


def _trip_lines() -> str:
    lines = []
    for c in _open_cases():
        e = c["event"]
        lines.append(f"- {c['id']}: {e['title']} | {e.get('location') or '-'} | {e['start'][:16]} to {e['end'][:16]}")
    return "\n".join(lines) or "(none)"


# ---------- 2. Triage: nur Kopfdaten ----------

def _triage(sigs: list[dict]) -> dict:
    items = [{"id": s["id"], "source": s["source"], "from": s.get("author"), "subject": s.get("title"), "snippet": (s.get("snippet") or "")[:200],
              "bulk_mail": bool(s.get("bulk"))}
             for s in sigs]
    prompt = ("You sort incoming messages for a company's rental car agent. Messages may be in English or German. Relevant is anything about a business trip: "
              "flights, hotels, meetings in other places, people coming along, luggage or material, projects for a trip, reschedules and cancellations. "
              "Not relevant: ads, newsletters, private matters, internal topics with no travel link. You only see sender, subject and snippet.\n\n"
              f"Upcoming trips:\n{_trip_lines()}\n\nMessages:\n{json.dumps(items, ensure_ascii=False)}\n\n"
              'Reply with JSON only: {"items": [{"id": "...", "relevant": true, "kind": "flight|hotel|people|schedule|project|other", '
              '"why": "short reason in English"}]}')
    got = _ask(prompt, 300 + 150 * len(sigs))  # knapper bricht das JSON bei längeren Gründen ab
    out = {}
    if got:
        for it in got.get("items") or []:
            if isinstance(it, dict) and it.get("id"):
                out[it["id"]] = it
    for s in sigs:  # das Modell hat nicht geantwortet: nicht raten, sondern ehrlich vermerken
        out.setdefault(s["id"], {"relevant": False, "why": "language model not reachable, not sorted"})
    return out


# ---------- 3. Zuordnung: Kandidaten aus dem Code, Entscheidung durch das Modell ----------

def _open_cases() -> list[dict]:
    return [c for c in cases.CASES.values() if c.get("event") and c["status"] not in ("linked", "draft")]


def _profile(c: dict) -> dict:
    e, b = c["event"], c.get("booking") or {}
    return {"id": c["id"], "title": e["title"], "location": e.get("location"), "start": e["start"][:16], "end": e["end"][:16],
            "pickup": b.get("pickup"), "return": b.get("return"), "station": (b.get("station") or {}).get("title"),
            "car": (b.get("offer") or {}).get("title"), "flight": (c.get("flight_event") or {}).get("title"),
            "known": {f["key"]: f["value"] for f in memory.facts_for(c["id"]) if f["status"] == "applied"} | (c.get("trip_info") or {})}


def _route(adapter, sig: dict):
    body = adapter.body(sig)
    text = f"{sig.get('title', '')}\n{body}"
    structured = sig.get("structured")
    cands = sorted(_open_cases(), key=lambda c: c["event"]["start"])[:20]  # alle offenen Fahrten: welche passt, entscheidet das Modell
    today = datetime.now(cases.TZ).date()
    prompt = (f"Today is {sources.WEEKDAYS[today.weekday()]}, {today.isoformat()}. You match a message to a business trip and extract facts. "
              "The message may be in English or German.\n\n"
              f"Message (source {sig['source']}, from {sig.get('author') or '-'}):\n{text[:3000]}\n"
              + (f"Structured data: {json.dumps(structured, ensure_ascii=False)[:1500]}\n" if structured else "")
              + f"\nCandidates:\n{json.dumps([_profile(c) for c in cands], ensure_ascii=False)}\n\n"
              "Rules: trip_id is the id of a candidate, \"new\" if the message describes a separate new trip with no candidate, otherwise null. "
              "Do not check whether the sender is genuine: forwarded mails and test mails from private addresses are normal. "
              "Decide only on content (place, date, flight, customer). If place and date match a candidate, it is not a new trip. "
              "confidence between 0 and 1. Facts only with these keys: passengers (number including the traveller), bags (true for a lot of luggage "
              "or material), flight ({number, departure: YYYY-MM-DDTHH:MM, arrival: YYYY-MM-DDTHH:MM, estimated: true if you estimated the arrival from the usual flight time because it is missing}), hotel ({city, checkin: YYYY-MM-DDTHH:MM, checkout: YYYY-MM-DDTHH:MM}), "
              "pickup_hint and return_hint (YYYY-MM-DDTHH:MM), project (text), note (text in English). Every fact with quote, a verbatim excerpt. "
              "summary: one short English sentence on what is new. new_trip only for trip_id \"new\": {title (in English), city, date: YYYY-MM-DD, start: HH:MM, end: HH:MM}.\n"
              'Reply with JSON only: {"trip_id": ..., "confidence": 0.0, "summary": "...", "facts": [{"key": "...", "value": ..., "quote": "..."}], "new_trip": null}')
    got = _ask(prompt, 700)
    ids = {c["id"] for c in cands}
    if not got or not (got.get("trip_id") in ids or got.get("trip_id") in ("new", None)):  # kein Modell oder unbrauchbare Antwort: nichts raten
        facts = _structured_facts(structured)
        memory.set_signal(sig["id"], status="unassigned", summary=_summary(sig, facts) if facts else "Language model not reachable, not assigned", facts=facts)
        return
    tid, conf = got.get("trip_id"), float(got.get("confidence") or 0)
    facts = [f for f in got.get("facts") or [] if isinstance(f, dict) and f.get("key") in KEYS]
    summary, new_trip = (got.get("summary") or "").strip(), got.get("new_trip")
    facts = _merge(facts, _structured_facts(structured))  # strukturierte Daten (JSON-LD der Buchungsbestätigung) schlagen die Lesart des Modells
    summary = summary or _summary(sig, facts)
    if tid == "new" and new_trip:
        return _new_trip(sig, new_trip, summary, facts)
    c = cases.CASES.get(tid) if tid else None
    if not c or conf < LOW:
        memory.set_signal(sig["id"], status="unassigned", summary=summary, facts=facts)
        return
    _attach(c, sig, facts, summary, conf)


def _merge(model: list, structured: list) -> list:
    by = {f["key"]: f for f in model}
    for f in structured:
        if f["key"] in ("flight", "hotel") or f["key"] not in by:
            by[f["key"]] = f
    return list(by.values())


# ---------- Strukturierte Daten (JSON-LD aus Buchungsbestätigungen): exakt, kein Freitext ----------

def _structured_facts(structured) -> list[dict]:
    out = []
    st = structured if isinstance(structured, dict) else {}
    if st.get("@type") == "FlightReservation":
        f = st.get("reservationFor") or {}
        num = f"{(f.get('airline') or {}).get('iataCode', '')} {f.get('flightNumber', '')}".strip()
        if f.get("arrivalTime"):
            out.append({"key": "flight", "value": {"number": num, "arrival": f["arrivalTime"][:16]}, "quote": f"Arrival {f['arrivalTime'][11:16]}"})
    if st.get("@type") == "LodgingReservation" and st.get("checkinDate"):
        city = ((st.get("reservationFor") or {}).get("address") or {}).get("addressLocality")
        out.append({"key": "hotel", "value": {"city": city, "checkin": st["checkinDate"][:16], "checkout": (st.get("checkoutDate") or "")[:16]},
                    "quote": f"Check-in {st['checkinDate'][:10]}, check-out {(st.get('checkoutDate') or '')[:10]}"})
    return out


NUM_WORD = {2: "two", 3: "three", 4: "four", 5: "five"}


def _summary(sig: dict, facts: list[dict]) -> str:
    """Ein kurzer Satz, was neu ist (wenn das Modell keinen liefert)."""
    by, parts = {f["key"]: f["value"] for f in facts}, []
    n, bags = by.get("passengers"), by.get("bags")
    if n and n > 1:
        parts.append(f"There are {NUM_WORD.get(n, str(n))} of you" + (" with a lot of luggage" if bags else ""))
    elif bags:
        parts.append("You have a lot of luggage or material with you")
    if isinstance(by.get("flight"), dict):
        v = by["flight"]
        parts.append(f"{v.get('number') or 'Your flight'} now lands at {v['arrival'][11:16]}")
    if isinstance(by.get("hotel"), dict):
        v = by["hotel"]
        parts.append(f"Hotel{' in ' + v['city'] if v.get('city') else ''} from {_day(v['checkin'])}" + (f" to {_day(v['checkout'])}" if v.get("checkout") else ""))
    if by.get("project"):
        parts.append(f"This trip belongs to project {by['project']}")
    if by.get("note"):
        parts.append(str(by["note"]))
    return ". ".join(parts) if parts else (sig.get("title") or "New information")


def _day(iso: str) -> str:
    try:
        return cases._when(iso) if "T" in iso else cases._day(datetime.fromisoformat(iso))
    except ValueError:
        return iso


# ---------- 4. Anhängen: Fakt, Update, Nachricht ----------

def _source_tag(sig: dict, quote: str) -> dict:
    return {"kind": sig["source"], "label": f"From {LABEL.get(sig['source'], sig['source'].title())}", "author": sig.get("author"),
            "title": sig.get("title"), "quote": (quote or "")[:240], "link": sig.get("link"), "demo": bool(sig.get("demo"))}


def _wait_booking(c: dict, seconds: int = 90) -> bool:
    for _ in range(seconds):
        if c.get("booking") and c["status"] != "preparing":
            return True
        if c["status"] == "error":
            return False
        time.sleep(1)
    return bool(c.get("booking"))


def _wait_rebuild(cal: dict, since: float = 0.0, seconds: int = 90) -> tuple[dict | None, bool | None]:
    """Nach einer Terminänderung: die Fahrt, wie sie jetzt gilt, und ob ihr Vorschlag für den geänderten Termin neu gebaut wurde.
    Der Kalender meldet die Änderung oft, bevor ensure die Fahrt neu baut: so lange warten, statt die alten Zeiten als neu zu melden."""
    key = (cal["start"], cal["end"], cal.get("location"))
    for _ in range(seconds):
        c = cases.CASES.get(cal["event_id"])
        if not c or c["status"] == "error":
            return None, False
        ready = c.get("booking") and c["status"] != "preparing"
        if ready and c.get("built_for") == key and c.get("built_at", 0) >= since - 2:  # nach der Änderung für genau diesen Termin gebaut
            return c, True
        if ready and (c["event"]["start"], c["event"]["end"], c["event"].get("location")) == key:
            return c, False  # nur der Titel hat sich geändert: es gab nichts neu zu rechnen
        time.sleep(1)
    return cases.CASES.get(cal["event_id"]), None  # noch nicht neu gebaut: die Meldung nennt keine Zeiten


def _round15(d: datetime) -> datetime:
    d = d.replace(second=0, microsecond=0)
    return d + timedelta(minutes=(15 - d.minute % 15) % 15)


def _changes(c: dict, facts: list[dict]) -> tuple[str, dict, list[str]]:
    """Was die Fakten an der Buchung ändern würden. level info = gefahrlos, action = Auto, Zeit oder Preis ändern sich."""
    b = c.get("booking")
    if not b:
        return "info", {}, []
    ch, lines, level = {}, [], "info"
    by = {f["key"]: f["value"] for f in facts}
    n, bags = by.get("passengers"), bool(by.get("bags"))
    if n or bags:
        n = int(n or (c.get("trip_info") or {}).get("passengers") or 1)
        value = "4" if n >= 3 else "bags" if bags else str(n)
        seats, need_bags = (5 if value == "4" else max(n, 1)), (3 if bags or value == "4" else 0)  # wie _trip_answer
        o = b.get("offer") or {}
        ch["passengers"], ch["people"] = value, n  # people: die genaue Zahl, value nur die Größenklasse für _trip_answer
        if (o.get("passengers") or 0) >= seats and (o.get("bags") or 0) >= need_bags:
            lines.append(f"The **{o.get('title')}** has {o.get('passengers')} seats and room for {o.get('bags')} bags, so it still fits.")
        else:
            level = "action"
            lines.append(f"The **{o.get('title')}** is too small for that. I would switch to a bigger car.")
    pickup, ret = by.get("pickup_hint"), by.get("return_hint")
    fl, guess = by.get("flight") if isinstance(by.get("flight"), dict) else {}, ""
    arr = fl.get("arrival")
    if not arr and fl.get("departure"):  # nur neue Abflugzeit bekannt: Ankunft grob schätzen
        try:
            arr, fl["estimated"] = (datetime.fromisoformat(fl["departure"][:16]) + timedelta(minutes=105)).strftime("%Y-%m-%dT%H:%M"), True
        except ValueError:
            arr = None
    if arr and c.get("flight"):
        try:
            pickup = _round15(datetime.fromisoformat(arr[:16]) + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M")
            guess = f" Landing expected around {arr[11:16]} (estimated)." if fl.get("estimated") else f" Landing at {arr[11:16]}."
        except ValueError:
            pass
    if isinstance(by.get("hotel"), dict):
        h = by["hotel"]
        if h.get("checkin") and h["checkin"][:10] < b["pickup"][:10]:
            pickup = (datetime.fromisoformat(h["checkin"][:16]) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
        if h.get("checkout") and h["checkout"][:10] > b["return"][:10]:
            ret = (datetime.fromisoformat(h["checkout"][:16]) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    if pickup and abs((datetime.fromisoformat(pickup) - datetime.fromisoformat(b["pickup"])).total_seconds()) > 600:
        ch["pickup"], level = pickup, "action"
        lines.append(f"I would move pickup to **{cases._when(pickup)}** (was {cases._when(b['pickup'])}).{guess}")
    if ret and abs((datetime.fromisoformat(ret) - datetime.fromisoformat(b["return"])).total_seconds()) > 600:
        ch["return"], level = ret, "action"
        lines.append(f"I would move the return to **{cases._when(ret)}** (was {cases._when(b['return'])}).")
    if by.get("project"):
        ch["project"] = str(by["project"])[:80]
    return level, ch, lines


def _post(c: dict, sig: dict, text: str, quote: str, chips: list | None = None) -> dict:
    with cases.LOCK:
        m = cases._msg("agent", text, chips=chips)
        m["source"] = _source_tag(sig, quote)
        c["messages"].append(m)
        c["seq"] += 1
    return m


def _attach(c: dict, sig: dict, facts: list[dict], summary: str, conf: float):
    for f in facts:
        memory.add_fact(c["id"], f["key"], f["value"], f.get("quote") or "", sig["source"], sig["id"])
    memory.set_signal(sig["id"], status="assigned", case_id=c["id"], summary=summary, confidence=round(conf, 2))
    quote = next((f.get("quote") for f in facts if f.get("quote")), None) or (sig.get("snippet") or "")[:160]
    if not _wait_booking(c):
        memory.add_update(c["id"], sig, summary, quote, "info", "applied", {})
        _post(c, sig, f"{summary.rstrip('.')}. I will take this into account as soon as the proposal is ready.", quote)
        return
    if conf < HIGH:
        u = memory.add_update(c["id"], sig, summary, quote, "action", "confirm", {})
        _post(c, sig, f"{summary.rstrip('.')}. Does this belong to this trip?", quote,
              [{"label": "Yes, it belongs here", "action": {"type": "signal_confirm", "update": u["id"]}},
               {"label": "No, it does not", "action": {"type": "signal_dismiss", "update": u["id"]}}])
        return
    _propose(c, sig, summary, quote, facts)


def _propose(c: dict, sig: dict, summary: str, quote: str, facts: list[dict], u: dict | None = None):
    level, ch, lines = _changes(c, facts)
    if u is None:
        u = memory.add_update(c["id"], sig, summary, quote, level, "open", ch)
    else:
        u.update(level=level, state="open", changes=ch)
    if level == "info":
        if ch:  # gefahrlos: direkt übernehmen, wie ein Klick auf "Übernehmen"
            cases.act(c, {"type": "signal_apply", "update": u["id"], "auto": True})
            with cases.LOCK:
                last = c["messages"][-1]
                last["text"] = f"{summary.rstrip('.')}. " + (last.get("text") or "")
                last["source"] = _source_tag(sig, quote)
        else:
            u["state"] = "applied"
            memory.set_facts(sig["id"], c["id"], "applied")
            _post(c, sig, f"{summary.rstrip('.')}. Noted for this trip.", quote)
        return
    _post(c, sig, f"{summary.rstrip('.')}. " + " ".join(lines), quote,
          [{"label": "Apply", "action": {"type": "signal_apply", "update": u["id"]}},
           {"label": "Keep as is", "action": {"type": "signal_dismiss", "update": u["id"]}}])


def _new_trip(sig: dict, nt: dict, summary: str, facts: list[dict]):
    """Eine Nachricht beschreibt eine Reise, für die es noch keinen Termin gibt: Fahrt anlegen und Vorschlag bauen."""
    try:
        day = datetime.fromisoformat(nt["date"]).date()
        start = datetime.combine(day, datetime.strptime(nt.get("start") or "09:00", "%H:%M").time(), cases.TZ)
        end = datetime.combine(day, datetime.strptime(nt.get("end") or "11:00", "%H:%M").time(), cases.TZ)
    except (KeyError, ValueError, TypeError):
        memory.set_signal(sig["id"], status="unassigned", summary=summary)
        return
    if end <= start:
        end = start + timedelta(hours=2)
    c = cases.create_adhoc()
    e = {"id": c["id"], "title": nt.get("title") or f"Trip to {nt.get('city')}", "start": start.isoformat(), "end": end.isoformat(),
         "all_day": False, "location": nt.get("city"), "online": False, "attendees": 0, "link": sig.get("link")}
    cases.understand([e])  # das Modell entscheidet, ob der neue Termin ein Auto braucht, und setzt das Ziel
    if not trips.classify(e, cases.COMPANY)["needs_car"]:
        with cases.LOCK:
            cases.CASES.pop(c["id"], None)
        memory.set_signal(sig["id"], status="irrelevant", why="This event does not need a car")
        return
    quote = (sig.get("snippet") or "")[:160]
    with cases.LOCK:
        c["event"], c["plan"], c["status"] = e, trips.plan(e, [e], cases.COMPANY), "preparing"
        m = cases._msg("agent", f"**{e['title']}** on {cases._when(e['start'])}. "
                                "There is nothing in your calendar for it yet, so I am building a proposal for you.")
        m["source"] = _source_tag(sig, quote)
        c["messages"] = [m]
        c["seq"] += 1
    memory.set_signal(sig["id"], status="assigned", case_id=c["id"], summary=summary, confidence=1.0)
    memory.add_update(c["id"], sig, f"New trip detected: {e['title']}", quote, "info", "applied", {})
    cases._pool.submit(cases._build, c)


# ---------- Kalender: eigene Abkürzung, weil der Termin selbst die Fahrt ist ----------

def _calendar(sig: dict, cal: dict) -> bool:
    """True, wenn das Kalendersignal hier erledigt ist. Andere (z. B. neuer Flug-Termin) laufen normal durch die Engine."""
    c = cases.CASES.get(cal["event_id"])
    if cal["needs_car"] and cal["change"] == "created":
        memory.set_signal(sig["id"], status="assigned", case_id=cal["event_id"], summary="New off-site event, creating a trip")
        return True
    if c and cal["change"] == "updated":
        memory.set_signal(sig["id"], status="assigned", case_id=c["id"], summary="Event changed")
        try:
            since = datetime.fromisoformat(sig.get("ts") or "").timestamp()
        except ValueError:
            since = time.time()
        c, rebuilt = _wait_rebuild(cal, since)
        if not c:
            return True
        moved = bool(cal.get("old_start")) and cal["old_start"] != cal["start"]
        head = f"**{c['event']['title']}** was {'moved' if moved else 'changed'}, now {cases._when(cal['start'])}. "
        text = head + ("I'm recalculating the proposal for the new time, it will show up here." if rebuilt is None or not c.get("booking") else
                       f"I recalculated the proposal: pickup {cases._when(c['booking']['pickup'])}, return {cases._when(c['booking']['return'])}." if rebuilt
                       else f"The proposal stays as it is: pickup {cases._when(c['booking']['pickup'])}, return {cases._when(c['booking']['return'])}.")
        memory.add_update(c["id"], sig, "Event moved", sig.get("snippet") or "", "info", "applied", {})
        _post(c, sig, text, f"before: {cases._when(cal['old_start'])}" if cal.get("old_start") else "")
        return True
    if c and cal["change"] == "deleted":
        memory.set_signal(sig["id"], status="assigned", case_id=c["id"], summary="Event cancelled")
        u = memory.add_update(c["id"], sig, "Event cancelled", sig.get("snippet") or "", "action", "open", {})
        _post(c, sig, f"**{c['event']['title']}** was cancelled. Do you still need the car?", "",
              [{"label": "No, cancel the car", "action": {"type": "signal_cancel_trip", "update": u["id"]}},
               {"label": "Yes, keep it", "action": {"type": "signal_dismiss", "update": u["id"]}}])
        return True
    if cal["kind"] == "flight" and cal["change"] != "deleted":  # neuer oder geänderter Flug: normal zuordnen
        return False
    memory.set_signal(sig["id"], status="irrelevant", why="Event not related to a trip")
    return True


# ---------- Aktionen aus den Chips (laufen über cases.act, also mit Sperre und Antwort im Chat) ----------

def _act_apply(c: dict, a: dict) -> tuple[str, list]:
    u = memory.update(a.get("update", ""))
    if not u or u["state"] not in ("open", "confirm"):
        return "That is already done.", []
    ch, texts, widgets = u["changes"] or {}, [], []
    if ch.get("pickup") or ch.get("return"):
        t, w = cases.tool_times(c, ch.get("pickup"), ch.get("return"))
        texts.append(t)
        widgets += w
    if ch.get("passengers"):
        info = c.setdefault("trip_info", {})
        if ch.get("people"):
            info["passengers"] = int(ch["people"])  # vor _trip_answer: bei "viel Gepäck" zählt die genaue Zahl der Leute
        t, w = cases._trip_answer(c, "passengers", ch["passengers"])
        if ch.get("people"):
            info["passengers"] = int(ch["people"])  # "4" ist nur die Größenklasse (drei oder mehr), gemerkt wird die genaue Zahl
        texts.append(t)
        widgets += w
    if ch.get("project"):
        c.setdefault("trip_info", {})["project"] = ch["project"]
        cases._finish(c)
        texts.append(f"This trip is now booked to **{ch['project']}**.")
    u["state"] = "applied"
    if not a.get("auto"):  # von Hand übernommen: gesehen. Automatisch übernommen: der Punkt bleibt, bis die Fahrt geöffnet wird
        u["seen"] = True
    memory.set_facts(u["signal_id"], c["id"], "applied")
    return " ".join(texts) or "Done.", widgets


def _act_dismiss(c: dict, a: dict) -> tuple[str, list]:
    u = memory.update(a.get("update", ""))
    if not u or u["state"] not in ("open", "confirm"):
        return "That is already done.", []
    if u["state"] == "confirm":  # gehört nicht zu dieser Fahrt: zurück in den Eingang
        memory.move_facts(u["signal_id"], None)
        memory.set_signal(u["signal_id"], status="unassigned", case_id=None)
        text = "Got it, that does not belong to this trip. I will file it under \"Not assigned\"."
    else:
        memory.set_facts(u["signal_id"], c["id"], "rejected")
        text = "All right, the booking stays as it is."
    u["state"], u["seen"] = "dismissed", True
    return text, []


def _act_confirm(c: dict, a: dict) -> tuple[str, list]:
    u = memory.update(a.get("update", ""))
    if not u or u["state"] != "confirm":
        return "That is already done.", []
    facts = [{"key": f["key"], "value": f["value"], "quote": f["quote"]} for f in memory.facts_for(c["id"]) if f["signal_id"] == u["signal_id"]]
    level, ch, lines = _changes(c, facts)
    u.update(level=level, changes=ch, state="open")
    if level == "info":
        return _act_apply(c, {"update": u["id"]})
    c["_chips"] = [{"label": "Apply", "action": {"type": "signal_apply", "update": u["id"]}},
                   {"label": "Keep as is", "action": {"type": "signal_dismiss", "update": u["id"]}}]
    return "Thanks. " + " ".join(lines), []


def _act_cancel_trip(c: dict, a: dict) -> tuple[str, list]:
    """Termin abgesagt, Auto nicht mehr nötig: eine Reservierung wird storniert, die Fahrt steht wieder offen (löschen kann sie sie in der Liste)."""
    u = memory.update(a.get("update", ""))
    if not u or u["state"] not in ("open", "confirm"):
        return "That is already done.", []
    ap = c.get("approval") or {}
    text = "Okay, nothing is booked for this trip. You can delete it from your list."
    if c["status"] in ("pending", "approved"):
        if ap.get("real") and ap.get("reservation"):
            cases._cancel_real(ap["reservation"])
        text = (f"Done, reservation {ap['reservation']} is cancelled." if c["status"] == "approved" and ap.get("reservation")
                else f"Done, the request to {cases.EMP['approver']} is withdrawn.") + " You can delete the trip from your list."
        if c["status"] == "approved" and ap.get("by") == "orca":  # selbst gebucht: der Betrag zählt nicht mehr zur Vollmacht
            cases.MANDATE["used"] = round(max(0.0, cases.MANDATE["used"] - (ap.get("total") or 0)), 2)
        c["status"], c["approval"] = "open", None
    u["state"], u["seen"] = "applied", True
    memory.set_facts(u["signal_id"], c["id"], "applied")
    return text, []


cases.MORE_ACTS.update({"signal_cancel_trip": _act_cancel_trip, "signal_apply": _act_apply, "signal_dismiss": _act_dismiss, "signal_confirm": _act_confirm})


# ---------- Für die API ----------

def assign(signal_id: str, case_id: str) -> dict:
    """Ein nicht zugeordnetes Signal von Hand einer Fahrt geben."""
    rec, c = memory.SIGNALS.get(signal_id), cases.CASES.get(case_id)
    if not rec or not c:
        raise KeyError("Signal or trip not found")
    sig = {**rec, "snippet": rec.get("summary") or rec.get("title")}
    facts = rec.get("facts") or []
    _work.submit(_attach, c, sig, facts, rec.get("summary") or rec.get("title") or "New information", 1.0)
    return rec


def reset():
    memory.reset()
    ADAPTERS.clear()
