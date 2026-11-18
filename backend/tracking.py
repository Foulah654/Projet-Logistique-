"""Mission-scoped latest GPS fix. Call ensure_tracking_indexes at startup."""
from datetime import datetime, timedelta, timezone
import math
import os
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from pymongo.errors import DuplicateKeyError

from backend.auth import check_write_request, current_user, require_chauffeur, require_responsable
from backend.road import road_service, RoutingUnavailable

router = APIRouter(prefix="/tracking", tags=["Suivi GPS"])


def env_seconds(name, default, minimum, maximum):
    """Fail startup on invalid settings rather than silently extending retention."""
    unit = "minutes" if name.endswith("_MINUTES") else "secondes"
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        raise ValueError(f"{name} doit être un entier en {unit}") from None
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} doit être compris entre {minimum} et {maximum} {unit}")
    return value


# auth loads the workspace .env before these settings are read. Restart to apply.
TTL_SECONDS = env_seconds("TRACKING_TTL_SECONDS", 120, 15, 900)
MIN_INTERVAL_SECONDS = env_seconds("TRACKING_MIN_INTERVAL_SECONDS", 10, 1, 60)
POLL_INTERVAL_SECONDS = env_seconds("TRACKING_POLL_INTERVAL_SECONDS", 15, 1, 60)
SIMULATION_TTL_SECONDS = env_seconds("TRACKING_SIMULATION_TTL_SECONDS", 1800, 30, 3600)
REPLAN_LATE_MINUTES = env_seconds("TRACKING_REPLAN_LATE_MINUTES", 10, 1, 240)
PUBLISH_INTERVAL_SECONDS = max(MIN_INTERVAL_SECONDS, POLL_INTERVAL_SECONDS)
if TTL_SECONDS <= PUBLISH_INTERVAL_SECONDS:
    raise ValueError("TRACKING_TTL_SECONDS doit dépasser les intervalles de publication et de polling")


class PositionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy: float = Field(ge=0, le=1000)
    captured_at: AwareDatetime
    consent: bool = Field(strict=True)


@router.get("/settings/config")
def tracking_config(response: Response, user=Depends(current_user)):
    response.headers["Cache-Control"] = "no-store"
    return {"ttl_seconds": TTL_SECONDS, "min_interval_seconds": MIN_INTERVAL_SECONDS,
            "poll_interval_seconds": POLL_INTERVAL_SECONDS,
            "publish_interval_seconds": PUBLISH_INTERVAL_SECONDS,
            "simulation_ttl_seconds": SIMULATION_TTL_SECONDS}


def ensure_tracking_indexes(database):
    # Dedicated collection: never put a TTL index on orders.
    database.tracking_positions.create_index("expires_at", expireAfterSeconds=0)
    database.tracking_positions.create_index([("driver_id", 1), ("received_at", -1)])
    database.tracking_simulations.create_index("expires_at", expireAfterSeconds=0)
    database.tracking_simulations.create_index([("scenario_id", 1), ("driver_id", 1), ("received_at", -1)])


def latest_driver_position(db, driver_id, *, source="gps", scenario_id=None, now=None):
    """Fresh fix for an assigned active mission, or None; never auto-fallback to simulation.

    Trusted backend helper. For a scenario pass source='simulation' AND scenario_id.
    Returns latitude/longitude plus GeoJSON location, timestamps, source and order_id.
    Driver IDs retain the database type (normally ObjectId).
    """
    if source not in {"gps", "simulation"} or (source == "simulation" and not scenario_id):
        raise ValueError("Source GPS ou scénario explicite requis")
    now = now or datetime.now(timezone.utc)
    missions = list(db.orders.find({"driver_id": driver_id, "status": "in_transit"}, {"_id": 1}))
    ids = [order["_id"] for order in missions]
    if not ids:
        return None
    query = {"driver_id": driver_id, "expires_at": {"$gt": now}}
    if source == "simulation":
        collection = db.tracking_simulations
        query.update({"scenario_id": scenario_id, "source": "simulation", "order_id": {"$in": ids}})
    else:
        collection = db.tracking_positions
        query.update({"_id": {"$in": ids}, "source": "gps"})
    record = collection.find_one(query, sort=[("received_at", -1)])
    if record is None:
        return None
    return {**public_position(record), "order_id": record.get("order_id", record["_id"]),
            "scenario_id": scenario_id if source == "simulation" else None,
            "location": {"type": "Point", "coordinates": [record["longitude"], record["latitude"]]}}


def public_position(record):
    return {**{key: record[key] for key in
               ("latitude", "longitude", "accuracy", "captured_at", "expires_at")},
            "source": record.get("source", "gps")}


