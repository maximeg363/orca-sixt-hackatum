"""Wie immer: Gewohnheiten der Reisenden merken, anwenden, vergessen."""

import re
import time
import uuid
import httpx

from .state import CASES, LOCK, MORE_ACTS, MORE_TOOLS, STEP_LABELS
from .tool_schema import TOOLS


# ---------- Wie immer: Gedächtnis für Gewohnheiten der Reisenden ----------
# Was die Reisende einmal sagt ("ich fahre nur Automatik"), gilt für alle Fahrten: es steht im Systemprompt jeder Fahrt,
# und was der Code auswerten kann (Getriebe, Koffer, Sitze, Vorabend), wirkt in _choose und in den Rückfragen.
# Firmenregeln gehen immer vor: gewählt wird nur unter Autos, die trips.check besteht. State im Speicher wie die Cases.

PREFS: list[dict] = []
PREF_KINDS = ("automatic", "min_bags", "min_seats", "no_evening_pickup", "note")
HABIT = re.compile(r"\b(immer|nie|niemals|grundsätzlich|generell|jedes ?mal|ab jetzt|in zukunft|künftig"
                   r"|always|never|generally|every time|from now on|in (?:the )?future)\b", re.I)


def preferences() -> list[dict]:
    """Gemerkte Vorlieben für die Oberfläche: [{ id, text, kind, value, why, from, at }]."""
    return [{k: p.get(k) for k in ("id", "text", "kind", "value", "why", "from", "at")} for p in PREFS]


def _need(c: dict) -> dict:
    """Was die gemerkten Vorlieben von Auto und Ablauf verlangen. Vorlieben nur für diese Fahrt stehen in c['own_prefs']."""
    need = {"automatic": False, "bags": 0, "seats": 0, "no_eve": False}
    for p in [*PREFS, *(c.get("own_prefs") or [])]:
        if p["kind"] == "automatic":
            need["automatic"] = True
        elif p["kind"] == "min_bags":
            need["bags"] = max(need["bags"], p.get("value") or 0)
        elif p["kind"] == "min_seats":
            need["seats"] = max(need["seats"], p.get("value") or 0)
        elif p["kind"] == "no_evening_pickup":
            need["no_eve"] = True
    return need


def _pref_ok(o: dict, need: dict) -> bool:
    return bool((o.get("automatic") or not need["automatic"]) and (o.get("bags") or 0) >= need["bags"] and (o.get("passengers") or 0) >= need["seats"])


def _wants(c: dict) -> dict:
    """Vorlieben plus das, was für diese Fahrt schon beantwortet ist (Mitfahrer, Gepäck)."""
    need, info = _need(c), c.get("trip_info") or {}
    n = info.get("passengers") or 0
    need["seats"] = max(need["seats"], 5 if n >= 4 else n)
    need["bags"] = max(need["bags"], 4 if info.get("bulky") else 3 if info.get("bags") else 0)  # Messestand oder Musterkoffer: Kombi
    return need


def _prefs_line(c: dict) -> str:
    """Zeilen für den Systemprompt jeder Fahrt: was die Reisende schon einmal gesagt hat, und ob die Fahrt schon abgeschlossen ist."""
    items = [p["text"] + (f" (reason: {p['why']})" if p.get("why") else "") for p in PREFS]
    own = [p["text"] for p in c.get("own_prefs") or []]
    done = "The car has been returned, the trip is complete. The booking receipt with cost center is in the chat, the invoice with the final amount comes from SIXT.\n" if c.get("returned") else ""
    if not items and not own:
        return "Remembered preferences of the traveller: none yet.\n" + done
    return done + ("Remembered preferences of the traveller (apply to all trips, she has said them before: stick to them and don't ask again, "
            "company rules come first): " + "; ".join(items or ["none"]) + "." + (f" Only for this trip: {'; '.join(own)}." if own else "") + "\n")


def _rechoose(c: dict) -> dict | None:
    """Vorschlag passend zu Vorlieben und Fahrt neu wählen, nur unter Autos innerhalb der Firmenregeln. Erst die schnelle Liste, dann alle der Station."""
    b, want = c["booking"], _wants(c)
    for pool in (lambda: offers_for(b), lambda: offers_for(b, full=True)):
        fits = [o for o in _safe(pool) or [] if o["compliant"] and _pref_ok(o, want)]
        if fits:
            return _choose(fits, c)
    return None


