"""Live-Protokoll eines laufenden Zugs (_begin, _step, _end, activity) und Pause bei Modellausfall (_pause)."""

import time

from .state import _cur


def _step(text: str):
    """Ein Schritt im Live-Protokoll des laufenden Chat-Zugs. Die UI zeigt die Schritte, während der Agent arbeitet."""
    c = getattr(_cur, "case", None)
    if c is None:
        return
    steps = c.setdefault("activity", [])
    if not steps or steps[-1]["text"] != text:
        steps.append({"at": time.time(), "text": text})


def _begin(c: dict, first: str):
    c["activity"], c["busy"] = [], True
    c["say"], c["saying"] = "", False  # Live-Text der Antwort, die gerade entsteht (Streaming)
    _cur.case = c
    _step(first)


def _end(c: dict):
    c["busy"], c["saying"] = False, False
    _cur.case = None


def activity(c: dict) -> dict:
    """Live-Protokoll des laufenden Zugs. text: die Antwort, soweit das Modell sie schon geschrieben hat, writing: es schreibt gerade."""
    return {"busy": bool(c.get("busy")), "steps": [s["text"] for s in c.get("activity") or []],
            "text": c.get("say") or "", "writing": bool(c.get("saying")),
            "voices": dict(c.get("voices") or {})}  # Nachrichten, deren Text das Modell gerade nachträglich schreibt (_voice): id auf Text bisher


def _join(a: str, b: str) -> str:
    """Text aus mehreren Tool-Runden läuft zu einer Antwort zusammen, ohne Wiederholung."""
    a, b = (a or "").strip(), (b or "").strip()
    return a if not b or b in a else b if not a or a in b else f"{a} {b}"
_pause = {"claude_until": 0.0}
