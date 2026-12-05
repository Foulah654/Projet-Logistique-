import math
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from ortools.constraint_solver import pywrapcp, routing_enums_pb2
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from backend.auth import check_write_request, require_responsable, require_chauffeur
from backend.prediction import TravelInput, estimate_duration
from backend.road import road_service, RoutingUnavailable
from backend.fleet import cargo_capacity

router = APIRouter(prefix="/routes", tags=["Tournees"])
MATRIX_VERSION = "demo-haversine-v1"
AVERAGE_SPEED_KMH = 35
SERVICE_MINUTES = 10


class RoutePlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vehicle_code: str | None = Field(default=None, min_length=2, max_length=50)
    vehicle_codes: list[str] | None = Field(default=None, min_length=1, max_length=20)
    order_ids: list[str] = Field(min_length=1, max_length=200)
    duration_policy: str = Field(default="road", pattern="^(road|median|p90)$")

    @model_validator(mode="after")
    def require_vehicles(self):
        if len(set(self.order_ids)) != len(self.order_ids):
            raise ValueError("Commandes dupliquees")
        if not self.vehicle_code and not self.vehicle_codes:
            raise ValueError("Au moins un vehicule est requis")
        if self.vehicle_code and self.vehicle_codes:
            raise ValueError("Utiliser vehicle_code ou vehicle_codes, pas les deux")
        if self.vehicle_codes and len(set(self.vehicle_codes)) != len(self.vehicle_codes):
            raise ValueError("Vehicules dupliques")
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


def solve_order(order_ids: list[str], distances: list[list[int]], durations: list[list[int]], time_windows: list[tuple[int, int]], end_node=None) -> tuple[list[int], dict[int, int]]:
    """Solve one depot tour; windows constrain service completion."""
    manager = pywrapcp.RoutingIndexManager(len(distances), 1, [0], [end_node]) if end_node is not None else pywrapcp.RoutingIndexManager(len(distances), 1, 0)
    routing = pywrapcp.RoutingModel(manager)

    def distance_callback(from_index, to_index):
        return distances[manager.IndexToNode(from_index)][manager.IndexToNode(to_index)]

    distance_index = routing.RegisterTransitCallback(distance_callback)
    routing.SetArcCostEvaluatorOfAllVehicles(distance_index)

    def time_callback(from_index, to_index):
        from_node = manager.IndexToNode(from_index)
        to_node = manager.IndexToNode(to_index)
        service = SERVICE_MINUTES if to_node and to_node != end_node else 0
        return durations[from_node][to_node] + service

    time_index = routing.RegisterTransitCallback(time_callback)
    horizon = max(window[1] for window in time_windows) + max(max(row) for row in durations) + SERVICE_MINUTES
    routing.AddDimension(time_index, horizon, horizon, True, "Time")
    time_dimension = routing.GetDimensionOrDie("Time")
    for node, (start, end) in enumerate(time_windows):
        if node == end_node:
            continue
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


def _relative_windows(
    orders: list[dict],
) -> tuple[datetime, list[tuple[int, int]]]:
    planning_start = datetime.now(timezone.utc)
    windows = []

    for order in orders:
        start = max(0, math.ceil(
            (order["window_start"] - planning_start).total_seconds() / 60
        ))
        end = math.floor(
            (order["window_end"] - planning_start).total_seconds() / 60
        )

        if end < start:
            raise HTTPException(
                status_code=422,
                detail="Créneau trop court ou invalide",
            )

        windows.append((start, end))

    depot_end = max(end for _, end in windows) + 240
    return planning_start, [(0, depot_end), *windows]

