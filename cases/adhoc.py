"""Ad-hoc-Buchung ohne Termin: das Modell führt das Gespräch und liest die Felder (_adhoc_talk), der Code baut daraus den Termin."""

import json
import re
import time
import uuid
from datetime import datetime, timedelta
import httpx
import trips
from datetime import time as _time

from .config import CLAUDE_EFFORT, CLAUDE_MODEL, COMPANY, EMP, G, LLM_BASE, LLM_KEY, LLM_MODEL, _claude
from .state import CASES, LOCK, _pool


# ---------- Ad-hoc: Buchung ohne Termin, alles im Chat ----------

WEEKDAYS = ["montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag"]
WEEKDAYS_EN = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
GREETING = ("Where are you going and when? Just write it in your own words, for example: "
            "**Thursday 10am client meeting at Bosch in Stuttgart, back around 4pm, two of us.**")


def create_adhoc() -> dict:
    with LOCK:  # ein leerer Entwurf liegt schon da: den nehmen statt einen zweiten anzulegen
        empty = next((c for c in CASES.values() if c.get("adhoc") and c["status"] == "draft" and not any(m["role"] == "user" for m in c["messages"])), None)
    if empty:
        return empty
    cid = "adhoc-" + uuid.uuid4().hex[:6]
    today = datetime.now(TZ).date().isoformat()
    c = {"id": cid, "adhoc": True, "draft": {}, "status": "draft", "flight_event": None, "booking": None, "merge": None,
         "linked_to": None, "error": None, "approval": None, "seq": 0,
         "event": {"id": cid, "title": "New booking", "start": today, "end": today, "all_day": True, "location": None},
         "plan": {"pickup_query": "", "pickup": "", "return": "", "note": ""},
         "messages": [_msg("agent", GREETING)]}
    with LOCK:
        CASES[cid] = c
    return c


def _hm2(h: str, m: str | None) -> str:
    return f"{int(h):02d}:{int(m or 0):02d}"


def _calendar(now: datetime) -> str:
    """Die nächsten 14 Tage mit Wochentag: das Modell liest daraus das Datum ab, statt Wochentage selbst auszurechnen."""
    return ", ".join(f"{WEEKDAYS_EN[d.weekday()].title()} {d:%Y-%m-%d}" for d in (now.date() + timedelta(days=i) for i in range(14)))


FIELDS_TEXT = (
    "date YYYY-MM-DD (read it off the calendar below, never work out weekdays yourself), start and end HH:MM (start and end of her meeting; "
    "'tomorrow morning' or 'in the afternoon' is not a time: null), days (only for several days), dest (destination city, any city in any country, lowercase, German spelling "
    "where one exists, e.g. 'münchen' for Munich, 'lyon', 'clermont-ferrand'), pickup (where she starts and picks up the car, only if she says so: a city or a station, German spelling, "
    "e.g. 'München' for 'from Munich' or 'München Flughafen'; null if she doesn't say, then the code uses the office in " + COMPANY["home_city"] + "), "
    "depart (true if the time she gives is when she wants the car or leaves, e.g. 'car from 12' or 'Munich to Berlin from 12', and there is no meeting at the destination: "
    "then start is that pickup time), back (HH:MM, only if she says when she'll be back with the car, e.g. 'back around 4pm'), "
    "passengers (people in the car, counting her), bags (true for lots of luggage or equipment), purpose (short English title, only if she names an occasion, "
    "e.g. 'Client meeting at Bosch'; a car wish is not an occasion), car_wish (the car she wants in her words, e.g. 'a Porsche' or 'an estate'), "
    "car_query (only brand and/or model of that wish, e.g. 'Porsche' or 'VW Golf', null for a pure type), car_group (type of that wish: one of " + ", ".join(trips.GROUPS) + " or null), "
    "electric (true: she wants to drive electric, false: explicitly not)")


def _extract_llm(text: str, now: datetime, draft: dict) -> dict:
    """Felder über den SIXT-Gateway, wenn kein Claude-Schlüssel da ist. Die Antwort an sie bleibt dann die Frage des Codes."""
    prompt = (f"Today is {WEEKDAYS_EN[now.weekday()].title()}, {now:%Y-%m-%d}. Calendar: {_calendar(now)}.\n"
              f"Known so far: {json.dumps({k: str(v) for k, v in draft.items()}, ensure_ascii=False)}.\n"
              "Read a rental car trip from the message (German or English). Answer only with one JSON object with these fields, leave out anything unknown: "
              + FIELDS_TEXT + ".\n\nMessage: " + text)
    r = httpx.post(f"{LLM_BASE}/chat/completions", timeout=25, headers={"Authorization": f"Bearer {LLM_KEY}"},
                   json={"model": LLM_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 400, "temperature": 0})
    r.raise_for_status()
    raw = r.json()["choices"][0]["message"]["content"]
    return _clean(json.loads(raw[raw.find("{"): raw.rfind("}") + 1]), now)


