"""LLM-first: Eröffnung durch das Modell (_think_intro), Texte zu Klicks (_voice), Cache, Freitext-Tools."""

import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
import copy
import hashlib

from .config import CLAUDE_EFFORT, CLAUDE_MODEL, DAYS, EMP, _claude
from .state import DEMO_MODE, LOCK, MORE_TOOLS, STEP_LABELS, _offers
from .tool_schema import TOOLS


_minds = ThreadPoolExecutor(max_workers=12)  # Modellaufrufe im Hintergrund, parallel über die Fahrten (dazu das Vorladen der Angebotslisten, _warm)
MIND_VERSION = "6"  # hochzählen, wenn sich die Aufgaben unten ändern: alte Cache-Einträge gelten dann nicht mehr
INTRO_LIMIT = float(os.environ.get("ORCA_INTRO_LIMIT", "15"))  # Sekunden je Vorschlag, danach gilt die Vorlage
VOICE_LIMIT = float(os.environ.get("ORCA_VOICE_LIMIT", "6"))   # Sekunden je Antworttext, danach gilt die Vorlage
VOICE_FIRST = 3.0  # kommt bis dahin kein erstes Wort, gilt die Vorlage: niemand wartet auf einen Satz
LLM_CACHE = Path(__file__).parent.parent.joinpath(".llm_cache.json")
_cache_lock = threading.Lock()
_cache_mem: dict = {}
_cache_read = False
STATS = {"eroeffnung_modell": 0, "eroeffnung_cache": 0, "eroeffnung_vorlage": 0, "text_modell": 0, "text_vorlage": 0}  # Zähler seit dem Start, für GET /api/llm
UI_TOOLS = ("quick_replies", "ask_open_question")  # setzen nur Antwortknöpfe, das Modell erfährt daraus nichts Neues
INTRO_TOOLS = ("trip_details", "find_cars", "select_car", "change_trip", "set_mileage", *UI_TOOLS)
VOICED = {"select_offer", "set_times", "set_station", "set_return", "set_protection", "set_mileage", "set_extra", "answer", "apply_replan"}


_mind_trouble = {"fails": 0, "until": 0.0}  # Sicherung für die Hintergrundläufe: nach drei Fehlern in Folge eine Minute nur Vorlagen


def _mind_on() -> bool:
    return bool(_claude) and time.time() > max(_pause["claude_until"], _mind_trouble["until"])


_full_jobs: dict = {}  # Schlüssel der Angebotsanfrage auf den laufenden Abruf der ganzen Liste


def _warm(b: dict):
    """Startet den Abruf aller Angebote für Station und Zeitraum im Hintergrund (wie _prefetch), merkt sich aber den Auftrag, damit man darauf warten kann."""
    key = _okey(b)
    job = _full_jobs.get(key)
    if job is None or (job.done() and not _offers.get(key + "|full")):
        snap = {"station": b["station"], "return_station": b.get("return_station"), "pickup": b["pickup"], "return": b["return"]}
        _full_jobs[key] = _minds.submit(lambda: _safe(lambda: offers_for(snap, full=True)))


def _warm_wait(b: dict, limit: float = 12.0):
    job = _full_jobs.get(_okey(b))
    if job is not None:
        _safe(lambda: job.result(timeout=limit))


def _mind_failed(err: Exception):
    """Schlüssel abgelehnt oder Limit erreicht: dieselbe Pause wie im Chat, damit nicht jeder Hintergrundlauf erneut anklopft.
    Jeder andere Fehler zählt: nach drei in Folge (Netz weg, Modell nicht erreichbar) gelten eine Minute lang sofort die Vorlagen.
    Ein überschrittenes eigenes Zeitlimit zählt nicht, sonst legen viele gleichzeitige Eröffnungen den Chat eine Minute lahm."""
    code = getattr(err, "status_code", 0)
    limit = "usage limits" in str(err)
    if code in (401, 403, 429) or limit:
        _pause["claude_until"] = time.time() + (600 if code in (401, 403) or limit else 30)
    if isinstance(err, TimeoutError):  # eigenes Zeitlimit: das Modell ist erreichbar, nur dieser Lauf war zu lang (z. B. viele Eröffnungen gleichzeitig)
        return
    _mind_trouble["fails"] += 1
    if _mind_trouble["fails"] >= 3:
        _mind_trouble.update(fails=0, until=time.time() + 60)


