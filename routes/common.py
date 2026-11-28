"""Gemeinsames für alle Router: Pfade, Firmenprofil, Zeitzone, get_case (404, wenn die Fahrt fehlt)."""

import json
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import HTTPException

import cases

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"
STATIC = ROOT / "static"
BERLIN = ZoneInfo("Europe/Berlin")
COMPANY = json.loads((ROOT / "demo" / "company.json").read_text())


def get_case(case_id: str) -> dict:
    c = cases.CASES.get(case_id)
    if not c:
        raise HTTPException(404, "Trip not found")
    return c
