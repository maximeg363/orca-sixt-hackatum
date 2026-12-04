"""Minimaler Client für den SIXT MCP-Server (Streamable HTTP, zustandslos, kein Login)."""

import os

import httpx

MCP_URL = os.environ.get("SIXT_MCP_URL", "https://hackatum26-mcp-stage.goorange.sixt.com/customer/mcp")
# Sprache der SIXT-Texte (Stationen, Pakete, Extras). cases/ sucht in manchen davon nach deutschen Wörtern, darum noch "de".
LANGUAGE = os.environ.get("SIXT_LANGUAGE", "en")


def call(tool: str, args: dict) -> dict:
    """Ruft ein MCP-Tool auf und gibt dessen structuredContent zurück."""
    r = httpx.post(
        MCP_URL,
        headers={"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": {"language": LANGUAGE, **args}}},
        timeout=12,  # kurz halten: ein hängender Aufruf darf die Demo nicht einfrieren
    )
    r.raise_for_status()
    body = r.json()
    if "error" in body:
        raise RuntimeError(f"{tool}: {body['error'].get('message')}")
    result = body["result"]
    if result.get("isError"):
        raise RuntimeError(f"{tool}: {result['content'][0].get('text', '')[:200]}")
    return result["structuredContent"]


if os.environ.get("SIXT_FAKE") == "1":
    # Offline demo: the hackathon server is gone, sixt_fake answers the same tools from demo/sixt.json
    from sixt_fake import call


def find_branch(query: str) -> dict | None:
    """Erste SIXT-Station zur Suchanfrage (z. B. 'Stuttgart Flughafen'), inkl. Öffnungszeiten."""
    for s in call("SuggestLocations", {"query": query})["suggestions"]:
        if s["location"].get("is_sixt_branch"):
            return s["location"]
    return None


def offers(branch_id: str, pickup: str, ret: str) -> list[dict]:
    """Angebote für Abholung und Rückgabe an derselben Station. pickup/ret: 'YYYY-MM-DDTHH:MM'."""
    sel = call("SelectLocation", {"location_id": branch_id})["location_selection_id"]
    res = call("GetOffers", {
        "pickup_location_selection_id": sel,
        "return_location_selection_id": sel,
        "pickup_date": pickup[:10], "pickup_time": pickup[11:16],
        "return_date": ret[:10], "return_time": ret[11:16],
    })
    return res["offers"]


if __name__ == "__main__":
    b = find_branch("Stuttgart Flughafen")
    assert b and b["location_id"].startswith("BRANCH:"), b
    o = offers(b["location_id"], "2026-12-07T09:00", "2026-12-07T18:00")
    assert o and o[0]["price_per_day"]["display_amount"]["value"] > 0
    print("ok:", b["title"], len(o), "offers, cheapest:", o[0]["title"])