def coordinates(item):
    lon, lat = item.get("longitude"), item.get("latitude")
    if (isinstance(lon, (int, float)) and isinstance(lat, (int, float))
            and math.isfinite(lon) and math.isfinite(lat) and abs(lon) <= 180 and abs(lat) <= 90):
        return [lon, lat]
    return None


def mission_eta(db, order, position, *, now=None):
    """Recompute remaining stops in published order; windows constrain completion.

    No optimization or route mutation. All pending services and waiting propagate
    to the last stop. Road provenance is independent from position provenance.
    """
    now = now or datetime.now(timezone.utc)
    route = db.routes.find_one({"_id": order["route_id"], "driver_id": order["driver_id"],
                                "status": "published"}) if order.get("route_id") else None
    rescue = None
    context_warning = None
    if not route and order.get("rescue_id"):
        rescue = db.rescue_missions.find_one({"_id": order["rescue_id"],
                                              "driver_id": order["driver_id"], "status": "transferred"})
        if not rescue or order["_id"] not in rescue.get("order_ids", []):
            context_warning = "Manifeste de secours introuvable ou incompatible : ETA indisponible"
    if route:
        planned = route["stops"]
    elif rescue and not context_warning:
        # Manifest order is explicit; it is not a new optimized OR-Tools route.
        planned = [{"order_id": key, "sequence": index, "service_minutes": 10}
                   for index, key in enumerate(dict.fromkeys(rescue["order_ids"]), 1)]
    elif order.get("rescue_id"):
        planned = []
    else:
        planned = [{"order_id": order["_id"], "service_minutes": 10}]
    ids = [stop["order_id"] for stop in planned]
    query = {"_id": {"$in": ids}, "driver_id": order["driver_id"]}
    if route:
        query["route_id"] = route["_id"]
    elif order.get("rescue_id"):
        query["rescue_id"] = order["rescue_id"]
    current = {item["_id"]: item for item in db.orders.find(query)}
    # An isolated mission still works without a published route.
    if not route and not order.get("rescue_id"):
        current[order["_id"]] = order
    completed = sum(current.get(key, {}).get("status") == "delivered" for key in ids)
    remaining = [(stop, current[stop["order_id"]]) for stop in planned
                 if stop["order_id"] in current
                 and current[stop["order_id"]].get("status") not in {"delivered", "cancelled"}]
    result = {"route_id": str(route["_id"]) if route else None,
              "rescue_id": str(order["rescue_id"]) if not route and order.get("rescue_id") else None,
              "stop_order_source": "published_route" if route else "rescue_manifest" if rescue else "single_mission",
              "completed": completed, "total": len(ids), "remaining": len(remaining),
              "computed_at": now, "position_source": position.get("source") if position else None,
              "source": None, "warning": None, "stops": [], "geometry": None,
              "last_stop_completion_at": None, "replan_recommended": False,
              "replan_late_threshold_minutes": REPLAN_LATE_MINUTES}
    if context_warning:
        return {**result, "warning": context_warning}
    if rescue and len(current) != len(ids):
        return {**result, "warning": "Affectation de secours modifiée : ETA complète indisponible"}
    if not position or position["expires_at"] <= now:
        return {**result, "warning": "Position absente ou périmée : ETA indisponible"}
    if position.get("accuracy", 0) > 200:
        return {**result, "warning": "Précision GPS supérieure à 200 m : ETA suspendue"}
    if any(item.get("status") == "incident" for _, item in remaining):
        return {**result, "warning": "Incident en cours : ETA suspendue"}
    if len(remaining) > 98:
        return {**result, "warning": "Tournée trop longue pour une matrice de suivi"}
    points = [coordinates(position)] + [coordinates(item) for _, item in remaining]
    if any(point is None for point in points):
        return {**result, "warning": "Coordonnées manquantes : ETA complète indisponible"}
    if not remaining:
        return result
    try:
        _, durations, matrix_source, warning = road_service.matrix(points)
        road = road_service.route(points)
    except RoutingUnavailable as error:
        return {**result, "warning": str(error)}
    cursor = now
    stops = []
    for index, (stop, item) in enumerate(remaining, 1):
        travel = durations[index - 1][index]
        arrival = cursor + timedelta(minutes=travel)
        service = stop.get("service_minutes", 10)
        completion = arrival + timedelta(minutes=service)
        window_start, window_end = item.get("window_start"), item.get("window_end")
        wait = max(0, (window_start - completion).total_seconds() / 60) if window_start else 0
        completion += timedelta(minutes=wait)
        plan_start = stop.get("planning_start") or (route or {}).get("planning_start")
        planned_offset = stop.get("service_completion_minutes_from_plan_start")
        scheduled_completion = None
        if (isinstance(plan_start, datetime) and plan_start.tzinfo is not None
                and isinstance(planned_offset, (int, float)) and math.isfinite(planned_offset)
                and planned_offset >= 0):
            scheduled_completion = plan_start + timedelta(minutes=planned_offset)
        schedule_delay = round(max(0, (completion - scheduled_completion).total_seconds() / 60), 2) if scheduled_completion else None
        stops.append({"order_id": str(item["_id"]), "sequence": stop.get("sequence", index),
                      "city": item.get("city"), "latitude": item["latitude"], "longitude": item["longitude"],
                      "status": item["status"], "arrival_at": arrival,
                      "service_start_at": arrival + timedelta(minutes=wait), "completion_at": completion,
                      "travel_minutes": travel, "waiting_minutes": round(wait, 2), "service_minutes": service,
                      "scheduled_completion_at": scheduled_completion, "schedule_delay_minutes": schedule_delay,
                      "late_minutes": round(max(0, (completion - window_end).total_seconds() / 60), 2) if window_end else 0})
        cursor = completion
    return {**result, "stops": stops, "geometry": road["geometry"],
            "replan_recommended": any(max(stop["late_minutes"], stop["schedule_delay_minutes"] or 0)
                                      >= REPLAN_LATE_MINUTES for stop in stops),
            "source": matrix_source if matrix_source == road["source"] else "mixed_simulation",
            "warning": warning or road.get("warning"), "time_window_reference": "service_completion",
            "last_stop_completion_at": cursor}


class SimulationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    source: Literal["simulation"] = "simulation"


@router.put("/simulation/{scenario_id}/{order_id}", dependencies=[Depends(check_write_request)])
def simulate(scenario_id: str, order_id: str, payload: SimulationInput, request: Request,
             response: Response, user=Depends(require_responsable)):
    response.headers["Cache-Control"] = "no-store"
    if not 1 <= len(scenario_id) <= 64 or not scenario_id.replace("-", "").replace("_", "").isalnum():
        raise HTTPException(422, "Identifiant de scénario invalide")
    db = request.app.state.database
    order = visible_mission(db, order_id, user)
    if order["status"] != "in_transit" or not order.get("driver_id"):
        raise HTTPException(409, "Une mission attribuée en livraison est requise")
    now = datetime.now(timezone.utc)
    record = {**payload.model_dump(), "order_id": order_id, "scenario_id": scenario_id,
              "driver_id": order["driver_id"], "accuracy": 0, "captured_at": now,
              "received_at": now, "expires_at": now + timedelta(seconds=SIMULATION_TTL_SECONDS)}
    db.tracking_simulations.update_one({"_id": f"{scenario_id}:{order_id}"}, {"$set": record}, upsert=True)
    return {"source": "simulation", "scenario_id": scenario_id,
            "position": public_position(record), "ttl_seconds": SIMULATION_TTL_SECONDS}


@router.delete("/simulation/{scenario_id}/{order_id}", dependencies=[Depends(check_write_request)])
def delete_simulation(scenario_id: str, order_id: str, request: Request, response: Response,
                      user=Depends(require_responsable)):
    response.headers["Cache-Control"] = "no-store"
    request.app.state.database.tracking_simulations.delete_one({"_id": f"{scenario_id}:{order_id}"})
    return {"source": "simulation", "shared": False}


@router.get("/fleet/overview")
def fleet_overview(request: Request, response: Response,
                   source: Literal["gps", "simulation"] = "gps",
                   scenario_id: str | None = Query(default=None, max_length=64),
                   user=Depends(require_responsable)):
    response.headers["Cache-Control"] = "no-store"
    if source == "simulation" and not scenario_id:
        raise HTTPException(422, "Scénario explicite requis")
    db = request.app.state.database
    now = datetime.now(timezone.utc)
    # Bound work per poll; no provider request for vehicles with no fresh fix.
    missions = list(db.orders.find({"status": "in_transit", "driver_id": {"$exists": True}}).limit(51))
    items, seen = [], set()
    for order in missions[:50]:
        key = (order["driver_id"], order.get("vehicle_code"))
        if key in seen:
            continue
        seen.add(key)
        position = latest_driver_position(db, order["driver_id"], source=source, scenario_id=scenario_id, now=now)
        eta = mission_eta(db, order, position, now=now)
        items.append({"driver_id": str(order["driver_id"]), "vehicle_code": order.get("vehicle_code"),
                      "order_id": str(order["_id"]), "position": position,
                      "stale": position is None, "eta": eta})
    return {"source": source, "scenario_id": scenario_id, "computed_at": now,
            "items": items, "truncated": len(missions) > 50}


