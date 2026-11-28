"""Ad-hoc-Buchung ohne Termin: Formular-Automat (Regeln) und Gespräch mit Claude (_adhoc_talk)."""

import difflib
import json
import re
import time
import uuid
from datetime import datetime, timedelta
import httpx
import trips
from datetime import time as _time

from .config import CLAUDE_EFFORT, CLAUDE_MODEL, COMPANY, EMP, G, LLM_BASE, LLM_KEY, LLM_MODEL, MOCK_LLM, MONTHS, MONTH_NAMES, PLACES, _claude
from .state import CASES, LOCK, _pool


# ---------- Ad-hoc: Buchung ohne Termin, alles im Chat ----------

WEEKDAYS = ["montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag"]
WEEKDAYS_EN = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS_DE = {m: i + 1 for i, m in enumerate(["januar", "februar", "märz", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "dezember"])}
MONTHS_EN = {**{m.lower(): i + 1 for i, m in enumerate(MONTH_NAMES)}, **{m.lower(): i + 1 for i, m in enumerate(MONTHS) if m.lower() != "may"}}
KIND_EN = {"kundentermin": "Client meeting", "kundenbesuch": "Client visit", "messe": "Trade fair", "schulung": "Training", "termin": "Meeting",
           "workshop": "Workshop", "meeting": "Meeting", "appointment": "Meeting"}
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


def _hm3(h: str, m: str | None, suffix: str | None) -> str:
    """Wie _hm2, dazu englisch "am"/"pm" ("5pm" ist 17:00)."""
    hh = int(h)
    if suffix and suffix.strip().startswith("p") and hh < 12:
        hh += 12
    return _hm2(str(hh), m)


def _fix_typos(t: str) -> str:
    """Vertipper bei Wochentagen und Monaten geradeziehen ("donnersetag", "freitga", "dezmber"), damit der Regel-Parser sie findet."""
    words = WEEKDAYS + WEEKDAYS_EN + list(MONTHS_DE) + list(MONTHS_EN)

    def fix(m):
        w = m.group(0)
        if len(w) < 5 or w in words:
            return w
        hit = difflib.get_close_matches(w, words, n=1, cutoff=0.8)
        return hit[0] if hit else w
    return re.sub(r"[a-zäöüß]+", fix, t)