def _clean(data: dict, now: datetime) -> dict:
    """Felder aus der Modellantwort prüfen: nur gültige Daten, Uhrzeiten und Zahlen gehen in den Entwurf."""
    out: dict = {}
    day = _safe(lambda: datetime.strptime(str(data["date"]), "%Y-%m-%d").date()) if data.get("date") else None
    if day and day < now.date():
        out["past"] = True  # eine Fahrt in der Vergangenheit lässt sich nicht buchen: adhoc_chat fragt nach einem neuen Tag
    elif day and day <= now.date() + timedelta(days=365):
        out["date"] = day
    for k in ("start", "end", "back"):
        hm = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(data.get(k) or ""))
        if hm:
            out[k] = _hm2(hm.group(1), hm.group(2))
    for k, lo, hi in (("days", 1, 14), ("passengers", 1, 9)):
        if isinstance(data.get(k), int) and lo <= data[k] <= hi:
            out[k] = data[k]
    for k, n in (("dest", 40), ("pickup", 60), ("purpose", 60), ("car_wish", 40), ("car_query", 40)):
        v = " ".join(str(data.get(k) or "").split())[:n]
        if v:
            out[k] = v.lower() if k == "dest" else v
    if data.get("car_group") in trips.GROUPS:
        out["car_group"] = data["car_group"]
    for k in ("bags", "depart"):
        if data.get(k) is True:
            out[k] = True
    if isinstance(data.get("electric"), bool):
        out["electric"] = data["electric"]
    return out


def _draft_text(d: dict) -> str:
    parts = []
    if d.get("purpose"):
        parts.append(d["purpose"])
    if d.get("dest"):
        parts.append(f"to {d['dest'].title()}")
    if d.get("date"):
        parts.append(f"on {_day(datetime.combine(d['date'], _time(9)))}")
    if d.get("start"):
        parts.append(f"from {d['start']}" + (f" to {d['end']}" if d.get("end") else ""))
    if d.get("passengers"):
        parts.append(_who(d["passengers"]))
    if d.get("car_wish"):
        parts.append(f"ideally a {d['car_wish']}")
    return ", ".join(parts)