def visible_mission(database, order_id, user):
    query = {"_id": order_id}
    if user["role"] == "client":
        query["client_id"] = user["_id"]
    elif user["role"] == "chauffeur":
        query["driver_id"] = user["_id"]
    elif user["role"] != "responsable":
        raise HTTPException(403, "Accès refusé")
    order = database.orders.find_one(query)
    if order is None:
        raise HTTPException(404, "Mission introuvable")
    return order


@router.put("/{order_id}", dependencies=[Depends(check_write_request)])
def publish(order_id: str, payload: PositionInput, request: Request,
            response: Response, user=Depends(require_chauffeur)):
    response.headers["Cache-Control"] = "no-store"
    db = request.app.state.database
    order = visible_mission(db, order_id, user)
    if order["status"] != "in_transit":
        raise HTTPException(409, "Le partage exige une mission en livraison")
    if not payload.consent:
        raise HTTPException(422, "Consentement GPS requis")
    now = datetime.now(timezone.utc)
    if not now - timedelta(seconds=60) <= payload.captured_at <= now + timedelta(seconds=5):
        raise HTTPException(422, "Position trop ancienne ou future")
    # Conditional upsert + unique _id makes frequency and ordering checks atomic.
    try:
        db.tracking_positions.update_one(
            {"_id": order_id, "$or": [
                {"driver_id": {"$ne": user["_id"]}},
                {"received_at": {"$lte": now - timedelta(seconds=MIN_INTERVAL_SECONDS)},
                 "captured_at": {"$lt": payload.captured_at}},
            ]},
            {"$set": {"driver_id": user["_id"], "source": "gps",
                      **payload.model_dump(exclude={"consent"}),
                      "received_at": now, "expires_at": now + timedelta(seconds=TTL_SECONDS)}},
            upsert=True,
        )
    except DuplicateKeyError:
        raise HTTPException(429, "Position trop fréquente ou désordonnée",
                            headers={"Retry-After": str(MIN_INTERVAL_SECONDS)}) from None
    return {"shared": True, "ttl_seconds": TTL_SECONDS}


@router.delete("/{order_id}", dependencies=[Depends(check_write_request)])
def revoke(order_id: str, request: Request, response: Response,
           user=Depends(require_chauffeur)):
    response.headers["Cache-Control"] = "no-store"
    # Allow revocation even after completion/reassignment.
    request.app.state.database.tracking_positions.delete_one(
        {"_id": order_id, "driver_id": user["_id"]})
    return {"shared": False}


@router.get("/{order_id}")
def locate(order_id: str, request: Request, response: Response,
           user=Depends(current_user)):
    response.headers["Cache-Control"] = "no-store"
    db = request.app.state.database
    order = visible_mission(db, order_id, user)
    position = None
    if order["status"] == "in_transit" and order.get("driver_id") is not None:
        position = db.tracking_positions.find_one({
            "_id": order_id, "driver_id": order["driver_id"], "source": "gps",
            "expires_at": {"$gt": datetime.now(timezone.utc)},
        })
        scope = {"route_id": order["route_id"]} if order.get("route_id") else (
            {"rescue_id": order["rescue_id"]} if order.get("rescue_id") else None)
        if position is None and scope:
            candidate = latest_driver_position(db, order["driver_id"])
            if candidate and db.orders.find_one({"_id": candidate["order_id"],
                                                  **scope,
                                                  "driver_id": order["driver_id"], "status": "in_transit"}):
                position = candidate
    eta = mission_eta(db, order, position) if position else None
    if eta and user["role"] == "client":
        # Never expose other clients' stops, route geometry, progress or destinations.
        own_stop = next((stop for stop in eta["stops"] if stop["order_id"] == order_id), None)
        if own_stop:
            # Explicit allowlist also excludes future geometry/history fields nested in a stop.
            own_stop = {key: own_stop[key] for key in (
                "order_id", "city", "latitude", "longitude", "status", "arrival_at",
                "service_start_at", "completion_at", "travel_minutes", "waiting_minutes",
                "service_minutes", "late_minutes",
            ) if key in own_stop}
        eta = {"stop": own_stop, "source": eta["source"], "position_source": eta["position_source"],
               "computed_at": eta["computed_at"], "warning": eta["warning"],
               "time_window_reference": "service_completion"}
    return {"order_id": order_id, "status": order["status"],
            "position": public_position(position) if position else None, "eta": eta}
