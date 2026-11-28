"""Firmenregeln: vom Chef gepflegt, firmenweit oder pro Person. Eingabe einzeln, als Satz oder per PDF.
Der Code entscheidet, ob ein Angebot passt (trips.check). Text, PDF und LLM liefern nur Regeln, keine Urteile."""

import io
import json
import os
import re
import threading
import unicodedata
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
    """Wer Regeln aus Text und PDF liest: eigener Anthropic-Schlüssel vor SIXT-Gateway vor Regel-Parser."""
    return "claude" if claude_key() else "gateway" if gateway_key() else "regeln"

KINDS = {"max_price_per_day", "electric", "exclude_group", "note"}  # electric: allow | forbid | only
LOCK = threading.RLock()
RULES: list[dict] = []
_LIVE: dict[str, dict] = {}  # person_id -> Guidelines-Dict, wird in place aktualisiert (cases.G zeigt darauf)
ON_CHANGE: list = []  # Callbacks nach jeder Änderung, z. B. cases.recheck(text)


def describe(r: dict) -> str:
    k, v = r["kind"], r["value"]
    if k == "max_price_per_day":
        return f"Höchstens {v:g} € pro Tag, darüber mit Freigabe"
    if k == "electric":
        return {"allow": "E-Autos sind erlaubt", "forbid": "Keine E-Autos", "only": "Nur E-Autos"}[v]
    if k == "exclude_group":
        return f"Keine {trips.GROUPS.get(v, v)}"
    return v


def scope_label(scope: str) -> str:
    return "Ganze Firma" if scope == "company" else TEAM[scope]["name"]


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
        lines.append(f"Höchstens {g['max_price_per_day']:g} € pro Tag, darüber mit Freigabe")
    lines.append("Nur E-Autos" if g["electric_only"] else "E-Autos sind erlaubt und bevorzugt" if g["allow_electric"] else "Keine E-Autos")
    lines += [f"Keine {trips.GROUPS.get(x, x)}" for x in g["exclude_groups"]] + g["notes"]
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
        raise ValueError("Unbekannte Person")
    if kind not in KINDS:
        raise ValueError("Unbekannte Regelart")
    if kind == "max_price_per_day":
        value = float(value)
        if not 10 <= value <= 2000:
            raise ValueError("Budget pro Tag bitte zwischen 10 und 2000 €")
    if kind == "electric" and value not in ("allow", "forbid", "only"):
        raise ValueError("E-Auto-Regel ist allow, forbid oder only")
    if kind == "exclude_group" and value not in trips.GROUPS:
        raise ValueError("Unbekannte Fahrzeuggruppe")
    if kind == "note":
        value = str(value).strip()[:200]
        if not value:
            raise ValueError("Leerer Hinweis")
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
            raise ValueError("Regel nicht gefunden")
        RULES.remove(r)
        _changed(f"{scope_label(r['scope'])}: Regel entfernt ({r['text']})")


# ---------- Text und PDF in Regeln übersetzen ----------

_GROUP_WORDS = {"suv": "SUV", "cabrio": "CONVERTIBLE", "coupé": "COUPE", "coupe": "COUPE", "sportwagen": "COUPE",
                "transporter": "VAN", "van": "VAN", "kombi": "STATION_WAGON", "limousine": "SEDAN"}
_NO = r"(kein\w*|nicht|verboten|ausgeschlossen|untersagt|unzulässig)"
_NO_AFTER = r"(nicht|verboten|ausgeschlossen|untersagt|unzulässig)"  # hinter dem Wort zählt "kein" nicht: es gehört zum nächsten ("reicht ein Kombi, keine SUVs")