def _extract_rules(text: str, now: datetime) -> dict:
    """Regel-Parser für die Ad-hoc-Buchung, Deutsch und Englisch ("Donnerstag 10 Uhr bei Bosch in Stuttgart, zu zweit",
    "Thursday 10am at Bosch in Stuttgart, two of us")."""
    t, out = _fix_typos(_en_places(text.lower())), {}
    today = now.date()
    if re.search(r"\b(vor)?gestern\b|letzte woche|\byesterday\b|last week", t):
        out["past"] = True  # eine Fahrt in der Vergangenheit lässt sich nicht buchen: _adhoc_chat fragt nach einem neuen Tag
    if re.search(r"nächste[nr]? woche|next week", t):
        out["week"] = today + timedelta(days=7 - today.weekday())  # Montag der nächsten Woche: die Tagesauswahl zeigt diese Woche
    if re.search(r"übermorgen|day after tomorrow", t):
        out["date"] = today + timedelta(days=2)
    elif re.search(r"\b(?:morgen|tomorrow)\b", t):
        out["date"] = today + timedelta(days=1)
    elif re.search(r"\b(?:heute|today)\b", t):
        out["date"] = today
    m = re.search(r"\b(\d{1,2})\.\s?(\d{1,2})\.(\d{2,4})?", t)
    m2 = (re.search(r"\b(\d{1,2})\.?\s*(" + "|".join(MONTHS_DE) + r")\b", t)
          or re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(" + "|".join(MONTHS_EN) + r")\b", t))
    m3 = re.search(r"\b(" + "|".join(MONTHS_EN) + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b", t)  # "December 3"
    wd = re.search(r"\b(" + "|".join(WEEKDAYS + WEEKDAYS_EN) + r")\b", t)
    if m or m2 or m3:
        if m:
            day, month = int(m.group(1)), int(m.group(2))
        elif m2:
            day, month = int(m2.group(1)), MONTHS_DE.get(m2.group(2)) or MONTHS_EN[m2.group(2)]
        else:
            day, month = int(m3.group(2)), MONTHS_EN[m3.group(1)]
        year = int(m.group(3)) if m and m.group(3) else today.year
        year += 2000 if year < 100 else 0
        try:
            d = datetime(year, month, day).date()
            out["date"] = d if d >= today or (m and m.group(3)) else d.replace(year=d.year + 1)
        except ValueError:
            pass
    elif wd:
        w = wd.group(1)
        idx = WEEKDAYS.index(w) if w in WEEKDAYS else WEEKDAYS_EN.index(w)
        ahead = (idx - today.weekday()) % 7 or 7
        out["date"] = today + timedelta(days=ahead)
    ampm = r"(uhr|[ap]\.?m\.?|o'?clock)"
    rng = re.search(r"(?:von\s+|from\s+)?\b(\d{1,2})(?::(\d{2}))?\s*(?:uhr\s*|([ap])\.?m\.?\s*)?(?:bis|-|to|until|till)\s*(\d{1,2})(?::(\d{2}))?\s*" + ampm, t)
    if rng:
        end_sfx = rng.group(6)
        start_sfx = rng.group(3) or ("p" if end_sfx.startswith("p") and int(rng.group(1)) < int(rng.group(4)) else None)
        out["start"], out["end"] = _hm3(rng.group(1), rng.group(2), start_sfx), _hm3(rng.group(4), rng.group(5), end_sfx)
    else:
        st = re.search(r"\b(?:um|gegen|at|around)\s+(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\b)?(?!\s*(?:km|tage|days|leute|people|personen))|\b(\d{1,2})(?::(\d{2}))?\s*" + ampm, t)
        back = re.search(r"(?:zurück|bis|ende|endet|back|until|till|ends?|finish\w*)\D{0,12}(\d{1,2})(?::(\d{2}))?\s*" + ampm, t)
        if st and (not back or st.start() < back.start()):
            out["start"] = _hm3(st.group(1) or st.group(4), st.group(2) or st.group(5), st.group(3) or st.group(6))
        if back and re.match(r"zurück|back", back.group(0)):  # "zurück gegen 16 Uhr": dann ist das Auto wieder an der Station, nicht das Terminende
            out["back"] = _hm3(back.group(1), back.group(2), back.group(3))
        elif back:
            out["end"] = _hm3(back.group(1), back.group(2), back.group(3))
    if re.search(r"ganztägig|ganzen tag|den tag über|all day|whole day|full day", t):
        out.setdefault("start", "09:00")
        out.setdefault("end", "17:00")
    days = re.search(r"(\d+|zwei|drei|vier|two|three|four)\s+(?:tage|days)", t)
    if days:
        out["days"] = _NUM.get(days.group(1), int(days.group(1)) if days.group(1).isdigit() else 1)
    pick = re.search(r"\b(?:ab|von|abholung in|abholen in|abholung am|from|pick ?up (?:in|at|from)|pickup (?:in|at|from))\s+(?:dem\s+|the\s+)?"
                     r"(flughafen\s+|airport\s+)?([a-zäöüß]+)(\s+flughafen|\s+hauptbahnhof|\s+hbf|\s+airport|\s+central station|\s+train station)?", t)
    if pick and pick.group(2) in PLACES:
        suffix = " Flughafen" if (pick.group(1) or "").strip() or re.search(r"flughafen|airport", pick.group(3) or "") else " Hauptbahnhof" if pick.group(3) else ""
        out["pickup"] = pick.group(2).title() + suffix
    skip = pick.group(2) if pick and pick.group(2) in PLACES else ""
    cities = [w for w in re.findall(r"[a-zäöüß]+", t) if w in PLACES and w != skip]
    near = re.search(r"\b(?:nach|in|zu|to)\s+([a-zäöüß]+)", t)
    if near and near.group(1) in PLACES and (near.group(1) != skip or re.search(r"\b(?:nach|to)\s+" + re.escape(skip) + r"\b", t)):  # "nach Stuttgart, Abholung am Flughafen Stuttgart": Ziel und Abholort dürfen dieselbe Stadt sein
        out["dest"] = near.group(1)
    elif cities:
        out["dest"] = cities[0]
    n, bags = _passengers_in(t)
    if n:
        out["passengers"] = n
    if bags:
        out["bags"] = True
    cust = _customer(text)
    kind = re.search(r"\b(kundentermin|kundenbesuch|workshop|messe|schulung|meeting|termin|client meeting|customer meeting|client visit|customer visit|"
                     r"trade fair|training|appointment)\b", t)
    # Ein Firmenname allein ist kein Anlass ("kann ich einen Porsche haben"): Zweck nur mit "bei", "zu" oder einem Wort für den Termin davor
    if cust and not kind and not re.search(r"\b(bei|zu|zum|zur|at|with|to|visit|visiting)\s+(?:de[rnm]\s+|die\s+|the\s+)?" + re.escape(cust.lower()), t):
        cust = None
    car = re.search(r"\b(porsche|bmw|audi|mercedes|tesla|vw|volkswagen|skoda|mini|cupra|kombi|suv|cabrio|van|limousine|estate|convertible|sedan)\b", t)
    if car and not cust and re.search(r"\b(ein|einen|nen|den|im|als|mit einem|mit dem|a|an|the)\s+(?:\w+\s+)?" + car.group(1), t):
        out["car_wish"] = car.group(1).upper() if len(car.group(1)) <= 3 else car.group(1).title()  # Autowunsch, kein Kunde: geht in den Vorschlag (_apply_wish)
    if re.search(r"\belektrisch|\be-auto|\belektroauto|\belectric|\bevs?\b", t):
        out["electric"] = True
    if (not kind and not cust and out.get("start") and not out.get("end") and re.search(r"\b(?:ab|from)\s+\d{1,2}\b", t)
            and re.search(r"\b(?:fahrzeug|auto|wagen|mietwagen|car|vehicle)\b|\bvon\s+\S+\s+nach\b|\bfrom\s+\S+\s+to\b", t)):
        out["depart"] = True  # "Auto ab 12 Uhr", "von München nach Berlin ab 12": das ist die Abholzeit, kein Terminbeginn am Ziel
    label = KIND_EN.get(kind.group(1), kind.group(1).capitalize()) if kind else None
    if cust:
        out["purpose"] = f"{label or 'Meeting'} at {cust}"
    elif kind and kind.group(1) not in ("termin", "appointment"):
        out["purpose"] = label
    return out


def _extract_llm(text: str, now: datetime, draft: dict) -> dict:
    prompt = (f"Today is {WEEKDAYS_EN[now.weekday()].title()}, {now:%Y-%m-%d}. Known so far: {json.dumps({k: str(v) for k, v in draft.items()}, ensure_ascii=False)}. "
              "Read a rental car trip from the message (it may be German or English). Answer only with JSON with the fields date (YYYY-MM-DD), start (HH:MM, meeting start), "
              "end (HH:MM, meeting end), days (number of days, only if several), dest (destination city, lowercase, German spelling as in 'münchen'), pickup (pickup station, e.g. 'München Flughafen'), "
              "passengers (number including the person), bags (true for lots of luggage or equipment), purpose (short English title, e.g. 'Client meeting at Bosch'). "
              "Leave out anything unknown.\n\nMessage: " + text)
    if _claude:
        r = _claude.messages.create(model=CLAUDE_MODEL, max_tokens=300, messages=[{"role": "user", "content": prompt}])
        raw = "".join(getattr(x, "text", "") for x in r.content)
    else:
        r = httpx.post(f"{LLM_BASE}/chat/completions", timeout=25, headers={"Authorization": f"Bearer {LLM_KEY}"},
                       json={"model": LLM_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 300, "temperature": 0})
        r.raise_for_status()
        raw = r.json()["choices"][0]["message"]["content"]
    data = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
    out = {k: v for k, v in data.items() if v not in (None, "", [])}
    if "date" in out:
        out["date"] = datetime.strptime(out["date"], "%Y-%m-%d").date()
    if "dest" in out:
        out["dest"] = str(out["dest"]).lower()
    return out


def _extract(text: str, draft: dict) -> dict:
    now = datetime.now(TZ)
    found = _extract_rules(text, now)
    if (_claude and time.time() > _pause["claude_until"]) or (LLM_KEY and not MOCK_LLM):
        model = _safe(lambda: _extract_llm(text, now, draft))
        if model:
            found.update(model)  # Modell versteht mehr, der Regel-Parser bleibt das Netz darunter
    return found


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
    found, reply = _adhoc_found(c, text)  # mit Claude ein Gespräch (Felder und eigene Antwort), sonst der Regel-Parser und die Vorlagen unten
    with LOCK:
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
            week = d.get("week")
            days = [week + timedelta(days=i) for i in range(5)] if week else None
            ask, chips = {
                "dest": ("Where are you going? A city is enough, for example Stuttgart.", []),
                "date": (("That date is in the past. " if past else "") + "Which day?",
                         [{"label": _day(datetime.combine(x, _time(9))), "action": {"type": "draft", "text": f"{x:%d.%m.%Y}"}} for x in days] if days else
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
            n = int(d.get("passengers") or 2)
            c["trip_info"] = {"passengers": n, "bags": bool(d.get("bags")) or n >= 4}
        if d.get("car_wish") or isinstance(d.get("electric"), bool):  # der Wunsch geht in den Vorschlag: _build löst ihn mit echten Angeboten ein (_apply_wish)
            c["wish"] = {"car": d.get("car_wish") or "", "electric": d.get("electric")}
        # Alles steht: eine Rückfrage des Modells passt jetzt nicht mehr, seine Sätze davor bleiben
        mine = " ".join(s for s in re.split(r"(?<=[.!?])\s+", reply) if s and not s.endswith("?"))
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
# mit echten Angeboten eingelöst (_apply_wish), die Regelprüfung bleibt trips.check. Ohne Modell bleibt der Formular-Automat in adhoc_chat.

ADHOC_LIMIT = 12.0  # Sekunden für einen Gesprächszug, danach antwortet der Automat
_NULL_STR, _NULL_INT, _NULL_BOOL = {"type": ["string", "null"]}, {"type": ["integer", "null"]}, {"type": ["boolean", "null"]}
ADHOC_SCHEMA = {"type": "object", "additionalProperties": False,
                "required": ["date", "start", "end", "days", "dest", "pickup", "passengers", "bags", "purpose", "car_wish", "electric", "complete", "reply"],
                "properties": {"date": _NULL_STR, "start": _NULL_STR, "end": _NULL_STR, "days": _NULL_INT, "dest": _NULL_STR, "pickup": _NULL_STR,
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
        "date YYYY-MM-DD (counted from today), start and end HH:MM (start and end of her meeting; 'tomorrow morning' or 'in the afternoon' is not a time: null and ask), "
        "days (only for several days), dest (destination city, lowercase, German spelling as in the list below, e.g. 'münchen'), pickup (where she starts and picks up the car, if she says so: a city or a station, German spelling, e.g. 'München' for 'from Munich' or 'München Flughafen'; null if she doesn't say, then the code uses the office in " f"{COMPANY['home_city']}), "
        "passengers (people in the car, counting her), bags (true for lots of luggage or equipment), purpose (short English title, only if she names an occasion, "
        "e.g. 'Client meeting at Bosch'; a car wish is not an occasion), car_wish (brand, model or type she wants, e.g. 'Porsche' or 'estate'), "
        "electric (true: she wants to drive electric, false: explicitly not), complete (true when destination, day and start time are clear).\n\n"
        "reply is your answer to her: at most two short sentences and then exactly one question about what's still missing (if several things are missing, ask them together). "
        "First respond to what she said or asked instead of just acknowledging it. "
        "If she wants a particular car, say you'll find it as soon as destination and time are clear. If you say anything about rules, only from the 'Company rules' block below: "
        f"For a wish that is clearly expensive (Porsche, sports car, luxury class), say honestly that it will probably be over the company budget ({limit}) and then {EMP['approver']} decides. "
        "Don't name prices and don't promise a specific car: offers only exist once destination and time are set. "
        "If complete is true, confirm in one sentence what you understood and say you're building the suggestion now: then no question. "
        "Always write reply in English, informal, friendly and direct. Write times like '10:00'. No lists, no dashes as punctuation, no arrows, no emojis.\n\n"
        f"Today is {WEEKDAYS_EN[now.weekday()].title()}, {now:%Y-%m-%d}, {now:%H:%M}.\n"
        f"Company rules: {G['text']} {EMP['approver']} approves every booking. Cost center {EMP['cost_center']}.\n"
        f"{_prefs_line(c)}"
        f"Known so far: {json.dumps(known, ensure_ascii=False) if known else 'nothing yet'}.\n"
        f"Cities the code knows as destinations: {', '.join(sorted(PLACES))}.")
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
    out: dict = {}
    day = _safe(lambda: datetime.strptime(data["date"], "%Y-%m-%d").date()) if data.get("date") else None
    if day and now.date() <= day <= now.date() + timedelta(days=365):
        out["date"] = day
    for k in ("start", "end"):
        hm = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", str(data.get(k) or ""))
        if hm:
            out[k] = _hm2(hm.group(1), hm.group(2))
    for k, lo, hi in (("days", 1, 14), ("passengers", 1, 9)):
        if isinstance(data.get(k), int) and lo <= data[k] <= hi:
            out[k] = data[k]
    for k, n in (("dest", 40), ("pickup", 60), ("purpose", 60), ("car_wish", 40)):
        v = " ".join(str(data.get(k) or "").split())[:n]
        if v:
            out[k] = v.lower() if k == "dest" else v
    if data.get("bags") is True:
        out["bags"] = True
    if isinstance(data.get("electric"), bool):
        out["electric"] = data["electric"]
    reply = _tidy(str(data.get("reply") or ""))[:600]
    # Der Code prüft die Antwort gegen das, was feststeht: Beträge nur aus den Firmenregeln, Uhrzeiten und Wochentage nur aus dem Gesagten und den erkannten Feldern
    said = " ".join(m["text"] for m in c["messages"] if m["role"] == "user")
    facts = " ".join([G["text"], said, json.dumps(known, ensure_ascii=False), f"{now:%Y-%m-%d}", str(out.get("date") or ""), out.get("start", ""), out.get("end", "")])
    if not _grounded(reply, facts):
        print(f"[orca] Ad-hoc {c['id']}: Vorlage statt Modell (Betrag, Uhrzeit oder Wochentag nicht belegt)")
        reply = ""
    return out, reply


def _adhoc_found(c: dict, text: str) -> tuple[dict, str]:
    """Was die Nachricht zur Fahrt sagt, und (mit Claude) die Antwort darauf. Ohne Modell oder bei Fehler: Felder aus dem Regel-Parser, keine Antwort,
    dann fragt der Formular-Automat in adhoc_chat weiter."""
    now = datetime.now(TZ)
    found = _extract_rules(text, now)
    if _mind_on():
        _begin(c, "Read your message")
        _step("Orca is thinking")
        try:
            fields, reply = _adhoc_talk(c, now)
            if found.get("pickup") and not fields.get("pickup"):
                fields["pickup"] = found["pickup"]  # "von München nach Berlin": den Startort erkennt auch der Regel-Parser, er geht nicht verloren
            if found.get("date"):
                fields["date"] = found["date"]  # ein ausdrücklich genannter Tag ("Donnerstag", "morgen", "3.12.") wird vom Code gerechnet, nicht vom Modell
            STATS["text_modell" if reply else "text_vorlage"] += 1
            return fields, reply
        except Exception as err:
            print(f"[orca] Ad-hoc {c['id']}: Automat statt Modell ({type(err).__name__})")
            _mind_failed(err)
            c["say"] = ""
        finally:
            _end(c)
    elif LLM_KEY and not MOCK_LLM:  # SIXT-Gateway: das Modell liest nur die Felder, die Antwort bleibt die Vorlage
        found.update(_safe(lambda: _extract_llm(text, now, c["draft"])) or {})
    return found, ""


def _apply_wish(c: dict):
    """Löst den ausdrücklichen Autowunsch aus dem Gespräch mit echten Angeboten der Station ein (c['wish'] = {car, electric}): unter den passenden
    zuerst eines innerhalb der Firmenregeln, sonst das günstigste. Ob es zu den Regeln passt, sagt danach trips.check über _finish."""
    w, b = c["wish"], c["booking"]
    car = (w.get("car") or "").lower()
    group = next((g for k, g in CAR_KINDS if k in car), "")
    words = " ".join(x for x in re.findall(r"[a-zäöüß0-9\-]+", car) if x not in CAR_FILLER and not any(k in x for k, _ in CAR_KINDS))
    w["done"] = False
    if not (words or group or isinstance(w.get("electric"), bool)):
        return
    found = _search(c, words, w["electric"] if isinstance(w.get("electric"), bool) else None, 0, group)
    if found:
        b["offer"] = next((o for o in found if o["compliant"]), found[0])
        _finish(c)
        w["done"] = True


def _wish_text(c: dict) -> str:
    w = c.get("wish") or {}
    return " and ".join(x for x in (w.get("car"), "electric" if w.get("electric") else "not electric" if w.get("electric") is False else "") if x)


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .live import _begin, _end, _pause, _step  # noqa: E402
from .util import _day, _msg  # noqa: E402
from .offers import _safe  # noqa: E402
from .build import _build  # noqa: E402
from .finish import _finish  # noqa: E402
from .tools import _search  # noqa: E402
from .agent_rules import _en_places  # noqa: E402
from .questions import TZ, _NUM, _customer, _passengers_in, _who  # noqa: E402
from .prefs import _prefs_line  # noqa: E402
from .counter_check import CAR_FILLER, CAR_KINDS  # noqa: E402
from .llm import STATS, _grounded, _mind_failed, _mind_on, _mind_trouble, _tidy  # noqa: E402
