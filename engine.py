"""Zuordnungs-Engine: Signal aus irgendeiner Quelle -> Triage -> Zuordnung zu einer Fahrt -> Fakt + Update + Nachricht.

Die Engine kennt keine Quelle, nur das Signal-Format aus sources.py. Ablauf pro Signal:
1. Vorfilter (Code): Duplikate, Newsletter ohne Reisebezug.
2. Triage (kleines Modell, nur Kopfdaten): relevant für eine Dienstreise, ja oder nein.
3. Zuordnung (Modell mit Kandidaten aus dem Code, erst jetzt mit vollem Text): welche Fahrt, wie sicher, welche Fakten.
4. Anhängen (Code): Fakt mit Quelle und Zitat, Update mit Punkt in der Liste, Agenten-Nachricht im Chat.
   info = still übernommen, action = Vorschlag mit Chips, confirm = Zuordnung unsicher, Frage im Chat.

Das Modell ordnet zu und extrahiert. Was eine Änderung an Auto, Zeit und Preis bedeutet und ob sie zur Richtlinie passt,
rechnet der Code (cases.*, trips.check). Ohne Modell (MOCK_LLM=1 oder kein Key) übernehmen Regeln, gleicher Ablauf.
"""

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import httpx

import cases
import memory
import sources
import trips

LABEL = {"gmail": "Gmail", "calendar": "Kalender", "slack": "Slack", "demo": "Demo", "api": "Eingang"}
HIGH, LOW = 0.75, 0.45          # ab HIGH direkt zuordnen, zwischen LOW und HIGH nachfragen, darunter "nicht zugeordnet"
KEYS = ("passengers", "bags", "flight", "hotel", "pickup_hint", "return_hint", "project", "note")
TRAVEL = re.compile(r"flug|flight|lufthansa|hotel|reservierung|buchung|bestätigung|booking|anreise|abreise|check-?in|"
                    r"kommt mit|kommen mit|mitfahr|koffer|gepäck|muster|termin|agenda|einladung|besuch|werk|messe|"
                    r"bahn|zug|mietwagen|abholung|verschoben|projekt", re.I)
FLIGHT_NO = re.compile(r"\b([A-Z]{2})\s?(\d{2,4})\b")
DATE_DE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")
DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})")
MONTHS_DE = ["januar", "februar", "märz", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "dezember"]
DATE_DE_NAME = re.compile(r"\b(\d{1,2})\.\s*(" + "|".join(MONTHS_DE) + r"|jan|feb|mär|apr|jun|jul|aug|sep|sept|okt|nov|dez)\.?\s+(\d{4})\b", re.I)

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
        if s.get("bulk") and not TRAVEL.search(f"{s.get('title', '')} {s.get('snippet', '')}"):
            memory.set_signal(s["id"], status="irrelevant", why="Newsletter oder Werbung")
            continue
        rest.append(s)
    if not rest:
        return
    verdicts = _triage(rest)
    for s in rest:
        v = verdicts.get(s["id"]) or {"relevant": False, "why": "keine Einschätzung"}
        if not v.get("relevant"):
            memory.set_signal(s["id"], status="irrelevant", why=v.get("why") or "kein Reisebezug")
            continue
        memory.set_signal(s["id"], why=v.get("why"), kind=v.get("kind"))
        _route(adapter, s)


# ---------- Modell ----------

def _ask(prompt: str, max_tokens: int = 600) -> dict | None:
    """Ein Aufruf an das kleine Modell, Antwort als JSON. None, wenn kein Modell da ist oder es scheitert (dann Regeln)."""
    if cases.MOCK_LLM:
        return None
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
        lines.append(f"- {c['id']}: {e['title']} | {e.get('location') or '-'} | {e['start'][:16]} bis {e['end'][:16]}")
    return "\n".join(lines) or "(keine)"


# ---------- 2. Triage: nur Kopfdaten ----------

