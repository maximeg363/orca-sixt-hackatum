"""Offline stand-in for the SIXT MCP server, used when SIXT_FAKE=1 (DEMO=1 turns it on).

The hackathon stage server is gone, so the demo answers the same ten tools locally.
call(tool, args) returns the same structuredContent shapes that sixt.call returned, which is why
nothing else in the app has to know whether it talks to SIXT or to this file.

Stations, cars and prices come from demo/sixt.json. Prices are deterministic: the same station,
car and period always cost the same, so a booking never fails the price check before confirming.
"""

import hashlib
import json
import math
import threading
import uuid
from datetime import datetime
from pathlib import Path

DATA = json.loads(Path(__file__).with_name("demo").joinpath("sixt.json").read_text())
STATIONS = {s["id"]: s for s in DATA["stations"]}
FLEET = {c["acriss"]: c for c in DATA["fleet"]}
CARS = Path(__file__).with_name("static").joinpath("cars")
PAGE_SIZE = 10

_lock = threading.Lock()
_drafts: dict[str, dict] = {}      # booking_id -> draft booking
_reservations: dict[str, dict] = {}


class FakeError(RuntimeError):
    pass


# ---------- helpers ----------

def _num_id(station_id: str) -> str:
    return station_id.split(":")[1]


def _station_by_num(num: str) -> dict:
    return STATIONS[f"BRANCH:{num}"]


def _km(a: dict, b: dict) -> float:
    """Road distance estimate between two stations: great circle times 1.25, same rule as cases.util._km."""
    la1, lo1, la2, lo2 = map(math.radians, [a["lat"], a["lon"], b["lat"], b["lon"]])
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h)) * 1.25


def _days(pickup: str, ret: str) -> int:
    """Rental days, counted like cases.util._days: every started 24 hours is a day."""
    p, r = datetime.fromisoformat(pickup), datetime.fromisoformat(ret)
    return max(1, math.ceil((r - p).total_seconds() / 86400))


def _wiggle(*parts: str) -> float:
    """Stable price variation between 0.94 and 1.06, so stations differ a little but never change between calls."""
    h = int(hashlib.sha1("|".join(parts).encode()).hexdigest()[:8], 16)
    return 0.94 + (h % 1200) / 10000


def _eur(x: float) -> str:
    return f"{x:.2f} EUR"


def _money(x: float) -> dict:
    return {"display_amount": {"value": round(x, 2), "currency_code": "EUR"}}


def _hours(st: dict) -> dict:
    """Opening hours in the SIXT shape: one summary per day range, times as HH:MM:SS, days 1 (Monday) to 7."""
    return {"summaries": [{"start_day": a, "end_day": b, "opening_hours_segments": [{"start": f"{o}:00", "end": f"{c}:00"}]}
                          for a, b, o, c in st["hours"]]}


def _location(st: dict) -> dict:
    return {"location_id": st["id"], "title": st["title"], "type": st["type"], "is_sixt_branch": True, "opening_hours": _hours(st)}


def _picture(car: dict) -> str:
    photo = CARS / f"{car['acriss']}.png"
    return f"/static/cars/{photo.name}" if photo.exists() else f"/static/cars/{car['acriss']}.svg"


# ---------- pricing ----------

def _rental(car: dict, pick: dict, ret: dict, days: int) -> dict:
    """Price parts of one offer: base rental, location fee (airport, station) and one-way fee. All rounded to cents."""
    base = round(car["day"] * _wiggle(pick["id"], car["acriss"]) * days, 2)
    fee = round(base * DATA["fees"].get(pick["type"], 0), 2)
    one_way = round(_km(pick, ret) * DATA["fees"]["one_way_per_km"]) if pick["id"] != ret["id"] else 0
    return {"base": base, "location_fee": fee, "one_way": float(one_way), "total": round(base + fee + one_way, 2)}


def _mileage_plans(days: int, selected: int) -> list[dict]:
    out = []
    for i, m in enumerate(DATA["mileage"], start=1):
        km = m["km_per_day"] * days if m["km_per_day"] else None
        out.append({"plan_number": i, "title": f"{km:,} km" if km else "Unlimited km",
                    "description": f"{km:,} km included" if km else "Drive as far as you like",
                    "price_label": _eur(m["price_per_day"] * days), "extra_mileage_cost": _eur(DATA["extra_km"]) + " / km",
                    "is_selected": i == selected})
    return out


