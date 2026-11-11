import math
from datetime import datetime, timezone
from uuid import uuid4

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr
from pymongo.errors import DuplicateKeyError

from backend.auth import (
    check_write_request,
    require_chauffeur,
    require_responsable,
)
from backend.security import hash_password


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
    driver = database.users.find_one(
        {"_id": driver_id, "role": "chauffeur", "is_active": True},
        {"_id": 1},
    )
    if driver is None:
        raise HTTPException(status_code=404, detail="Chauffeur introuvable")

    updated = database.vehicles.update_one(
        {"code": vehicle_code, "status": {"$in": ["available", "assigned"]}},
        {"$set": {"driver_id": driver_id, "status": "assigned", "updated_by": responsable["_id"]}},
    )
    if updated.modified_count != 1:
        raise HTTPException(status_code=409, detail="Véhicule indisponible ou introuvable")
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
                "capacity": {"$gte": order["quantity"]},
            },
            session=session,
        )
        if vehicle is None:
            raise HTTPException(
                status_code=409,
                detail="Aucun véhicule compatible n'est attribué à ce chauffeur.",
            )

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
        result = session.with_transaction(assign_in_transaction)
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
            return {"id": order_id, "status": "incident"}
        if order["status"] not in {"loaded", "in_transit"}:
            raise HTTPException(status_code=409, detail="Incident impossible dans ce statut")

        incident_id = f"incident-{order_id}"
        database.incidents.update_one(
            {"_id": incident_id},
            {
                "$setOnInsert": {
                    "order_id": order_id,
                    "vehicle_code": order.get("vehicle_code"),
                    "driver_id": chauffeur["_id"],
                    "kind": payload.kind,
                    "description": payload.description,
                    "breakdown_location": {
                        "latitude": payload.latitude if payload.latitude is not None else order.get("latitude"),
                        "longitude": payload.longitude if payload.longitude is not None else order.get("longitude"),
                    },
                    "status": "open",
                    "created_at": datetime.now(timezone.utc),
                }
            },
            upsert=True,
            session=session,
        )
        if order.get("vehicle_code"):
            database.vehicles.update_one(
                {"code": order["vehicle_code"], "driver_id": chauffeur["_id"]},
                {"$set": {"status": "unavailable", "unavailable_reason": "incident"}},
                session=session,
            )
        database.orders.update_one(
            {"_id": order_id, "status": {"$in": ["loaded", "in_transit"]}},
            {"$set": {"status": "incident", "incident_id": incident_id}},
            session=session,
        )
        return {"id": order_id, "status": "incident", "incident_id": incident_id}

    with database.client.start_session() as session:
        result = session.with_transaction(incident_in_transaction)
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

    required_capacity = sum(order["quantity"] for order in orders)
    vehicle = database.vehicles.find_one(
        {
            "status": {"$in": ["available", "assigned"]},
            "capacity": {"$gte": required_capacity},
            "driver_id": {"$exists": True},
            "rescue_id": {"$exists": False},
        }
    )
    if vehicle is None:
        return {
            "status": "blocked",
            "reason": "aucun_véhicule_et_chauffeur_compatible",
            "orders": payload.order_ids,
            "excluded_delivered": True,
        }

    breakdown = incident.get("breakdown_location") or {}
    depot = database.depots.find_one({"code": vehicle.get("depot_code")})
    origin = tuple((depot or {}).get("location", {}).get("coordinates", [0, 0]))
    destination = (breakdown.get("longitude"), breakdown.get("latitude"))
    recovery_distance = 0.0
    if destination[0] is not None and destination[1] is not None:
        lon1, lat1 = origin
        lon2, lat2 = destination
        delta_lat = math.radians(lat2 - lat1)
        delta_lon = math.radians(lon2 - lon1)
        haversine = math.sin(delta_lat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(delta_lon / 2) ** 2
        recovery_distance = 6371 * 2 * math.asin(math.sqrt(haversine))
    recovery_minutes = round(recovery_distance / 35 * 60)
    transfer_minutes = 20 + recovery_minutes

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
            {"$set": {"status": "approved", "approved_at": datetime.now(timezone.utc)}},
            session=session,
        )
        return {"rescue_id": rescue_id, "status": "approved"}

    with database.client.start_session() as session:
        result = session.with_transaction(approve_in_transaction)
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

        updated = database.orders.update_many(
            {"_id": {"$in": rescue["order_ids"]}, "status": {"$in": ["loaded", "in_transit", "incident"]}},
            {
                "$set": {
                    "status": "in_transit",
                    "driver_id": rescue["driver_id"],
                    "vehicle_code": rescue["vehicle_code"],
                    "transferred_at": datetime.now(timezone.utc),
                    "route_status": "rescue",
                }
            },
            session=session,
        )
        if updated.modified_count != len(rescue["order_ids"]):
            raise HTTPException(status_code=409, detail="Le contenu du secours a changé")
        database.rescue_missions.update_one(
            {"_id": rescue_id, "status": "approved"},
            {"$set": {"status": "transferred", "transferred_at": datetime.now(timezone.utc)}},
            session=session,
        )
        database.incidents.update_one(
            {"_id": rescue["incident_id"]},
            {"$set": {"status": "recovered", "recovered_at": datetime.now(timezone.utc)}},
            session=session,
        )
        return {"rescue_id": rescue_id, "status": "transferred"}

    with database.client.start_session() as session:
        result = session.with_transaction(transfer_in_transaction)
    response.headers["Cache-Control"] = "no-store"
    return result
