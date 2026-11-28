"""Entscheidungs-Stapel: offene Grundfragen aller Fahrten auf einmal, Alle buchen."""

import re
from datetime import timedelta

from .state import CASES


# ---------- Entscheidungs-Stapel: die offenen Grundfragen aller Fahrten auf einmal ----------
# Statt jede Fahrt einzeln zu öffnen, bekommt die Reisende einen Stapel mit genau den Fragen, die Orca nicht selbst
# entscheiden darf. Der Stapel liest nur: beantwortet wird über die vorhandenen Aktionen (act), gebucht über checkout.

def _stack_cases(ids=None) -> list[dict]:
    """Fahrten mit fertigem Vorschlag in Reihenfolge der Termine. ids: Termine aus dem Kalender, Ad-hoc-Fahrten zählen immer."""
    return sorted((c for c in list(CASES.values()) if c.get("booking") and c["status"] == "open"
                   and (ids is None or c["id"] in ids or c.get("adhoc"))), key=lambda c: c["event"]["start"])


def _decision_text(c: dict, q: dict, rec: dict | None) -> tuple[str, str]:
    """Für die Karte im Stapel: die Lage in einem Satz und Orcas Empfehlung als eigener Satz (leer, wenn es keine gibt)."""
    b, e, key = c["booking"], c["event"], q["key"]
    would = ""
    a = (rec or {}).get("action") or {}
    if a.get("type") == "set_times" and (a.get("return") or a.get("pickup")):
        d = _dt(a.get("return") or a["pickup"])
        day = "the evening before" if "the evening before" in rec["label"] else f"on {WEEKDAYS_EN[d.weekday()].capitalize()}"
        would = f"I'd {'return' if a.get('return') else 'pick up'} {day} at {d:%H:%M}."
    try:
        drive = _drive(c)
        if key == "merge":
            m = c["merge"]
            return f"On the same day you also have {m['title']} at {_dt(m['start']):%H:%M}.", "I'd keep the car for that too."
        if key == "pickup_late":
            pick = _dt(b["pickup"])
            return (f"With pickup at {pick:%H:%M} you'd only get there around {pick + timedelta(minutes=drive):%H:%M}, "
                    f"but the meeting starts at {_dt(e['start']):%H:%M}."), would
        if key == "return_early":
            m, end, ret = c.get("merge"), _dt(e["end"]), _dt(b["return"])
            if m and m["state"] == "yes":
                end = max(end, _dt(m["end"]))
            w = _window(b.get("return_station") or b["station"], ret)
            head = f"The station closes at {ret:%H:%M}" if w and ret.strftime("%H:%M") >= _hm(w[1]) else f"The return is set for {ret:%H:%M}"
            back = _drive(c, back=True) if not b.get("return_station") or c.get("return_drive") is None else c["return_drive"]
            if m and m["state"] == "yes" and m.get("chain"):
                back = m.get("drive") or back
            return f"{head}, but you'll only be back around {end + timedelta(minutes=back):%H:%M}.", would
    except (KeyError, TypeError, ValueError):
        pass  # unerwartete Daten: der Fragetext aus dem Chat trägt auch
    plain = re.sub(r"\*\*(.+?)\*\*", r"\1", q["text"])
    return (plain.split("?")[0] + "?" if "?" in plain else plain), would


def decisions(ids=None) -> dict:
    """Offene Grundfragen aller Fahrten in Reihenfolge der Termine, je mit Antwortmöglichkeiten und Orcas Empfehlung.
    Dazu: wie viele Fahrten danach buchbar sind (trips, total) und welche es jetzt schon sind (ready)."""
    out, after, ready = [], [], []
    for c in _stack_cases(ids):
        b, qs = c["booking"], [q for q in c.get("questions") or [] if not q.get("soft")]
        o = b.get("offer")
        if not o:
            continue  # ohne Angebot gibt es nichts zu buchen: das klärt der Chat der Fahrt
        after.append(c)
        if b.get("can_checkout"):
            ready.append(c)
        for q in qs:
            # Empfehlung: die erste Antwort, die wirklich entscheidet. "show" öffnet nur eine Auswahl im Chat der Fahrt.
            opts = [{"label": ch["label"], "action": ch["action"], "chat": ch["action"].get("type") == "show"} for ch in q["chips"]]
            rec = next((i for i, x in enumerate(opts) if not x["chat"]), 0)
            text, advice = _decision_text(c, q, opts[rec] if opts else None)
            out.append({"case_id": c["id"], "title": c["event"]["title"], "start": c["event"]["start"], "all_day": c["event"].get("all_day", False),
                        "location": c["event"].get("location"), "car": o["title"], "image": o.get("image"), "price_total": b["price_total"],
                        "key": q["key"], "label": q["label"], "text": text, "advice": advice, "question": q["text"],
                        "options": opts, "recommended": rec})
    total = lambda cs: round(sum(c["booking"]["price_total"] for c in cs), 2)  # noqa: E731
    return {"decisions": out, "trips": len(after), "total": total(after),
            "ready": {"count": len(ready), "total": total(ready), "cases": [summary(c) for c in ready]},
            "preparing": sum(1 for c in list(CASES.values()) if c["status"] == "preparing" and (ids is None or c["id"] in ids or c.get("adhoc")))}


def checkout_all(ids=None) -> list[dict]:
    """Bucht alle fertigen Fahrten (Status open, can_checkout) über checkout, in Reihenfolge der Termine."""
    done = []
    for c in _stack_cases(ids):
        if not c["booking"].get("can_checkout"):
            continue
        try:
            checkout(c)
        except ValueError:
            continue  # inzwischen gebucht oder wieder offen: diese Fahrt bleibt, wie sie ist
        done.append(c)
    return done


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .util import _dt  # noqa: E402
from .offers import _hm, _window  # noqa: E402
from .build import _drive  # noqa: E402
from .booking import checkout  # noqa: E402
from .adhoc import WEEKDAYS_EN  # noqa: E402
from .output import summary  # noqa: E402