def _parse_rules(text: str) -> list[tuple[str, object]]:
    """Regel-Parser ohne LLM: Budget, E-Auto, Fahrzeuggruppen. Unklare Sätze über Mietwagen werden Hinweise."""
    out: list[tuple[str, object]] = []
    # PDF-Zeilen zusammenfügen, Überschriften (kurze Zeilen ohne Satzende) weglassen
    lines = [ln.strip() for ln in unicodedata.normalize("NFKC", text).splitlines()]
    text = " ".join(ln for ln in lines if ln and (len(ln.split()) > 4 or ln[-1] in ".!?;:"))
    for sent in re.split(r"(?<=[.!?;])\s+", text):
        s = sent.strip().lower()
        if not s:
            continue
        hit = False
        m = re.search(r"(\d{2,4})(?:[.,]\d{1,2})?\s*(?:€|eur\b|euro)", s)
        if m and re.search(r"\btag|täglich|pro tag|/\s*tag", s):
            out.append(("max_price_per_day", float(m.group(1))))
            hit = True
        if re.search(r"(nur|ausschließlich|ausschliesslich)\s+(e-?autos?|elektro)", s):
            out.append(("electric", "only"))
            hit = True
        elif re.search(_NO + r".{0,30}(e-?autos?|elektro)|(e-?autos?|elektro\w*).{0,30}" + _NO_AFTER, s):
            out.append(("electric", "forbid"))
            hit = True
        elif re.search(r"(e-?autos?|elektro\w*).{0,40}(erwünscht|bevorzugt|erlaubt|gewünscht)", s):
            out.append(("electric", "allow"))
            hit = True
        for word, group in _GROUP_WORDS.items():
            if re.search(_NO + r".{0,40}\b" + word + r"|\b" + word + r"\w*.{0,40}" + _NO_AFTER, s):
                out.append(("exclude_group", group))
                hit = True
        if not hit and re.search(r"mietwagen|fahrzeug|\bauto|pkw|buchung|\bkm\b|schutz|selbstbeteiligung", s) and len(s) > 15:
            out.append(("note", " ".join(sent.split())))
    return out


def _parse_llm(text: str) -> list[tuple[str, object]]:
    prompt = (
        "Extrahiere Mietwagen-Regeln aus dem Text. Antworte nur mit JSON: {\"rules\": [{\"kind\": ..., \"value\": ...}]}. "
        "kind ist max_price_per_day (value: Zahl in Euro), electric (value: allow, forbid oder only), "
        f"exclude_group (value: einer von {list(trips.GROUPS)}) oder note (value: kurzer deutscher Satz, nur für "
        "Mietwagen-Regeln, die in keine andere Art passen). Ignoriere alles, was nicht Mietwagen betrifft.\n\nText:\n" + text[:12000])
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
    """(Regeln, Verfahren). Mit eigenem Anthropic-Schlüssel über Claude, sonst über den SIXT-Gateway, sonst Regel-Parser."""
    if engine() != "regeln":
        try:
            return _parse_llm(text), "llm"
        except Exception:
            pass
    return _parse_rules(text), "regeln"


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
    got = _parse_rules("Mietwagen dürfen höchstens 80 € pro Tag kosten. SUVs und Cabrios sind nicht erlaubt. Keine E-Autos. "
                       "Bei Fahrten über 300 km bitte die Bahn prüfen. Das Kantinenessen kostet 5 €.")
    assert ("max_price_per_day", 80.0) in got and ("exclude_group", "SUV") in got and ("exclude_group", "CONVERTIBLE") in got, got
    assert ("electric", "forbid") in got and any(k == "note" and "300 km" in v for k, v in got) and len(got) == 5, got
    add_many("lena", [("max_price_per_day", 60), ("exclude_group", "SUV")])
    g = guidelines("lena")
    assert g["max_price_per_day"] == 60 and "SUV" in g["exclude_groups"] and guidelines("tobias")["max_price_per_day"] == 100
    remove(next(r["id"] for r in RULES if r["scope"] == "lena" and r["kind"] == "max_price_per_day"))
    assert g["max_price_per_day"] == 100, "in place aktualisiert"
    print("rules ok")
