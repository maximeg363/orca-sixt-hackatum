"""Firmenweite Stellschrauben: Schutz-Standard, Vollmacht, Limit-Spiegel."""

import rules
import trips

from .config import EMP, G
from .state import CASES, LOCK


def protection_overview() -> dict:
    """Für den Chef: wie die anstehenden Fahrten geschützt sind und was jede Stufe kostet (echte SIXT-Preise aus den Entwürfen)."""
    with LOCK:
        live = [c for c in CASES.values() if c.get("booking") and c["status"] in ("open", "declined") and (c["booking"].get("options") or {}).get("real")]
        names = {"none": "No extra protection", "basic": "Basic protection", "smart": "Smart protection", "all": "All Inclusive protection"}
        rows = {k: {"key": k, "title": names[k], "text": "", "total": 0.0, "days": 0} for k in names}
        days = uncovered = 0
        current = set()
        for c in live:
            b = c["booking"]
            days += b["days"]
            uncovered += 1 if not (b["protection_info"] or {}).get("per_day") else 0
            current.add(_level((b["protection_info"] or {}).get("title")))
            for p in b["options"]["protection"]:
                k = _level(p["title"])
                if k in rows:
                    rows[k]["total"] += p["per_day"] * b["days"]
                    rows[k]["days"] += b["days"]
                    rows[k]["text"] = p["text"]
        opts = [{**r, "total": round(r["total"], 2), "per_day": round(r["total"] / r["days"], 2) if r["days"] else 0} for r in rows.values() if r["days"]]
        return {"trips": len(live), "days": days, "uncovered": uncovered, "options": opts, "approver": EMP["approver"], "real": True,
                "current": PROTECT["level"] or (current.pop() if len(current) == 1 else None)}


def set_protection_level(level: str) -> dict:
    """Der Chef legt den Schutz für alle Fahrten fest: gilt für offene Fahrten sofort und für neue als Standard."""
    if level not in ("none", "basic", "smart", "all"):
        raise ValueError("Unknown protection level")
    with LOCK:
        PROTECT["level"] = level
        for c in CASES.values():
            b = c.get("booking")
            if not b or c["status"] not in ("open", "declined") or not (b.get("options") or {}).get("real"):
                continue
            hit = next((p for p in b["options"]["protection"] if _level(p["title"]) == level), None)
            if not hit or hit["id"] == b["protection"]:
                continue
            before = _snap(b)
            b["protection"] = hit["id"]
            _finish(c)
            after = _snap(b)
            b["changed"] = [k for k in after if after[k] != before[k]]
            extra = f" That's {eur(hit['per_day'])} per day, new total {eur(b['price_total'])}." if hit["per_day"] else f" New total {eur(b['price_total'])}."
            c["messages"].append(_msg("agent", f"**{EMP['approver']}** set the protection for all company trips: **{hit['title']}** ({hit['text']}).{extra}"))
            c["seq"] += 1
    return protection_overview()


def mandate() -> dict:
    """Vollmacht: was Orca ohne den Chef buchen darf, und was davon diesen Monat schon genutzt ist."""
    with LOCK:
        ready = [c for c in CASES.values() if c.get("booking") and c["status"] in ("open", "declined") and c["booking"]["check"]["compliant"]
                 and c["booking"]["price_total"] <= MANDATE["per_trip"]]
        # Der Monatsbetrag deckelt mit: in Reihenfolge der Termine, bis der Rest dieses Monats aufgebraucht ist
        left, fits = MANDATE["per_month"] - MANDATE["used"], []
        for c in sorted(ready, key=lambda c: c["event"]["start"]):
            if c["booking"]["price_total"] <= left + 0.005:
                fits.append(c)
                left -= c["booking"]["price_total"]
        todo = [c["booking"] for c in CASES.values() if c.get("booking") and c["status"] in ("open", "declined")]
        rest = {"exceptions": sum(1 for b in todo if not b["check"]["compliant"]),  # Ausnahme von den Firmenregeln
                "over_trip": sum(1 for b in todo if b["check"]["compliant"] and b["price_total"] > MANDATE["per_trip"]),
                "over_month": len(ready) - len(fits)}
        ready = fits
        by_orca = [c for c in CASES.values() if (c.get("approval") or {}).get("by") == "orca"]
        return {**MANDATE, **rest, "covered": len(ready), "covered_total": round(sum(c["booking"]["price_total"] for c in ready), 2),
                "open": len([c for c in CASES.values() if c.get("booking") and c["status"] in ("open", "declined")]),
                "booked_by_orca": len(by_orca), "approver": EMP["approver"]}