def _eve_chip(c: dict) -> bool:
    """Steht in der offenen Frage zur Abholzeit gerade der Vorschlag, früher (am Vorabend) abzuholen?"""
    return any(ch["action"].get("type") == "set_times" and ch["action"].get("pickup")
               for q in c.get("questions") or [] if q["key"] == "pickup_late" for ch in q["chips"])


def _apply_pref(c: dict, p: dict) -> dict | None:
    """Wendet eine neue Vorliebe auf eine offene Fahrt an. Liefert, was sich geändert hat ({old, to} oder {eve}), sonst None.
    Die Spur bleibt in c['pref_marks'], damit 'nur diesmal' und Löschen die Änderung zurücknehmen können."""
    b = c.get("booking")
    if not b or c["status"] not in ("open", "declined") or not b.get("offer"):
        return None
    o, mark, had_eve = b["offer"], {}, _eve_chip(c)
    if not _pref_ok(o, _need(c)):
        pick = _rechoose(c)
        if pick and pick["id"] != o["id"]:
            before = _snap(b)
            b["offer"] = pick
            mark = {"old": o, "to": pick["id"]}
    if not mark and p["kind"] != "no_evening_pickup":
        return None
    _finish(c)
    if mark:
        after = _snap(b)
        b["changed"] = [k for k in after if after[k] != before[k]]
    elif had_eve and not _eve_chip(c):
        mark = {"eve": True}
    if mark:
        c.setdefault("pref_marks", {})[p["id"]] = mark
    return mark or None


def _tell(c: dict, text: str):
    """Orca meldet sich in einer Fahrt, die gerade nicht offen sein muss. Die nächste offene Frage hängt an, damit ihre Antwortknöpfe am Ende bleiben."""
    b, qs = c["booking"], [q for q in c.get("questions") or [] if not q.get("soft")]
    chips = []
    if qs:
        text += "\n\n" + qs[0]["text"]
        chips, c["asked"] = qs[0]["chips"], qs[0]["key"]
    elif b.get("can_checkout") and c["status"] == "open":
        chips = [{"label": "Book now", "action": {"type": "checkout"}}]
    c["messages"].append(_msg("agent", text, chips=chips))
    c["alert"] = True
    c["seq"] += 1


