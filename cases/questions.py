"""Fragen pro Fahrt: Mitfahrer und Gepäck, Projekt, Begründung; Antworten per Chip oder Freitext."""

import re
from datetime import timedelta
from zoneinfo import ZoneInfo

from .config import EMP


TZ = ZoneInfo("Europe/Berlin")
TRIP_KEYS = ("passengers", "project", "reason")
CUSTOMERS = re.compile(r"\b(audi|bmw|bosch|siemens(?: healthineers)?|zf|mercedes|daimler|porsche|vw|volkswagen|sap|allianz|continental|infineon|airbus|man|knorr-bremse)\b", re.I)
_NUM = {"einem": 1, "einer": 1, "zwei": 2, "drei": 3, "vier": 4, "one": 1, "two": 2, "three": 3, "four": 4, "1": 1, "2": 2, "3": 3, "4": 4}


def _customer(title: str) -> str | None:
    m = CUSTOMERS.search(title or "")
    return m.group(1).upper() if m and len(m.group(1)) <= 3 else m.group(1).title() if m else None


def _pax_question(text: str = "Are you travelling alone?") -> dict:
    return {"key": "passengers", "label": "Passengers and luggage", "soft": True, "text": text,
            "chips": [{"label": label, "action": {"type": "answer", "key": "passengers", "value": v}}
                      for label, v in (("Alone", "1"), ("Two of us", "2"), ("Three or more", "4"), ("Lots of luggage", "bags"))]}


def _trip_questions(c: dict) -> list[dict]:
    b, info, qs = c["booking"], c.setdefault("trip_info", {}), []
    if "project" not in info and _customer(c["event"].get("title", "")):
        info["project"] = f"Client {_customer(c['event']['title'])}"  # steht im Termin, keine Frage nötig
    b["project"] = info.get("project")
    if "passengers" not in info:
        # soft: Orca nimmt "allein, normales Gepäck" an. Die Frage steht im Chat, sperrt aber den Buchen-Knopf nicht.
        qs.append(_pax_question())
    if "project" not in info:
        qs.append({"key": "project", "label": "Project or client", "soft": True,
                   "text": "Which project is this trip for?",
                   "chips": [{"label": "Cost center only", "action": {"type": "answer", "key": "project", "value": ""}},
                             {"label": "Internal trip", "action": {"type": "answer", "key": "project", "value": "Internal"}}]})
    a = c.get("approval") or {}
    if c.get("status") == "declined" and a.get("snap") and a["snap"] == _snap(b):  # abgelehnt und seitdem nichts geändert
        qs.append({"key": "reason", "label": "Change something after the decline",
                   "text": f"Change the booking or tell {EMP['approver']} in one sentence why it is needed exactly like this. Then I'll ask again.",
                   "chips": [{"label": label, "action": {"type": "answer", "key": "reason", "value": label}}
                             for label in ("Important client meeting", "The train doesn't fit the schedule", "Lots of luggage or equipment")]})
    elif b.get("offer") and not b["check"]["compliant"] and not c.get("note"):
        qs.append({"key": "reason", "label": "Reason for approval",
                   "text": f"This car is over the company rules. Why do you need exactly this one? {EMP['approver']} will see the reason.",
                   "chips": [{"label": label, "action": {"type": "answer", "key": "reason", "value": label}}
                             for label in ("Important client meeting", "Lots of luggage or equipment", "Nothing else available")]})
    return qs


