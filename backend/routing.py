import math
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from ortools.constraint_solver import pywrapcp, routing_enums_pb2
from pydantic import BaseModel, ConfigDict, Field
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from backend.auth import check_write_request, require_responsable
from backend.prediction import TravelInput, estimate_duration


router = APIRouter(prefix="/routes", tags=["Tournées"])
MATRIX_VERSION = "demo-haversine-v1"
AVERAGE_SPEED_KMH = 35
SERVICE_MINUTES = 10


class RoutePlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vehicle_code: str = Field(min_length=2, max_length=50)
    order_ids: list[str] = Field(min_length=1, max_length=50)


def haversine_km(first: tuple[float, float], second: tuple[float, float]) -> float:
    lon1, lat1 = first
    lon2, lat2 = second
    radius = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    value = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    )
    return 2 * radius * math.asin(math.sqrt(value))


def build_matrix(locations: list[tuple[float, float]]) -> tuple[list[list[int]], list[list[int]]]:
    distances = []
    durations = []
    for origin in locations:
        distance_row = []
        duration_row = []
        for destination in locations:
            km = haversine_km(origin, destination)
            distance_row.append(round(km * 1000))
            duration_row.append(round(km / AVERAGE_SPEED_KMH * 60))
        distances.append(distance_row)
        durations.append(duration_row)
    return distances, durations


def solve_order(
    order_ids: list[str],
    distances: list[list[int]],
    durations: list[list[int]],
    time_windows: list[tuple[int, int]],
) -> tuple[list[int], dict[int, int]]:
    """Solve a depot tour with hard time windows and service time.

    Node zero is the depot. Durations include travel only; the transit callback
    adds service time at customer nodes. Waiting is represented by the Time
    dimension slack, so an early vehicle can wait until a window opens.
    """
    manager = pywrapcp.RoutingIndexManager(len(distances), 1, 0)
    routing = pywrapcp.RoutingModel(manager)

    def distance_callback(from_index, to_index):
        return distances[manager.IndexToNode(from_index)][manager.IndexToNode(to_index)]

    callback_index = routing.RegisterTransitCallback(distance_callback)
    routing.SetArcCostEvaluatorOfAllVehicles(callback_index)

    def time_callback(from_index, to_index):
        from_node = manager.IndexToNode(from_index)
        to_node = manager.IndexToNode(to_index)
        service = SERVICE_MINUTES if from_node else 0
        return durations[from_node][to_node] + service

    time_callback_index = routing.RegisterTransitCallback(time_callback)
    horizon = max(window[1] for window in time_windows) + max(
        max(row) for row in durations
    ) + SERVICE_MINUTES
    routing.AddDimension(
        time_callback_index,
        horizon,
        horizon,
        False,
        "Time",
    )
    time_dimension = routing.GetDimensionOrDie("Time")
    for node, (start, end) in enumerate(time_windows):
        index = manager.NodeToIndex(node)
        time_dimension.CumulVar(index).SetRange(start, end)
    time_dimension.CumulVar(routing.Start(0)).SetRange(0, horizon)
    time_dimension.CumulVar(routing.End(0)).SetRange(0, horizon)
    time_dimension.SetGlobalSpanCostCoefficient(1)
    parameters = pywrapcp.DefaultRoutingSearchParameters()
    parameters.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    parameters.time_limit.FromSeconds(2)
    solution = routing.SolveWithParameters(parameters)
    if solution is None:
        raise HTTPException(status_code=409, detail="Aucune tournée réalisable")

    index = routing.Start(0)
    sequence = []
    while not routing.IsEnd(index):
        node = manager.IndexToNode(index)
        if node:
            sequence.append(node - 1)
        index = solution.Value(routing.NextVar(index))
    arrival_minutes = {}
    index = routing.Start(0)
    while not routing.IsEnd(index):
        node = manager.IndexToNode(index)
        if node:
            arrival_minutes[node - 1] = solution.Value(
                time_dimension.CumulVar(index)
            )
        index = solution.Value(routing.NextVar(index))
    return sequence, arrival_minutes


