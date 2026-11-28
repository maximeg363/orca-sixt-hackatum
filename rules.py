"""Firmenregeln: vom Chef gepflegt, firmenweit oder pro Person. Eingabe einzeln, als Satz oder per PDF.
Der Code entscheidet, ob ein Angebot passt (trips.check). Text, PDF und LLM liefern nur Regeln, keine Urteile."""

import io
import json
import os
import threading
import uuid
from pathlib import Path

import httpx

import trips

COMPANY = json.loads(Path(__file__).with_name("demo").joinpath("company.json").read_text())
TEAM = {p["id"]: p for p in COMPANY["team"]}
LLM_BASE = os.environ.get("LLM_GW_BASE_URL", "https://llm.orange.sixt.com/v1")
LLM_MODEL = os.environ.get("LLM_MODEL", "claude-haiku-5.5")


# Schlüssel erst beim Aufruf lesen: rules wird in app.py vor dem .env-Loader importiert.
def claude_key() -> str:
    return os.environ.get("ORCA_ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_API_KEY", "")


def gateway_key() -> str:
    return os.environ.get("LLM_GW_API_KEY", "")


def engine() -> str:
    """Wer Regeln aus Text und PDF liest: eigener Anthropic-Schlüssel vor SIXT-Gateway. "none": kein Modell, dann werden keine Regeln gelesen."""
    return "claude" if claude_key() else "gateway" if gateway_key() else "none"

KINDS = {"max_price_per_day", "electric", "exclude_group", "note"}  # electric: allow | forbid | only
LOCK = threading.RLock()
RULES: list[dict] = []
_LIVE: dict[str, dict] = {}  # person_id -> Guidelines-Dict, wird in place aktualisiert (cases.G zeigt darauf)
ON_CHANGE: list = []  # Callbacks nach jeder Änderung, z. B. cases.recheck(text)


def describe(r: dict) -> str:
    k, v = r["kind"], r["value"]
    if k == "max_price_per_day":
        return f"Max €{v:g} per day, approval needed above that"
    if k == "electric":
        return {"allow": "Electric cars are allowed", "forbid": "No electric cars", "only": "Electric cars only"}[v]
    if k == "exclude_group":
        return f"No {trips.GROUPS.get(v, v)}"
    return v


def scope_label(scope: str) -> str:
    return "Whole company" if scope == "company" else TEAM[scope]["name"]


def effective(pid: str) -> dict:
    """Regeln für eine Person: erst firmenweit, persönliche Regeln überschreiben."""
    g = {"max_price_per_day": None, "allow_electric": True, "electric_only": False, "exclude_groups": [], "notes": [], "lines": []}
    for scope in ("company", pid):
        for r in (x for x in RULES if x["scope"] == scope):
            k, v = r["kind"], r["value"]
            if k == "max_price_per_day":
                g["max_price_per_day"] = v
            elif k == "electric":
                g["allow_electric"], g["electric_only"] = v != "forbid", v == "only"
            elif k == "exclude_group" and v not in g["exclude_groups"]:
                g["exclude_groups"].append(v)
            elif k == "note":
                g["notes"].append(v)
    lines = []
    if g["max_price_per_day"]:
        lines.append(f"Max €{g['max_price_per_day']:g} per day, approval needed above that")
    lines.append("Electric cars only" if g["electric_only"] else "Electric cars are allowed and preferred" if g["allow_electric"] else "No electric cars")
    lines += [f"No {trips.GROUPS.get(x, x)}" for x in g["exclude_groups"]] + g["notes"]
    g["lines"] = lines
    g["text"] = ". ".join(lines) + "."
    return g


def guidelines(pid: str) -> dict:
    with LOCK:
        if pid not in _LIVE:
            _LIVE[pid] = effective(pid)
        return _LIVE[pid]


def _changed(what: str):
    for pid, live in _LIVE.items():
        live.clear()
        live.update(effective(pid))
    for fn in ON_CHANGE:
        fn(what)


def _valid(scope: str, kind: str, value):
    if scope != "company" and scope not in TEAM:
        raise ValueError("Unknown person")
    if kind not in KINDS:
        raise ValueError("Unknown rule type")
    if kind == "max_price_per_day":
        value = float(value)
        if not 10 <= value <= 2000:
            raise ValueError("Daily budget must be between 10 and 2000 €")
    if kind == "electric" and value not in ("allow", "forbid", "only"):
        raise ValueError("Electric car rule must be allow, forbid or only")
    if kind == "exclude_group" and value not in trips.GROUPS:
        raise ValueError("Unknown vehicle group")
    if kind == "note":
        value = str(value).strip()[:200]
        if not value:
            raise ValueError("Empty note")
    return value