def _cache_get(key: str) -> dict | None:
    global _cache_read
    with _cache_lock:
        if not _cache_read:
            _cache_read = True
            try:
                _cache_mem.update(json.loads(LLM_CACHE.read_text()))
            except (OSError, ValueError):
                pass
        return _cache_mem.get(key)


def _cache_put(key: str, value: dict):
    _cache_get(key)  # Datei einmal lesen, bevor sie überschrieben wird
    with _cache_lock:
        _cache_mem[key] = {**value, "at": time.time()}
        for old in sorted(_cache_mem, key=lambda k: _cache_mem[k].get("at", 0))[:-400]:
            _cache_mem.pop(old)
        try:  # erst daneben schreiben, dann tauschen: ein Neustart mitten im Schreiben hinterlässt keine halbe Datei
            tmp = LLM_CACHE.with_suffix(".tmp")
            tmp.write_text(json.dumps(_cache_mem, ensure_ascii=False))
            tmp.replace(LLM_CACHE)
        except OSError:
            pass


def _figures(s: str) -> set[float]:
    """Alle Zahlen eines Textes, deutsch (1.234,50), englisch (1,234.50) und wie Python sie schreibt (142.5)."""
    out = set()
    for raw in re.findall(r"\d[\d.,]*\d|\d", s):
        if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", raw):  # deutsch mit Tausenderpunkt: 1.234,50
            form = raw.replace(".", "").replace(",", ".")
        elif "." in raw or re.fullmatch(r"\d{1,3}(,\d{3})+", raw):  # sonst ist der Punkt ein Dezimalpunkt, Komma vor drei Ziffern trennt Tausender
            form = raw.replace(",", "")
        else:  # deutsches Dezimalkomma: 57,99
            form = raw.replace(",", ".")
        try:
            out.add(float(form))
        except ValueError:
            pass
    return out


def _clocks(s: str) -> set[str]:
    return {f"{int(h):02d}:{m}" for h, m in re.findall(r"(?<![\d:])(\d{1,2}):(\d{2})(?![\d:])", s)}


def _grounded(text: str, facts: str) -> bool:
    """Das Modell erfindet nichts: jeder Eurobetrag und jede Uhrzeit in seinem Text muss in den Fakten des Codes stehen
    (Stand der Buchung, Vorlage, Tool-Ergebnisse). Glatte Beträge dürfen gerundet sein. Sonst gilt die Vorlage."""
    have = _figures(facts)
    amounts = re.findall(r"(\d[\d.,]*\d|\d)\s*(?:€|Euros?\b|EUR\b)", text, re.I) + re.findall(r"€\s*(\d[\d.,]*\d|\d)", text)  # "57,99 €" und "€57.99"
    for raw in amounts:
        if not any(abs(v - f) < 0.006 or (v.is_integer() and abs(v - f) <= 0.5) for v in _figures(raw) for f in have):
            return False
    # Wochentage rechnet das Modell nicht selbst aus: genannt werden dürfen nur die Tage, die als Datum in den Fakten stehen
    days = {d.weekday() for d in (_safe(lambda x=x: datetime.fromisoformat(x)) for x in re.findall(r"\d{4}-\d{2}-\d{2}", facts)) if d}
    days |= {i for i, ab in enumerate(DAYS) if re.search(rf"\b{ab}, \d", facts)}  # so schreibt _day den Wochentag in die Vorlagen
    said = {i for names in (WEEKDAYS, WEEKDAYS_EN) for i, w in enumerate(names) if re.search(rf"\b{w}s?\b", text.lower())}
    return _clocks(text) <= _clocks(facts) and said <= days