def tool_remember(c: dict, text: str, kind: str = "note", value=None, why: str = "") -> tuple[str, list]:
    """Merkt sich eine Gewohnheit für alle Fahrten, passt diese Fahrt an und meldet sich in den anderen offenen Fahrten, deren Vorschlag sich ändert."""
    text = " ".join(str(text or "").split()).strip(" .!")[:80]
    if not text:
        return "Please tell me in one sentence what I should remember for all trips.", []
    kind = kind if kind in PREF_KINDS else "note"
    val = None
    if kind in ("min_bags", "min_seats"):
        low = 3 if kind == "min_bags" else 2  # wer sich Gepäck merken lässt, braucht Platz: wie "Mit viel Gepäck" mindestens 3 Koffer
        try:
            val = min(9, max(low, int(value)))
        except (TypeError, ValueError):
            val = 3 if kind == "min_bags" else 5
    PREFS[:] = [x for x in PREFS if not ((x["kind"] == kind and kind != "note") or x["text"].lower() == text.lower())]  # eine Vorliebe je Art, die neue ersetzt die alte
    why = " ".join(str(why or "").split()).strip(" .")[:80]
    p = {"id": uuid.uuid4().hex[:8], "text": text, "kind": kind, "value": val, "why": "" if any(w in text.lower() for w in re.findall(r"\w{5,}", why.lower())) else why,  # ein Grund, der nur die Vorliebe wiederholt, sagt nichts
         "from": c["event"]["title"], "case": c["id"], "at": time.time()}
    PREFS.append(p)
    _step(f"Remembered for all trips: {text}")
    here = _apply_pref(c, p)
    moved = []
    for o in list(CASES.values()):
        if o is c or not o.get("booking"):
            continue
        saved = _save(o)
        try:
            mark = _apply_pref(o, p)
        except (httpx.HTTPError, RuntimeError):  # SIXT antwortet für diese Fahrt nicht: sie bleibt, wie sie war
            o["booking"].update(saved)
            continue
        if not mark:
            continue
        ob = o["booking"]
        if mark.get("to"):
            _tell(o, f"I adjusted your suggestion to \"{text}\": **{ob['offer']['title']}** instead of the {mark['old']['title']}, {eur(ob['price_total'])} in total.")
            moved.append({"id": o["id"], "title": o["event"]["title"], "text": f"{ob['offer']['title']} instead of {mark['old']['title']}"})
        else:
            _tell(o, f"Remembered for all trips: \"{text}\". I won't offer you pickup the evening before here any more.")
            moved.append({"id": o["id"], "title": o["event"]["title"], "text": "no pickup the evening before"})
    if moved:
        _step(f"Adjusted {len(moved)} more {'trip' if len(moved) == 1 else 'trips'}")
    b = c.get("booking") or {}
    parts = [f"Got it: **{text}**. That now applies to all your trips, you don't need to say it again."]
    if here and here.get("to"):
        parts.append(f"So here I'm switching to the **{b['offer']['title']}** instead of the {here['old']['title']}, {eur(b['price_total'])} in total.")
    elif here:
        parts.append("I won't offer you pickup the evening before on this trip any more.")
    elif c["status"] in ("pending", "approved"):
        parts.append("I won't change anything on this trip, it's already booked.")
    elif b.get("offer") and not _pref_ok(b["offer"], _need(c)):
        parts.append("For this trip I can't find a car for that within the company rules, the suggestion stays.")
    elif b.get("offer") and kind in ("automatic", "min_bags", "min_seats"):
        parts.append(f"The {b['offer']['title']} on this trip already fits, nothing changes here.")
    if moved:
        parts.append(f"I've also adjusted {'one more trip' if len(moved) == 1 else f'{len(moved)} more trips'} right away.")
    return " ".join(parts), [{"type": "memory", "id": p["id"], "text": text, "why": p["why"], "trips": moved}]


def forget(pid: str, keep: dict | None = None) -> dict | None:
    """Löscht eine Vorliebe. keep: die Fahrt, in der sie trotzdem weiter gilt ('nur diesmal').
    Was die Vorliebe an anderen offenen Fahrten geändert hat, wird zurückgenommen, mit kurzer Nachricht dort."""
    with LOCK:
        p = next((x for x in PREFS if x["id"] == pid), None)
        if not p:
            return None
        PREFS.remove(p)
        if keep is not None:
            keep.setdefault("own_prefs", []).append(p)
        for c in list(CASES.values()):
            mark = (c.get("pref_marks") or {}).pop(pid, None)
            b = c.get("booking")
            if c is keep or not mark or not b or c["status"] not in ("open", "declined"):
                continue
            back = None
            if mark.get("to") and (b.get("offer") or {}).get("id") == mark["to"]:  # nur zurück, wenn seither niemand ein anderes Auto gewählt hat
                old = mark["old"]
                back = (next((x for x in _safe(lambda: offers_for(b)) or [] if x["id"] == old["id"]), None)
                        or _same_car(_safe(lambda: offers_for(b, full=True)) or [], old) or old)
                b["offer"] = back
            _finish(c)
            if back:
                _tell(c, f"\"{p['text']}\" no longer applies to all trips. Your suggestion is the **{back['title']}** again, {eur(b['price_total'])} in total.")
            elif mark.get("eve"):
                _tell(c, f"\"{p['text']}\" no longer applies to all trips.")
        return p


def _act_pref_once(c: dict, action: dict) -> tuple[str, list]:
    c.pop("_chips", None)  # Antwortvorschläge des Modells aus dem Zug davor gelten nicht für diese Antwort
    p = forget(str(action.get("id", "")), keep=c)
    if not p:
        return "I've already forgotten that, it no longer applies to any other trip.", []
    return f"Okay, **{p['text']}** only applies to this trip. I've forgotten it for all the others.", []


