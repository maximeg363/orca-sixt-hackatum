"""Einstieg des Servers: .env laden, FastAPI bauen, Router aus routes/ einhängen. Kein HTML-Rendering, keine Logik.

Start: uv run --with-requirements requirements.txt uvicorn app:app --reload --port 8000
Wo was liegt: ARCHITECTURE.md. API-Vertrag: docs/API.md.
"""

import os
from pathlib import Path

# ponytail: Mini-.env-Loader statt python-dotenv. Muss vor dem Import der Router laufen:
# die importieren cases/, und das liest beim Import Schlüssel und Schalter aus der Umgebung.
env = Path(__file__).with_name(".env")
if env.exists():
    for line in env.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

# DEMO=1: offline demo with sample data, no keys needed. Calendar from demo/calendar.json, SIXT from sixt_fake.py,
# simulated reservation numbers. Values set in .env or the shell still win.
if os.environ.get("DEMO") == "1":
    for k, v in {"MOCK_CALENDAR": "1", "SIXT_FAKE": "1", "SIXT_REAL_BOOKING": "0"}.items():
        os.environ.setdefault(k, v)

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from routes import auth, case_api, demo, events, media, policy, settings, signals  # noqa: E402

app = FastAPI()
app.mount("/static", StaticFiles(directory=Path(__file__).with_name("static")), name="static")


@app.middleware("http")
async def dev_middleware(request: Request, call_next):
    """Frische Dateien ohne Cache (sonst zeigt v. a. Firefox nach einem Pull die alte Oberfläche) und Sessions sichern."""
    resp = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"
    auth.persist_sessions()
    return resp


for r in (media, auth, events, signals, case_api, settings, policy, demo):
    app.include_router(r.router)