def _make_route(database, vehicle: dict, orders: list[dict], plan_id: str, responsable_id, duration_policy="road", origin=None, planning_start_override=None):
    depot = database.depots.find_one({"code": vehicle["depot_code"], "active": True})
    if depot is None:
        raise HTTPException(status_code=422, detail="Depot du vehicule introuvable")
    depot_coordinates = tuple(depot.get("location", {}).get("coordinates", []))
    if len(depot_coordinates) != 2 or any(not isinstance(v, (int,float)) or not math.isfinite(v) for v in depot_coordinates) or abs(depot_coordinates[0]) > 180 or abs(depot_coordinates[1]) > 90:
        raise HTTPException(status_code=422, detail="Coordonnees du depot invalides")
    locations = [origin or depot_coordinates] + [(order["longitude"], order["latitude"]) for order in orders] + ([depot_coordinates] if origin else [])
    end_node = len(locations)-1 if origin else None
    try:
        distances, reference_durations, source, warning = road_service.matrix(locations)
    except RoutingUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from None
    durations = [row[:] for row in reference_durations]
    planning_start, time_windows = _relative_windows(orders)
    if planning_start_override:
        planning_start = planning_start_override
        time_windows = [(0, max(240, math.ceil((max(o["window_end"] for o in orders)-planning_start).total_seconds()/60)+240))] + [(max(0, math.ceil((o["window_start"]-planning_start).total_seconds()/60)), math.floor((o["window_end"]-planning_start).total_seconds()/60)) for o in orders]
        if any(end < start for start, end in time_windows):
            raise HTTPException(status_code=409, detail="Creneaux expires")
    cities = [depot["city"]] + [order["city"] for order in orders]
    if origin:
        cities.append(depot["city"])
        time_windows.append(time_windows[0])
    predictions = {}
    def populate_predictions(departures):
        for i in range(len(locations)):
            for j in range(len(locations)):
                if i == j:
                    continue
                distance = distances[i][j] / 1000
                if distance > 2000:
                    raise HTTPException(status_code=422, detail="Distance hors domaine IA (2000 km)")
                prediction = estimate_duration(TravelInput(origin_city=cities[i], destination_city=cities[j], departure_hour=departures[i].astimezone(ZoneInfo("Africa/Casablanca")).hour, distance_km=max(distance, 0.1)))
                predictions[i, j] = prediction
                if duration_policy != "road":
                    durations[i][j] = math.ceil(prediction["p90_minutes" if duration_policy == "p90" else "median_minutes"])
    if duration_policy != "road":
        # Fixed point: predicted arc hours must match the departure hours of
        # the final feasible solution. Refuse an unstable time-dependent plan.
        departures = [planning_start] * len(locations)
        for _ in range(6):
            populate_predictions(departures)
            sequence, arrivals = solve_order([o["_id"] for o in orders], distances, durations, time_windows, end_node)
            updated = [planning_start] + [planning_start + timedelta(minutes=arrivals[i]) for i in range(len(orders))] + ([planning_start] if origin else [])
            if all(a.astimezone(ZoneInfo("Africa/Casablanca")).hour == b.astimezone(ZoneInfo("Africa/Casablanca")).hour for a,b in zip(departures,updated)):
                break
            departures = updated
        else:
            raise HTTPException(status_code=409, detail="Predictions horaires instables; choisir la reference routiere")
    sequence, arrivals = solve_order([order["_id"] for order in orders], distances, durations, time_windows, end_node)
    ordered = [orders[index] for index in sequence]
    stops, previous_index = [], 0
    for order in ordered:
        order_index = orders.index(order) + 1
        departure = planning_start if previous_index == 0 else planning_start + timedelta(minutes=arrivals[previous_index-1])
        prediction = predictions.get((previous_index, order_index))
        if prediction is None and distances[previous_index][order_index] <= 2_000_000:
            prediction = estimate_duration(TravelInput(origin_city=cities[previous_index], destination_city=order["city"], departure_hour=departure.astimezone(ZoneInfo("Africa/Casablanca")).hour, distance_km=max(distances[previous_index][order_index] / 1000, 0.1)))
        prediction = prediction or {"p90_minutes": None, "median_minutes": None, "source": "hors domaine IA"}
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
            "predicted_median_minutes": prediction["median_minutes"],
            "reference_road_minutes": reference_durations[previous_index][order_index],
            "solver_travel_minutes": durations[previous_index][order_index],
            "segment_origin": list(locations[previous_index]),
            "departure_at": departure,
        })
        previous_index = order_index
    route_id = f"route-{uuid4()}"
    path = [locations[0]] + [(o["longitude"], o["latitude"]) for o in ordered] + [depot_coordinates]
    try:
        road_route = road_service.route(path)
    except RoutingUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from None
    route_nodes = [0] + [orders.index(order) + 1 for order in ordered] + [end_node or 0]
    route = {
        "_id": route_id,
        "plan_id": plan_id,
        "vehicle_code": vehicle["code"],
        "depot_code": vehicle["depot_code"],
        "order_ids": [order["_id"] for order in ordered],
        "stops": stops,
        "distance_meters": sum(distances[a][b] for a, b in zip(route_nodes, route_nodes[1:])),
        "solver_duration_minutes": sum(durations[a][b] for a, b in zip(route_nodes, route_nodes[1:])),
        "matrix_version": "osrm-driving-v1" if source == "osrm" else MATRIX_VERSION,
        "matrix_provenance": "OSRM driving; sans trafic en direct" if source == "osrm" else "simulation geodesique locale; pas une duree OSRM observee",
        "routing_source": source if road_route["source"] == source else "mixed_simulation",
        "routing_warning": warning or road_route["warning"],
        "geometry": road_route["geometry"],
        "depot_coordinates": depot_coordinates,
        "reference_duration_minutes": road_route["duration_minutes"],
        "duration_policy": duration_policy,
        "traffic_source": None,
        "driver_id": vehicle.get("driver_id"),
        "planning_start": planning_start,
        "return_minutes_from_plan_start": arrivals[orders.index(ordered[-1])] + durations[previous_index][end_node or 0],
        "order_snapshot": [{key: order.get(key) for key in ("_id", "status", "quantity", "driver_id", "vehicle_code", "depot_code", "latitude", "longitude", "window_start", "window_end", "zone")} for order in orders],
        "solver": "OR-Tools PATH_CHEAPEST_ARC avec dimension Time",
        "status": "proposed",
        "created_at": datetime.now(timezone.utc),
        "created_by": responsable_id,
    }
    database.routes.insert_one(route)
    return route