def _triage(sigs: list[dict]) -> dict:
    items = [{"id": s["id"], "source": s["source"], "from": s.get("author"), "subject": s.get("title"), "snippet": (s.get("snippet") or "")[:200]}
             for s in sigs]
    prompt = ("Du sortierst eingehende Nachrichten für den Mietwagen-Agenten einer Firma. Relevant ist alles, was eine Dienstreise betrifft: "
              "Flüge, Hotels, Termine an anderen Orten, Mitfahrer, Gepäck oder Material, Projekte zu einer Reise, Verschiebungen und Absagen. "
              "Nicht relevant: Werbung, Newsletter, Privates, interne Themen ohne Reisebezug. Du siehst nur Absender, Betreff und Anriss.\n\n"
              f"Anstehende Fahrten:\n{_trip_lines()}\n\nNachrichten:\n{json.dumps(items, ensure_ascii=False)}\n\n"
              'Antworte nur mit JSON: {"items": [{"id": "...", "relevant": true, "kind": "flight|hotel|people|schedule|project|other", '
              '"why": "kurzer Grund auf Deutsch"}]}')
    got = _ask(prompt, 300 + 150 * len(sigs))  # knapper bricht das JSON bei längeren Gründen ab
    out = {}
    if got:
        for it in got.get("items") or []:
            if isinstance(it, dict) and it.get("id"):
                out[it["id"]] = it
    for s in sigs:  # Regeln für alles, was das Modell nicht beantwortet hat
        if s["id"] not in out:
            head = f"{s.get('title', '')} {s.get('snippet', '')}"
            hit = TRAVEL.search(head) or any(_place_hit(c, head) for c in _open_cases())
            out[s["id"]] = {"relevant": bool(hit), "why": f"Stichwort „{hit.group(0)}“" if hasattr(hit, "group") else "Ort einer Fahrt" if hit else "kein Reisebezug"}
    return out


# ---------- 3. Zuordnung: Kandidaten aus dem Code, Entscheidung durch das Modell ----------

def _open_cases() -> list[dict]:
    return [c for c in cases.CASES.values() if c.get("event") and c["status"] not in ("linked", "draft")]


def _dates(text: str, structured) -> set:
    found = {datetime(int(y), int(m), int(d)).date() for d, m, y in DATE_DE.findall(text) if 1 <= int(m) <= 12 and 1 <= int(d) <= 31}
    for d, mon, y in DATE_DE_NAME.findall(text):  # "28. Januar 2027", wie in Mails von Airlines und Hotels
        m = next(i for i, n in enumerate(MONTHS_DE, 1) if n.startswith(mon.lower()[:3]))
        if 1 <= int(d) <= 31:
            try:
                found.add(datetime(int(y), m, int(d)).date())
            except ValueError:
                pass
    blob = text + " " + (json.dumps(structured, ensure_ascii=False) if structured else "")
    found |= {datetime(int(y), int(m), int(d)).date() for y, m, d in DATE_ISO.findall(blob)}
    return found


def _place_hit(c: dict, text: str) -> bool:
    t = text.lower()
    loc = (c["event"].get("location") or "").lower()
    words = {w for w in re.findall(r"[a-zäöüß]{5,}", loc) if w not in ("straße", "group", "messe", "gmbh")}
    return bool((c.get("dest") and c["dest"] in t) or any(re.search(rf"\b{re.escape(w)}\b", t) for w in words))