def add_many(scope: str, items: list[tuple[str, object]], source: str = "manual") -> list[dict]:
    """Fügt Regeln hinzu. Gleiche Art bei Budget und E-Auto ersetzt die alte Regel derselben Person."""
    added = []
    with LOCK:
        for kind, value in items:
            value = _valid(scope, kind, value)
            if kind in ("max_price_per_day", "electric"):
                RULES[:] = [r for r in RULES if not (r["scope"] == scope and r["kind"] == kind)]
            elif any(r["scope"] == scope and r["kind"] == kind and r["value"] == value for r in RULES):
                continue
            r = {"id": uuid.uuid4().hex[:8], "scope": scope, "kind": kind, "value": value, "source": source}
            r["text"] = describe(r)
            RULES.append(r)
            added.append(r)
        if added:
            _changed(f"{scope_label(scope)}: " + ", ".join(r["text"] for r in added))
    return added


def remove(rule_id: str) -> None:
    with LOCK:
        r = next((x for x in RULES if x["id"] == rule_id), None)
        if not r:
            raise ValueError("Rule not found")
        RULES.remove(r)
        _changed(f"{scope_label(r['scope'])}: rule removed ({r['text']})")



# ---------- Text und PDF in Regeln übersetzen ----------

def _parse_llm(text: str) -> list[tuple[str, object]]:
    prompt = (
        "Extract rental car rules from the text. The text may be German or English. Reply with JSON only: "
        "{\"rules\": [{\"kind\": ..., \"value\": ...}]}. "
        "kind is max_price_per_day (value: number in euros), electric (value: allow, forbid or only), "
        f"exclude_group (value: one of {list(trips.GROUPS)}) or note (value: a short sentence in English, only for "
        "rental car rules that fit no other kind). Ignore everything that is not about rental cars.\n\nText:\n" + text[:12000])
    if claude_key():
        import anthropic  # nur hier gebraucht
        client = anthropic.Anthropic(api_key=claude_key(), timeout=60.0, max_retries=1)
        msg = client.messages.create(model=os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5"), max_tokens=800,
                                     messages=[{"role": "user", "content": prompt}])
        raw = "".join(getattr(b, "text", "") for b in msg.content)
    else:
        r = httpx.post(f"{LLM_BASE}/chat/completions", timeout=60, headers={"Authorization": f"Bearer {gateway_key()}"},
                       json={"model": LLM_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 800, "temperature": 0})
        r.raise_for_status()
        raw = r.json()["choices"][0]["message"]["content"]
    data = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
    return [(x["kind"], x["value"]) for x in data.get("rules", []) if x.get("kind") in KINDS]


def parse(text: str) -> tuple[list[tuple[str, object]], str]:
    """(Regeln, Verfahren). Das Modell liest den Text (Claude, sonst SIXT-Gateway). ValueError, wenn keines erreichbar ist."""
    if engine() == "none":
        raise ValueError("No language model configured: rules can only be read from text with ORCA_ANTHROPIC_API_KEY or LLM_GW_API_KEY")
    try:
        return _parse_llm(text), "llm"
    except Exception as err:
        raise ValueError(f"The language model could not read the rules right now ({type(err).__name__}). Try again in a moment.") from err


def pdf_text(data: bytes) -> str:
    from pypdf import PdfReader  # nur hier gebraucht
    return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)


def reset():
    with LOCK:
        RULES.clear()
        g = COMPANY["guidelines"]
        add_many("company", [("max_price_per_day", g["max_price_per_day"]), ("electric", "allow" if g.get("allow_electric", True) else "forbid")], "start")


reset()


if __name__ == "__main__":
    add_many("lena", [("max_price_per_day", 60), ("exclude_group", "SUV")])
    g = guidelines("lena")
    assert g["max_price_per_day"] == 60 and "SUV" in g["exclude_groups"] and guidelines("tobias")["max_price_per_day"] == 100
    remove(next(r["id"] for r in RULES if r["scope"] == "lena" and r["kind"] == "max_price_per_day"))
    assert g["max_price_per_day"] == 100, "in place aktualisiert"
    print("rules ok")