def eligibility_reasons(order, vehicle, now=None):
    now = now or datetime.now(timezone.utc)
    reasons = []
    if order.get("status") != "stock_reserved":
        reasons.append("statut_non_planifiable:" + str(order.get("status")))
    if order.get("route_id"):
        reasons.append("deja_planifiee")
    if not all(isinstance(order.get(k), (int, float)) and not isinstance(order[k], bool) and math.isfinite(order[k]) and abs(order[k]) <= limit for k, limit in (("latitude", 90), ("longitude", 180))):
        reasons.append("coordonnees_manquantes_ou_invalides")
    start, end = order.get("window_start"), order.get("window_end")
    if not isinstance(start, datetime) or not isinstance(end, datetime) or start.tzinfo is None or end.tzinfo is None or end <= start:
        reasons.append("creneau_invalide")
    elif end <= now:
        reasons.append("creneau_expire")
    if not order.get("driver_id"):
        reasons.append("chauffeur_non_affecte")
    if not order.get("vehicle_code"):
        reasons.append("vehicule_non_affecte")
    if vehicle:
        if str(order.get("driver_id")) != str(vehicle.get("driver_id")):
            reasons.append("chauffeur_incompatible")
        if order.get("vehicle_code") != vehicle.get("code"):
            reasons.append("vehicule_incompatible")
        if order.get("depot_code") != vehicle.get("depot_code"):
            reasons.append("depot_incompatible")
        if vehicle.get("zones") and order.get("zone") not in vehicle["zones"]:
            reasons.append("zone_incompatible")
        if (order.get("required_capacity", order.get("quantity", 0)) or 0) > vehicle.get("capacity", 0):
            reasons.append("capacite_insuffisante")
        if vehicle.get("status") not in {"assigned", "available"} or vehicle.get("active_route_id") or vehicle.get("rescue_id"):
            reasons.append("vehicule_indisponible")
        if vehicle.get("_driver_unavailable"):
            reasons.append("chauffeur_indisponible")
    return reasons


def check_driver_availability(database, vehicle):
    if vehicle:
        vehicle["_driver_unavailable"] = database.users.find_one({"_id": vehicle.get("driver_id"), "role": "chauffeur", "is_active": True, "active_route_id": {"$exists": False}, "rescue_id": {"$exists": False}}) is None


@router.get("/eligibility")
def route_eligibility(request: Request, response: Response, vehicle_code: str = "", responsable=Depends(require_responsable)):
    db = request.app.state.database
    vehicle = db.vehicles.find_one({"code": vehicle_code})
    check_driver_availability(db, vehicle)
    response.headers["Cache-Control"] = "no-store"
    items = []
    for order in db.orders.find({}).sort("created_at", -1).limit(200):
        reasons = eligibility_reasons(order, vehicle)
        if vehicle is None:
            reasons.append("vehicule_introuvable")
        items.append({"id": str(order["_id"]), "eligible": not reasons, "reasons": reasons})
    return {"items": items}


