"""Konfiguration: Umgebung, Schlüssel und Modelle, Pfade, Firmenprofil (COMPANY, EMP), lebende Richtlinie G, Claude-Client."""

import json
import os
from pathlib import Path
import rules


DEMO = Path(__file__).parent.parent.joinpath("demo")
COMPANY = json.loads((DEMO / "company.json").read_text())
CHAT = json.loads((DEMO / "chat.json").read_text())
G = rules.guidelines(COMPANY["employee"]["id"])  # lebendes Dict: Regeländerungen des Chefs wirken sofort
EMP = COMPANY["employee"]
PLACES = CHAT["places"]
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
# Für "Extras zum Termin" (Regeln als Plan B): Ziele im Ausland und Ziele, an denen im Winter Schnee liegen kann
ABROAD = {"salzburg": "Austria", "wien": "Austria", "zürich": "Switzerland"}
SNOW = {"friedrichshafen": "on Lake Constance", "salzburg": "at the edge of the Alps", "zürich": "at the edge of the Alps", "freiburg": "by the Black Forest",
        "hof": "by the Fichtel Mountains", "bayreuth": "by the Fichtel Mountains"}

LLM_KEY = os.environ.get("LLM_GW_API_KEY", "")
LLM_BASE = os.environ.get("LLM_GW_BASE_URL", "https://llm.orange.sixt.com/v1")
LLM_MODEL = os.environ.get("LLM_MODEL", "claude-haiku-5.5")
MOCK_LLM = os.environ.get("MOCK_LLM") == "1"
# ORCA_ANTHROPIC_API_KEY hat Vorrang, weil ein ANTHROPIC_API_KEY aus der Shell sonst die .env überstimmt
CLAUDE_KEY = os.environ.get("ORCA_ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5")  # Projektentscheidung: schnelles Modell, siehe CLAUDE.md
CLAUDE_EFFORT = os.environ.get("ANTHROPIC_EFFORT", "low")
_claude = None
if CLAUDE_KEY and not MOCK_LLM:
    try:
        import anthropic
        _claude = anthropic.Anthropic(api_key=CLAUDE_KEY, timeout=25.0, max_retries=1)
    except ImportError:  # Paket fehlt: Gateway oder Regel-Agent übernehmen
        _claude = None
