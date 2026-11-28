"""Aktionen aus Chips und Widgets: act (Einstieg), _act (Verteiler), Sichern/Zurückrollen, Antwort bauen (_reply)."""

import time
from datetime import timedelta
import httpx

from .config import EMP
from .state import CASES, LOCK, MORE_ACTS, _pool


def _ack(c: dict, key: str) -> str:
    """Sie lässt die knappe Abhol- oder Rückgabezeit bewusst so: Frage schließen und sagen, was das heißt."""
    c.setdefault("acks", {})[key] = True
    _finish(c)
    b = c["booking"]
    if key == "return_early":
        return (f"All right, the return stays at {_when(b['return'])}. If you're later, SIXT charges another rental day, "
                f"and after closing time you can only use the key box, if the station has one.")
    return f"All right, the pickup stays at {_when(b['pickup'])}, you'll get there around {_dt(b['pickup']) + timedelta(minutes=_drive(c)):%H:%M}."


def linked_reply(c: dict, text: str) -> dict:
    """Nachricht an einen Termin, der über eine andere Fahrt läuft (zweiter Termin am Tag, durchgemietet)."""
    main = CASES.get(c.get("linked_to") or "")
    with LOCK:
        if text:
            c["messages"].append(_msg("user", text))
        where = f"**{main['event']['title']}**" if main else "another trip"
        c["messages"].append(_msg("agent", f"This meeting runs on {where}, with the same car. Make changes to the car, times or station there."))
        c["seq"] += 1
    return c


def act(c: dict, action: dict, say: str | None = None) -> dict:
    """Führt eine Aktion aus Chip oder Widget aus und antwortet als Agent.
    say (Beschriftung des Chips): Der Chat will den Antworttext vom Modell. Die Aktion wirkt sofort und kommt sofort zurück,
    den Text schreibt das Modell danach (_voice). Ohne say, ohne Modell und für reine Anzeigen (show) bleibt die Vorlage."""
    t = action.get("type")
    _begin(c, "Got your choice")
    try:
        with LOCK:
            c["alert"] = False
            before = _snap(c["booking"])
            saved = _save(c)
            c.pop("_chips", None)  # Antwortvorschläge des Modells aus einem früheren Zug gehören nicht an diese Antwort
            try:
                text, widgets = _act(c, t, action)
            except (httpx.HTTPError, RuntimeError) as err:
                text, widgets = _restore(c, saved, err), []
                say = None  # eine Fehlermeldung formuliert niemand um
            m = _reply(c, before, text, widgets, c.pop("_chips", None))  # _chips: Aktion will eigene Antwortknöpfe (engine.py)
            # Vom Modell formuliert wird, was die Buchung ändert oder einordnet. Reine Anzeigen (show) und Quittungen ("Passt so", Projekt, Begründung)
            # behalten die Vorlage: dort gibt es nichts einzuordnen, und der Text steht ohne Wartezeit da.
            if say is not None and t in VOICED and not (t == "answer" and action.get("key") in ("pickup_late", "return_early", "project", "reason")):
                was, now = before.get("price") or 0, c["booking"].get("price_total") or 0
                _voice(c, m, "click", say, f"Total price before {eur(was)}, now {eur(now)}." if abs(was - now) > 0.005 else "The total price stayed the same.")
            return m
    finally:
        _end(c)


def _save(c: dict) -> dict:
    return {k: c["booking"].get(k) for k in ("station", "return_station", "pickup", "return", "protection", "mileage", "extras", "offer")}


def _restore(c: dict, saved: dict, err: Exception) -> str:
    """SIXT hat eine Änderung abgelehnt: Buchung zurück auf den Stand davor."""
    c["booking"].update(saved)
    _finish(c)
    return f"SIXT doesn't accept that ({str(err)[:120]}). I left the booking as it was."


