import math
from datetime import datetime, timezone
from uuid import uuid4
from typing import Literal

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, model_validator
from pymongo.errors import DuplicateKeyError

from backend.auth import (
    check_write_request,
    require_chauffeur,
    require_responsable,
)
from backend.security import hash_password
from backend.road import road_service, RoutingUnavailable
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern


router = APIRouter(prefix="/fleet", tags=["Flotte et chauffeurs"])


class VehicleInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    code: str = Field(min_length=2, max_length=50, pattern=r"^[A-Z0-9-]+$")
    depot_code: str = Field(min_length=2, max_length=50)
    capacity: int = Field(strict=True, ge=1, le=100_000)
    zones: list[str] = Field(default_factory=list, max_length=100)


class DriverInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    password: SecretStr = Field(min_length=15, max_length=128)


class DriverAssignment(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    driver_id: str = Field(min_length=1, max_length=40)


ACTIVE_CARGO_STATUSES = ["stock_reserved", "loaded", "in_transit", "incident"]


def _notify_affected(database, kind, event_id, cargo, message, session,
                     *, incident_id=None, rescue_id=None, driver_ids=()):
    """Persist one private event per active recipient in the business transaction."""
    clients = list({order["client_id"] for order in cargo if order.get("client_id") is not None})
    recipients = database.users.find({"is_active": True, "$or": [
        {"role": "responsable"},
        {"role": "client", "_id": {"$in": clients}},
        {"role": "chauffeur", "_id": {"$in": list(driver_ids)}},
    ]}, session=session)
    client_messages = {
        "incident_reported": "Une panne affecte votre livraison. Une prise en charge est en cours.",
        "rescue_approved": "Un secours a ete approuve pour prendre en charge votre livraison.",
        "rescue_transferred": "Votre colis a ete transfere au secours pour poursuivre sa livraison.",
    }
    now = datetime.now(timezone.utc)
    for recipient in recipients:
        identifier = f"{event_id}:{kind}:{recipient['_id']}"
        database.notifications.update_one({"_id": identifier}, {"$setOnInsert": {
            "user_id": recipient["_id"], "kind": kind,
            "message": client_messages[kind] if recipient["role"] == "client" else message,
            "created_at": now,
            **({"incident_id": incident_id} if incident_id else {}),
            **({"rescue_id": rescue_id} if rescue_id else {}),
        }}, upsert=True, session=session)


def _coordinates(location):
    if not isinstance(location, dict):
        return None
    lon, lat = location.get("longitude"), location.get("latitude")
    if all(isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
           for value in (lon, lat)) and abs(lon) <= 180 and abs(lat) <= 90:
        return [lon, lat]
    return None


def _breakdown_position(database, order, payload, now, session):
    if payload.latitude is not None:
        return {"latitude": payload.latitude, "longitude": payload.longitude,
                "source": "explicit", "captured_at": now}
    from backend.tracking import TTL_SECONDS, SIMULATION_TTL_SECONDS

    missions = list(database.orders.find({"driver_id": order["driver_id"],
        "vehicle_code": order.get("vehicle_code"),
        "status": {"$in": ["loaded", "in_transit", "incident"]}}, session=session))
    mission_ids = [mission["_id"] for mission in missions]
    query = {"driver_id": order["driver_id"], "source": payload.position_source}
    if payload.position_source == "simulation":
        if not payload.scenario_id:
            return None
        collection = database.tracking_simulations
        query.update({"scenario_id": payload.scenario_id, "order_id": {"$in": mission_ids}})
    else:
        collection = database.tracking_positions
        query["_id"] = {"$in": mission_ids}
    positions = collection.find(query, session=session).sort("received_at", -1).limit(20)
    for position in positions:
        source = position.get("source")
        ttl = TTL_SECONDS if source == "gps" else SIMULATION_TTL_SECONDS
        captured, received, expires = (position.get(key) for key in ("captured_at", "received_at", "expires_at"))
        if not all(isinstance(value, datetime) and value.tzinfo is not None for value in (captured, received, expires)):
            continue
        if not (0 <= (now - received).total_seconds() <= ttl
                and -5 <= (now - captured).total_seconds() <= ttl and expires > now):
            continue
        accuracy = position.get("accuracy")
        if not _coordinates(position) or not isinstance(accuracy, (int, float)) or isinstance(accuracy, bool) or not math.isfinite(accuracy) or not 0 <= accuracy <= 1000:
            continue
        return {"latitude": position["latitude"], "longitude": position["longitude"],
                "source": source, "captured_at": captured, "received_at": received,
                "accuracy": accuracy, "tracking_order_id": position.get("order_id", position["_id"]),
                **({"scenario_id": payload.scenario_id} if source == "simulation" else {})}
    return None


def cargo_capacity(database, orders, session=None):
    total = 0
    for order in orders:
        product = database.products.find_one({"code": order["product_code"]}, session=session)
        units = (product or {}).get("capacity_units")
        if not isinstance(units, int) or isinstance(units, bool) or units <= 0:
            raise HTTPException(status_code=409, detail="Capacite produit inconnue ou invalide")
        total += order["quantity"] * units
    return total


def lock_resources(database, vehicle, session, rescue_id=None):
    """Write both resources: concurrent assignments must conflict on these documents."""
    driver_query = {"_id": vehicle.get("driver_id"), "role": "chauffeur", "is_active": True}
    vehicle_query = {"code": vehicle["code"], "driver_id": vehicle.get("driver_id"),
                     "status": {"$in": ["available", "assigned"]}}
    if rescue_id is None:
        driver_query["rescue_id"] = {"$exists": False}
        vehicle_query["rescue_id"] = {"$exists": False}
    else:
        driver_query["rescue_id"] = rescue_id
        vehicle_query["rescue_id"] = rescue_id
    if database.users.update_one(driver_query, {"$inc": {"resource_version": 1}}, session=session).matched_count != 1:
        raise HTTPException(status_code=409, detail="Chauffeur indisponible")
    if database.vehicles.update_one(vehicle_query, {"$inc": {"resource_version": 1}}, session=session).matched_count != 1:
        raise HTTPException(status_code=409, detail="Vehicule indisponible")


def rescue_context(database, rescue, session):
    incident = database.incidents.find_one({"_id": rescue["incident_id"], "status": "open"}, session=session)
    if not incident or not incident.get("vehicle_code"):
        raise HTTPException(status_code=409, detail="Incident ferme ou sans vehicule")
    if not _coordinates(incident.get("breakdown_location")) or (incident.get("breakdown_location") or {}).get("source") not in {"explicit", "gps", "simulation"}:
        raise HTTPException(status_code=409, detail="position_panne_manquante")
    orders = list(database.orders.find({"vehicle_code": incident["vehicle_code"],
        "status": {"$in": ["loaded", "in_transit", "incident"]}}, session=session))
    ids = rescue["order_ids"]
    if not ids or len(ids) != len(set(ids)) or set(ids) != {order["_id"] for order in orders}:
        raise HTTPException(status_code=409, detail="Le contenu du secours a change")
    vehicle = database.vehicles.find_one({"code": rescue["vehicle_code"], "driver_id": rescue["driver_id"]}, session=session)
    if not vehicle or vehicle["code"] == incident["vehicle_code"] or vehicle["driver_id"] == incident.get("driver_id"):
        raise HTTPException(status_code=409, detail="Ressources de secours incompatibles")
    driver = database.users.find_one({"_id": vehicle["driver_id"], "role": "chauffeur", "is_active": True}, session=session)
    if not driver or driver.get("active_route_id") or vehicle.get("active_route_id"):
        raise HTTPException(status_code=409, detail="Ressources reservees pour une tournee")
    # A rescue pair must have no other active mission, including on another vehicle.
    busy = database.orders.find_one({"status": {"$in": ACTIVE_CARGO_STATUSES}, "$or": [
        {"vehicle_code": vehicle["code"]}, {"driver_id": vehicle["driver_id"]}]}, session=session)
    if busy or cargo_capacity(database, orders, session) > vehicle["capacity"]:
        raise HTTPException(status_code=409, detail="Capacite ou disponibilite de secours insuffisante")
    if vehicle.get("zones") and any(order.get("zone") not in vehicle["zones"] for order in orders):
        raise HTTPException(status_code=409, detail="Zones du chargement incompatibles avec le secours")
    return incident, orders, vehicle


def release_completed_resources(database, order, session):
    """Serialize completion with publication/replanning before checking remaining cargo."""
    for field, order_field in (("active_route_id", "route_id"), ("rescue_id", "rescue_id")):
        reservation = order.get(order_field)
        if not reservation:
            continue
        for collection in (database.vehicles, database.users):
            collection.update_many({field: reservation}, {"$inc": {"resource_version": 1}}, session=session)
        if database.orders.find_one({order_field: reservation,
                "status": {"$in": ACTIVE_CARGO_STATUSES}}, session=session):
            continue
        for collection in (database.vehicles, database.users):
            collection.update_many({field: reservation}, {"$unset": {field: ""}}, session=session)
        if field == "active_route_id":
            database.routes.update_one({"_id": reservation, "status": "published"},
                {"$set": {"status": "completed", "completed_at": datetime.now(timezone.utc)}}, session=session)


@router.get("/rescue/missions", dependencies=[Depends(require_responsable)])
def list_rescue_missions(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    missions = list(request.app.state.database.rescue_missions.find({}, {
        "_id": 1, "incident_id": 1, "order_ids": 1, "vehicle_code": 1,
        "driver_id": 1, "status": 1, "recovery_distance_km": 1,
        "recovery_minutes": 1, "transfer_minutes": 1, "created_at": 1,
        "recovery_source": 1, "recovery_simulated": 1, "recovery_warning": 1,
        "breakdown_position_source": 1, "recovery_origin_source": 1,
        "recovery_geometry": 1, "transfer_service_minutes": 1,
    }).sort("created_at", -1).limit(100))
    for mission in missions:
        mission["rescue_id"] = str(mission.pop("_id"))
        mission["driver_id"] = str(mission["driver_id"])
    return {"items": missions}


def _object_id(value: str) -> ObjectId:
    if not ObjectId.is_valid(value):
        raise HTTPException(status_code=422, detail="Identifiant chauffeur invalide")
    return ObjectId(value)


@router.get(
    "/vehicles",
    dependencies=[Depends(require_responsable)],
)
def list_vehicles(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    vehicles = list(
        request.app.state.database.vehicles.find(
            {},
            {
                "_id": 0,
                "code": 1,
                "depot_code": 1,
                "capacity": 1,
                "status": 1,
                "zones": 1,
                "driver_id": 1,
                "active_route_id": 1,
                "rescue_id": 1,
            },
        ).sort("code", 1).limit(200)
    )
    for vehicle in vehicles:
        if "driver_id" in vehicle:
            vehicle["driver_id"] = str(vehicle["driver_id"])
    return {"items": vehicles}


@router.post(
    "/vehicles",
    status_code=201,
    dependencies=[Depends(check_write_request)],
)
def create_vehicle(
    payload: VehicleInput,
    request: Request,
    response: Response,
    responsable=Depends(require_responsable),
):
    database = request.app.state.database
    if database.depots.find_one({"code": payload.depot_code, "active": True}) is None:
        raise HTTPException(status_code=422, detail="Dépôt actif introuvable")

    vehicle = {
        **payload.model_dump(),
        "status": "available",
        "created_at": datetime.now(timezone.utc),
        "created_by": responsable["_id"],
    }
    try:
        database.vehicles.insert_one(vehicle)
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail="Ce véhicule existe déjà") from None
    response.headers["Cache-Control"] = "no-store"
    return {"code": vehicle["code"], "status": vehicle["status"]}


@router.post(
    "/drivers",
    status_code=201,
    dependencies=[Depends(check_write_request)],
)
def create_driver(
    payload: DriverInput,
    request: Request,
    response: Response,
    responsable=Depends(require_responsable),
):
    database = request.app.state.database
    email = str(payload.email)
    driver = {
        "name": payload.name,
        "email": email,
        "email_key": email.casefold(),
        "password_hash": hash_password(payload.password.get_secret_value()),
        "role": "chauffeur",
        "is_active": True,
        "created_at": datetime.now(timezone.utc),
        "created_by": responsable["_id"],
    }
    try:
        database.users.insert_one(driver)
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail="Ce compte existe déjà") from None
    response.headers["Cache-Control"] = "no-store"
    return {"id": str(driver["_id"]), "email": email, "role": "chauffeur"}


@router.post(
    "/vehicles/{vehicle_code}/driver",
    dependencies=[Depends(check_write_request)],
)
def assign_driver(
    vehicle_code: str,
    payload: DriverAssignment,
    request: Request,
    response: Response,
    responsable=Depends(require_responsable),
):
    database = request.app.state.database
    driver_id = _object_id(payload.driver_id)
    def assign_in_transaction(session):
        vehicle = database.vehicles.find_one({"code": vehicle_code}, session=session)
        if vehicle is None:
            raise HTTPException(status_code=404, detail="Vehicule introuvable")
        if database.users.update_one({"_id": driver_id, "role": "chauffeur", "is_active": True,
                "rescue_id": {"$exists": False}, "active_route_id": {"$exists": False}},
                {"$inc": {"resource_version": 1}}, session=session).matched_count != 1:
            raise HTTPException(status_code=409, detail="Chauffeur indisponible")
        if database.vehicles.update_one({"code": vehicle_code, "status": {"$in": ["available", "assigned"]},
                "rescue_id": {"$exists": False}, "active_route_id": {"$exists": False}},
                {"$inc": {"resource_version": 1}}, session=session).matched_count != 1:
            raise HTTPException(status_code=409, detail="Vehicule indisponible")
        if database.orders.find_one({"status": {"$in": ACTIVE_CARGO_STATUSES}, "$or": [
            {"vehicle_code": vehicle_code}, {"driver_id": driver_id}]}, session=session):
            raise HTTPException(status_code=409, detail="Ressources deja en mission")
        if database.vehicles.find_one({"code": {"$ne": vehicle_code}, "driver_id": driver_id,
                                      "status": {"$in": ["assigned", "available"]}}, session=session):
            raise HTTPException(status_code=409, detail="Chauffeur deja affecte")
        database.vehicles.update_one({"code": vehicle_code}, {"$set": {
            "driver_id": driver_id, "status": "assigned", "updated_by": responsable["_id"]}}, session=session)

    with database.client.start_session() as session:
        session.with_transaction(assign_in_transaction, read_concern=ReadConcern("snapshot"), write_concern=WriteConcern("majority"))
    response.headers["Cache-Control"] = "no-store"
    return {"code": vehicle_code, "driver_id": str(driver_id), "status": "assigned"}


@router.post(
    "/orders/{order_id}/assign",
    dependencies=[Depends(check_write_request)],
)
def assign_order_driver(
    order_id: str,
    payload: DriverAssignment,
    request: Request,
    response: Response,
    responsable=Depends(require_responsable),
):
    database = request.app.state.database
    driver_id = _object_id(payload.driver_id)

    def assign_in_transaction(session):
        order = database.orders.find_one({"_id": order_id}, session=session)
        if order is None:
            raise HTTPException(status_code=404, detail="Commande introuvable")
        if order.get("driver_id") == driver_id:
            return {
                "id": order_id,
                "driver_id": str(driver_id),
                "vehicle_code": order.get("vehicle_code"),
                "status": order["status"],
            }
        if order["status"] != "stock_reserved":
            raise HTTPException(
                status_code=409,
                detail="Seule une commande réservée peut être attribuée.",
            )

        vehicle = database.vehicles.find_one(
            {
                "driver_id": driver_id,
                "status": "assigned",
                "depot_code": order["depot_code"],
                "rescue_id": {"$exists": False},
            },
            session=session,
        )
        if vehicle is None:
            raise HTTPException(
                status_code=409,
                detail="Aucun véhicule compatible n'est attribué à ce chauffeur.",
            )

        lock_resources(database, vehicle, session)
        driver = database.users.find_one({"_id": driver_id}, session=session)
        for resource in (vehicle, driver):
            if resource.get("active_route_id") and resource["active_route_id"] != order.get("route_id"):
                raise HTTPException(status_code=409, detail="Ressources reservees pour une autre tournee")
        if database.orders.find_one({"driver_id": driver_id, "vehicle_code": {"$ne": vehicle["code"]},
                "status": {"$in": ACTIVE_CARGO_STATUSES}}, session=session):
            raise HTTPException(status_code=409, detail="Chauffeur deja en mission sur un autre vehicule")
        assigned = list(database.orders.find({"vehicle_code": vehicle["code"],
            "status": {"$in": ACTIVE_CARGO_STATUSES}}, session=session))
        if cargo_capacity(database, assigned + [order], session) > vehicle["capacity"]:
            raise HTTPException(status_code=409, detail="Capacite cumulee insuffisante")
        if vehicle.get("zones") and order.get("zone") not in vehicle["zones"]:
            raise HTTPException(status_code=409, detail="Zone incompatible")

        updated = database.orders.update_one(
            {"_id": order_id, "status": "stock_reserved", "driver_id": {"$exists": False}},
            {
                "$set": {
                    "driver_id": driver_id,
                    "vehicle_code": vehicle["code"],
                    "assigned_driver_at": datetime.now(timezone.utc),
                    "assigned_driver_by": responsable["_id"],
                }
            },
            session=session,
        )
        if updated.modified_count != 1:
            raise HTTPException(status_code=409, detail="La commande a déjà un chauffeur.")
        return {
            "id": order_id,
            "driver_id": str(driver_id),
            "vehicle_code": vehicle["code"],
            "status": order["status"],
        }

    with database.client.start_session() as session:
        result = session.with_transaction(assign_in_transaction, read_concern=ReadConcern("snapshot"), write_concern=WriteConcern("majority"))
    response.headers["Cache-Control"] = "no-store"
    return result


@router.get(
    "/driver/missions",
    dependencies=[Depends(require_chauffeur)],
)
def list_driver_missions(request: Request, response: Response, chauffeur=Depends(require_chauffeur)):
    response.headers["Cache-Control"] = "no-store"
    missions = list(
        request.app.state.database.orders.find(
            {"driver_id": chauffeur["_id"]},
            {
                "_id": 1,
                "product_code": 1,
                "quantity": 1,
                "address": 1,
                "city": 1,
                "zone": 1,
                "latitude": 1,
                "longitude": 1,
                "window_start": 1,
                "window_end": 1,
                "status": 1,
                "depot_code": 1,
                "vehicle_code": 1,
                "route_id": 1,
                "route_status": 1,
            },
        ).sort([("window_start", 1), ("_id", 1)]).limit(100)
    )
    for mission in missions:
        mission["id"] = str(mission.pop("_id"))
    return {"items": missions}


class IncidentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: str = Field(min_length=2, max_length=50)
    description: str = Field(min_length=5, max_length=500)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    position_source: Literal["gps", "simulation"] = "gps"
    scenario_id: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")

    @model_validator(mode="after")
    def validate_coordinates(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Coordonnees incompletes")
        if self.latitude is None and self.position_source == "simulation" and not self.scenario_id:
            raise ValueError("Scenario explicite requis pour une position simulee")
        return self


class RescueInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident_id: str = Field(min_length=3, max_length=100)
    order_ids: list[str] | None = Field(default=None, max_length=100)


@router.post(
    "/driver/missions/{order_id}/incident",
    dependencies=[Depends(check_write_request)],
)
def report_incident(
    order_id: str,
    payload: IncidentInput,
    request: Request,
    response: Response,
    chauffeur=Depends(require_chauffeur),
):
    database = request.app.state.database

    def incident_in_transaction(session):
        order = database.orders.find_one(
            {"_id": order_id, "driver_id": chauffeur["_id"]},
            session=session,
        )
        if order is None:
            raise HTTPException(status_code=404, detail="Mission introuvable")
        if order["status"] == "incident":
            return {"id": order_id, "status": "incident", "incident_id": order.get("incident_id")}
        if order["status"] not in {"loaded", "in_transit"}:
            raise HTTPException(status_code=409, detail="Incident impossible dans ce statut")

        now = datetime.now(timezone.utc)
        breakdown_location = _breakdown_position(database, order, payload, now, session)
        incident_id = f"incident-{uuid4()}"
        database.incidents.update_one(
            {"_id": incident_id},
            {
                "$setOnInsert": {
                    "order_id": order_id,
                    "vehicle_code": order.get("vehicle_code"),
                    "driver_id": chauffeur["_id"],
                    "kind": payload.kind,
                    "description": payload.description,
                    "breakdown_location": breakdown_location,
                    "status": "open",
                    "created_at": datetime.now(timezone.utc),
                }
            },
            upsert=True,
            session=session,
        )
        if not order.get("vehicle_code"):
            raise HTTPException(status_code=409, detail="Mission sans vehicule")
        vehicle_result = database.vehicles.update_one(
            {"code": order["vehicle_code"], "driver_id": chauffeur["_id"]},
            {"$set": {"status": "unavailable", "unavailable_reason": "incident"}},
            session=session,
        )
        if vehicle_result.matched_count != 1:
            raise HTTPException(status_code=409, detail="Affectation vehicule incoherente")
        order_result = database.orders.update_one(
            {"_id": order_id, "driver_id": chauffeur["_id"], "status": {"$in": ["loaded", "in_transit"]}},
            {"$set": {"status": "incident", "incident_id": incident_id}},
            session=session,
        )
        if order_result.modified_count != 1:
            raise HTTPException(status_code=409, detail="La mission a change")
        cargo = list(database.orders.find({"vehicle_code": order["vehicle_code"],
            "status": {"$in": ["loaded", "in_transit", "incident"]}}, session=session))
        _notify_affected(database, "incident_reported", incident_id, cargo,
            "Panne signalee sur une mission : secours a organiser", session,
            incident_id=incident_id, driver_ids=[chauffeur["_id"]])
        return {"id": order_id, "status": "incident", "incident_id": incident_id}

    with database.client.start_session() as session:
        result = session.with_transaction(incident_in_transaction, read_concern=ReadConcern("snapshot"), write_concern=WriteConcern("majority"))
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post(
    "/rescue/proposals",
    dependencies=[Depends(check_write_request)],
)
def propose_rescue(
    payload: RescueInput,
    request: Request,
    response: Response,
    responsable=Depends(require_responsable),
):
    database = request.app.state.database
    incident = database.incidents.find_one({"_id": payload.incident_id})
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident introuvable")
    response.headers["Cache-Control"] = "no-store"
    if incident.get("status") != "open" or not incident.get("vehicle_code"):
        raise HTTPException(status_code=409, detail="Incident ferme ou sans vehicule")
    remaining = list(database.orders.find({
        "vehicle_code": incident.get("vehicle_code"),
        "status": {"$in": ["loaded", "in_transit", "incident"]},
    }))
    remaining_ids = {order["_id"] for order in remaining}
    if payload.order_ids is None:
        payload.order_ids = sorted(remaining_ids)
    orders = list(database.orders.find({"_id": {"$in": payload.order_ids}}))
    if len(orders) != len(set(payload.order_ids)):
        raise HTTPException(status_code=404, detail="Colis de secours introuvable")
    if set(payload.order_ids) != remaining_ids:
        raise HTTPException(status_code=409, detail="Toutes les commandes ne sont pas bloquées")

    if not orders or len(payload.order_ids) != len(set(payload.order_ids)):
        raise HTTPException(status_code=409, detail="Secours vide ou commandes dupliquees")
    breakdown = incident.get("breakdown_location")
    if not _coordinates(breakdown) or breakdown.get("source") not in {"explicit", "gps", "simulation"}:
        return {"status": "blocked", "reason": "position_panne_manquante",
                "orders": payload.order_ids, "excluded_delivered": True}
    required_capacity = cargo_capacity(database, orders)
    vehicle = None
    for candidate in database.vehicles.find({
        "code": {"$ne": incident["vehicle_code"]},
        "status": {"$in": ["available", "assigned"]},
        "capacity": {"$gte": required_capacity},
        "driver_id": {"$exists": True, "$ne": incident.get("driver_id")},
        "rescue_id": {"$exists": False},
        "active_route_id": {"$exists": False},
    }).sort("code", 1):
        if candidate.get("zones") and any(order.get("zone") not in candidate["zones"] for order in orders):
            continue
        if database.users.find_one({"_id": candidate["driver_id"], "role": "chauffeur",
            "is_active": True, "rescue_id": {"$exists": False},
            "active_route_id": {"$exists": False}}) is None:
            continue
        if database.orders.find_one({"status": {"$in": ACTIVE_CARGO_STATUSES}, "$or": [
            {"vehicle_code": candidate["code"]}, {"driver_id": candidate["driver_id"]}]}):
            continue
        vehicle = candidate
        break
    if vehicle is None:
        return {
            "status": "blocked",
            "reason": "aucun_véhicule_et_chauffeur_compatible",
            "orders": payload.order_ids,
            "excluded_delivered": True,
        }

    depot = database.depots.find_one({"code": vehicle.get("depot_code")})
    origin = ((depot or {}).get("location") or {}).get("coordinates")
    if not isinstance(origin, (list, tuple)) or len(origin) != 2 or not _coordinates({"longitude": origin[0], "latitude": origin[1]}):
        return {"status": "blocked", "reason": "position_secours_manquante", "orders": payload.order_ids}
    try:
        recovery_route = road_service.route([list(origin), _coordinates(breakdown)])
    except RoutingUnavailable as error:
        return {"status": "blocked", "reason": "routage_secours_indisponible",
                "detail": str(error), "orders": payload.order_ids}
    recovery_distance = recovery_route["distance_meters"] / 1000
    recovery_minutes = recovery_route["duration_minutes"]
    transfer_minutes = 20 + recovery_minutes
    provenance = {"recovery_source": recovery_route["source"],
        "recovery_simulated": recovery_route["source"] != "osrm",
        "recovery_warning": recovery_route.get("warning"),
        "recovery_geometry": recovery_route["geometry"],
        "breakdown_position_source": breakdown["source"],
        "recovery_origin_source": "depot", "transfer_service_minutes": 20}

    rescue_id = f"rescue-{uuid4()}"
    rescue = {
        "_id": rescue_id,
        "incident_id": payload.incident_id,
        "order_ids": payload.order_ids,
        "vehicle_code": vehicle["code"],
        "driver_id": vehicle["driver_id"],
        "recovery_distance_km": round(recovery_distance, 2),
        "recovery_minutes": recovery_minutes,
        "transfer_minutes": transfer_minutes,
        **provenance,
        "excluded_delivered_order_ids": [],
        "status": "proposed",
        "created_at": datetime.now(timezone.utc),
        "created_by": responsable["_id"],
    }
    database.rescue_missions.insert_one(rescue)
    response.headers["Cache-Control"] = "no-store"
    return {
        "rescue_id": rescue_id,
        "status": "proposed",
        "vehicle_code": vehicle["code"],
        "driver_id": str(vehicle["driver_id"]),
        "recovery_distance_km": round(recovery_distance, 2),
        "recovery_minutes": recovery_minutes,
        "transfer_minutes": transfer_minutes,
        "orders": payload.order_ids,
        **provenance,
    }


@router.post(
    "/rescue/{rescue_id}/approve",
    dependencies=[Depends(check_write_request)],
)
def approve_rescue(
    rescue_id: str,
    request: Request,
    response: Response,
    responsable=Depends(require_responsable),
):
    database = request.app.state.database

    def approve_in_transaction(session):
        rescue = database.rescue_missions.find_one({"_id": rescue_id}, session=session)
        if rescue is None:
            raise HTTPException(status_code=404, detail="Secours introuvable")
        if rescue["status"] in {"approved", "transferred"}:
            return {"rescue_id": rescue_id, "status": rescue["status"]}
        if rescue["status"] != "proposed":
            raise HTTPException(status_code=409, detail="Secours non validable")
        incident, orders, selected = rescue_context(database, rescue, session)
        lock_resources(database, selected, session)
        if database.incidents.update_one({"_id": incident["_id"], "status": "open",
                "rescue_id": {"$exists": False}}, {"$set": {"rescue_id": rescue_id}}, session=session).modified_count != 1:
            raise HTTPException(status_code=409, detail="Incident deja pris en charge")
        database.users.update_one({"_id": rescue["driver_id"]},
            {"$set": {"rescue_id": rescue_id}}, session=session)
        vehicle = database.vehicles.update_one(
            {
                "code": rescue["vehicle_code"],
                "status": {"$in": ["available", "assigned"]},
                "rescue_id": {"$exists": False},
            },
            {
                "$set": {
                    "status": "assigned",
                    "rescue_id": rescue_id,
                    "updated_by": responsable["_id"],
                }
            },
            session=session,
        )
        if vehicle.modified_count != 1:
            raise HTTPException(status_code=409, detail="Véhicule de secours déjà pris")
        database.rescue_missions.update_one(
            {"_id": rescue_id, "status": "proposed"},
            {"$set": {"status": "approved", "approved_at": datetime.now(timezone.utc)},
             "$push": {"notifications": {"kind": "rescue_approved", "recipient_id": rescue["driver_id"],
                 "created_at": datetime.now(timezone.utc), "status": "pending"}}},
            session=session,
        )
        database.notifications.insert_one({"_id": f"{rescue_id}:approved", "user_id": rescue["driver_id"],
            "kind": "rescue_approved", "rescue_id": rescue_id,
            "message": "Secours approuve : rejoindre le vehicule en panne", "created_at": datetime.now(timezone.utc)}, session=session)
        _notify_affected(database, "rescue_approved", rescue_id, orders,
            "Secours approuve : ressources reservees pour la recuperation", session,
            incident_id=rescue["incident_id"], rescue_id=rescue_id)
        return {"rescue_id": rescue_id, "status": "approved"}

    with database.client.start_session() as session:
        result = session.with_transaction(approve_in_transaction, read_concern=ReadConcern("snapshot"), write_concern=WriteConcern("majority"))
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post(
    "/rescue/{rescue_id}/transfer",
    dependencies=[Depends(check_write_request)],
)
def confirm_rescue_transfer(
    rescue_id: str,
    request: Request,
    response: Response,
    responsable=Depends(require_responsable),
):
    database = request.app.state.database

    def transfer_in_transaction(session):
        rescue = database.rescue_missions.find_one({"_id": rescue_id}, session=session)
        if rescue is None:
            raise HTTPException(status_code=404, detail="Secours introuvable")
        if rescue["status"] == "transferred":
            return {"rescue_id": rescue_id, "status": "transferred"}
        if rescue["status"] != "approved":
            raise HTTPException(status_code=409, detail="Le secours doit être approuvé")

        incident, orders, selected = rescue_context(database, rescue, session)
        lock_resources(database, selected, session, rescue_id)
        if incident.get("rescue_id") != rescue_id:
            raise HTTPException(status_code=409, detail="Secours non proprietaire de cet incident")
        updated = database.orders.update_many(
            {"_id": {"$in": rescue["order_ids"]}, "vehicle_code": incident["vehicle_code"],
             "status": {"$in": ["loaded", "in_transit", "incident"]}},
            {
                "$set": {
                    "status": "in_transit",
                    "driver_id": rescue["driver_id"],
                    "vehicle_code": rescue["vehicle_code"],
                    "transferred_at": datetime.now(timezone.utc),
                    "route_status": "rescue",
                    "rescue_id": rescue_id,
                },
                "$unset": {"route_id": "", "incident_id": ""},
            },
            session=session,
        )
        if updated.modified_count != len(rescue["order_ids"]):
            raise HTTPException(status_code=409, detail="Le contenu du secours a changé")
        database.rescue_missions.update_one(
            {"_id": rescue_id, "status": "approved"},
            {"$set": {"status": "transferred", "transferred_at": datetime.now(timezone.utc)},
             "$push": {"notifications": {"kind": "rescue_transferred", "recipient_id": rescue["driver_id"],
                 "created_at": datetime.now(timezone.utc), "status": "pending"}}},
            session=session,
        )
        # Keep the rescue pair reserved until its final cargo is delivered.
        for order in orders:
            release_completed_resources(database, order, session)
        database.incidents.update_one(
            {"_id": rescue["incident_id"]},
            {"$set": {"status": "recovered", "recovered_at": datetime.now(timezone.utc)}},
            session=session,
        )
        database.notifications.insert_one({"_id": f"{rescue_id}:transferred", "user_id": rescue["driver_id"],
            "kind": "rescue_transferred", "rescue_id": rescue_id,
            "message": "Colis transferes : poursuivre les livraisons de secours", "created_at": datetime.now(timezone.utc)}, session=session)
        _notify_affected(database, "rescue_transferred", rescue_id, orders,
            "Transfert physique confirme : livraisons reprises par le secours", session,
            incident_id=rescue["incident_id"], rescue_id=rescue_id)
        return {"rescue_id": rescue_id, "status": "transferred"}

    with database.client.start_session() as session:
        result = session.with_transaction(transfer_in_transaction, read_concern=ReadConcern("snapshot"), write_concern=WriteConcern("majority"))
    response.headers["Cache-Control"] = "no-store"
    return result
