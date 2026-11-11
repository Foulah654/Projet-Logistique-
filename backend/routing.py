import math
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from ortools.constraint_solver import pywrapcp, routing_enums_pb2
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from backend.auth import check_write_request, require_responsable
from backend.prediction import TravelInput, estimate_duration

router = APIRouter(prefix="/routes", tags=["Tournees"])
MATRIX_VERSION = "demo-haversine-v1"
AVERAGE_SPEED_KMH = 35
SERVICE_MINUTES = 10


class RoutePlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vehicle_code: str | None = Field(default=None, min_length=2, max_length=50)
    vehicle_codes: list[str] | None = Field(default=None, min_length=1, max_length=20)
    order_ids: list[str] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def require_vehicles(self):
        if not self.vehicle_code and not self.vehicle_codes:
            raise ValueError("Au moins un vehicule est requis")
        if self.vehicle_code and self.vehicle_codes:
            raise ValueError("Utiliser vehicle_code ou vehicle_codes, pas les deux")
        return self

    @property
    def selected_vehicle_codes(self) -> list[str]:
        return self.vehicle_codes or [self.vehicle_code]


def haversine_km(first: tuple[float, float], second: tuple[float, float]) -> float:
    lon1, lat1 = first
    lon2, lat2 = second
    radius = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    value = math.sin(delta_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(value))


def build_matrix(locations: list[tuple[float, float]]) -> tuple[list[list[int]], list[list[int]]]:
    distances, durations = [], []
    for origin in locations:
        distance_row, duration_row = [], []
        for destination in locations:
            km = haversine_km(origin, destination)
            distance_row.append(round(km * 1000))
            duration_row.append(round(km / AVERAGE_SPEED_KMH * 60))
        distances.append(distance_row)
        durations.append(duration_row)
    return distances, durations


def solve_order(order_ids: list[str], distances: list[list[int]], durations: list[list[int]], time_windows: list[tuple[int, int]]) -> tuple[list[int], dict[int, int]]:
    """Solve one depot tour; windows constrain service completion."""
    manager = pywrapcp.RoutingIndexManager(len(distances), 1, 0)
    routing = pywrapcp.RoutingModel(manager)

    def distance_callback(from_index, to_index):
        return distances[manager.IndexToNode(from_index)][manager.IndexToNode(to_index)]

    distance_index = routing.RegisterTransitCallback(distance_callback)
    routing.SetArcCostEvaluatorOfAllVehicles(distance_index)

    def time_callback(from_index, to_index):
        from_node = manager.IndexToNode(from_index)
        to_node = manager.IndexToNode(to_index)
        service = SERVICE_MINUTES if to_node else 0
        return durations[from_node][to_node] + service

    time_index = routing.RegisterTransitCallback(time_callback)
    horizon = max(window[1] for window in time_windows) + max(max(row) for row in durations) + SERVICE_MINUTES
    routing.AddDimension(time_index, horizon, horizon, True, "Time")
    time_dimension = routing.GetDimensionOrDie("Time")
    for node, (start, end) in enumerate(time_windows):
        time_dimension.CumulVar(manager.NodeToIndex(node)).SetRange(start, end)
        routing.AddVariableMinimizedByFinalizer(time_dimension.CumulVar(manager.NodeToIndex(node)))
    routing.AddVariableMinimizedByFinalizer(time_dimension.CumulVar(routing.Start(0)))
    routing.AddVariableMinimizedByFinalizer(time_dimension.CumulVar(routing.End(0)))
    time_dimension.SetGlobalSpanCostCoefficient(1)

    parameters = pywrapcp.DefaultRoutingSearchParameters()
    parameters.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    parameters.time_limit.FromSeconds(2)
    solution = routing.SolveWithParameters(parameters)
    if solution is None:
        raise HTTPException(status_code=409, detail="Aucune tournee realisable")

    sequence, arrivals = [], {}
    index = routing.Start(0)
    while not routing.IsEnd(index):
        node = manager.IndexToNode(index)
        if node:
            sequence.append(node - 1)
            arrivals[node - 1] = solution.Value(time_dimension.CumulVar(index))
        index = solution.Value(routing.NextVar(index))
    return sequence, arrivals