def _tidy(text: str) -> str:
    """Hausregeln für Modelltext: keine langen Gedankenstriche, keine Pfeile."""
    text = re.sub(r"\s*[\u2014\u2013]\s*", ", ", text or "")
    return re.sub(r"[ \t]{2,}", " ", re.sub(r"\s*(?:\u2192|->|=>)\s*", " ", text)).strip()


def _state(c: dict) -> str:
    return _system(c).split("\n\nCompany rules:", 1)[1]


def _mind(c: dict, msgs: list, allowed: tuple = (), rounds: int = 3, limit: float = 10.0, live=None, first: float = 0, think: bool = True) -> tuple[str, list, str]:
    """Begrenzter Modelllauf neben dem Chat: derselbe Systemblock und dieselbe Tool-Liste wie im Chat (ein gemeinsamer Prompt-Cache),
    ausgeführt werden aber nur die Tools aus allowed. live(text) bekommt den wachsenden Text. Liefert (Text, Tool-Aufrufe, Tool-Ergebnisse).
    Wirft bei Zeitlimit, Fehler oder Ablehnung: der Aufrufer nimmt dann die Vorlage des Codes."""
    tools = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in TOOLS]
    t0, ops, seen, text, nudged = time.time(), [], [], "", False
    for _ in range(rounds + 1):
        left = limit - (time.time() - t0)
        if left < 1.5:
            break
        rules_part, state_part = _system(c).split("\n\nCompany rules:", 1)
        args = dict(model=CLAUDE_MODEL, max_tokens=3000, tools=tools, messages=msgs, output_config={"effort": CLAUDE_EFFORT},
                    system=[{"type": "text", "text": rules_part, "cache_control": {"type": "ephemeral"}},
                            {"type": "text", "text": "Company rules:" + state_part}])
        if not allowed:
            args["tool_choice"] = {"type": "none"}  # nur formulieren: ändert den Cache von Tools und Systemblock nicht
        if not think:
            args["thinking"] = {"type": "disabled"}  # ein Satz zum Umformulieren braucht kein Nachdenken: das erste Wort kommt früher
        part = ""
        with _claude.with_options(timeout=left, max_retries=0).messages.stream(**args) as stream:
            for ev in stream:
                if time.time() - t0 > limit or (first and not part and not text and time.time() - t0 > first):
                    raise TimeoutError("model time limit exceeded")
                if ev.type == "text":
                    part += ev.text
                    if live:
                        live(_join(text, part))
            r = stream.get_final_message()
        if r.stop_reason == "refusal":
            raise RuntimeError("model refused")
        _mind_trouble["fails"] = 0  # das Modell antwortet
        said = "".join(blk.text for blk in r.content if blk.type == "text").strip()
        text = _join(text, said)
        calls = [blk for blk in r.content if blk.type == "tool_use"]
        if r.stop_reason != "tool_use" or not calls:
            if text or nudged or not ops:
                return text, ops, " ".join(seen)
            nudged = True  # Tools gelaufen, aber kein Satz dazu: einmal nachfassen, wie im Chat
            msgs = msgs + [{"role": "assistant", "content": r.content or "(done)"}, {"role": "user", "content": "(Now write your message to the traveller, in English.)"}]
            continue
        results = []
        if any(blk.name in ("find_cars", "select_car") for blk in calls):
            _warm_wait(c["booking"], max(1.0, limit - (time.time() - t0) - 3))  # die ganze Angebotsliste lädt seit _build: kurz darauf warten statt doppelt holen
        for blk in calls:
            a = blk.input if isinstance(blk.input, dict) else {}
            if blk.name not in allowed:
                results.append({"type": "tool_result", "tool_use_id": blk.id, "is_error": True, "content": "This tool isn't available here."})
                continue
            with LOCK:
                saved = _save(c)
                try:
                    res, _ = _run_tool(c, blk.name, a)
                    ops.append([blk.name, a])
                    seen.append(res or "")
                    results.append({"type": "tool_result", "tool_use_id": blk.id, "content": res or "ok"})
                except Exception as err:  # auch falsche Argumenttypen vom Modell
                    results.append({"type": "tool_result", "tool_use_id": blk.id, "is_error": True, "content": _restore(c, saved, err)})
        if said and all(blk.name in UI_TOOLS for blk in calls):
            return text, ops, " ".join(seen)  # Text steht, dazu kamen nur Antwortknöpfe: keine weitere Runde
        msgs = msgs + [{"role": "assistant", "content": r.content}, {"role": "user", "content": results}]
    raise TimeoutError("model time limit exceeded")


