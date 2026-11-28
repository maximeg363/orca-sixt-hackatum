"""Fragen pro Fahrt: Mitfahrer und Gepäck, Projekt, Begründung. Antworten per Chip, Freitext liest das Modell (trip_details, answer_question)."""

from zoneinfo import ZoneInfo

from .config import EMP


TZ = ZoneInfo("Europe/Berlin")
TRIP_KEYS = ("passengers", "project", "reason")
_NUM = {"einem": 1, "einer": 1, "zwei": 2, "drei": 3, "vier": 4, "one": 1, "two": 2, "three": 3, "four": 4, "1": 1, "2": 2, "3": 3, "4": 4}


def _pax_question(text: str = "Are you travelling alone?") -> dict:
    return {"key": "passengers", "label": "Passengers and luggage", "soft": True, "text": text,
            "chips": [{"label": label, "action": {"type": "answer", "key": "passengers", "value": v}}
                      for label, v in (("Alone", "1"), ("Two of us", "2"), ("Three or more", "4"), ("Lots of luggage", "bags"))]}


def _trip_questions(c: dict) -> list[dict]:
    b, info, qs = c["booking"], c.setdefault("trip_info", {}), []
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


def _trip_answer(c: dict, key: str, value: str, bulky: bool = False) -> tuple[str, list]:
    """bulky: sperriges Material (Messestand, Rollbanner, Werkzeugkisten). Dann zählt nicht die Kofferzahl, es muss ein Kombi oder größer sein."""
    info, b = c.setdefault("trip_info", {}), c["booking"]
    if key == "project":
        info["project"] = value.strip()[:80] or None
        _finish(c)
        return (f"Good, the trip is billed to **{info['project']}**." if info["project"] else f"Good, it's billed to cost center {EMP['cost_center']} only."), []
    if key == "reason":
        out = tool_note(c, value)
        _finish(c)  # die Begründung steht: die offene Frage danach fällt weg, der Knopf wird frei
        return out
    # "Viel Gepäck" sagt nichts über die Zahl der Leute: es bleibt bei der bekannten Zahl, sonst allein
    n = max(1, int(info.get("passengers") or 1)) if value == "bags" else max(1, _NUM.get(value, 1))
    for k in ("from_event", "label", "bulky"):  # ihre Antwort gilt jetzt statt der Lesart aus dem Termin
        info.pop(k, None)
    info["passengers"], info["bags"] = n, value == "bags" or n >= 4 or bulky
    if bulky:
        info["bulky"] = True
    seats, bags = (5 if n >= 4 else n), (4 if bulky else 3 if info["bags"] else 0)
    need = _need(c)  # gemerkte Vorlieben zählen mit (Automatik, Koffer, Sitze)
    seats, bags = max(seats, need["seats"]), max(bags, need["bags"])
    gear = _wants(c)  # Getriebe: Gewohnheit oder ausdrücklicher Wunsch für diese Fahrt
    o = b["offer"]
    fits = lambda x: (x["passengers"] or 0) >= seats and (x["bags"] or 0) >= bags and _gear_ok(x, gear)  # noqa: E731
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


def _who(n: int) -> str:
    return "alone" if n == 1 else f"{n} people"


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .util import eur  # noqa: E402
from .offers import _safe, offers_for  # noqa: E402
from .build import _choose  # noqa: E402
from .finish import _finish, _snap  # noqa: E402
from .tools import tool_note  # noqa: E402
from .prefs import _gear_ok, _need, _wants  # noqa: E402