def _relative_windows(orders: list[dict]) -> tuple[datetime, list[tuple[int, int]]]:
    planning_start = min(order["window_start"] for order in orders)
    windows = [(0, max(1, round((order["window_end"] - planning_start).total_seconds() / 60))) for order in orders]
    depot_end = max(window[1] for window in windows) + 240
    return planning_start, [(0, depot_end), *windows]


def _make_route(database, vehicle: dict, orders: list[dict], plan_id: str, responsable_id):
    depot = database.depots.find_one({"code": vehicle["depot_code"]})
    if depot is None:
        raise HTTPException(status_code=422, detail="Depot du vehicule introuvable")
    depot_coordinates = tuple(depot["location"]["coordinates"])
    locations = [depot_coordinates] + [(order["longitude"], order["latitude"]) for order in orders]
    distances, durations = build_matrix(locations)
    planning_start, time_windows = _relative_windows(orders)
    sequence, arrivals = solve_order([order["_id"] for order in orders], distances, durations, time_windows)
    ordered = [orders[index] for index in sequence]
    stops, previous_index = [], 0
    for order in ordered:
        order_index = orders.index(order) + 1
        prediction = estimate_duration(TravelInput(origin_city=depot["city"], destination_city=order["city"], departure_hour=8, distance_km=max(distances[previous_index][order_index] / 1000, 0.1)))
        stops.append({
            "order_id": order["_id"],
            "sequence": len(stops) + 1,
            "service_completion_minutes_from_plan_start": arrivals[order_index - 1],
            "planning_start": planning_start,
            "window_start": order["window_start"],
            "window_end": order["window_end"],
            "time_window_enforced": True,
            "time_window_reference": "service_completion",
            "latitude": order["latitude"],
            "longitude": order["longitude"],
            "service_minutes": SERVICE_MINUTES,
            "predicted_p90_minutes": prediction["p90_minutes"],
            "prediction_source": prediction["source"],
        })
        previous_index = order_index
    route_id = f"route-{uuid4()}"
    route = {
        "_id": route_id,
        "plan_id": plan_id,
        "vehicle_code": vehicle["code"],
        "depot_code": vehicle["depot_code"],
        "order_ids": [order["_id"] for order in ordered],
        "stops": stops,
        "distance_meters": sum(distances[a][b] for a, b in zip([0] + [orders.index(order) + 1 for order in ordered], [orders.index(order) + 1 for order in ordered] + [0])),
        "matrix_version": MATRIX_VERSION,
        "matrix_provenance": "simulation geodesique locale; pas une duree OSRM observee",
        "solver": "OR-Tools PATH_CHEAPEST_ARC avec dimension Time",
        "status": "proposed",
        "created_at": datetime.now(timezone.utc),
        "created_by": responsable_id,
    }
    database.routes.insert_one(route)
    return route