def adhoc_chat(c: dict, text: str) -> dict:
    """Sammelt im Chat Ziel, Tag und Uhrzeit. Sobald alles da ist, entsteht ein Termin und der normale Ablauf startet."""
    with LOCK:
        c["messages"].append(_msg("user", text))
    found, reply = _adhoc_found(c, text)  # Claude: Felder und eigene Antwort. Gateway: nur Felder, die Frage stellt der Code. None: kein Modell erreichbar
    with LOCK:
        if found is None:
            c["messages"].append(_msg("agent", "I can't reach my language model right now, so I can't read that properly. Try again in a moment."
                                      if (_claude or LLM_KEY) else "No language model is configured on this server (ORCA_ANTHROPIC_API_KEY or LLM_GW_API_KEY in .env).",
                                      chips=[{"label": "Try again", "action": {"type": "draft", "text": text[:200]}}] if (_claude or LLM_KEY) else []))
            c["seq"] += 1
            return c
        d = c["draft"]
        past = found.pop("past", None)
        if past and not found.get("date"):
            d.pop("date", None)
        d.update({k: v for k, v in found.items() if v not in (None, "")})
        if d.get("date") and d["date"] < datetime.now(TZ).date():  # Tag liegt in der Vergangenheit: neu fragen statt still umdeuten
            d.pop("date")
            past = True
        missing = [k for k in ("dest", "date", "start") if not d.get(k)]
        got = _draft_text(d)
        if missing:
            ask, chips = {
                "dest": ("Where are you going? A city is enough, for example Stuttgart.", []),
                "date": (("That date is in the past. " if past else "") + "Which day?",
                         [{"label": x, "action": {"type": "draft", "text": x.lower()}} for x in ("Today", "Tomorrow", "Day after tomorrow")]),
                "start": ("What time does the meeting start, and roughly when does it end?",
                          [{"label": x, "action": {"type": "draft", "text": y}} for x, y in (("9:00 to 17:00", "from 9 to 5pm"), ("All day", "all day"))]),
            }[missing[0]]
            # Mit Modell: seine Antwort. Fragt es nicht selbst nach dem, was fehlt, hängt die Frage des Codes an.
            c["messages"].append(_msg("agent", (reply if "?" in reply else f"{reply} {ask}") if reply else (f"Got it: {got}. " if got else "") + ask, chips=chips))
            if reply:
                c["messages"][-1]["by"] = "model"
            c["seq"] += 1
            return c
        start = datetime.combine(d["date"], datetime.strptime(d["start"], "%H:%M").time(), TZ)
        end_t = datetime.strptime(d["end"], "%H:%M").time() if d.get("end") else (start + timedelta(hours=2)).time()
        end = datetime.combine(d["date"] + timedelta(days=max(1, d.get("days") or 1) - 1), end_t, TZ)
        if end <= start:
            end = start + timedelta(hours=2)
        dest = d["dest"].title()
        e = {"id": c["id"], "title": d.get("purpose") or f"Trip to {dest}", "start": start.isoformat(), "end": end.isoformat(),
             "all_day": False, "location": dest, "online": False, "attendees": 0, "link": None,
             "description": " ".join(m["text"] for m in c["messages"] if m["role"] == "user")[:600]}  # ihre eigenen Worte: Kontext für das Modell beim Vorschlag
        c["event"] = e
        plan = trips.plan(e, [e], COMPANY)
        if d.get("pickup"):
            plan["pickup_query"], plan["note"] = d["pickup"], f"Pickup in {d['pickup']}, as requested."
            c["own_pickup"] = True
        if d.get("depart"):  # "ab 12 Uhr" ist die Abholung: _fit_drive zieht sie nicht vor, und die Frage "zu spät am Termin" entfällt
            plan["pickup"] = f"{start:%Y-%m-%dT%H:%M}"
            c["depart_fixed"] = True
            e["end"] = e["start"]  # kein Termin am Ziel: die Rückfahrt startet bei der Ankunft
        if d.get("back"):  # "zurück gegen 16 Uhr": die Rückgabe steht, _fit_drive schiebt sie nicht
            plan["return"] = f"{end:%Y-%m-%d}T{d['back']}"
            c["back_fixed"] = True
        c["plan"] = plan
        if d.get("passengers") or d.get("bags"):
            n = int(d.get("passengers") or 1)  # nur "viel Gepäck" genannt: sie fährt allein
            c["trip_info"] = {"passengers": n, "bags": bool(d.get("bags")) or n >= 4}
        if d.get("car_wish") or d.get("car_query") or d.get("car_group") or isinstance(d.get("electric"), bool):  # der Wunsch geht in den Vorschlag: _build löst ihn mit echten Angeboten ein (_apply_wish)
            c["wish"] = {"car": d.get("car_wish") or d.get("car_query") or "", "query": d.get("car_query") or "", "group": d.get("car_group") or "",
                         "electric": d.get("electric")}
        # Alles steht: das Modell bestätigt mit complete=true ohne Rückfrage (so steht es im Prompt)
        mine = reply
        c["messages"].append(_msg("agent", mine or f"All right: {got}. I'm building your suggestion now: finding a station, getting offers, checking the company rules."))
        if mine:
            c["messages"][-1]["by"] = "model"
        c["status"] = "preparing"
        c["seq"] += 1
    _pool.submit(_build, c)
    return c


# ----- 4. Ad-hoc-Buchung ("Buchung erstellen") als Gespräch -----
# Mit Modell führt Claude das Gespräch: es liest aus dem Verlauf die Felder der Fahrt UND schreibt die Antwort selbst (JSON nach striktem Schema,
# die Antwort wird live gestreamt). Wünsche wie "einen Porsche" gehen nicht verloren: sie stehen im Entwurf und werden beim Bauen des Vorschlags
# mit echten Angeboten eingelöst (_apply_wish), die Regelprüfung bleibt trips.check. Über den Gateway liest das Modell nur die Felder (_extract_llm).

ADHOC_LIMIT = 12.0  # Sekunden für einen Gesprächszug, danach übernimmt der Gateway oder Orca meldet den Ausfall
_NULL_STR, _NULL_INT, _NULL_BOOL = {"type": ["string", "null"]}, {"type": ["integer", "null"]}, {"type": ["boolean", "null"]}
ADHOC_SCHEMA = {"type": "object", "additionalProperties": False,
                "required": ["date", "start", "end", "days", "dest", "pickup", "depart", "back", "passengers", "bags", "purpose", "car_wish", "car_query", "car_group", "electric", "complete", "reply"],
                "properties": {"date": _NULL_STR, "start": _NULL_STR, "end": _NULL_STR, "days": _NULL_INT, "dest": _NULL_STR, "pickup": _NULL_STR,
                               "depart": _NULL_BOOL, "back": _NULL_STR, "car_query": _NULL_STR, "car_group": _NULL_STR,
                               "passengers": _NULL_INT, "bags": _NULL_BOOL, "purpose": _NULL_STR, "car_wish": _NULL_STR, "electric": _NULL_BOOL,
                               "complete": {"type": "boolean"}, "reply": {"type": "string"}}}