# ----- 1. Eröffnung: das Modell schaut auf Termin und Vorschlag -----

def _event_brief(c: dict) -> str:
    e = c["event"]
    last = (_dt(e["end"][:10] + "T00:00") - timedelta(days=1)) if e.get("all_day") else None  # ganztägig: das Ende im Kalender ist der Tag danach
    when = (f"all day, {_day(_dt(e['start'][:10] + 'T00:00'))}" + (f" up to and including {_day(last)}" if last and f"{last:%Y-%m-%d}" > e["start"][:10] else "")
            if e.get("all_day") else f"{_when(e['start'])} to {_dt(e['end']):%H:%M}")
    lines = [f"Title: {e['title']}", f"Time: {when}", f"Location: {e.get('location') or 'unknown'}",
             f"Attendees per calendar: {e.get('attendees') or 'not given'} (these are invitees, not automatically passengers)"]
    if e.get("description"):
        lines.append(f"Description: {' '.join(str(e['description']).split())[:600]}")
    day = [f"{x['title']} ({'all day' if len(x['start']) <= 10 else x['start'][11:16]}{', ' + x['location'] if x.get('location') else ''})" for x in c.get("day") or []]
    lines.append("Other events on the same day: " + ("; ".join(day) if day else "none"))
    w, b = c.get("wish") or {}, c.get("booking") or {}
    if w.get("done"):
        lines.append(f"Explicit wish of the traveller: {_wish_text(c)}. The code has already chosen the {(b.get('offer') or {}).get('title')} for it: leave this car. "
                     + ("It fits the company rules." if b["check"]["compliant"] else
                        f"The code's rule check says: {b['check']['reason']}. Say that in half a sentence and that {EMP['approver']} then decides, "
                        "and make your one question the one about the reason (ask_open_question with key reason)."))
    elif w.get("done") is False and _wish_text(c):
        lines.append(f"Explicit wish of the traveller: {_wish_text(c)}. There's no offer for it at this station: say so honestly in half a sentence. "
                     "As your one question you may offer to show the sportiest or most similar cars at this station (quick_replies).")
    return "\n".join(lines)


def _mark(b: dict) -> list:
    return [(b.get("offer") or {}).get("title"), b["pickup"], b["return"], round(b.get("price_total") or 0, 2)]