def set_mandate(on: bool | None = None, per_trip: float | None = None, per_month: float | None = None) -> dict:
    with LOCK:
        if on is not None:
            MANDATE["on"] = bool(on)
        if per_trip is not None and 0 < per_trip <= 5000:
            MANDATE["per_trip"] = float(per_trip)
        if per_month is not None and 0 < per_month <= 100000:
            MANDATE["per_month"] = float(per_month)
    return mandate()


def limit_preview(mx: float, scope: str = "company") -> dict:
    """Limit-Spiegel für das Budgetfeld der Firmenregeln: was ein Tagesbudget von mx Euro an echten SIXT-Angeboten erlaubt.
    Gerechnet wird über die anstehenden Fahrten, nur mit bereits geladenen Angeboten (_loaded). Ob ein Auto passt, prüft trips.check
    mit den übrigen Firmenregeln. keep: die Fahrt behält ihr Auto, switch: sie braucht ein anderes, none: kein passendes Auto."""
    own = next((r["value"] for r in rules.RULES if r["scope"] == scope and r["kind"] == "max_price_per_day"), None)
    mine = scope == EMP["id"] or (scope == "company" and not any(r["scope"] == EMP["id"] and r["kind"] == "max_price_per_day" for r in rules.RULES))
    with LOCK:
        live = [c for c in CASES.values() if c.get("booking") and c["status"] in ("open", "declined") and c["booking"].get("offer")]
    pools, complete = {}, True
    for c in live:  # ohne die Sperre: fehlt eine Liste ganz, holt _loaded die günstigsten Angebote nach (zwei Aufrufe)
        got = _safe(lambda: _loaded(c["booking"])) or ([], False)
        pools[c["id"]], complete = got[0], complete and got[1]

    def view(limit) -> dict:
        g = {**G, "max_price_per_day": limit}
        out, top = {"max": limit, "trips": len(live) if mine else 0, "keep": 0, "switch": 0, "none": 0, "top": None}, None
        for c in live:
            b, want = c["booking"], _wants(c)
            ok = [o for o in pools[c["id"]] if trips.check(o, g)["compliant"]]
            best = max(ok, key=lambda o: o["price_day"], default=None)
            if best and (not top or best["price_day"] > top["price_day"]):
                top = best
            if not mine:
                continue
            fine = trips.check(b["offer"], g)["compliant"] and (not limit or b["price_total"] / max(1, b["days"]) <= limit + 0.005)
            out["keep" if fine else "switch" if any(_pref_ok(o, want) for o in ok) else "none"] += 1
        out["top"] = {"title": top["title"], "price_day": top["price_day"]} if top else None
        return out

    today = own if own is not None else G.get("max_price_per_day")
    return {**view(mx), "scope": scope, "today": view(today) if today and abs(today - mx) > 0.005 else None, "today_max": today,
            "offers": sum(len(p) for p in pools.values()), "complete": complete}


# Querverweise am Ende: so dürfen sich Module gegenseitig aufrufen (alle def stehen beim Import schon)
from .util import _msg, eur  # noqa: E402
from .offers import _safe  # noqa: E402
from .finish import _finish, _level, _snap  # noqa: E402
from .booking import MANDATE, PROTECT, _loaded  # noqa: E402
from .prefs import _pref_ok, _wants  # noqa: E402