@router.post(
    "/plan",
    dependencies=[Depends(check_write_request)],
)
def propose_route(
    payload: RoutePlanInput,
    request: Request,
    response: Response,
    responsable=Depends(require_responsable),
):
    database = request.app.state.database
    vehicle = database.vehicles.find_one({"code": payload.vehicle_code})
    if vehicle is None:
        raise HTTPException(status_code=404, detail="Véhicule introuvable")
    if vehicle["status"] not in {"available", "assigned"}:
        raise HTTPException(status_code=409, detail="Véhicule indisponible")

    orders = list(database.orders.find({"_id": {"$in": payload.order_ids}}))
    by_id = {order["_id"]: order for order in orders}
    unserved = []
    eligible = []
    for order_id in payload.order_ids:
        order = by_id.get(order_id)
        if order is None:
            unserved.append({"id": order_id, "reason": "commande_introuvable"})
        elif order["status"] != "stock_reserved":
            unserved.append({"id": order_id, "reason": "statut_non_planifiable"})
        elif order.get("depot_code") != vehicle["depot_code"]:
            unserved.append({"id": order_id, "reason": "dépôt_incompatible"})
        elif "latitude" not in order or "longitude" not in order:
            unserved.append({"id": order_id, "reason": "coordonnées_manquantes"})
        elif "route_id" in order:
            unserved.append({"id": order_id, "reason": "déjà_affectée"})
        else:
            eligible.append(order)

    if not eligible:
        response.headers["Cache-Control"] = "no-store"
        return {"status": "proposed", "route_id": None, "stops": [], "unserved": unserved}

    total_capacity = sum(order["quantity"] for order in eligible)
    if total_capacity > vehicle["capacity"]:
        unserved.extend(
            {"id": order["_id"], "reason": "capacité_véhicule"} for order in eligible
        )
        eligible = []
    if not eligible:
        return {"status": "proposed", "route_id": None, "stops": [], "unserved": unserved}

    depot = database.depots.find_one({"code": vehicle["depot_code"]})
    depot_coordinates = tuple(depot["location"]["coordinates"])
    locations = [depot_coordinates] + [
        (order["longitude"], order["latitude"]) for order in eligible
    ]
    distances, durations = build_matrix(locations)
    planning_start = min(order["window_start"] for order in eligible)
    time_windows = [(0, max(1, round((order["window_end"] - planning_start).total_seconds() / 60))) for order in eligible]
    time_windows.insert(0, (0, max(window[1] for window in time_windows) + 240))
    sequence, arrival_minutes = solve_order(
        [order["_id"] for order in eligible],
        distances,
        durations,
        time_windows,
    )
    ordered = [eligible[index] for index in sequence]
    stops = []
    previous_index = 0
    for order in ordered:
        order_index = eligible.index(order) + 1
        prediction = estimate_duration(
            TravelInput(
                origin_city=depot["city"],
                destination_city=order["city"],
                departure_hour=8,
                distance_km=max(distances[previous_index][order_index] / 1000, 0.1),
            )
        )
        stops.append(
            {
                "order_id": order["_id"],
                "sequence": len(stops) + 1,
                "eta_minutes_from_plan_start": arrival_minutes[order_index - 1],
                "planning_start": planning_start,
                "window_start": order["window_start"],
                "window_end": order["window_end"],
                "time_window_enforced": True,
                "latitude": order["latitude"],
                "longitude": order["longitude"],
                "service_minutes": SERVICE_MINUTES,
                "predicted_p90_minutes": prediction["p90_minutes"],
                "prediction_source": prediction["source"],
            }
        )
        previous_index = order_index

    route_id = f"route-{uuid4()}"
    route = {
        "_id": route_id,
        "vehicle_code": vehicle["code"],
        "depot_code": vehicle["depot_code"],
        "order_ids": [order["_id"] for order in ordered],
        "stops": stops,
        "distance_meters": sum(
            distances[a][b]
            for a, b in zip([0] + [eligible.index(order) + 1 for order in ordered], [eligible.index(order) + 1 for order in ordered] + [0])
        ),
        "matrix_version": MATRIX_VERSION,
        "matrix_provenance": "simulation géodésique locale; pas une durée OSRM observée",
        "solver": "OR-Tools PATH_CHEAPEST_ARC",
        "status": "proposed",
        "created_at": datetime.now(timezone.utc),
        "created_by": responsable["_id"],
    }
    database.routes.insert_one(route)
    response.headers["Cache-Control"] = "no-store"
    return {"status": "proposed", "route_id": route_id, "stops": stops, "unserved": unserved}


@router.post(
    "/{route_id}/publish",
    dependencies=[Depends(check_write_request)],
)
def publish_route(
    route_id: str,
    request: Request,
    response: Response,
    responsable=Depends(require_responsable),
):
    database = request.app.state.database

    def publish_in_transaction(session):
        route = database.routes.find_one({"_id": route_id}, session=session)
        if route is None:
            raise HTTPException(status_code=404, detail="Tournée introuvable")
        if route["status"] == "published":
            return {"route_id": route_id, "status": "published"}
        if route["status"] != "proposed":
            raise HTTPException(status_code=409, detail="Tournée non publiable")

        updated = database.orders.update_many(
            {
                "_id": {"$in": route["order_ids"]},
                "status": "stock_reserved",
                "route_id": {"$exists": False},
            },
            {"$set": {"route_id": route_id, "route_status": "published"}},
            session=session,
        )
        if updated.modified_count != len(route["order_ids"]):
            raise HTTPException(status_code=409, detail="La tournée est périmée")
        database.routes.update_one(
            {"_id": route_id, "status": "proposed"},
            {"$set": {"status": "published", "published_at": datetime.now(timezone.utc), "published_by": responsable["_id"]}},
            session=session,
        )
        return {"route_id": route_id, "status": "published"}

    with database.client.start_session() as session:
        result = session.with_transaction(
            publish_in_transaction,
            read_concern=ReadConcern("snapshot"),
            write_concern=WriteConcern("majority"),
        )
    response.headers["Cache-Control"] = "no-store"
    return result