def _act(c: dict, t: str, action: dict) -> tuple[str, list]:
    if t == "answer" and action.get("key") in TRIP_KEYS:
        return _trip_answer(c, action["key"], str(action.get("value", "")))
    if t in MORE_ACTS:  # Aktionen aus Gedächtnis, Fahrtbeleg und Schalter-Check (weiter unten)
        return MORE_ACTS[t](c, action)
    if True:
        if t == "apply_replan" and (c.get("replan") or {}).get("state") == "open":
            r, b = c["replan"], c["booking"]
            r["state"] = "applied"
            b["station"], b["pickup"], b["return"], b["offer"] = r["station"], r["pickup"], r["return"], r["offer"]
            b["return_station"] = None  # die Umplanung gibt an der neuen Abholstation zurück
            c["flight"] = False
            c["oneway_km"] = r.get("oneway_km") or c.get("oneway_km")
            if r.get("merge") and c.get("merge"):
                c["merge"]["state"] = "yes"
            c["acks"] = {}
            _finish(c)
            again = ""
            if c["status"] in ("pending", "approved"):
                if b["check"]["compliant"] and b["price_total"] <= (r.get("old_total") or 0) + 0.005:
                    c["_keep_approval"] = True  # im Budget und nicht teurer: die Freigabe bleibt gültig
                    again = f" The booking stays within budget and doesn't get more expensive, {EMP['approver']} just gets informed."
                else:
                    c["status"], c["approval"] = "open", None
                    again = f" Because the booking got more expensive, it needs a new approval from {EMP['approver']}."
            return (f"Replanned: pickup {_when(b['pickup'])} at **{b['station']['title']}**, "
                    f"**{b['offer']['title']}** for {eur(b['price_total'])}.{again}"), [_trip_widget(c)]
        if t == "answer" and action.get("key") == "replan" and c.get("replan"):
            c["replan"]["state"] = "declined"
            return "Okay, the booking stays as it was. Let me know if you want me to replan after all.", []
        if t == "select_offer":
            text, widgets = tool_select(c, action.get("offer_id", ""))
        elif t == "set_times":
            text, widgets = tool_times(c, action.get("pickup"), action.get("return"))
        elif t == "set_station":
            text, widgets = tool_station(c, action.get("query", ""), action.get("station_id", ""))
        elif t == "set_return":  # Rückgabe-Retter: andere Rückgabezeit, andere Rückgabestation (Einweg) oder beides
            text, widgets = tool_return(c, str(action.get("station_id") or ""), str(action.get("time") or ""), str(action.get("query") or ""))
        elif t == "set_protection":
            text, widgets = tool_protection(c, str(action.get("id", "")))
        elif t == "set_mileage":
            text, widgets = tool_mileage(c, str(action.get("id", "")))
        elif t == "set_extra":
            text, widgets = tool_extra(c, str(action.get("id", "")), bool(action.get("on", True)))
        elif t == "set_note":
            text, widgets = tool_note(c, str(action.get("text", "")))
            _finish(c)  # die Begründung steht: die offene Frage danach fällt weg, der Knopf rechts wird frei
        elif t == "show":
            text, widgets = tool_show(c, action.get("what", ""), action.get("city", ""))
        elif t == "ask":  # Annahme-Zeile rechts in der Buchung: die Frage steht mit ihren Antwortknöpfen im Chat
            q = next((x for x in c.get("questions") or [] if x["key"] == action.get("key")), None)
            if not q and action.get("key") == "passengers" and (c.get("trip_info") or {}).get("from_event"):
                q = _pax_question(f"{c['trip_info']['label']}. Is that right?")  # aus dem Termin gelesen: zum Korrigieren
            if not q and action.get("key") == "return_time" and _allday_plan(c):  # Annahme bei mehrtägigen Terminen: erklären, was daraus folgt
                p, b = _allday_plan(c), c["booking"]
                text, widgets = (f"With pickup {_when(b['pickup'])} you'd be in {(c.get('dest') or 'the destination').title()} around {p['arrive']:%H:%M}. "
                                 f"To return the car on {_when(b['return'])} you'd leave there on {_day(p['leave'])} around {p['leave']:%H:%M}. "
                                 "Tell me when you need to be there or when you leave, and I'll move pickup or return."), []
            else:
                text, widgets = (q["text"] if q else "That's already sorted."), []
            if q:
                c["_chips"], c["asked"] = q["chips"], q["key"]
        elif t == "unchain":
            text, widgets = _unchain(c)
        elif t == "answer" and action.get("key") == "chain" and (c.get("chain") or {}).get("state") == "open":
            text, widgets = _chain_apply(c, action.get("value") == "yes")  # Durchmieten statt Doppelmiete
        elif t == "answer" and action.get("key") in ("pickup_late", "return_early"):
            text, widgets = _ack(c, action["key"]), []
        elif t == "answer" and action.get("key") == "merge" and c.get("merge"):
            m = c["merge"]
            m["state"] = action.get("value", "no")
            if m["state"] == "yes":
                text, widgets = tool_times(c, None, m["return"])
                b = c["booking"]
                text = f"Good, you keep the car until after **{m['title']}**: return {_when(b['return'])}, the price is {eur(b['price_total'])}."
            else:
                other = CASES.get(m["event_id"])
                if other and other["status"] == "linked":
                    other["linked_to"], other["status"] = None, "preparing"
                    _pool.submit(_build, other)
                _finish(c)
                text, widgets = f"Okay, **{m['title']}** gets its own booking in your list.", []
        else:
            text, widgets = "I can't do that here.", []
        return text, widgets