def _score(c: dict, text: str, structured) -> tuple[int, list]:
    e, b = c["event"], c.get("booking") or {}
    score, why = 0, []
    fe = (c.get("flight_event") or {}).get("title", "").replace(" ", "")
    nums = {a + n for a, n in FLIGHT_NO.findall(text)}
    if isinstance(structured, dict) and structured.get("@type") == "FlightReservation":
        f = structured.get("reservationFor") or {}
        nums.add(f"{(f.get('airline') or {}).get('iataCode', '')}{f.get('flightNumber', '')}")
    if fe and any(n and n in fe for n in nums):
        score, why = score + 6, why + ["Flugnummer"]
    lo = (b.get("pickup") or e["start"])[:10]
    hi = (b.get("return") or e["end"])[:10]
    lo_d = datetime.fromisoformat(lo).date() - timedelta(days=1)
    hi_d = datetime.fromisoformat(hi).date() + timedelta(days=1)
    if any(lo_d <= d <= hi_d for d in _dates(text, structured)):
        score, why = score + 3, why + ["Datum"]
    if _place_hit(c, text):
        score, why = score + 3, why + ["Ort"]
    cust = cases._customer(e["title"])
    if cust and re.search(rf"\b{re.escape(cust)}\b", text, re.I):
        score, why = score + 2, why + ["Kunde"]
    dow = sources.WEEKDAYS[datetime.fromisoformat(e["start"][:10]).weekday()].lower()
    if dow in text.lower() and not any(d for d in _dates(text, structured)):
        score, why = score + 1, why + ["Wochentag"]
    return score, why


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
    ranked = sorted(((*_score(c, text, structured), c) for c in _open_cases()), key=lambda x: (-x[0], x[2]["event"]["start"]))
    cands = [x for x in ranked if x[0] > 0][:5] or ranked[:5]
    hard = next((c for s, why, c in cands if "Flugnummer" in why), None)
    today = datetime.now(cases.TZ).date()
    prompt = (f"Heute ist {sources.WEEKDAYS[today.weekday()]}, {today.isoformat()}. Du ordnest eine Nachricht einer Dienstreise zu und liest Fakten aus.\n\n"
              f"Nachricht (Quelle {sig['source']}, von {sig.get('author') or '-'}):\n{text[:3000]}\n"
              + (f"Strukturierte Daten: {json.dumps(structured, ensure_ascii=False)[:1500]}\n" if structured else "")
              + f"\nKandidaten:\n{json.dumps([_profile(c) for _, _, c in cands], ensure_ascii=False)}\n\n"
              "Regeln: trip_id ist die id eines Kandidaten, \"new\" wenn die Nachricht eine eigene neue Reise ohne Kandidat beschreibt, sonst null. "
              "Ob der Absender echt ist, prüfst du nicht: weitergeleitete Mails und Testmails von privaten Adressen sind normal. "
              "Entscheide nur nach dem Inhalt (Ort, Datum, Flug, Kunde). Passen Ort und Datum zu einem Kandidaten, ist das kein neuer Trip. "
              "confidence zwischen 0 und 1. Fakten nur mit diesen Schlüsseln: passengers (Zahl inklusive der Reisenden), bags (true bei viel Gepäck "
              "oder Material), flight ({number, departure: YYYY-MM-DDTHH:MM, arrival: YYYY-MM-DDTHH:MM, estimated: true wenn du die Ankunft aus der üblichen Flugdauer geschätzt hast, weil sie fehlt}), hotel ({city, checkin: YYYY-MM-DDTHH:MM, checkout: YYYY-MM-DDTHH:MM}), "
              "pickup_hint und return_hint (YYYY-MM-DDTHH:MM), project (Text), note (Text). Jeder Fakt mit quote, einem wörtlichen Ausschnitt. "
              "summary: ein kurzer deutscher Satz, was neu ist. new_trip nur bei trip_id \"new\": {title, city, date: YYYY-MM-DD, start: HH:MM, end: HH:MM}.\n"
              'Antworte nur mit JSON: {"trip_id": ..., "confidence": 0.0, "summary": "...", "facts": [{"key": "...", "value": ..., "quote": "..."}], "new_trip": null}')
    got = _ask(prompt, 700)
    ids = {c["id"] for _, _, c in cands}
    if got and (got.get("trip_id") in ids or got.get("trip_id") in ("new", None)):
        tid, conf = got.get("trip_id"), float(got.get("confidence") or 0)
        facts = [f for f in got.get("facts") or [] if isinstance(f, dict) and f.get("key") in KEYS]
        summary, new_trip = (got.get("summary") or "").strip(), got.get("new_trip")
        facts = _merge(facts, _rule_facts(body, structured))  # strukturierte Daten schlagen die Lesart des Modells
    else:
        best = cands[0] if cands and cands[0][0] >= 3 else None
        tid, conf = (best[2]["id"], min(1.0, best[0] / 6)) if best else (None, 0.0)
        facts, summary, new_trip = _rule_facts(body, structured), "", None
        if not best:
            new_trip = _rule_new_trip(sig, text)
            tid = "new" if new_trip else None
    if hard:
        tid, conf = hard["id"], max(conf, 0.95)
    elif tid in (None, "new") and cands and cands[0][0] >= 6 and (len(cands) < 2 or cands[1][0] < 6):
        # Datum und Ort passen eindeutig zu einer Fahrt: der Code entscheidet, auch wenn das Modell zögert
        tid, conf, new_trip = cands[0][2]["id"], max(conf if tid else 0.0, HIGH), None
    summary = summary or _summary(sig, facts)
    if tid == "new" and new_trip:
        return _new_trip(sig, new_trip, summary, facts)
    c = cases.CASES.get(tid) if tid else None
    if not c or conf < LOW:
        memory.set_signal(sig["id"], status="unassigned", summary=summary, facts=facts)
        return
    _attach(c, sig, facts, summary, conf)


