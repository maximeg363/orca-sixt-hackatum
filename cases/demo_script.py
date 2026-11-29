"""Demo-Drehbuch (nur im Demo-Modus): Freitext für die Pitch-Schritte läuft jedes Mal gleich.
Das Modell ordnet die Nachricht einem Schritt zu (electric, luxury, other), der Code liefert Auto, Text und Widgets.
Bei "other" oder ohne Modell geht die Nachricht ganz normal an den Agenten."""

import functools
import json

from .config import CLAUDE_MODEL, _claude
from .state import DEMO_MODE


@functools.lru_cache(maxsize=256)
def _step(text: str) -> str:
    """Welcher Demo-Schritt ist gemeint? Nur das Modell liest den Satz, gemerkt je Text: gleicher Satz, gleicher Schritt."""
    r = _claude.with_options(timeout=8, max_retries=0).messages.create(
        model=CLAUDE_MODEL, max_tokens=40, thinking={"type": "disabled"}, messages=[{"role": "user", "content": (
            "A traveller writes to her rental car assistant (German or English):\n" + text + "\n\n"
            "Which wish is it? electric: she wants an electric car. luxury: she wants a luxury, premium or more representative car. "
            'other: anything else. Answer only with JSON: {"step": "electric" | "luxury" | "other"}')}])
    raw = "".join(getattr(x, "text", "") for x in r.content)
    return json.loads(raw[raw.find("{"): raw.rfind("}") + 1]).get("step", "other")


def demo_turn(c: dict, text: str) -> tuple[str, list] | None:
    """Antwort für einen Demo-Schritt oder None (dann antwortet der Agent wie immer)."""
    if not DEMO_MODE["on"] or not _claude or not c["booking"].get("offer"):
        return None
    step = _step(text.strip().lower())
    if step in ("electric", "luxury"):
        c.setdefault("soft_asked", []).extend(k for k in ("passengers", "project") if k not in c["soft_asked"])  # keine Mitfahrer-Frage zwischen den Schritten
    if step == "electric":
        # das günstigste E-Auto im Budget, dazu die Fahrt-Karte mit Ladestopps (tool_select über _ev_switch)
        pool = sorted(_search(c, electric=True, full=True), key=lambda o: (not o["compliant"], o["price_total"]))
        return tool_select(c, pool[0]["id"]) if pool else None
    if step == "luxury":
        # die teuersten Autos der Station bis fünf Sitze, über und im Budget gemischt: wer ein teures nimmt, sieht die Firmenregel (policy)
        pool = [o for o in _search(c, sort="premium", full=True) if (o["passengers"] or 0) <= 5 and "VAN" not in (o["group"] or "")]
        over, ok = [o for o in pool if not o["compliant"]][:3], [o for o in pool if o["compliant"]][:3]
        if not pool:
            return None
        cars = sorted(over + ok, key=lambda o: -o["price_total"])
        note = f" The top {len(over)} are above the company rules, {EMP['approver']} would have to approve them." if over else ""
        return f"Here are the most premium cars at **{c['booking']['station']['title']}**.{note}", [_offers_widget(c, cars, "Luxury cars")]
    return None


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .config import EMP  # noqa: E402
from .tools import _offers_widget, _search, tool_select  # noqa: E402