@router.post("/plan", dependencies=[Depends(check_write_request)])
def propose_route(payload: RoutePlanInput, request: Request, response: Response, responsable=Depends(require_responsable)):
    database = request.app.state.database
    vehicles = list(database.vehicles.find({"code": {"$in": payload.selected_vehicle_codes}}))
    for vehicle in vehicles:
        check_driver_availability(database, vehicle)
    by_code = {vehicle["code"]: vehicle for vehicle in vehicles}
    unserved = []
    for code in payload.selected_vehicle_codes:
        vehicle = by_code.get(code)
        if vehicle is None:
            unserved.append({"vehicle_code": code, "reason": "vehicule_introuvable"})
        elif vehicle["status"] not in {"available", "assigned"}:
            unserved.append({"vehicle_code": code, "reason": "vehicule_indisponible"})
    orders = list(database.orders.find({"_id": {"$in": payload.order_ids}}))
    for order in orders:
        product = database.products.find_one({"code": order["product_code"]})
        units = (product or {}).get("capacity_units")
        order["required_capacity"] = order["quantity"] * units if isinstance(units, int) and not isinstance(units,bool) and units > 0 else None
    by_id = {order["_id"]: order for order in orders}
    eligible = []
    for order_id in payload.order_ids:
        order = by_id.get(order_id)
        if order is None:
            unserved.append({"id": order_id, "reason": "commande_introuvable"})
        else:
            reasons = eligibility_reasons(order, by_code.get(order.get("vehicle_code")))
            if order.get("required_capacity") is None:
                reasons.append("capacite_produit_inconnue")
            if reasons:
                unserved.append({"id": order_id, "reason": ", ".join(reasons), "reasons": reasons})
            else:
                eligible.append(order)

    assignments = {code: [] for code in payload.selected_vehicle_codes if code in by_code and by_code[code]["status"] in {"available", "assigned"}}
    for order in eligible:
        compatible = [code for code in assignments if not eligibility_reasons(order, by_code[code])]
        compatible.sort(key=lambda code: sum(item["required_capacity"] for item in assignments[code]))
        selected = next((code for code in compatible if sum(item["required_capacity"] for item in assignments[code]) + order["required_capacity"] <= by_code[code]["capacity"]), None)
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
            route = _make_route(database, by_code[code], assigned, plan_id, responsable["_id"], payload.duration_policy)
        except HTTPException as error:
            if error.status_code == 503:
                raise
            unserved.extend({"id": order["_id"], "reason": str(error.detail)} for order in assigned)
            continue
        routes.append(route)
        stops.extend(route["stops"])
    response.headers["Cache-Control"] = "no-store"
    return {"status": "proposed", "plan_id": plan_id if routes else None, "route_id": routes[0]["_id"] if len(routes) == 1 else None, "route_ids": [route["_id"] for route in routes], "routes": [{k: v for k,v in route.items() if k not in {"created_by", "driver_id", "order_snapshot"}} for route in routes], "stops": stops, "unserved": unserved}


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
        if len(routes) == 1 and routes[0].get("parent_route_id"):
            return _publish_replan(database, routes[0], session)
        now = datetime.now(timezone.utc)
        for route in routes:
            if not isinstance(route.get("created_at"), datetime) or now - route["created_at"] > timedelta(minutes=15):
                raise HTTPException(status_code=409, detail="Plan expire (15 minutes); recalcul requis")
            vehicle = database.vehicles.find_one({"code": route["vehicle_code"]}, session=session)
            if not vehicle or not vehicle.get("driver_id") or str(vehicle["driver_id"]) != str(route.get("driver_id")):
                raise HTTPException(status_code=409, detail="Affectation chauffeur modifiee")
            depot = database.depots.find_one({"code": route["depot_code"], "active": True}, session=session)
            if not depot or list(depot.get("location", {}).get("coordinates", [])) != list(route.get("depot_coordinates", [])):
                raise HTTPException(409, "Depot modifie; recalcul requis")
            if database.orders.find_one({"_id": {"$nin": route["order_ids"]}, "status": {"$in": ["loaded", "in_transit", "incident"]}, "$or": [{"driver_id": route["driver_id"]}, {"vehicle_code": route["vehicle_code"]}]}, session=session):
                raise HTTPException(409, "Chauffeur ou vehicule transporte deja une autre mission")
            for snapshot in route.get("order_snapshot", []):
                current = database.orders.find_one({"_id": snapshot["_id"]}, session=session)
                if not current or any(current.get(k) != v for k,v in snapshot.items()) or eligibility_reasons(current, vehicle, now):
                    raise HTTPException(status_code=409, detail="Commande ou affectation modifiee; recalcul requis")
            orders = list(database.orders.find({"_id": {"$in": route["order_ids"]}}, session=session))
            capacity = cargo_capacity(database, orders, session)
            if capacity > vehicle["capacity"]:
                raise HTTPException(status_code=409, detail="Capacite cumulee insuffisante")
            claimed = database.vehicles.update_one({"code": route["vehicle_code"], "driver_id": route["driver_id"], "status": {"$in": ["available", "assigned"]}, "active_route_id": {"$exists": False}, "rescue_id": {"$exists": False}}, {"$set": {"active_route_id": route["_id"], "status": "assigned"}}, session=session)
            driver = database.users.update_one({"_id": route["driver_id"], "role": "chauffeur", "is_active": True, "active_route_id": {"$exists": False}, "rescue_id": {"$exists": False}}, {"$set": {"active_route_id": route["_id"]}}, session=session)
            if claimed.modified_count != 1 or driver.modified_count != 1:
                raise HTTPException(status_code=409, detail="Vehicule ou chauffeur deja reserve")
        all_order_ids = [order_id for route in routes for order_id in route["order_ids"]]
        updated = database.orders.update_many({"_id": {"$in": all_order_ids}, "status": "stock_reserved", "route_id": {"$exists": False}}, {"$set": {"route_status": "published"}}, session=session)
        if updated.modified_count != len(all_order_ids):
            raise HTTPException(status_code=409, detail="La tournee est perimee")
        for route in routes:
            database.orders.update_many({"_id": {"$in": route["order_ids"]}, "route_status": "published"}, {"$set": {"route_id": route["_id"]}}, session=session)
            recipients = {route["driver_id"], responsable["_id"]}
            recipients.update(o["client_id"] for o in database.orders.find({"_id": {"$in": route["order_ids"]}}, session=session) if o.get("client_id"))
            for recipient in recipients:
                database.notifications.update_one({"_id": f"published:{route['_id']}:{recipient}"}, {"$setOnInsert": {"user_id": recipient, "kind": "route_published", "message": "Une tournee concernant votre livraison a ete publiee", "created_at": now}}, upsert=True, session=session)
        database.routes.update_many({"_id": {"$in": [route["_id"] for route in routes]}, "status": "proposed"}, {"$set": {"status": "published", "published_at": datetime.now(timezone.utc), "published_by": responsable["_id"]}}, session=session)
        return {"route_id": route_id, "route_ids": [route["_id"] for route in routes], "status": "published"}

    with database.client.start_session() as session:
        result = session.with_transaction(publish_in_transaction, read_concern=ReadConcern("snapshot"), write_concern=WriteConcern("majority"))
    response.headers["Cache-Control"] = "no-store"
    return result