def _think_intro(c: dict) -> dict | None:
    """Das Modell schaut einmal auf Termin, Vorlieben, Firmenregeln und den fertigen Vorschlag, darf ihn mit den Tools aus INTRO_TOOLS anpassen
    und schreibt die Eröffnungsnachricht. Liefert {text, chips} für _intro oder None, dann gilt die Vorlage.
    Der Code behält das letzte Wort: Beträge und Uhrzeiten müssen in den Fakten stehen (_grounded), und ein Vorschlag, der
    vorher zu den Firmenregeln gepasst hat, darf danach nicht dagegen verstoßen. Sonst wird alles zurückgestellt."""
    b = c["booking"]
    if not _mind_on() or not b.get("offer") or DEMO_MODE["on"]:  # Demo-Modus: die Vorlage, damit die Eröffnung jedes Mal gleich ist
        return None
    with LOCK:
        draft, state, saved, was_ok = _intro(c)["text"], _state(c), _save(c), b["check"]["compliant"]
        # neben der Buchung ändern die Tools der Eröffnung auch die Angaben zur Fahrt (trip_details, Getriebewunsch) und die Begründung:
        # wird verworfen, gehen beide mit zurück, sonst stünde rechts "mit Ausrüstung" neben einem Auto, das nie dafür gewählt wurde
        saved_info, saved_note = copy.deepcopy(c.get("trip_info")), c.get("note")
        c.pop("_chips", None)
    user = ("(New calendar event detected. The code has built the suggestion for it that is in the state below. Take one look at event and suggestion "
            "and write the opening message to the traveller, in English.)\n"
            f"{_event_brief(c)}\n"
            f"The code's draft, all numbers in it are correct: {draft}\n\n"
            "First: does the suggestion fit exactly this event? If the event or its description mentions passengers, lots of luggage or equipment "
            "or the project, record that first with trip_details ('I'm driving alone' is people=1 too): the code then sizes the car accordingly, "
            "and the question about it goes away. For bulky equipment (trade fair booth, roll-up banner, counter, tool boxes) set equipment=true: "
            "the code then switches to an estate car or bigger on its own. "
            "If the event clearly needs more beyond that (very long distance, different car needed), you may adjust it: find_cars with budget_only=true and select=true for another car (for equipment group STATION_WAGON), "
            "set_mileage for the kilometres, change_trip for the times. Only within the company rules and the remembered preferences and only with a reason "
            "that is in the event. If in doubt, change nothing and ask instead. If you need several tools, call them together in one turn.\n"
            "Second the message, at most 30 words, in the short tone of the draft: car and total price, then the one point she needs to know for exactly "
            "this event (your reason for an adjustment, otherwise the most important thing from the draft), then at most one question. Pick the question "
            "whose answer changes the booking most. If it's under 'Open questions', ask it in your own words and call "
            "ask_open_question with its key in the same turn. If it's your own question, set quick_replies in the same turn. If nothing is open, ask no question.\n"
            "Invent nothing: amounts, times and kilometres only from the state, the draft or tool results. Write prices like '€57.99', times like '10:00', dates like 'Tue, 1 Dec'. "
            "The code detects problems with times and opening hours: only mention what is in the draft or under 'Open questions', and don't work out weekdays or times yourself. "
            "Don't list figures (seats, driving time, kilometres), unless exactly one of them is the reason or the problem. "
            "No filler like 'that fits your meeting', no greeting, no pointer to the book button. Don't talk about your check or "
            "your sources ('according to the description', 'according to the check', 'I'm not changing anything', 'the suggestion fits'): just say what applies and why.")
    # Schlüssel aus allem, was das Modell sieht (Termin, Vorschlag, Regeln, Vorlieben, Aufgabe): gleiche Eingaben nach einem Neustart kosten keinen
    # neuen Aufruf. Die Liste der buchbaren Extras bleibt draußen: SIXT Stage liefert sie bei jedem Entwurf in anderer Auswahl und Reihenfolge.
    seen_by_model = re.sub(r"\nExtras: \[.*?\]\.\n", "\n", _system(c), flags=re.S)
    key = hashlib.sha256(json.dumps([MIND_VERSION, CLAUDE_MODEL, CLAUDE_EFFORT, seen_by_model, user], ensure_ascii=False).encode()).hexdigest()[:32]

    def undo():
        with LOCK:
            c["booking"].update(saved)
            c["trip_info"] = copy.deepcopy(saved_info) if saved_info is not None else {}
            if saved_note is None:
                c.pop("note", None)
                c["booking"].pop("note", None)
            else:
                c["note"] = c["booking"]["note"] = saved_note
            c.pop("_chips", None)
            _finish(c)

    hit = _cache_get(key)
    if hit and not hit.get("text"):  # beim letzten Mal hat der Code den Modelltext verworfen: gleiche Eingaben, gleiche Vorlage, kein neuer Aufruf
        STATS["eroeffnung_cache"] += 1
        return None
    if hit:  # schon einmal gedacht (z. B. vor dem Neustart): dieselben Tool-Aufrufe noch einmal ausführen, kein Modellaufruf
        try:
            with LOCK:
                for name, a in hit.get("ops") or []:
                    _run_tool(c, name, a)
                if _mark(b) == hit.get("after") and (b["check"]["compliant"] or not was_ok):
                    STATS["eroeffnung_cache"] += 1
                    return {"text": hit["text"], "chips": c.pop("_chips", None), "cached": True}
        except Exception:
            pass
        undo()  # SIXT liefert inzwischen etwas anderes: neu denken
    began = time.time()
    try:
        text, ops, seen = _mind(c, [{"role": "user", "content": user}], INTRO_TOOLS, rounds=3, limit=INTRO_LIMIT)
        text = _tidy(text)
        with LOCK:
            facts = " ".join([state, draft, seen, _state(c), _intro(c)["text"]])
            why = ("no text" if not text else "too long" if len(text) > 700 else "amount, time or weekday not grounded" if not _grounded(text, facts)
                   else "no offer any more" if not b.get("offer") else "breaks the company rules" if was_ok and not b["check"]["compliant"]
                   else "wished car swapped" if (c.get("wish") or {}).get("done") and b["offer"]["title"] != saved["offer"]["title"] else "")
        if why:
            _cache_put(key, {"text": "", "why": why})  # verworfen ist auch ein Ergebnis: der Neustart fragt nicht noch einmal
    except Exception as err:  # Zeitlimit, Netz, Limit: nicht merken, beim nächsten Mal neu versuchen
        _mind_failed(err)
        why = type(err).__name__
    if why:
        print(f"[orca] Eröffnung {c['id']}: Vorlage statt Modell ({why})")  # nur der Grund, nie Inhalte oder Schlüssel
        STATS["eroeffnung_vorlage"] += 1
        undo()
        return None
    STATS["eroeffnung_modell"] += 1
    STATS["eroeffnung_sekunden"] = (STATS.get("eroeffnung_sekunden") or [])[-19:] + [round(time.time() - began, 1)]  # Dauer der letzten Modellläufe
    _cache_put(key, {"text": text, "ops": ops, "after": _mark(b)})
    return {"text": text, "chips": c.pop("_chips", None)}