def _json_tail(raw: str, key: str) -> str:
    """Der Wert eines String-Feldes aus JSON, das gerade noch geschrieben wird: so erscheint die Antwort schon, während das Modell sie schreibt."""
    i = raw.find(f'"{key}"')
    colon = raw.find(":", i) if i >= 0 else -1
    j = raw.find('"', colon) if colon >= 0 else -1
    if j < 0:
        return ""
    s, out, k = raw[j + 1:], [], 0
    while k < len(s) and s[k] != '"':
        if s[k] != "\\":
            out.append(s[k])
            k += 1
            continue
        if k + 1 >= len(s) or (s[k + 1] == "u" and k + 6 > len(s)):
            break  # die Maskierung ist noch nicht vollständig angekommen
        if s[k + 1] == "u":
            out.append(_safe(lambda: chr(int(s[k + 2:k + 6], 16))) or "")
            k += 6
        else:
            out.append({"n": "\n", "t": " ", "r": ""}.get(s[k + 1], s[k + 1]))
            k += 2
    return "".join(out)


def _adhoc_talk(c: dict, now: datetime) -> tuple[dict, str]:
    """Ein Gesprächszug mit Claude für eine Buchung ohne Termin. Liefert (erkannte Felder, Antwort an die Reisende). Wirft bei Fehler oder Zeitlimit."""
    known = {k: str(v) for k, v in c["draft"].items() if v not in (None, "")}
    limit = f"€{G['max_price_per_day']:g} per day" if G.get("max_price_per_day") else "no fixed daily rate"
    system = (
        f"You are Orca, the SIXT business travel assistant for {EMP['name']} at {COMPANY['company']} (based in {COMPANY['home_city']}). "
        "She chose 'Create booking': there's no calendar event yet. You lead the conversation until it's clear where the trip goes (city), "
        "on which day and at what time her meeting there starts. As soon as that's clear, the code builds the suggestion with real SIXT offers.\n\n"
        "You answer as JSON following the schema. The fields only get what she said or what is clear from the conversation, everything else is null:\n"
        + FIELDS_TEXT + ", complete (true when destination, day and start time are clear). 'All day' means 09:00 to 17:00.\n\n"
        "reply is your answer to her: at most two short sentences and then exactly one question about what's still missing (if several things are missing, ask them together). "
        "First respond to what she said or asked instead of just acknowledging it. "
        "If she wants a particular car, say you'll find it as soon as destination and time are clear. If you say anything about rules, only from the 'Company rules' block below: "
        "If she asks for a Transporter or cargo van: SIXT only has people carriers in the van group (Touran, Caddy, Rifter, V-Class), no cargo vans; say so once and that you'll pick the roomiest van. "
        f"For a wish that is clearly expensive (Porsche, sports car, luxury class), say honestly that it will probably be over the company budget ({limit}) and then {EMP['approver']} decides. "
        "Don't name prices and don't promise a specific car: offers only exist once destination and time are set. "
        "If complete is true, confirm in one sentence what you understood and say you're building the suggestion now: then no question. "
        "Always write reply in English, informal, friendly and direct. Write times like '10:00'. No lists, no dashes as punctuation, no arrows, no emojis.\n\n"
        f"Today is {WEEKDAYS_EN[now.weekday()].title()}, {now:%Y-%m-%d}, {now:%H:%M}.\n"
        f"Calendar: {_calendar(now)}.\n"
        f"Company rules: {G['text']} {EMP['approver']} approves every booking. Cost center {EMP['cost_center']}.\n"
        f"{_prefs_line(c)}"
        f"Known so far: {json.dumps(known, ensure_ascii=False) if known else 'nothing yet'}.\n"
        "Any city in any country works as a destination: the code finds it on the map and looks for SIXT stations.")
    msgs = [{"role": "assistant" if m["role"] == "agent" else "user", "content": m["text"]} for m in c["messages"][-12:] if m["text"]]
    if not msgs or msgs[0]["role"] != "user":
        msgs.insert(0, {"role": "user", "content": "(She chose \"Create booking\".)"})
    t0, raw = time.time(), ""
    with _claude.with_options(timeout=ADHOC_LIMIT, max_retries=0).messages.stream(
            model=CLAUDE_MODEL, max_tokens=2000, system=system, messages=msgs,
            output_config={"effort": CLAUDE_EFFORT, "format": {"type": "json_schema", "schema": ADHOC_SCHEMA}}) as stream:
        for ev in stream:
            if time.time() - t0 > ADHOC_LIMIT:
                raise TimeoutError("model time limit exceeded")
            if ev.type == "text":
                raw += ev.text
                live = _json_tail(raw, "reply")
                if live:
                    c["say"], c["saying"] = _tidy(live), True
        r = stream.get_final_message()
    c["saying"] = False
    if r.stop_reason != "end_turn":
        raise RuntimeError(f"model didn't finish ({r.stop_reason})")
    data = json.loads(next(blk.text for blk in r.content if blk.type == "text"))
    _mind_trouble["fails"] = 0
    out = _clean(data, now)
    reply = _tidy(str(data.get("reply") or ""))[:600]
    # Der Code prüft die Antwort gegen das, was feststeht: Beträge nur aus den Firmenregeln, Uhrzeiten und Wochentage nur aus dem Gesagten und den erkannten Feldern
    said = " ".join(m["text"] for m in c["messages"] if m["role"] == "user")
    facts = " ".join([G["text"], said, json.dumps(known, ensure_ascii=False), f"{now:%Y-%m-%d}", str(out.get("date") or ""), out.get("start", ""), out.get("end", "")])
    if not _grounded(reply, facts):
        print(f"[orca] Ad-hoc {c['id']}: Vorlage statt Modell (Betrag, Uhrzeit oder Wochentag nicht belegt)")
        reply = ""
    return out, reply


