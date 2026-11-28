"""Firmenregeln des Chefs: Regeln (einzeln, als Satz, per PDF), Schutz-Standard, Vollmacht, Limit-Spiegel."""

from fastapi import APIRouter, Body, HTTPException, Request

import cases
import rules
import trips

from .common import COMPANY

router = APIRouter()


def rules_state() -> dict:
    people = [{"id": "company", "name": "Whole company", "role": "Applies to everyone"}] + COMPANY["team"]
    for p in people:
        p["count"] = sum(1 for r in rules.RULES if r["scope"] == p["id"])
    return {"company": COMPANY["company"], "approver": COMPANY["employee"]["approver"], "people": people, "rules": rules.RULES,
            "effective": {p["id"]: rules.effective(p["id"])["lines"] for p in COMPANY["team"]},
            "groups": trips.GROUPS, "parser": "llm" if rules.engine() != "none" else "none"}


@router.get("/api/rules")
def list_rules():
    return rules_state()


@router.post("/api/rules")
def add_rule(body: dict = Body(...)):
    """Body: { scope, kind, value } für eine Regel oder { scope, text } für einen Satz in eigenen Worten."""
    scope = body.get("scope") or "company"
    understood = 1
    try:
        if (body.get("text") or "").strip():
            items, how = rules.parse(body["text"].strip()[:2000])
            understood = len(items)  # 0: der Satz ergab keine Regel. Größer als added: die Regel gilt schon
            added = rules.add_many(scope, items, "text")
        else:
            added, how = rules.add_many(scope, [(body.get("kind"), body.get("value"))]), "manuell"
    except (ValueError, TypeError) as err:
        raise HTTPException(400, str(err))
    return {**rules_state(), "added": added, "how": how, "understood": understood}


@router.post("/api/rules/pdf")
async def add_rules_pdf(request: Request, scope: str = "company", name: str = "Policy.pdf"):
    """Body: die PDF-Datei als Rohdaten (kein Multipart). Regeln werden extrahiert und sofort übernommen."""
    data = await request.body()
    if not data.startswith(b"%PDF"):
        raise HTTPException(400, "That is not a PDF file")
    if len(data) > 10_000_000:
        raise HTTPException(400, "The PDF is larger than 10 MB")
    try:
        text = rules.pdf_text(data)
    except Exception:
        raise HTTPException(400, "The PDF could not be read")
    if len(text.strip()) < 20:
        raise HTTPException(400, "The PDF has no readable text (scanned?)")
    try:
        items, how = rules.parse(text)
        added = rules.add_many(scope, items, "pdf")
    except ValueError as err:
        raise HTTPException(400, str(err))
    return {**rules_state(), "added": added, "how": how, "file": name[:120]}


@router.delete("/api/rules/{rule_id}")
def delete_rule(rule_id: str):
    try:
        rules.remove(rule_id)
    except ValueError as err:
        raise HTTPException(404, str(err))
    return rules_state()


@router.get("/api/protection")
def protection():
    """Schutz-Entscheid des Chefs: { trips, days, uncovered, current, options: [{ key, title, text, per_day, total }] }"""
    return cases.protection_overview()


@router.post("/api/protection")
def set_protection(body: dict = Body(...)):
    """Body: { level: 'none' | 'basic' | 'smart' | 'all' }. Gilt für alle offenen Fahrten und als Standard für neue."""
    try:
        return cases.set_protection_level(str(body.get("level")))
    except ValueError as err:
        raise HTTPException(400, str(err))


@router.get("/api/mandate")
def get_mandate():
    """Vollmacht: { on, per_trip, per_month, used, covered, covered_total, open, booked_by_orca }"""
    return cases.mandate()


@router.post("/api/mandate")
def post_mandate(body: dict = Body(...)):
    """Body: { on?, per_trip?, per_month? }. Mit Vollmacht reserviert Orca regelkonforme Fahrten im Rahmen selbst."""
    num = lambda k: float(body[k]) if isinstance(body.get(k), (int, float)) else None
    return cases.set_mandate(body.get("on") if isinstance(body.get("on"), bool) else None, num("per_trip"), num("per_month"))


@router.get("/api/limit-preview")
def limit_preview(request: Request, scope: str = "company"):
    """Limit-Spiegel: was ein Tagesbudget (?max=60) für die anstehenden Fahrten bedeutet, aus den bereits geladenen SIXT-Angeboten.
    { max, trips, keep, switch, none, top: { title, price_day }, today: dasselbe für das heutige Limit oder null, today_max, offers, complete }"""
    try:
        mx = float(request.query_params.get("max", ""))
    except ValueError:
        raise HTTPException(400, "Please enter a daily budget as a number")
    if not 10 <= mx <= 2000:
        raise HTTPException(400, "Daily budget must be between 10 and 2000 €")
    if scope != "company" and scope not in rules.TEAM:
        raise HTTPException(400, "Unknown person")
    return cases.limit_preview(mx, scope)