def _open(c: dict):
    """Zweiter Teil von _build, wenn ein Modell da ist: erst denkt das Modell mit, dann steht die Fahrt offen. Läuft im Pool _minds,
    damit die Vorschläge der anderen Fahrten währenddessen weitergebaut werden."""
    try:
        c.setdefault("activity", []).append({"at": time.time(), "text": "Orca is looking at the event, rules and suggestion"})  # letzter Schritt im Live-Protokoll des Bauens
        said = _safe(lambda: _think_intro(c))
        with LOCK:
            try:
                m = _intro(c, said)
            except Exception:
                m = _intro(c)
            c["messages"].append(m)
            _soft_seen(c, m["chips"])
            c["status"] = "open"
        _prefetch(c["booking"])
    except Exception as err:
        with LOCK:
            c["status"], c["error"] = "error", _human_error(err)


# ----- 2. Antworten auf Klicks und proaktive Meldungen: der Code liefert sofort, das Modell formuliert danach -----

def _voice(c: dict, m: dict, why: str, label: str = "", more: str = ""):
    """Lässt das Modell den Text einer Nachricht schreiben, die der Code schon mit Widgets, Chips und Vorlagentext angehängt hat.
    Die Nachricht geht sofort raus (text leer, draft = Vorlage, writing = true), der Text wächst danach in activity().voices[id].
    Am Ende steht in text der Modelltext oder, bei Zeitlimit, Fehler oder erfundenen Zahlen, die Vorlage."""
    if not _mind_on() or not (m.get("text") or "").strip() or DEMO_MODE["on"]:
        return
    m["draft"], m["text"], m["writing"] = m["text"], "", True
    c.setdefault("voices", {})[m["id"]] = ""
    _minds.submit(_voice_run, c, m, why, label, more)


