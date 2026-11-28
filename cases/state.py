"""Zustand im Speicher: CASES, LOCK, Thread-Pools, Caches, Register für Zusatz-Tools (MORE_TOOLS, MORE_ACTS), STEP_LABELS."""

import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor


CASES: dict[str, dict] = {}
# Demo-Modus (Einstellungen): Eröffnung und Antworten auf Klicks kommen aus der Code-Vorlage, darum jedes Mal gleich. Freitext versteht weiter das Modell.
DEMO_MODE = {"on": os.environ.get("ORCA_DEMO") == "1"}
LOCK = threading.RLock()
_stations: dict[str, tuple[float, dict]] = {}
_queries: dict[str, list[dict]] = {}
_offers: dict[str, tuple[float, list[dict]]] = {}
_pool = ThreadPoolExecutor(max_workers=4)
_pages = ThreadPoolExecutor(max_workers=8)
_vars = ThreadPoolExecutor(max_workers=5)  # Sparhebel: Varianten parallel rechnen (eigener Pool, weil offers_for selbst _pages nutzt)
# Stationen, die für eine Dienstreise mit Pkw nicht taugen (Lkw-Zentrum, US-Militär, Privatflieger, Teststation)
BAD_STATION = re.compile(r"truck|lkw|aafes|military|barracks|\bpatch\b|\btest\b|\bgat\b|privatflughafen", re.I)
_cur = threading.local()  # Case, an dem dieser Request gerade arbeitet (für das Live-Protokoll)
STEP_LABELS = {
    "change_trip": "Changing station and times", "find_cars": "Searching cars at the station", "select_car": "Putting the car into the booking",
    "set_protection": "Changing the protection package", "set_mileage": "Changing the mileage package", "set_extra": "Changing an extra",
    "ev_route": "Calculating route and charging stops", "show": "Gathering the details", "answer_question": "Taking your answer",
    "note_for_approver": "Writing down the reason for your manager",
    "suggest_extras": "Picking extras for this trip", "add_stop": "Recalculating the route with the extra stop",
    "find_savings": "Checking cheaper options at SIXT", "approval_brief": "Preparing the request for your manager",
    "return_options": "Checking return options at SIXT",
}


MORE_TOOLS: dict = {}  # Modell-Tools aus den Abschnitten hier unten: Name auf Funktion (c, Argumente)
MORE_ACTS: dict = {}   # Aktionen aus den Widgets hier unten: Typ auf Funktion (c, Aktion)