def _merge(model: list, rules: list) -> list:
    by = {f["key"]: f for f in model}
    for f in rules:
        if f["key"] in ("flight", "hotel") or f["key"] not in by:
            by[f["key"]] = f
    return list(by.values())


# ---------- Regeln (ohne Modell, und als Netz unter dem Modell für strukturierte Daten) ----------

def _rule_facts(text: str, structured) -> list[dict]:
    out = []
    st = structured if isinstance(structured, dict) else {}
    if st.get("@type") == "FlightReservation":
        f = st.get("reservationFor") or {}
        num = f"{(f.get('airline') or {}).get('iataCode', '')} {f.get('flightNumber', '')}".strip()
        if f.get("arrivalTime"):
            out.append({"key": "flight", "value": {"number": num, "arrival": f["arrivalTime"][:16]}, "quote": f"Ankunft {f['arrivalTime'][11:16]}"})
    if st.get("@type") == "LodgingReservation" and st.get("checkinDate"):
        city = ((st.get("reservationFor") or {}).get("address") or {}).get("addressLocality")
        out.append({"key": "hotel", "value": {"city": city, "checkin": st["checkinDate"][:16], "checkout": (st.get("checkoutDate") or "")[:16]},
                    "quote": f"Anreise {st['checkinDate'][:10]}, Abreise {(st.get('checkoutDate') or '')[:10]}"})
    names = re.findall(r"\b([A-ZÄÖÜ][a-zäöüß]+)\s+(?:kommt|fährt)\s+mit\b", text)
    n, bags = cases._passengers_in(text)
    if names and not n:
        n = 1 + len(set(names))
    if n and n > 1:
        m = re.search(r"[^.:\n]*\b(?:kommt|kommen|fährt|fahren)\s+mit[^.\n]*|[^.:\n]*\bzu (?:zweit|dritt|viert)[^.\n]*", text)
        out.append({"key": "passengers", "value": n, "quote": (m.group(0) if m else text[:120]).strip()})
    if bags:
        m = re.search(r"[^.,:\n]*(?:gepäck|koffer|material|messestand|muster)[^.\n]*", text, re.I)
        out.append({"key": "bags", "value": True, "quote": (m.group(0) if m else "").strip()})
    m = re.search(r"Projekt\s+([A-Z]{1,4}-?\d+(?:\s+[A-ZÄÖÜ][a-zäöü]+\s+\d+)?)", text)
    if m:
        out.append({"key": "project", "value": m.group(1).strip(), "quote": m.group(0)})
    return out


