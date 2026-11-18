import hashlib
from datetime import datetime, timezone
from uuid import UUID
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from backend.auth import require_responsable
from backend.fleet import cargo_capacity, lock_resources, release_completed_resources
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)
from pymongo.errors import DuplicateKeyError

from backend.auth import check_write_request, current_user


router = APIRouter(prefix="/orders", tags=["Commandes"])

RESERVATION_STATUSES = {"pending_assignment", "stock_reserved"}


def order_identifier(client_id, request_id: UUID) -> str:
    """Build the idempotency key without allowing clients to collide."""
    return hashlib.sha256(
        f"{client_id}:{request_id}".encode("utf-8")
    ).hexdigest()


def order_fingerprint(payload: "OrderInput") -> str:
    return hashlib.sha256(
        payload.model_dump_json(exclude={"request_id"}).encode("utf-8")
    ).hexdigest()


class OrderInput(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    request_id: UUID
    product_code: str = Field(min_length=1, max_length=50)
    quantity: int = Field(strict=True, ge=1, le=1000)
    address: str = Field(min_length=5, max_length=300)
    city: str = Field(min_length=2, max_length=100)
    zone: str | None = Field(default=None, min_length=1, max_length=100)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    window_start: AwareDatetime
    window_end: AwareDatetime

    @model_validator(mode="after")
    def validate_window(self):
        if self.window_end <= self.window_start:
            raise ValueError(
                "La fin du créneau doit être après son début."
            )
        return self

    @model_validator(mode="after")
    def validate_location(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError(
                "La latitude et la longitude doivent être fournies ensemble."
            )
        return self


def require_client(user=Depends(current_user)):
    if user["role"] != "client":
        raise HTTPException(status_code=403, detail="Accès client requis")
    return user


def require_operator(user=Depends(current_user)):
    if user["role"] not in {"responsable", "chauffeur"}:
        raise HTTPException(status_code=403, detail="Accès opérateur requis")
    return user


@router.post(
    "",
    status_code=201,
    dependencies=[Depends(check_write_request)],
)
def create_order(
    payload: OrderInput,
    request: Request,
    response: Response,
    user=Depends(require_client),
):
    database = request.app.state.database
    response.headers["Cache-Control"] = "no-store"

    # Une même demande du même client produit le même identifiant.
    order_id = order_identifier(user["_id"], payload.request_id)

    content = payload.model_dump(exclude={"request_id"})
    content["window_start"] = payload.window_start.astimezone(timezone.utc)
    content["window_end"] = payload.window_end.astimezone(timezone.utc)

    fingerprint = order_fingerprint(payload)

    existing = database.orders.find_one({"_id": order_id})

    if existing:
        if existing["request_fingerprint"] != fingerprint:
            raise HTTPException(
                status_code=409,
                detail="Cet identifiant de demande a déjà été utilisé.",
            )
        response.status_code = 200
        return {"id": order_id, "status": existing["status"]}

    now = datetime.now(timezone.utc)

    if content["window_start"] <= now:
        raise HTTPException(
            status_code=422,
            detail="Le créneau doit commencer dans le futur.",
        )

    product = database.products.find_one(
        {"code": payload.product_code}
    )

    if product is None:
        raise HTTPException(status_code=404, detail="Produit introuvable")

    order = {
        "_id": order_id,
        "client_id": user["_id"],
        **content,
        "request_fingerprint": fingerprint,
        "status": "pending_assignment",
        "created_at": now,
    }

    try:
        database.orders.insert_one(order)
    except DuplicateKeyError:
        existing = database.orders.find_one({"_id": order_id})

        if (
            existing is None
            or existing["request_fingerprint"] != fingerprint
        ):
            raise HTTPException(
                status_code=409,
                detail="Conflit sur la demande de commande.",
            ) from None

        response.status_code = 200
        return {"id": order_id, "status": existing["status"]}

    return {"id": order_id, "status": order["status"]}


@router.get("/mine")
def list_my_orders(
    request: Request,
    response: Response,
    user=Depends(require_client),
):
    response.headers["Cache-Control"] = "no-store"

    orders = list(
        request.app.state.database.orders.find(
            {"client_id": user["_id"]},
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
                "created_at": 1,
                "cancelled_at": 1,
                "loaded_at": 1,
                "departed_at": 1,
                "delivered_at": 1,
            },
        )
        .sort([("created_at", -1), ("_id", -1)])
        .limit(50)
    )

    for order in orders:
        order["id"] = str(order.pop("_id"))

    return {"items": orders}


@router.post(
    "/{order_id}/cancel",
    dependencies=[Depends(check_write_request)],
)
def cancel_order(
    order_id: str,
    request: Request,
    response: Response,
    user=Depends(require_client),
):
    """Cancel before loading and release a reservation atomically."""
    database = request.app.state.database
    response.headers["Cache-Control"] = "no-store"

    def cancel_in_transaction(session):
        order = database.orders.find_one(
            {"_id": order_id, "client_id": user["_id"]},
            session=session,
        )
        if order is None:
            raise HTTPException(status_code=404, detail="Commande introuvable")

        if order["status"] == "cancelled":
            return {"id": order_id, "status": "cancelled"}

        if order["status"] not in RESERVATION_STATUSES:
            raise HTTPException(
                status_code=409,
                detail="La commande ne peut plus être annulée après chargement.",
            )

        if order["status"] == "stock_reserved":
            released = database.stocks.update_one(
                {
                    "depot_code": order.get("depot_code"),
                    "product_code": order["product_code"],
                    "reserved_quantity": {"$gte": order["quantity"]},
                },
                {"$inc": {"reserved_quantity": -order["quantity"]}},
                session=session,
            )
            if released.modified_count != 1:
                raise HTTPException(
                    status_code=409,
                    detail="La réservation de stock est incohérente.",
                )

        updated = database.orders.update_one(
            {
                "_id": order_id,
                "client_id": user["_id"],
                "status": {"$in": list(RESERVATION_STATUSES)},
            },
            {
                "$set": {
                    "status": "cancelled",
                    "cancelled_at": datetime.now(timezone.utc),
                }
            },
            session=session,
        )
        if updated.modified_count != 1:
            raise HTTPException(
                status_code=409,
                detail="La commande a changé. Actualise les données.",
            )
        release_completed_resources(database, order, session)
        return {"id": order_id, "status": "cancelled"}

    with database.client.start_session() as session:
        return session.with_transaction(
            cancel_in_transaction,
            read_concern=ReadConcern("snapshot"),
            write_concern=WriteConcern("majority"),
        )


@router.post(
    "/{order_id}/load",
    dependencies=[Depends(check_write_request)],
)
def load_order(
    order_id: str,
    request: Request,
    response: Response,
    operator=Depends(require_operator),
):
    database = request.app.state.database
    response.headers["Cache-Control"] = "no-store"

    def load_in_transaction(session):
        order = database.orders.find_one({"_id": order_id}, session=session)
        if order is None:
            raise HTTPException(status_code=404, detail="Commande introuvable")
        if operator["role"] == "chauffeur" and order.get("driver_id") != operator["_id"]:
            raise HTTPException(status_code=403, detail="Mission non attribuée")
        if order["status"] in {"loaded", "in_transit", "delivered"}:
            return {"id": order_id, "status": order["status"]}
        if order["status"] != "stock_reserved":
            raise HTTPException(
                status_code=409,
                detail="Seule une commande réservée peut être chargée.",
            )

        vehicle = database.vehicles.find_one({"code": order.get("vehicle_code"),
            "driver_id": order.get("driver_id"), "depot_code": order.get("depot_code")}, session=session)
        if vehicle is None or order.get("driver_id") is None:
            raise HTTPException(status_code=409, detail="Vehicule et chauffeur requis avant chargement")
        lock_resources(database, vehicle, session)
        if vehicle.get("zones") and order.get("zone") not in vehicle["zones"]:
            raise HTTPException(status_code=409, detail="Zone incompatible avec le vehicule")
        cargo = list(database.orders.find({"vehicle_code": vehicle["code"],
            "status": {"$in": ["loaded", "in_transit", "incident"]}}, session=session))
        if cargo_capacity(database, cargo + [order], session) > vehicle["capacity"]:
            raise HTTPException(status_code=409, detail="Capacite de chargement insuffisante")

        moved = database.stocks.update_one(
            {
                "depot_code": order.get("depot_code"),
                "product_code": order["product_code"],
                "physical_quantity": {"$gte": order["quantity"]},
                "reserved_quantity": {"$gte": order["quantity"]},
            },
            {
                "$inc": {
                    "physical_quantity": -order["quantity"],
                    "reserved_quantity": -order["quantity"],
                }
            },
            session=session,
        )
        if moved.modified_count != 1:
            raise HTTPException(
                status_code=409,
                detail="Stock insuffisant ou réservation incohérente.",
            )

        updated = database.orders.update_one(
            {"_id": order_id, "status": "stock_reserved"},
            {
                "$set": {
                    "status": "loaded",
                    "loaded_at": datetime.now(timezone.utc),
                    "updated_by": operator["_id"],
                }
            },
            session=session,
        )
        if updated.modified_count != 1:
            raise HTTPException(status_code=409, detail="La commande a changé.")
        return {"id": order_id, "status": "loaded"}

    with database.client.start_session() as session:
        return session.with_transaction(
            load_in_transaction,
            read_concern=ReadConcern("snapshot"),
            write_concern=WriteConcern("majority"),
        )


@router.post(
    "/{order_id}/depart",
    dependencies=[Depends(check_write_request)],
)
def depart_order(
    order_id: str,
    request: Request,
    response: Response,
    operator=Depends(require_operator),
):
    return _transition_order(
        request.app.state.database,
        order_id,
        "loaded",
        "in_transit",
        "departed_at",
        response,
        operator,
    )


@router.post(
    "/{order_id}/deliver",
    dependencies=[Depends(check_write_request)],
)
def deliver_order(
    order_id: str,
    request: Request,
    response: Response,
    operator=Depends(require_operator),
):
    return _transition_order(
        request.app.state.database,
        order_id,
        "in_transit",
        "delivered",
        "delivered_at",
        response,
        operator,
    )


def _transition_order(
    database,
    order_id: str,
    expected_status: str,
    next_status: str,
    timestamp_field: str,
    response: Response,
    operator,
):
    response.headers["Cache-Control"] = "no-store"

    def transition(session):
        order = database.orders.find_one({"_id": order_id}, session=session)
        if order is None:
            raise HTTPException(status_code=404, detail="Commande introuvable")
        if operator["role"] == "chauffeur" and order.get("driver_id") != operator["_id"]:
            raise HTTPException(status_code=403, detail="Mission non attribuée")
        if order["status"] == next_status:
            return {"id": order_id, "status": next_status}
        if order["status"] in {"in_transit", "delivered"} and next_status == "loaded":
            return {"id": order_id, "status": order["status"]}
        if order["status"] != expected_status:
            raise HTTPException(
                status_code=409,
                detail=f"Transition interdite depuis le statut {order['status']}.",
            )

        vehicle = database.vehicles.find_one({"code": order.get("vehicle_code"),
            "driver_id": order.get("driver_id")}, session=session)
        if vehicle is None or order.get("driver_id") is None:
            raise HTTPException(status_code=409, detail="Ressources de mission introuvables")
        lock_resources(database, vehicle, session, rescue_id=order.get("rescue_id"))

        updated = database.orders.update_one(
            {"_id": order_id, "status": expected_status},
            {
                "$set": {
                    "status": next_status,
                    timestamp_field: datetime.now(timezone.utc),
                    "updated_by": operator["_id"],
                }
            },
            session=session,
        )
        if updated.modified_count != 1:
            raise HTTPException(status_code=409, detail="La commande a changé.")
        if next_status == "delivered":
            release_completed_resources(database, order, session)
        return {"id": order_id, "status": next_status}

    with database.client.start_session() as session:
        return session.with_transaction(
            transition,
            read_concern=ReadConcern("snapshot"),
            write_concern=WriteConcern("majority"),
        )

@router.post(
    "/{order_id}/assign",
    dependencies=[Depends(check_write_request)],
)
def assign_order(
    order_id: str,
    request: Request,
    response: Response,
    responsable=Depends(require_responsable),
):
    database = request.app.state.database
    response.headers["Cache-Control"] = "no-store"

    def reserve_in_transaction(session):
        order = database.orders.find_one(
            {"_id": order_id},
            session=session,
        )

        if order is None:
            raise HTTPException(
                status_code=404,
                detail="Commande introuvable",
            )

        # Répéter l’appel ne réserve pas une deuxième fois.
        if order["status"] == "stock_reserved":
            return {
                "id": order_id,
                "status": order["status"],
                "depot_code": order["depot_code"],
            }

        if order["status"] != "pending_assignment":
            raise HTTPException(
                status_code=409,
                detail="Cette commande ne peut pas être affectée.",
            )

        if order["window_end"] <= datetime.now(timezone.utc):
            raise HTTPException(
                status_code=409,
                detail="Le créneau est expiré. Une nouvelle commande est requise.",
            )

        product = database.products.find_one(
            {"code": order["product_code"]},
            session=session,
        )

        if product is None:
            raise HTTPException(
                status_code=409,
                detail="Le produit de la commande est introuvable.",
            )

        required_capacity = (
            order["quantity"] * product["capacity_units"]
        )

        depots = list(
            database.depots.find(
                {"active": True},
                session=session,
            )
        )

        destination_city = order["city"].strip().casefold()

        depots.sort(
            key=lambda depot: (
                depot["city"].strip().casefold() != destination_city,
                depot["code"],
            )
        )

        selected_depot = None

        for depot in depots:
            vehicle = database.vehicles.find_one(
                {
                    "depot_code": depot["code"],
                    "status": {"$in": ["available", "assigned"]},
                    "active_route_id": {"$exists": False},
                    "rescue_id": {"$exists": False},
                    "capacity": {"$gte": required_capacity},
                },
                session=session,
            )

            if vehicle is None:
                continue

            stock_result = database.stocks.update_one(
                {
                    "depot_code": depot["code"],
                    "product_code": order["product_code"],
                    "$expr": {
                        "$gte": [
                            {
                                "$subtract": [
                                    "$physical_quantity",
                                    "$reserved_quantity",
                                ]
                            },
                            order["quantity"],
                        ]
                    },
                },
                {"$inc": {"reserved_quantity": order["quantity"]}},
                session=session,
            )

            if stock_result.modified_count == 1:
                selected_depot = depot["code"]
                break

        if selected_depot is None:
            raise HTTPException(
                status_code=409,
                detail="Aucun dépôt ne dispose du stock et de la capacité requis.",
            )

        update_result = database.orders.update_one(
            {
                "_id": order_id,
                "status": "pending_assignment",
            },
            {
                "$set": {
                    "status": "stock_reserved",
                    "depot_code": selected_depot,
                    "assigned_at": datetime.now(timezone.utc),
                    "assigned_by": responsable["_id"],
                }
            },
            session=session,
        )

        if update_result.modified_count != 1:
            raise HTTPException(
                status_code=409,
                detail="La commande a changé. Actualise les données.",
            )

        return {
            "id": order_id,
            "status": "stock_reserved",
            "depot_code": selected_depot,
        }

    with database.client.start_session() as session:
        return session.with_transaction(
            reserve_in_transaction,
            read_concern=ReadConcern("snapshot"),
            write_concern=WriteConcern("majority"),
        )