@router.post("/plan", dependencies=[Depends(check_write_request)])
def propose_route(payload: RoutePlanInput, request: Request, response: Response, responsable=Depends(require_responsable)):
    database = request.app.state.database
    vehicles = list(database.vehicles.find({"code": {"$in": payload.selected_vehicle_codes}}))
    by_code = {vehicle["code"]: vehicle for vehicle in vehicles}
    unserved = []
    for code in payload.selected_vehicle_codes:
        vehicle = by_code.get(code)
        if vehicle is None:
            unserved.append({"vehicle_code": code, "reason": "vehicule_introuvable"})
        elif vehicle["status"] not in {"available", "assigned"}:
            unserved.append({"vehicle_code": code, "reason": "vehicule_indisponible"})
    orders = list(database.orders.find({"_id": {"$in": payload.order_ids}}))
    by_id = {order["_id"]: order for order in orders}
    eligible = []
    for order_id in payload.order_ids:
        order = by_id.get(order_id)
        if order is None:
            unserved.append({"id": order_id, "reason": "commande_introuvable"})
        elif order["status"] != "stock_reserved":
            unserved.append({"id": order_id, "reason": "statut_non_planifiable"})
        elif "latitude" not in order or "longitude" not in order:
            unserved.append({"id": order_id, "reason": "coordonnees_manquantes"})
        elif "route_id" in order:
            unserved.append({"id": order_id, "reason": "deja_affectee"})
        else:
            eligible.append(order)

    assignments = {code: [] for code in payload.selected_vehicle_codes if code in by_code and by_code[code]["status"] in {"available", "assigned"}}
    for order in eligible:
        compatible = [code for code in assignments if by_code[code]["depot_code"] == order.get("depot_code") and (not by_code[code].get("zones") or not order.get("zone") or order["zone"] in by_code[code]["zones"])]
        compatible.sort(key=lambda code: sum(item["quantity"] for item in assignments[code]))
        selected = next((code for code in compatible if sum(item["quantity"] for item in assignments[code]) + order["quantity"] <= by_code[code]["capacity"]), None)
        if selected is None:
            unserved.append({"id": order["_id"], "reason": "capacite_ou_zone_incompatible"})
        else:
            assignments[selected].append(order)

    plan_id = f"plan-{uuid4()}"
    routes, stops = [], []
    for code, assigned in assignments.items():
        if not assigned:
            continue
        try:
            route = _make_route(database, by_code[code], assigned, plan_id, responsable["_id"])
        except HTTPException:
            unserved.extend({"id": order["_id"], "reason": "creneaux_non_realisables"} for order in assigned)
            continue
        routes.append(route)
        stops.extend(route["stops"])
    response.headers["Cache-Control"] = "no-store"
    return {"status": "proposed", "plan_id": plan_id if routes else None, "route_id": routes[0]["_id"] if len(routes) == 1 else None, "route_ids": [route["_id"] for route in routes], "stops": stops, "unserved": unserved}


@router.post("/{route_id}/publish", dependencies=[Depends(check_write_request)])
def publish_route(route_id: str, request: Request, response: Response, responsable=Depends(require_responsable)):
    database = request.app.state.database

    def publish_in_transaction(session):
        routes = list(database.routes.find({"$or": [{"_id": route_id}, {"plan_id": route_id}]}, session=session))
        if not routes:
            raise HTTPException(status_code=404, detail="Tournee introuvable")
        if all(route["status"] == "published" for route in routes):
            return {"route_id": route_id, "route_ids": [route["_id"] for route in routes], "status": "published"}
        if any(route["status"] != "proposed" for route in routes):
            raise HTTPException(status_code=409, detail="Tournee non publiable")
        all_order_ids = [order_id for route in routes for order_id in route["order_ids"]]
        updated = database.orders.update_many({"_id": {"$in": all_order_ids}, "status": "stock_reserved", "route_id": {"$exists": False}}, {"$set": {"route_status": "published"}}, session=session)
        if updated.modified_count != len(all_order_ids):
            raise HTTPException(status_code=409, detail="La tournee est perimee")
        for route in routes:
            database.orders.update_many({"_id": {"$in": route["order_ids"]}, "route_status": "published"}, {"$set": {"route_id": route["_id"]}}, session=session)
        database.routes.update_many({"_id": {"$in": [route["_id"] for route in routes]}, "status": "proposed"}, {"$set": {"status": "published", "published_at": datetime.now(timezone.utc), "published_by": responsable["_id"]}}, session=session)
        return {"route_id": route_id, "route_ids": [route["_id"] for route in routes], "status": "published"}

    with database.client.start_session() as session:
        result = session.with_transaction(publish_in_transaction, read_concern=ReadConcern("snapshot"), write_concern=WriteConcern("majority"))
    response.headers["Cache-Control"] = "no-store"
    return result