@router.get("/active")
def active_routes(request: Request, response: Response, responsable=Depends(require_responsable)):
    response.headers["Cache-Control"] = "no-store"
    return {"items": [{k: v for k,v in route.items() if k not in {"created_by", "published_by", "driver_id", "order_snapshot"}} for route in request.app.state.database.routes.find({"status": "published"}).limit(100)]}


@router.get("/driver/current")
def driver_route(request: Request, response: Response, chauffeur=Depends(require_chauffeur)):
    response.headers["Cache-Control"] = "no-store"
    return {"items": [{k: v for k,v in route.items() if k not in {"created_by", "published_by", "driver_id", "order_snapshot"}} for route in request.app.state.database.routes.find({"status": "published", "driver_id": chauffeur["_id"]}).limit(20)]}


@router.post("/{route_id}/replan", dependencies=[Depends(check_write_request)])
def propose_replan(route_id: str, request: Request, response: Response, position_source: str = "gps", scenario_id: str | None = None, responsable=Depends(require_responsable)):
    db = request.app.state.database
    parent = db.routes.find_one({"_id": route_id, "status": "published"})
    if not parent:
        raise HTTPException(409, "Tournee active introuvable")
    vehicle = db.vehicles.find_one({"code": parent["vehicle_code"], "active_route_id": route_id})
    if not vehicle or vehicle.get("status") == "unavailable":
        raise HTTPException(409, "Vehicule indisponible; organiser le secours")
    now = datetime.now(timezone.utc)
    if position_source not in {"gps", "simulation"} or (position_source == "simulation" and not scenario_id):
        raise HTTPException(422, "Source gps ou simulation avec scenario_id requis")
    collection = db.tracking_positions if position_source == "gps" else db.tracking_simulations
    position = collection.find_one({"driver_id": vehicle.get("driver_id"), "expires_at": {"$gt": now}, "captured_at": {"$gte": now - timedelta(seconds=120)}, "accuracy": {"$lte": 200}, **({"scenario_id": scenario_id} if position_source == "simulation" else {})}, sort=[("captured_at", -1)])
    if not position:
        raise HTTPException(409, "Position recente exploitable requise pour replanifier")
    orders = list(db.orders.find({"route_id": route_id, "status": {"$nin": ["delivered", "cancelled"]}}))
    if not orders or any(o["status"] not in {"loaded", "in_transit"} for o in orders):
        raise HTTPException(409, "Replanification reservee aux colis embarques hors panne")
    route = _make_route(db, vehicle, orders, f"plan-{uuid4()}", responsable["_id"], parent.get("duration_policy", "road"), origin=(position["longitude"], position["latitude"]), planning_start_override=now)
    db.routes.update_one({"_id": route["_id"]}, {"$set": {"parent_route_id": route_id, "position_source": position_source, "position_captured_at": position["captured_at"], "scenario_id": scenario_id}})
    old = [o for o in parent["order_ids"] if o in route["order_ids"]]
    response.headers["Cache-Control"] = "no-store"
    return {"plan_id": route["plan_id"], "route_id": route["_id"], "parent_route_id": route_id, "previous_order": old, "proposed_order": route["order_ids"], "stops": route["stops"], "geometry": route["geometry"], "routing_source": route["routing_source"], "position_source": position_source, "requires_approval": True}