def _packages() -> list[dict]:
    return [{"id": p["id"], "name": p["name"], "deductible_text": p["deductible"], "features": p["features"],
             "price": p["per_day"], "stars": p["stars"]} for p in DATA["protection"]]


def _addons() -> list[dict]:
    return [{"charge_code": a["code"], "name": a["name"], "is_protection": False,
             "price_label": _eur(a["per_day"]) + " / day" if "per_day" in a else _eur(a["once"]) + " once"} for a in DATA["addons"]]


def _summary(d: dict) -> dict:
    """Price breakdown of a draft. Lines add up to total_price, like the real summary."""
    days, r = d["days"], d["rental"]
    car_lines = [{"description": f"{d['car']['title']}, {days} {'day' if days == 1 else 'days'}", "amount": r["base"]}]
    if r["location_fee"]:
        car_lines.append({"description": "Location fee", "amount": r["location_fee"]})
    if r["one_way"]:
        car_lines.append({"description": "One-way fee", "amount": r["one_way"]})
    groups = [{"type": "RENTAL", "title": "Vehicle", "lines": car_lines}]
    plan = DATA["mileage"][d["mileage"] - 1]
    if plan["price_per_day"]:
        groups.append({"type": "MILEAGE", "title": "Mileage", "lines": [{"description": "Mileage package", "amount": round(plan["price_per_day"] * days, 2)}]})
    pkg = next((p for p in DATA["protection"] if str(p["id"]) == str(d["package"])), None)
    if pkg and pkg["per_day"]:
        groups.append({"type": "PROTECTION", "title": "Protection", "lines": [{"description": pkg["name"], "amount": round(pkg["per_day"] * days, 2)}]})
    extra_lines = []
    for e in d["extras"]:
        a = next((x for x in DATA["addons"] if x["code"] == e), None)
        if a:
            extra_lines.append({"description": a["name"], "amount": round(a["per_day"] * days if "per_day" in a else a["once"], 2)})
    if extra_lines:
        groups.append({"type": "EXTRAS", "title": "Extras", "lines": extra_lines})
    total = round(sum(ln["amount"] for g in groups for ln in g["lines"]), 2)
    groups.append({"type": "TOTAL", "title": "Total", "lines": [{"description": "Total", "amount": total}]})
    return {"booking_id": d["booking_id"], "total_price": _eur(total), "price_breakdown": groups,
            "terms": [{"consent_id": "TERMS", "required": True}, {"consent_id": "PRIVACY", "required": True}]}


# ---------- the ten tools ----------

def suggest_locations(args: dict) -> dict:
    """Stations whose title or city contains every word of the query. 'Flughafen', 'Hbf' and friends narrow the type."""
    words = [w for w in args["query"].lower().replace("-", " ").split() if w]
    kinds = {"flughafen": "airport", "airport": "airport", "hauptbahnhof": "train_station", "hbf": "train_station", "bahnhof": "train_station"}
    want = next((kinds[w] for w in words if w in kinds), None)
    names = [w for w in words if w not in kinds]
    hits = [s for s in DATA["stations"] if all(w in f"{s['title']} {s['city']}".lower() for w in names)]
    hits.sort(key=lambda s: s["type"] != want)  # the asked-for type first, the rest of the city after it
    return {"suggestions": [{"location": _location(s)} for s in hits]}


def select_location(args: dict) -> dict:
    st = STATIONS.get(args["location_id"])
    if not st:
        raise FakeError(f"Unknown location {args['location_id']}")
    return {"location_selection_id": "SEL-" + _num_id(st["id"]), "title": st["title"], "formatted_address": st["address"],
            "position": {"latitude": st["lat"], "longitude": st["lon"]}}