def _habit(text: str) -> tuple | None:
    """Einfache Erkennung einer Gewohnheit im Satz (Plan B ohne Modell): (Vorliebe, Art, Wert) oder None."""
    t = text.lower()
    if (("automatik" in t and re.search(r"\b(nur|immer|ausschließlich|grundsätzlich)\b", t)) or re.search(r"\b(kein\w*|nie) schalt", t)
            or ("automatic" in t and re.search(r"\b(only|always|exclusively)\b", t)) or re.search(r"\b(?:no|never|can't drive|don't drive)\s+(?:a\s+)?manual", t)):
        return "Automatic only", "automatic", None
    if (re.search(r"vorabend|abend vorher|am vortag|evening before|night before|day before", t)
            and re.search(r"geht nicht|geht nie|\bnie\b|\bkein|\bnicht\b|doesn't work|does not work|\bnever\b|can't|cannot|\bnot\b|\bno\b", t)):
        return "No pickup the evening before", "no_evening_pickup", None
    if not HABIT.search(t):
        return None
    m = re.search(r"\b(\w*koffer|messestand|material|gepäck|muster|trade fair case|sample case|\w*case|luggage|equipment|samples|booth)\b", t)
    if m:
        w = m.group(1)
        thing = {"messekoffer": "the trade fair case", "musterkoffer": "the sample case", "koffer": "a suitcase", "messestand": "the trade fair booth",
                 "material": "equipment", "gepäck": "luggage", "muster": "samples"}.get(w, w if w in ("luggage", "equipment", "samples") else f"the {w}")
        return f"Always travels with {thing}", "min_bags", 4 if re.search(r"messe|muster|material|trade fair|sample|equipment|booth", t) else 3
    n = next((v for w, v in (("zu zweit", 2), ("zu dritt", 3), ("zu viert", 4), ("zu fünft", 5), ("two of us", 2), ("three of us", 3), ("four of us", 4), ("five of us", 5)) if w in t), None)
    if n:
        return f"Always travels in a group of {n}", "min_seats", n
    return " ".join(text.split()).strip(" .!")[:80], "note", None


def _rules_pre(c: dict, text: str) -> tuple | None:
    """Vorab-Erkennung im Regel-Agenten für das, was hier unten gebaut ist. None: der Regel-Agent macht weiter wie bisher."""
    h = _habit(text)
    if h:
        with LOCK:  # ändert auch andere Fahrten
            return tool_remember(c, *h)
    return _counter_said(c, text)  # Angebot am Schalter: der Vergleich, bevor die Autosuche unten das genannte Auto einfach übernimmt


TOOLS.append(
    {"name": "remember", "description": "Remember a habit of the traveller for ALL her trips, so she never has to say it again. Use it right away and without asking "
     "when she says something that generally applies to her ('I only drive automatic', 'we always bring the trade fair case', 'the evening before doesn't work, I have a child in the evenings'). "
     "Not for one-off wishes for this one trip. The code then adjusts the suggestions of all open trips, company rules come first: "
     "take from the result what changed, and don't change the car yourself again for it.",
     "parameters": {"type": "object", "properties": {
         "text": {"type": "string", "description": "The preference as a short English note, at most six words, e.g. 'Automatic only', 'No pickup the evening before', 'Always travels with the trade fair case'"},
         "kind": {"type": "string", "enum": list(PREF_KINDS), "description": "automatic: only drives automatic. min_bags: always needs room for luggage or equipment (value = how many bags the car must hold at least: "
                  "3 for lots of luggage, 4 for a trade fair case, sample case, booth or equipment). "
                  "min_seats: always travels with passengers (value = seats). no_evening_pickup: never picks up the evening before. note: anything else, it is then available to you on every trip as a note."},
         "value": {"type": "integer", "description": "Only for min_bags and min_seats"},
         "because": {"type": "string", "description": "The reason in a few words, if she gives one, e.g. 'child in the evenings'"}},
         "required": ["text", "kind"]}})
MORE_TOOLS["remember"] = lambda c, a: tool_remember(c, a.get("text", ""), a.get("kind", "note"), a.get("value"), a.get("because", ""))
MORE_ACTS["pref_once"] = _act_pref_once
STEP_LABELS["remember"] = "Remembering for all trips"


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .live import _step  # noqa: E402
from .util import _msg, eur  # noqa: E402
from .offers import _safe, offers_for  # noqa: E402
from .build import _choose  # noqa: E402
from .finish import _finish, _snap  # noqa: E402
from .options import _same_car  # noqa: E402
from .actions import _save  # noqa: E402
from .counter_check import _counter_said  # noqa: E402