def _publish_replan(db, route, session):
    now = datetime.now(timezone.utc)
    parent_id = route["parent_route_id"]
    if now - route["created_at"] > timedelta(minutes=2):
        raise HTTPException(409, "Replanification expiree; recalcul requis")
    parent = db.routes.find_one({"_id": parent_id, "status": "published"}, session=session)
    orders = list(db.orders.find({"route_id": parent_id, "status": {"$nin": ["delivered", "cancelled"]}}, session=session))
    if not parent or {o["_id"] for o in orders} != set(route["order_ids"]):
        raise HTTPException(409, "Arrets restants modifies")
    snapshots = {o["_id"]: o for o in route["order_snapshot"]}
    for order in orders:
        if any(order.get(k) != v for k,v in snapshots[order["_id"]].items()) or order["window_end"] <= now:
            raise HTTPException(409, "Mission modifiee depuis la proposition")
    for collection, query in ((db.vehicles, {"code": route["vehicle_code"], "driver_id": route["driver_id"], "status": "assigned"}), (db.users, {"_id": route["driver_id"], "is_active": True})):
        result = collection.update_one({**query, "active_route_id": parent_id}, {"$set": {"active_route_id": route["_id"]}}, session=session)
        if result.modified_count != 1:
            raise HTTPException(409, "Ressource modifiee")
    db.orders.update_many({"_id": {"$in": route["order_ids"]}, "route_id": parent_id}, {"$set": {"route_id": route["_id"]}}, session=session)
    db.routes.update_one({"_id": parent_id, "status": "published"}, {"$set": {"status": "superseded", "superseded_by": route["_id"]}}, session=session)
    db.routes.update_one({"_id": route["_id"], "status": "proposed"}, {"$set": {"status": "published", "published_at": now}}, session=session)
    db.notifications.insert_one({"user_id": route["driver_id"], "kind": "replanned", "route_id": route["_id"], "message": "Tournee restante replanifiee par le responsable", "created_at": now}, session=session)
    for recipient in {o["client_id"] for o in orders if o.get("client_id")}:
        db.notifications.insert_one({"user_id": recipient, "kind": "replanned", "message": "Le trajet de votre livraison a ete replanifie", "created_at": now}, session=session)
    return {"route_id": route["_id"], "status": "published"}