def get_offers(args: dict) -> dict:
    # selection ids are "SEL-<number>", so they stay valid across restarts
    pick = _station_by_num(args["pickup_location_selection_id"].removeprefix("SEL-"))
    ret = _station_by_num(args["return_location_selection_id"].removeprefix("SEL-"))
    pickup, back = f"{args['pickup_date']}T{args['pickup_time']}", f"{args['return_date']}T{args['return_time']}"
    days = _days(pickup, back)
    cars = [c for c in DATA["fleet"] if not args.get("show_electric_only") or c["electric"]]
    if not cars:
        raise FakeError("No offers found")  # SIXT answers an empty filter with an error, cases.offers_for expects that
    offers = []
    for car in cars:
        r = _rental(car, pick, ret, days)
        matrix = f"{pickup}|{back}"
        offers.append({
            "offer_id": f"{car['acriss']}-{_num_id(pick['id'])}-{_num_id(ret['id'])}", "offer_matrix_id": matrix,
            "title": car["title"], "subtitle": car["subtitle"], "group_type": car["group"],
            "price_per_day": _money(r["total"] / days), "price_total": _money(r["total"]),
            "is_electric": car["electric"], "passengers_count": car["seats"], "bags_count": car["bags"],
            "transmission_type": "automatic" if car["auto"] else "manual", "transmission_display": "Automatic" if car["auto"] else "Manual",
            # a freely licensed photo where we have one (static/cars/CREDITS.md), otherwise our own drawing
            "vehicle_images_v2": [{"images": [{"medium_url": _picture(car), "large_url": _picture(car)}]}],
        })
    offers.sort(key=lambda o: o["price_total"]["display_amount"]["value"], reverse=bool(args.get("show_most_expensive")))
    pages = max(1, math.ceil(len(offers) / PAGE_SIZE))
    page = int(args.get("page") or 1)
    return {"offers": offers[(page - 1) * PAGE_SIZE: page * PAGE_SIZE], "total_pages": pages, "page": page}


def create_booking(args: dict) -> dict:
    """Unbinding draft for one offer. Holds what the later Configure calls change."""
    acriss, p, r = args["offer_id"].split("-")
    pickup, back = args["offer_matrix_id"].split("|")
    car, pick, ret = FLEET[acriss], _station_by_num(p), _station_by_num(r)
    days = _days(pickup, back)
    bid = "DRAFT-" + uuid.uuid4().hex[:10].upper()
    with _lock:
        _drafts[bid] = {"booking_id": bid, "car": car, "days": days, "rental": _rental(car, pick, ret, days),
                        "mileage": 1, "package": DATA["protection"][0]["id"], "extras": [], "driver": None}
    return {"booking_id": bid, "mileage_plans": _mileage_plans(days, 1), "packages": _packages(), "addons": _addons()}


def _draft(args: dict) -> dict:
    d = _drafts.get(args["booking_id"])
    if not d:
        raise FakeError("Booking not found or expired")
    return d


def configure_mileage_plan(args: dict) -> dict:
    _draft(args)["mileage"] = int(args["plan_number"])
    return {"ok": True}


def configure_add_ons(args: dict) -> dict:
    d = _draft(args)
    if args.get("packages"):
        d["package"] = args["packages"][0]
    if "product_options" in args:
        d["extras"] = [x["charge_code"] for x in args["product_options"]]
    return {"ok": True}


def configure_driver(args: dict) -> dict:
    _draft(args)["driver"] = {k: args.get(k) for k in ("first_name", "last_name", "email")}
    return {"ok": True}


def get_booking_summary(args: dict) -> dict:
    return _summary(_draft(args))


def confirm_booking(args: dict) -> dict:
    d = _draft(args)
    total = _summary(d)["total_price"]
    if args.get("agreed_total_price") != total:
        raise FakeError("The price has changed")
    rid = "DEMO-" + uuid.uuid4().hex[:8].upper()
    _reservations[rid] = {"draft": d["booking_id"], "cancelled": False}
    return {"reservation_id": rid, "status": "CONFIRMED", "total_price": total}


def cancel_booking(args: dict) -> dict:
    res = _reservations.get(args["reservation_id"])
    if not res:
        raise FakeError("Reservation not found")
    if args.get("confirmed"):
        res["cancelled"] = True
        return {"status": "CANCELLED"}
    return {"cancellation_cost": {"amount": 0, "currency": "EUR"}}


TOOLS = {"SuggestLocations": suggest_locations, "SelectLocation": select_location, "GetOffers": get_offers,
         "CreateBooking": create_booking, "ConfigureMileagePlan": configure_mileage_plan, "ConfigureAddOns": configure_add_ons,
         "ConfigureDriver": configure_driver, "GetBookingSummary": get_booking_summary, "ConfirmBooking": confirm_booking,
         "CancelBooking": cancel_booking}


def call(tool: str, args: dict) -> dict:
    """Same contract as sixt.call: structuredContent on success, RuntimeError with the tool name on failure."""
    fn = TOOLS.get(tool)
    if not fn:
        raise RuntimeError(f"{tool}: not available in the offline demo")
    try:
        return fn({k: v for k, v in args.items() if k != "language"})
    except (FakeError, KeyError, ValueError) as err:
        raise RuntimeError(f"{tool}: {err}") from None