def _trip_answer(c: dict, key: str, value: str) -> tuple[str, list]:
    info, b = c.setdefault("trip_info", {}), c["booking"]
    if key == "project":
        info["project"] = value.strip()[:80] or None
        _finish(c)
        return (f"Good, the trip is billed to **{info['project']}**." if info["project"] else f"Good, it's billed to cost center {EMP['cost_center']} only."), []
    if key == "reason":
        out = tool_note(c, value)
        _finish(c)  # die Begründung steht: die offene Frage danach fällt weg, der Knopf wird frei
        return out
    n = 2 if value == "bags" else max(1, _NUM.get(value, 1))
    for k in ("from_event", "label", "bulky"):  # ihre Antwort gilt jetzt statt der Lesart aus dem Termin
        info.pop(k, None)
    info["passengers"], info["bags"] = n, value == "bags" or n >= 4
    seats, bags = (5 if n >= 4 else n), (3 if info["bags"] else 0)
    need = _need(c)  # gemerkte Vorlieben zählen mit (Automatik, Koffer, Sitze)
    seats, bags = max(seats, need["seats"]), max(bags, need["bags"])
    o = b["offer"]
    fits = lambda x: (x["passengers"] or 0) >= seats and (x["bags"] or 0) >= bags and (x["automatic"] or not need["automatic"])  # noqa: E731
    if o and fits(o):
        _finish(c)
        return f"Fits, the **{o['title']}** has {o['passengers']} seats and {o['bags']} bags, that's enough.", []
    pool = [x for x in (_safe(lambda: offers_for(b, full=True)) or offers_for(b)) if fits(x)]
    pick = _choose([x for x in pool if x["compliant"]] or pool, c) if pool else None
    if not pick:
        _finish(c)
        return f"There's no bigger car available at {b['station']['title']} right now, so the {o['title'] if o else 'suggestion'} stays in.", []
    b["offer"] = pick
    _finish(c)
    return f"Then I'll take the **{pick['title']}** with {pick['passengers']} seats and {pick['bags']} bags, {eur(b['price_total'])} in total.", []


def _passengers_in(t: str) -> tuple[int | None, bool]:
    t = t.lower()
    bags = bool(re.search(r"gepäck|koffer|material|messestand|muster|luggage|baggage|suitcase|\bbags\b|equipment|samples|trade fair|booth", t) and not re.search(r"\bnur (laptop|handgepäck)|\b(?:just|only) (?:a |my )?laptop", t))
    m = re.search(r"mit\s+(einem|einer|zwei|drei|vier|\d)\s+kolleg|with\s+(a|an|one|two|three|four|\d)\s+(?:colleague|coworker|co-worker)", t)
    en = re.search(r"\b(two|three|four|five)\s+of\s+us\b|\b(two|three|four|five|\d)\s+(?:people|persons)\b", t)
    if m:
        w = m.group(1) or m.group(2)
        n = ({"a": 1, "an": 1}.get(w) or _NUM.get(w, 1)) + 1
    elif re.search(r"\ballein|\balone\b|by myself|on my own|just me", t):
        n = 1
    elif en:
        w = en.group(1) or en.group(2)
        n = int(w) if w.isdigit() else _GROUP[w]
    else:
        n = next((v for w, v in (("zu zweit", 2), ("zu dritt", 3), ("zu viert", 4), ("zu fünft", 5)) if w in t), None)
    return n, bags


def _who(n: int) -> str:
    return "alone" if n == 1 else f"{n} people"


def _event_trip_info(e: dict) -> dict | None:
    """Mitfahrer und Gepäck aus Titel und Beschreibung des Termins. None, wenn dort nichts dazu steht."""
    raw = f"{e.get('title') or ''}. {e.get('description') or ''}"
    n, bags = _passengers_in(raw)
    # "Thomas fährt mit", "Anna und Jan kommen mit", "Thomas is coming along", "Anna and Jan are joining"
    m = (re.search(r"\b([A-ZÄÖÜ][a-zäöüß]+(?:(?:,\s*|\s+und\s+)[A-ZÄÖÜ][a-zäöüß]+)*)\s+(?:fährt|fahren|kommt|kommen)\s+(?:auch\s+)?mit\b", raw)
         or re.search(r"\b([A-Z][a-z]+(?:(?:,\s*|\s+and\s+)[A-Z][a-z]+)*)\s+(?:is|are)\s+(?:also\s+)?(?:coming(?:\s+along|\s+with\s+me)?|joining)\b", raw))
    if n is None and m:
        n = 1 + len(re.split(r",\s*|\s+und\s+|\s+and\s+", m.group(1)))
    if n is None and not bags:
        return None
    bulky = bool(re.search(r"messestand|rollbanner|theke|musterkoffer|material|booth|roll-?up|banner|sample case|equipment", raw.lower()))
    n = n or 1
    who = _who(n)
    return {"passengers": n, "bags": bags or n >= 4, "bulky": bulky, "from_event": True,
            "label": f"From the meeting: {who}" + (", with equipment" if bulky else ", with luggage" if bags else "")}