def _voice_run(c: dict, m: dict, why: str, label: str, more: str = ""):
    draft, text = m["draft"], ""
    try:
        with LOCK:
            state, chips = _state(c), m.get("chips") or []
            upto = next((i for i, x in enumerate(c["messages"]) if x is m), len(c["messages"]))
            msgs = [{"role": "assistant" if x["role"] == "agent" else "user", "content": x["text"] or x.get("draft") or ""}
                    for x in c["messages"][max(0, upto - 8):upto] if x["text"] or x.get("draft")]
        if not msgs or msgs[0]["role"] != "user":
            msgs.insert(0, {"role": "user", "content": f"(New calendar event detected: {c['event']['title']})"})
        if why == "click":
            task = (f"(She just tapped \"{label}\". The code has already carried it out, the booking on the right shows it. Result according to the code: \"{draft}\" {more}\n"
                    "Now write your reply to her in English, at most two short sentences: what changed and what follows from it for exactly this trip. "
                    "If the result ends with a question, exactly that question stays your last sentence, in your own words. If there's no question, don't ask one either "
                    "and don't offer anything new. "
                    "Amounts and times only from the result or the state, written like '€57.99' and '10:00', invent nothing, no tool.)")
        else:
            task = (f"(You're reaching out on your own, she didn't ask anything. Occasion: {why}. The code's notice with all facts: \"{draft}\"\n"
                    "Write this notice in your own words in English, at most three short sentences: first what happened, then what you've already done or suggest. "
                    "If the notice contains a question, it stays your last sentence. "
                    + (f"Under your notice are the reply buttons {', '.join(chr(34) + ch['label'] + chr(34) for ch in chips)}: you may end with the one question that fits them exactly. "
                       if chips else "Don't ask a question. ")
                    + "Amounts, times and names only from the notice, invent nothing, no tool.)")
        msgs.append({"role": "user", "content": task})
        said, _, _ = _mind(c, msgs, (), rounds=1, limit=VOICE_LIMIT, first=VOICE_FIRST, think=False, live=lambda t: c["voices"].__setitem__(m["id"], t) if m["id"] in c.get("voices", {}) else None)
        said = _tidy(said)
        # Der Code behält das letzte Wort: belegte Zahlen, und genau dann eine Frage, wenn auch die Vorlage eine stellt (an ihr hängen die Antwortknöpfe)
        bad = ("no text" if not said else "too long" if len(said) > max(420, 2 * len(draft)) else "amount, time or weekday not grounded" if not _grounded(said, " ".join([draft, more, state]))
               else "question dropped" if "?" in draft and "?" not in said
               else "question invented" if "?" in said and "?" not in draft and (why == "click" or not chips) else "")
        if bad:
            print(f"[orca] Antworttext {c['id']}: Vorlage statt Modell ({bad})")  # nur der Grund, nie Inhalte oder Schlüssel
        else:
            text = said
    except Exception as err:
        print(f"[orca] Antworttext {c['id']}: Vorlage statt Modell ({type(err).__name__})")
        _mind_failed(err)
    finally:
        with LOCK:
            m["text"] = text or draft
            STATS["text_modell" if text else "text_vorlage"] += 1
            if text:
                m["by"] = "model"
            m.pop("writing", None)
            m.pop("draft", None)
            (c.get("voices") or {}).pop(m["id"], None)
            c["seq"] += 1


# ----- 3. Tools für Freitext -----

def tool_trip_details(c: dict, a: dict) -> tuple[str, list]:
    """Mitfahrende, Gepäck und Projekt aus einem frei formulierten Satz. Die Größe des Autos richtet der Code danach (_trip_answer)."""
    info, out = c.setdefault("trip_info", {}), []
    if a.get("people") is not None or a.get("luggage") is not None or a.get("equipment"):
        try:
            n = min(9, max(1, int(a["people"]))) if a.get("people") is not None else int(info.get("passengers") or 1)
        except (TypeError, ValueError):
            n = 1
        bulky = bool(a.get("equipment"))
        bags = bulky or (bool(a["luggage"]) if a.get("luggage") is not None else bool(info.get("bags")))
        # Das Modell liest nur aus, der Code wählt das Auto: bei sperrigem Material mindestens ein Kombi (_wants, 4 Koffer)
        info["passengers"] = n  # vor _trip_answer: bei "viel Gepäck" rechnet es mit der genauen Zahl der Leute
        out.append(_trip_answer(c, "passengers", "bags" if bags and n < 4 else str(min(n, 4)), bulky=bulky)[0])
        info["passengers"], info["bags"] = n, bags or n >= 4  # die genaue Zahl bleibt stehen (Schalter-Check, Gegenvorschlag)
        # rechts in der Buchung sichtbar, was Orca weiß, und per Klick korrigierbar (finish.py, Aktion ask)
        info["from_event"], info["label"] = True, f"Noted: {_who(n)}" + (", with equipment" if bulky else ", with luggage" if bags else "")
        _finish(c)  # die Zeile "Noted: ..." rechts in der Buchung gleich zeigen (_trip_answer hat vor dem Merken gerechnet)
    if isinstance(a.get("project"), str):
        out.append(_trip_answer(c, "project", a["project"])[0])
    return " ".join(out) or "Nothing recorded.", []