def _rule_new_trip(sig: dict, text: str) -> dict | None:
    if not re.search(r"termin|einladung|besuch|meeting", text, re.I):
        return None
    city = cases._city(text, skip=cases.COMPANY["home_city"].lower())
    d = sorted(_dates(text, None))
    t = re.search(r"\bum\s+(\d{1,2})(?:[:.](\d{2}))?\s*Uhr", text)
    if not (city and d and t):
        return None
    start = f"{int(t.group(1)):02d}:{t.group(2) or '00'}"
    end = f"{min(int(t.group(1)) + 2, 22):02d}:{t.group(2) or '00'}"
    title = re.sub(r"^(einladung|termin|re|aw|fw):\s*", "", sig.get("title") or "", flags=re.I)
    title = re.sub(r"\s+am\s+\d{1,2}\.\d{1,2}\.\d{4}$", "", title) or f"Termin in {city.title()}"
    return {"title": title, "city": city.title(), "date": d[0].isoformat(), "start": start, "end": end}


NUM_WORD = {2: "zweit", 3: "dritt", 4: "viert", 5: "fünft"}


def _summary(sig: dict, facts: list[dict]) -> str:
    """Ein kurzer Satz, was neu ist (wenn das Modell keinen liefert)."""
    by, parts = {f["key"]: f["value"] for f in facts}, []
    n, bags = by.get("passengers"), by.get("bags")
    if n and n > 1:
        parts.append(f"Ihr seid zu {NUM_WORD.get(n, str(n))}" + (" und habt viel Gepäck dabei" if bags else ""))
    elif bags:
        parts.append("Du hast viel Gepäck oder Material dabei")
    if isinstance(by.get("flight"), dict):
        v = by["flight"]
        parts.append(f"{v.get('number') or 'Dein Flug'} landet jetzt um {v['arrival'][11:16]} Uhr")
    if isinstance(by.get("hotel"), dict):
        v = by["hotel"]
        parts.append(f"Hotel{' in ' + v['city'] if v.get('city') else ''} ab {_day(v['checkin'])}" + (f" bis {_day(v['checkout'])}" if v.get("checkout") else ""))
    if by.get("project"):
        parts.append(f"Die Fahrt gehört zum Projekt {by['project']}")
    if by.get("note"):
        parts.append(str(by["note"]))
    return ". ".join(parts) if parts else (sig.get("title") or "Neue Information")


def _day(iso: str) -> str:
    try:
        return cases._when(iso) if "T" in iso else cases._day(datetime.fromisoformat(iso))
    except ValueError:
        return iso


# ---------- 4. Anhängen: Fakt, Update, Nachricht ----------

def _source_tag(sig: dict, quote: str) -> dict:
    return {"kind": sig["source"], "label": f"Aus {LABEL.get(sig['source'], sig['source'].title())}", "author": sig.get("author"),
            "title": sig.get("title"), "quote": (quote or "")[:240], "link": sig.get("link"), "demo": bool(sig.get("demo"))}


