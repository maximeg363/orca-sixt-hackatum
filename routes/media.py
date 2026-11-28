"""Startseite, Live-Reload, Fahrzeugbilder und Kartenkacheln über den eigenen Server (gecacht, demo-fest bei schwachem WLAN)."""

import os

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from .common import STATIC

router = APIRouter()
LIVE_RELOAD = os.environ.get("ORCA_LIVE_RELOAD", "1") == "1"  # vor der Demo auf 0 setzen, damit ein Push die Bühne nicht neu lädt


@router.get("/api/dev/version")
def dev_version():
    """Live-Reload: neuester Änderungszeitpunkt in static/. Die Seite lädt neu, sobald er sich ändert."""
    if not LIVE_RELOAD:
        return {"v": None}
    return {"v": max(f.stat().st_mtime for f in STATIC.rglob("*") if f.is_file())}


@router.get("/")
def index():
    return FileResponse(STATIC / "index.html")


# ponytail: Fahrzeugbilder über den eigenen Server, im Speicher gecacht. SIXT blockt manche Clients (Hotlink),
# und so bleiben die Autos sichtbar, wenn das WLAN am Demo-Tag hakt.
IMAGE_CACHE: dict[str, tuple[bytes, str]] = {}


@router.get("/api/image")
def image(u: str):
    from urllib.parse import urlparse
    from fastapi.responses import Response
    parts = urlparse(u)
    if parts.scheme != "https" or parts.hostname != "www.sixt.com" or not parts.path.startswith("/fileadmin"):
        raise HTTPException(400, "Only car images from sixt.com")
    if u not in IMAGE_CACHE:
        try:
            r = httpx.get(u, timeout=6, follow_redirects=False)
        except httpx.HTTPError:
            raise HTTPException(502, "Image not available")
        if r.status_code != 200 or not r.headers.get("content-type", "").startswith("image/"):
            raise HTTPException(502, "Image not available")
        IMAGE_CACHE[u] = (r.content, r.headers["content-type"])
    body, ctype = IMAGE_CACHE[u]
    return Response(body, media_type=ctype, headers={"Cache-Control": "public, max-age=86400"})


# Kartenkacheln von OpenStreetMap über den eigenen Server: gecacht, damit die Karte im Chat auch bei schwachem WLAN steht.
TILE_CACHE: dict[str, bytes] = {}


@router.get("/api/tile/{z}/{x}/{y}.png")
def tile(z: int, x: int, y: int):
    from fastapi.responses import Response
    if not (0 <= z <= 14 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise HTTPException(400, "Invalid tile")
    key = f"{z}/{x}/{y}"
    if key not in TILE_CACHE:
        try:
            r = httpx.get(f"https://tile.openstreetmap.org/{key}.png", timeout=6, headers={"User-Agent": "orca-hackathon-demo"})
        except httpx.HTTPError:
            raise HTTPException(502, "Map not available"
)
        if r.status_code != 200:
            raise HTTPException(502, "Map not available"
)
        TILE_CACHE[key] = r.content
    return Response(TILE_CACHE[key], media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})