# "eine Stunde früher abholen", "30 Minuten später zurückgeben", "pick up an hour earlier", "return 30 minutes later"
SHIFT = re.compile(r"(\d+|eine?r?|halbe|an?|half an?)\s*(stunden?|std|minuten|min|hours?|minutes?|mins?)\s+(früher|später|earlier|later)\s+(ab\w*|zurück\w*|rückgabe|bringen)"
                   r"|(pick(?:\s*up|\s+it\s+up)?|return|drop\s+off|bring\s+it\s+back)\s+(?:the car\s+|it\s+)?(\d+|an?|half an?)\s*(hours?|minutes?|mins?)\s+(earlier|later)")
AGREE = re.compile(r"\b(passt|ok|okay|in ordnung|reicht|geht klar|kein problem|komme (?:\w+ )?später|bin (?:\w+ )?zurück"
                   r"|fine|that works|no problem|i'?ll (?:be|arrive) (?:a bit |a little )?late|i'?ll be back)\b")


def _typed_answer(c: dict, text: str) -> tuple[str, list] | None:
    """Freitext als Antwort auf die gerade offene Frage pro Fahrt. Sonst None, dann übernimmt der Agent."""
    keys = [x["key"] for x in c.get("questions") or []]
    q = keys[0] if keys else None
    low = text.lower()
    m = SHIFT.search(low)
    if m:
        amount, unit, way, what = (m.group(1), m.group(2), m.group(3), m.group(4)) if m.group(1) else (m.group(6), m.group(7), m.group(8), m.group(5))
        half = amount in ("halbe", "half a", "half an")
        n = 30 if half else int(amount) if amount.isdigit() else 1
        mins = n * (60 if unit.startswith(("stunde", "std", "hour")) and not half else 1) * (-1 if way in ("früher", "earlier") else 1)
        b = c["booking"]
        if what.startswith(("ab", "pick")):
            return tool_times(c, _iso(_dt(b["pickup"]) + timedelta(minutes=mins)), None)
        return tool_times(c, None, _iso(_dt(b["return"]) + timedelta(minutes=mins)))
    if q in ("pickup_late", "return_early") and "?" not in text and AGREE.search(low):
        return _ack(c, q), []
    if "passengers" in keys:  # Mitfahrer werden erkannt, egal welche Frage gerade oben steht
        n, bags = _passengers_in(text)
        if n or bags:
            return _trip_answer(c, "passengers", "bags" if bags and (n or 1) < 4 else str(n or 2))
    if q == "project" and "?" not in text and len(text) <= 80:
        return _trip_answer(c, "project", "" if re.search(r"\b(keins|kein projekt|nur kostenstelle|none|no project|cost center only|just the cost center|only the cost center)\b", text.lower()) else text)
    if q == "reason" and "?" not in text:
        return _trip_answer(c, "reason", text)
    return None


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .util import _dt, _iso, eur  # noqa: E402
from .offers import _safe, offers_for  # noqa: E402
from .build import _choose  # noqa: E402
from .finish import _finish, _snap  # noqa: E402
from .tools import tool_note, tool_times  # noqa: E402
from .actions import _ack  # noqa: E402
from .agent_rules import _GROUP  # noqa: E402
from .prefs import _need  # noqa: E402