def _wait_booking(c: dict, seconds: int = 90) -> bool:
    for _ in range(seconds):
        if c.get("booking") and c["status"] != "preparing":
            return True
        if c["status"] == "error":
            return False
        time.sleep(1)
    return bool(c.get("booking"))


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
        seats, need_bags = (5 if value == "4" else max(n, 2 if value == "bags" else n)), (3 if bags or value == "4" else 0)
        o = b.get("offer") or {}
        ch["passengers"] = value
        if (o.get("passengers") or 0) >= seats and (o.get("bags") or 0) >= need_bags:
            lines.append(f"Der **{o.get('title')}** hat {o.get('passengers')} Sitze und {o.get('bags')} Koffer, das passt weiter.")
        else:
            level = "action"
            lines.append(f"Der **{o.get('title')}** ist dafür zu klein. Ich würde auf ein größeres Auto wechseln.")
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
            guess = f" Landung voraussichtlich {arr[11:16]} Uhr (geschätzt)." if fl.get("estimated") else f" Landung {arr[11:16]} Uhr."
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
        lines.append(f"Abholung würde ich auf **{cases._when(pickup)}** legen (bisher {cases._when(b['pickup'])}).{guess}")
    if ret and abs((datetime.fromisoformat(ret) - datetime.fromisoformat(b["return"])).total_seconds()) > 600:
        ch["return"], level = ret, "action"
        lines.append(f"Rückgabe würde ich auf **{cases._when(ret)}** legen (bisher {cases._when(b['return'])}).")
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
        _post(c, sig, f"{summary.rstrip('.')}. Ich berücksichtige das, sobald der Vorschlag steht.", quote)
        return
    if conf < HIGH:
        u = memory.add_update(c["id"], sig, summary, quote, "action", "confirm", {})
        _post(c, sig, f"{summary.rstrip('.')}. Gehört das zu dieser Fahrt?", quote,
              [{"label": "Ja, gehört dazu", "action": {"type": "signal_confirm", "update": u["id"]}},
               {"label": "Nein, gehört nicht dazu", "action": {"type": "signal_dismiss", "update": u["id"]}}])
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
            _post(c, sig, f"{summary.rstrip('.')}. Habe ich mir für die Fahrt gemerkt.", quote)
        return
    _post(c, sig, f"{summary.rstrip('.')}. " + " ".join(lines), quote,
          [{"label": "Übernehmen", "action": {"type": "signal_apply", "update": u["id"]}},
           {"label": "So lassen", "action": {"type": "signal_dismiss", "update": u["id"]}}])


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
    e = {"id": c["id"], "title": nt.get("title") or f"Fahrt nach {nt.get('city')}", "start": start.isoformat(), "end": end.isoformat(),
         "all_day": False, "location": nt.get("city"), "online": False, "attendees": 0, "link": sig.get("link")}
    if not trips.classify(e, cases.COMPANY)["needs_car"]:
        with cases.LOCK:
            cases.CASES.pop(c["id"], None)
        memory.set_signal(sig["id"], status="irrelevant", why="Termin braucht kein Auto")
        return
    quote = (sig.get("snippet") or "")[:160]
    with cases.LOCK:
        c["event"], c["plan"], c["status"] = e, trips.plan(e, [e], cases.COMPANY), "preparing"
        m = cases._msg("agent", f"**{e['title']}** am {cases._when(e['start'])}. "
                                "Dafür steht noch nichts im Kalender, ich baue dir schon mal den Vorschlag.")
        m["source"] = _source_tag(sig, quote)
        c["messages"] = [m]
        c["seq"] += 1
    memory.set_signal(sig["id"], status="assigned", case_id=c["id"], summary=summary, confidence=1.0)
    memory.add_update(c["id"], sig, f"Neue Fahrt erkannt: {e['title']}", quote, "info", "applied", {})
    cases._pool.submit(cases._build, c)


# ---------- Kalender: eigene Abkürzung, weil der Termin selbst die Fahrt ist ----------

def _calendar(sig: dict, cal: dict) -> bool:
    """True, wenn das Kalendersignal hier erledigt ist. Andere (z. B. neuer Flug-Termin) laufen normal durch die Engine."""
    c = cases.CASES.get(cal["event_id"])
    if cal["needs_car"] and cal["change"] == "created":
        memory.set_signal(sig["id"], status="assigned", case_id=cal["event_id"], summary="Neuer Auswärtstermin, Fahrt wird angelegt")
        return True
    if c and cal["change"] == "updated":
        memory.set_signal(sig["id"], status="assigned", case_id=c["id"], summary="Termin geändert")
        if not _wait_booking(c):
            return True
        text = (f"**{c['event']['title']}** wurde verschoben, jetzt {cases._when(cal['start'])}. "
                f"Ich habe den Vorschlag neu gerechnet: Abholung {cases._when(c['booking']['pickup'])}, Rückgabe {cases._when(c['booking']['return'])}.")
        memory.add_update(c["id"], sig, "Termin verschoben", sig.get("snippet") or "", "info", "applied", {})
        _post(c, sig, text, f"vorher {cases._when(cal['old_start'])}" if cal.get("old_start") else "")
        return True
    if c and cal["change"] == "deleted":
        memory.set_signal(sig["id"], status="assigned", case_id=c["id"], summary="Termin abgesagt")
        memory.add_update(c["id"], sig, "Termin abgesagt", sig.get("snippet") or "", "action", "open", {})
        _post(c, sig, f"**{c['event']['title']}** wurde abgesagt. Brauchst du das Auto trotzdem?", "")
        return True
    if cal["kind"] == "flight" and cal["change"] != "deleted":  # neuer oder geänderter Flug: normal zuordnen
        return False
    memory.set_signal(sig["id"], status="irrelevant", why="Termin ohne Bezug zu einer Fahrt")
    return True