def tool_ask(c: dict, a: dict) -> tuple[str, list]:
    q = next((x for x in c.get("questions") or [] if x["key"] == a.get("key")), None)
    if not q:
        return "That question isn't open.", []
    c["_chips"], c["asked"] = q["chips"], q["key"]
    return "The reply buttons for this question are attached to your message. Ask the question in one sentence.", []


TOOLS.append(
    {"name": "trip_details", "description": "Record what the traveller says about exactly this trip: how many people travel in total (counting herself, "
     "'Thomas is coming along' means people=2, 'two colleagues' means people=3), whether there's lots of luggage or equipment (trade fair booth, sample case, tools) "
     "and which project or client the trip is for. The code then checks whether the car is big enough and otherwise switches to a suitable one "
     "within the company rules: take from the result what changed. Use it right away when she mentions something like that, even in the middle of a "
     "longer sentence. Only set the fields she said something about.",
     "parameters": {"type": "object", "properties": {
         "people": {"type": "integer", "description": "People in the car in total, counting the traveller"},
         "luggage": {"type": "boolean", "description": "true for lots of luggage or equipment"},
         "equipment": {"type": "boolean", "description": "true for bulky equipment that does not fit in suitcases (trade fair booth, roll-up banner, counter, "
                       "tool boxes). The code then switches to an estate car or bigger within the company rules."},
         "project": {"type": "string", "description": "Project or client, empty for 'cost center only'"}}}})
TOOLS.append(
    {"name": "ask_open_question", "description": "You ask one of the questions from 'Open questions' in your message in your own words: "
     "the code then attaches the matching reply buttons (they act immediately). Call it in the same turn as your text, instead of quick_replies.",
     "parameters": {"type": "object", "properties": {"key": {"type": "string", "description": "key of the question from 'Open questions'"}}, "required": ["key"]}})
MORE_TOOLS["trip_details"] = tool_trip_details
MORE_TOOLS["ask_open_question"] = tool_ask
STEP_LABELS["trip_details"] = "Taking passengers and luggage"


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .live import _join, _pause  # noqa: E402
from .util import _day, _dt, _when  # noqa: E402
from .offers import _okey, _prefetch, _safe, offers_for  # noqa: E402
from .build import _human_error  # noqa: E402
from .finish import _finish, _intro  # noqa: E402
from .actions import _restore, _save, _soft_seen  # noqa: E402
from .agent import _run_tool, _system  # noqa: E402
from .questions import _trip_answer, _who  # noqa: E402
from .adhoc import WEEKDAYS, WEEKDAYS_EN, _wish_text  # noqa: E402


if __name__ == "__main__":  # Selbsttest: PYTHONPATH=. python -m cases.llm
    assert _figures("€1,250.00 1.234,50 57,99 €57.99 142.5 1,250") == {1250.0, 1234.5, 57.99, 142.5}
    assert not _grounded("It costs €5799.", "Price €57.99") and not _grounded("It costs €1250.", "Price €12.50")
    assert _grounded("It costs €1,250.00.", "Total €1250.00") and _grounded("Now 57,99 €.", "Price €57.99")
    print("ok")