def _adhoc_found(c: dict, text: str) -> tuple[dict | None, str]:
    """Was die Nachricht zur Fahrt sagt, und (mit Claude) die Antwort darauf. Über den Gateway nur die Felder, die Frage stellt dann adhoc_chat.
    (None, ""), wenn kein Modell erreichbar ist: dann sagt Orca das, statt per Regeln zu raten."""
    now = datetime.now(TZ)
    if _mind_on():
        _begin(c, "Read your message")
        _step("Orca is thinking")
        try:
            fields, reply = _adhoc_talk(c, now)
            STATS["text_modell" if reply else "text_vorlage"] += 1
            return fields, reply
        except Exception as err:
            print(f"[orca] Ad-hoc {c['id']}: Modell nicht erreichbar ({type(err).__name__})")
            _mind_failed(err)
            c["say"] = ""
        finally:
            _end(c)
    if LLM_KEY:
        fields = _safe(lambda: _extract_llm(text, now, c["draft"]))
        if fields is not None:
            return fields, ""
    return None, ""


def _apply_wish(c: dict):
    """Löst den ausdrücklichen Autowunsch aus dem Gespräch mit echten Angeboten der Station ein (c['wish'] = {car, query, group, electric},
    query und group hat das Modell schon getrennt), geordnet vom Modell nach dem Wunsch (_rank_by_need): das erste innerhalb der Firmenregeln, sonst das erste.
    Ob es zu den Regeln passt, sagt danach trips.check über _finish."""
    w, b = c["wish"], c["booking"]
    words, group = w.get("query") or "", w.get("group") or ""
    w["done"] = False
    if not (words or group or isinstance(w.get("electric"), bool)):
        return
    found = _search(c, words, w["electric"] if isinstance(w.get("electric"), bool) else None, 0, group)
    if found and w.get("car"):  # das Modell ordnet die echten Angebote nach dem Wunsch in ihren Worten ("Transporter": möglichst viel Laderaum)
        found = _rank_by_need(c, found, w["car"]) or found
    if found:
        b["offer"] = next((o for o in found if o["compliant"]), found[0])
        _finish(c)
        w["done"] = True


def _wish_text(c: dict) -> str:
    w = c.get("wish") or {}
    return " and ".join(x for x in (w.get("car"), "electric" if w.get("electric") else "not electric" if w.get("electric") is False else "") if x)


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .live import _begin, _end, _step  # noqa: E402
from .util import _day, _msg  # noqa: E402
from .offers import _safe  # noqa: E402
from .build import _build  # noqa: E402
from .finish import _finish  # noqa: E402
from .tools import _rank_by_need, _search  # noqa: E402
from .questions import TZ, _who  # noqa: E402
from .prefs import _prefs_line  # noqa: E402
from .llm import STATS, _grounded, _mind_failed, _mind_on, _mind_trouble, _tidy  # noqa: E402