# ---------- Aktionen aus den Chips (laufen über cases.act, also mit Sperre und Antwort im Chat) ----------

def _act_apply(c: dict, a: dict) -> tuple[str, list]:
    u = memory.update(a.get("update", ""))
    if not u or u["state"] not in ("open", "confirm"):
        return "Das ist schon erledigt.", []
    ch, texts, widgets = u["changes"] or {}, [], []
    if ch.get("pickup") or ch.get("return"):
        t, w = cases.tool_times(c, ch.get("pickup"), ch.get("return"))
        texts.append(t)
        widgets += w
    if ch.get("passengers"):
        t, w = cases._trip_answer(c, "passengers", ch["passengers"])
        texts.append(t)
        widgets += w
    if ch.get("project"):
        c.setdefault("trip_info", {})["project"] = ch["project"]
        cases._finish(c)
        texts.append(f"Die Fahrt läuft jetzt auf **{ch['project']}**.")
    u["state"] = "applied"
    if not a.get("auto"):  # von Hand übernommen: gesehen. Automatisch übernommen: der Punkt bleibt, bis die Fahrt geöffnet wird
        u["seen"] = True
    memory.set_facts(u["signal_id"], c["id"], "applied")
    return " ".join(texts) or "Übernommen.", widgets


def _act_dismiss(c: dict, a: dict) -> tuple[str, list]:
    u = memory.update(a.get("update", ""))
    if not u or u["state"] not in ("open", "confirm"):
        return "Das ist schon erledigt.", []
    if u["state"] == "confirm":  # gehört nicht zu dieser Fahrt: zurück in den Eingang
        memory.move_facts(u["signal_id"], None)
        memory.set_signal(u["signal_id"], status="unassigned", case_id=None)
        text = "Gut, dann gehört das nicht zu dieser Fahrt. Ich lege es unter „Nicht zugeordnet“ ab."
    else:
        memory.set_facts(u["signal_id"], c["id"], "rejected")
        text = "In Ordnung, die Buchung bleibt, wie sie ist."
    u["state"], u["seen"] = "dismissed", True
    return text, []


def _act_confirm(c: dict, a: dict) -> tuple[str, list]:
    u = memory.update(a.get("update", ""))
    if not u or u["state"] != "confirm":
        return "Das ist schon erledigt.", []
    facts = [{"key": f["key"], "value": f["value"], "quote": f["quote"]} for f in memory.facts_for(c["id"]) if f["signal_id"] == u["signal_id"]]
    level, ch, lines = _changes(c, facts)
    u.update(level=level, changes=ch, state="open")
    if level == "info":
        return _act_apply(c, {"update": u["id"]})
    c["_chips"] = [{"label": "Übernehmen", "action": {"type": "signal_apply", "update": u["id"]}},
                   {"label": "So lassen", "action": {"type": "signal_dismiss", "update": u["id"]}}]
    return "Danke. " + " ".join(lines), []


cases.MORE_ACTS.update({"signal_apply": _act_apply, "signal_dismiss": _act_dismiss, "signal_confirm": _act_confirm})


# ---------- Für die API ----------

def assign(signal_id: str, case_id: str) -> dict:
    """Ein nicht zugeordnetes Signal von Hand einer Fahrt geben."""
    rec, c = memory.SIGNALS.get(signal_id), cases.CASES.get(case_id)
    if not rec or not c:
        raise KeyError("Signal oder Fahrt nicht gefunden")
    sig = {**rec, "snippet": rec.get("summary") or rec.get("title")}
    facts = rec.get("facts") or []
    _work.submit(_attach, c, sig, facts, rec.get("summary") or rec.get("title") or "Neue Information", 1.0)
    return rec


def reset():
    memory.reset()
    ADAPTERS.clear()