SOFT_KEYS = ("passengers", "project")  # Annahme-Fragen: sperren den Buchen-Knopf nicht (soft in _trip_questions)


def _soft_seen(c: dict, chips: list | None):
    """Merkt sich, welche Annahme-Fragen schon mit ihren Antwortknöpfen im Chat standen: von selbst stellt Orca jede nur einmal je Fahrt (_reply)."""
    for ch in chips or []:
        a = ch.get("action") or {}
        if a.get("type") == "answer" and a.get("key") in SOFT_KEYS and a["key"] not in c.setdefault("soft_asked", []):
            c["soft_asked"].append(a["key"])


def _reply(c: dict, before: dict, text: str, widgets: list, chips: list | None = None, by_model: bool = False) -> dict:
    """Agentennachricht anhängen, geänderte Felder markieren, nächste offene Frage stellen."""
    # eine Karte pro Antwort: rufen mehrere Tools eine Karte auf (Auto gewählt, dann "geht das elektrisch?"), gilt die Fahrt-Karte mit dem aktuellen Auto
    kinds = [w.get("type") for w in widgets]
    if "trip" in kinds:
        last = len(kinds) - 1 - kinds[::-1].index("trip")
        widgets = [w for i, w in enumerate(widgets) if (w.get("type") not in ("trip", "ev") or i == last)]
    b = c["booking"]
    after = _snap(b)
    b["changed"] = [k for k in after if after[k] != before[k]]
    real = [k for k in b["changed"] if k != "note"]
    swap = c.pop("_counter", None)  # Schalter-Check: Tausch am Schalter mit eigenem Text für den Chef
    if real and c["status"] == "declined":
        c["status"] = "open"
    elif real and c["status"] in ("pending", "approved") and not c.pop("_keep_approval", False):  # eine freigegebene Buchung darf sich nicht still ändern
        a = c["approval"] or {}
        delta = round(b["price_total"] - (a.get("total") or b["price_total"]), 2)
        # Spielraum gegen den freigegebenen Preis, nicht gegen die letzte Änderung: viele kleine Schritte summieren sich nicht am Chef vorbei
        since = round(b["price_total"] - (a.get("approved_total") or a.get("total") or b["price_total"]), 2)
        if c["status"] == "approved" and b["check"]["compliant"] and since <= TOLERANCE:
            # Spielraum: kleine Änderung nach der Freigabe, der Chef wird nur informiert
            what = {"return": f"Return {_when(b['return'])}", "pickup": f"Pickup {_when(b['pickup'])}", "offer": f"Car {(b['offer'] or {}).get('title')}",
                    "station": f"Station {b['station']['title']}", "return_station": f"Return at {_rst(b)['title']}",
                    "mileage": f"Mileage {(b.get('mileage_info') or {}).get('title')}",
                    "extras": "Extras changed", "protection": f"Protection {b['protection_info']['title']}"}
            parts = [swap] if swap else [what[k] for k in real if k in what] or ["Booking adjusted"]
            c.setdefault("adjustments", []).append({"at": time.time(), "text": ", ".join(parts), "delta": delta})
            old = a.get("reservation") if a.get("real") and not swap else None  # am Schalter tauscht SIXT das Auto selbst: die Reservierung bleibt, Orca bucht nicht neu
            a["total"] = b["price_total"]
            if old:  # echte Reservierung: neu anlegen, die alte stornieren (der MCP kann keine Buchung ändern)
                try:
                    got = _book_real(c)
                    a["reservation"], a["confirmed_total"] = got["reservation"], got["confirmed_total"]
                    _cancel_real(old)
                except Exception as err:
                    a["book_error"] = str(err)[:200]
            amount = f"plus {eur(delta)}" if delta > 0.005 else f"minus {eur(-delta)}" if delta < -0.005 else "no extra cost"
            text = (text + " " if text else "") + f"That's within your leeway of €{TOLERANCE:.0f} ({amount}), {EMP['approver']} is informed and doesn't need to do anything."
        else:
            if a.get("real") and a.get("reservation"):
                _cancel_real(a["reservation"])
            c["status"], c["approval"] = "open", None
            text = (text + " " if text else "") + f"Because the booking changed, it needs a new approval from {EMP['approver']}."
    c["seq"] += 1
    qs = (c.get("questions") or []) if c["status"] in ("open", "declined") else []  # gebucht oder reserviert: keine Grundfragen mehr unter den Antworten
    if qs and qs[0]["key"] == "reason" and any(w.get("type") == "brief" for w in widgets):
        qs = []  # die Begründungen zum Antippen stehen im Chef-Brief darüber: keine zweite Frage, keine zweiten Knöpfe
    if qs and qs[0].get("soft"):
        # Annahmen (Mitfahrer, Projekt) stellt Orca höchstens einmal je Fahrt von selbst, und nie direkt nach einer harten Frage oder einer Begründung.
        # Danach bleiben sie über die Annahme-Zeile rechts erreichbar (Aktion ask).
        last = next((x for x in reversed(c["messages"]) if x["role"] == "agent"), None) or {}
        after_hard = any((ch.get("action") or {}).get("type") == "answer" and ch["action"].get("key") not in SOFT_KEYS for ch in last.get("chips") or [])
        if after_hard or "note" in b["changed"] or qs[0]["key"] in c.get("soft_asked", []):
            qs = []
    if by_model:
        if not chips and qs and "?" not in (text or ""):  # keine eigene Frage des Modells: Antwortknöpfe zur offenen Grundfrage zeigen
            chips = qs[0]["chips"]
        elif not chips and b["changed"] and b["can_checkout"] and c["status"] == "open":
            chips = [{"label": "Book now", "action": {"type": "checkout"}}]
    elif qs and not chips:
        # schon gestellt (auch in der Eröffnung): nicht unter jede Antwort hängen, die Knöpfe reichen. Neu fragen nur, wenn sich die Buchung geändert hat.
        asked = c.get("asked") == qs[0]["key"] or any(qs[0]["text"] in (x.get("text") or "") for x in c["messages"] if x["role"] == "agent")
        if (not asked or b["changed"]) and not (by_model and text):  # das Modell stellt die Rückfrage selbst
            text = (text + "\n\n" if text else "") + qs[0]["text"]
        chips = qs[0]["chips"]
        c["asked"] = qs[0]["key"]
    elif not qs and b["changed"] and b["can_checkout"] and c["status"] in ("open", "declined") and not chips:
        chips = [{"label": "Request again" if c["status"] == "declined" else "Book now", "action": {"type": "checkout"}}]
    if chips and qs and qs[0]["key"] == "return_early" and any(w.get("type") == "returns" for w in widgets):
        chips = [ch for ch in chips if ch["action"].get("type") == "answer"]  # die Auswege stehen im Widget darüber: nur "Passt so" bleibt als Chip
    if not chips and c["status"] in ("open", "declined") and (c.get("chain") or {}).get("state") == "open":
        chips = _chain_chips()  # der Vorschlag zum Durchmieten bleibt beantwortbar, solange nichts anderes gefragt ist
    _soft_seen(c, chips)
    m = _msg("agent", text, widgets, chips)
    c["messages"].append(m)
    return m


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .live import _begin, _end  # noqa: E402
from .util import _day, _dt, _msg, _when, eur  # noqa: E402
from .offers import _rst  # noqa: E402
from .build import _build, _drive  # noqa: E402
from .finish import _allday_plan, _finish, _snap, _trip_widget  # noqa: E402
from .tools import tool_note, tool_select, tool_station, tool_times  # noqa: E402
from .returns import tool_return  # noqa: E402
from .chain import _chain_apply, _chain_chips, _unchain  # noqa: E402
from .options import tool_extra, tool_mileage, tool_protection, tool_show  # noqa: E402
from .booking import TOLERANCE, _book_real, _cancel_real  # noqa: E402
from .questions import TRIP_KEYS, _pax_question, _trip_answer  # noqa: E402
from .llm import VOICED, _voice  # noqa: E402
