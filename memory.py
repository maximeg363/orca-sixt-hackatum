"""Gedächtnis: Signale (was hereinkam), Fakten (was wir daraus wissen) und Updates (was an einer Fahrt neu ist).

Keine Chatlogs, keine Rohtexte: von einem Signal bleiben Kopfdaten, Zusammenfassung und das Zitat, auf dem ein Fakt beruht.
Kennt weder Quellen noch Agent. State im Speicher wie die Cases, Neustart = leer.
"""

import threading
import time
import uuid

LOCK = threading.RLock()
SIGNALS: dict[str, dict] = {}   # id: { id, source, author, title, ts, link, status, case_id, summary, why, at }
FACTS: list[dict] = []          # { id, case_id, key, value, quote, source, signal_id, status, at }
UPDATES: list[dict] = []        # { id, case_id, signal_id, source, summary, quote, level, state, seen, changes, at }

# Signal-Status: new, irrelevant, unassigned, assigned, dismissed
# Update-Level: info (schon übernommen) oder action (wartet auf Entscheidung)
# Update-State: open, applied, dismissed, confirm (Zuordnung unsicher, Frage offen)


def _id(prefix: str) -> str:
    return f"{prefix}{uuid.uuid4().hex[:8]}"


def known(signal_id: str) -> bool:
    return signal_id in SIGNALS


def log_signal(sig: dict, status: str = "new") -> dict:
    """Merkt ein Signal mit Kopfdaten. Text und Body werden nicht gespeichert."""
    with LOCK:
        rec = SIGNALS.get(sig["id"]) or {k: sig.get(k) for k in ("id", "source", "author", "title", "ts", "link")}
        rec.setdefault("at", time.time())
        rec["status"] = status
        SIGNALS[sig["id"]] = rec
        return rec


def set_signal(signal_id: str, **fields):
    with LOCK:
        if signal_id in SIGNALS:
            SIGNALS[signal_id].update(fields)


def add_fact(case_id: str, key: str, value, quote: str, source: str, signal_id: str, status: str = "proposed") -> dict:
    with LOCK:
        f = {"id": _id("f"), "case_id": case_id, "key": key, "value": value, "quote": (quote or "")[:240],
             "source": source, "signal_id": signal_id, "status": status, "at": time.time()}
        FACTS.append(f)
        return f


def set_facts(signal_id: str, case_id: str, status: str):
    """Fakten eines Signals übernehmen (applied) oder verwerfen (rejected). Übernommene ersetzen ältere zum selben Schlüssel."""
    with LOCK:
        mine = [f for f in FACTS if f["signal_id"] == signal_id and f["case_id"] == case_id]
        for f in mine:
            f["status"] = status
            if status == "applied":
                for old in FACTS:
                    if old is not f and old["case_id"] == case_id and old["key"] == f["key"] and old["status"] == "applied":
                        old["status"] = "superseded"


def move_facts(signal_id: str, case_id: str | None):
    with LOCK:
        for f in FACTS:
            if f["signal_id"] == signal_id:
                f["case_id"] = case_id


def facts_for(case_id: str) -> list[dict]:
    with LOCK:
        return [dict(f) for f in FACTS if f["case_id"] == case_id and f["status"] in ("applied", "proposed")]


def add_update(case_id: str, sig: dict, summary: str, quote: str, level: str, state: str, changes: dict) -> dict:
    with LOCK:
        u = {"id": _id("u"), "case_id": case_id, "signal_id": sig["id"], "source": sig["source"], "author": sig.get("author"),
             "title": sig.get("title"), "link": sig.get("link"), "summary": summary, "quote": (quote or "")[:240],
             "level": level, "state": state, "seen": False, "changes": changes, "at": time.time()}
        UPDATES.append(u)
        return u


def update(uid: str) -> dict | None:
    with LOCK:
        return next((u for u in UPDATES if u["id"] == uid), None)


def updates_for(case_id: str) -> list[dict]:
    with LOCK:
        return [dict(u) for u in UPDATES if u["case_id"] == case_id]


def counts(case_id: str) -> dict:
    """Für den Punkt in der Fahrtenliste: unseen = neue Infos, action = wartet auf eine Entscheidung."""
    with LOCK:
        mine = [u for u in UPDATES if u["case_id"] == case_id]
        return {"unseen": sum(1 for u in mine if not u["seen"]),
                "action": sum(1 for u in mine if u["state"] in ("open", "confirm"))}


def mark_seen(case_id: str) -> int:
    with LOCK:
        n = 0
        for u in UPDATES:
            if u["case_id"] == case_id and not u["seen"]:
                u["seen"], n = True, n + 1
        return n


def sources_for(case_id: str) -> list[str]:
    with LOCK:
        return sorted({u["source"] for u in UPDATES if u["case_id"] == case_id})


def signals() -> list[dict]:
    with LOCK:
        return sorted((dict(s) for s in SIGNALS.values()), key=lambda s: -s["at"])


def reset():
    with LOCK:
        SIGNALS.clear()
        FACTS.clear()
        UPDATES.clear()
