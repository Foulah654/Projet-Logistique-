"""Focused regression tests. The transaction double proves rollback paths, not Mongo isolation."""
from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from bson import ObjectId
from fastapi import HTTPException, Response
from starlette.requests import Request

from backend import fleet, orders, routing
from backend.auth import check_write_request, current_user, require_chauffeur, require_responsable


def matches(doc, query):
    for key, value in query.items():
        if key == "$expr":
            left, right = value["$gte"]
            first, second = left["$subtract"]
            if doc[first.lstrip("$")] - doc[second.lstrip("$")] < right:
                return False
            continue
        if key == "$or":
            if not any(matches(doc, item) for item in value):
                return False
            continue
        actual = doc.get(key)
        if isinstance(value, dict):
            for op, operand in value.items():
                if op == "$exists" and (key in doc) != operand:
                    return False
                if op == "$in" and actual not in operand:
                    return False
                if op == "$nin" and actual in operand:
                    return False
                if op == "$ne" and actual == operand:
                    return False
                if op == "$gte" and (actual is None or actual < operand):
                    return False
        elif actual != value:
            return False
    return True


class Cursor(list):
    def sort(self, key, direction=1):
        return Cursor(sorted(self, key=lambda doc: doc[key], reverse=direction < 0))

    def limit(self, count):
        return Cursor(self[:count])


class Collection:
    def __init__(self, docs=()):
        self.docs = deepcopy(list(docs))
        self.fail = False

    def find(self, query, *args, **kwargs):
        return Cursor(deepcopy([doc for doc in self.docs if matches(doc, query)]))

    def find_one(self, query, *args, **kwargs):
        return next(iter(self.find(query)), None)

    def insert_one(self, doc, **kwargs):
        self.docs.append(deepcopy(doc))

    def update_many(self, query, update, session=None, upsert=False):
        if self.fail:
            raise RuntimeError("injected write failure")
        selected = [doc for doc in self.docs if matches(doc, query)]
        if not selected and upsert:
            doc = {**query, **deepcopy(update.get("$setOnInsert", {}))}
            self.docs.append(doc)
            selected = [doc]
        changed = 0
        for doc in selected:
            before = deepcopy(doc)
            doc.update(deepcopy(update.get("$set", {})))
            for key, value in update.get("$inc", {}).items():
                doc[key] = doc.get(key, 0) + value
            for key in update.get("$unset", {}):
                doc.pop(key, None)
            for key, value in update.get("$push", {}).items():
                doc.setdefault(key, []).append(deepcopy(value))
            changed += before != doc
        return SimpleNamespace(matched_count=len(selected), modified_count=changed)

    def update_one(self, query, update, **kwargs):
        # Fixtures have unique matching keys for all update_one calls.
        return self.update_many(query, update, **kwargs)


class Transaction:
    def __init__(self, database):
        self.database = database

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def with_transaction(self, callback, **kwargs):
        collections = {k: v for k, v in vars(self.database).items() if isinstance(v, Collection)}
        before = {k: deepcopy(v.docs) for k, v in collections.items()}
        try:
            return callback(self)
        except Exception:
            for key, docs in before.items():
                collections[key].docs = docs
            raise


@pytest.fixture
def scenario(monkeypatch):
    monkeypatch.setattr(fleet.road_service, "route", lambda points: {"distance_meters": 7000, "duration_minutes": 16, "source": "simulation", "warning": "test", "geometry": {"type": "LineString", "coordinates": points}})
    driver, broken_driver = ObjectId(), ObjectId()
    db = SimpleNamespace(
        users=Collection([{"_id": driver, "role": "chauffeur", "is_active": True}]),
        vehicles=Collection([{"code": "RESCUE", "driver_id": driver, "status": "assigned", "capacity": 10, "depot_code": "DEP"}]),
        products=Collection([{"code": "BOX", "capacity_units": 3}]),
        orders=Collection([{"_id": "cargo", "vehicle_code": "BROKEN", "driver_id": broken_driver,
            "product_code": "BOX", "quantity": 3, "status": "incident", "depot_code": "DEP", "route_id": "old-route"}]),
        incidents=Collection([{"_id": "incident", "vehicle_code": "BROKEN", "driver_id": broken_driver, "status": "open", "breakdown_location": {"latitude": 33.5, "longitude": -7.6, "source": "explicit"}}]),
        rescue_missions=Collection([{"_id": "rescue", "incident_id": "incident", "order_ids": ["cargo"],
            "vehicle_code": "RESCUE", "driver_id": driver, "status": "proposed"}]),
        stocks=Collection([{"depot_code": "DEP", "product_code": "BOX", "physical_quantity": 20, "reserved_quantity": 5}]),
        depots=Collection([{"code": "DEP", "city": "Casa", "active": True, "location": {"coordinates": [-7.65, 33.58]}}]), routes=Collection(), notifications=Collection(), tracking_positions=Collection(), tracking_simulations=Collection(),
    )
    db.client = SimpleNamespace(start_session=lambda: Transaction(db))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(database=db)))
    return db, request, {"_id": ObjectId(), "role": "responsable"}


def approve(scenario, rescue_id="rescue"):
    db, request, manager = scenario
    return fleet.approve_rescue(rescue_id, request, Response(), manager)


def transfer(scenario):
    db, request, manager = scenario
    return fleet.confirm_rescue_transfer("rescue", request, Response(), manager)


def test_transfer_is_atomic_idempotent_and_never_changes_stock(scenario):
    db, _, _ = scenario
    stock = deepcopy(db.stocks.docs)
    assert approve(scenario)["status"] == "approved"
    assert approve(scenario)["status"] == "approved"
    assert transfer(scenario)["status"] == "transferred"
    assert transfer(scenario)["status"] == "transferred"
    cargo = db.orders.docs[0]
    assert cargo["vehicle_code"] == "RESCUE"
    assert cargo["driver_id"] == db.users.docs[0]["_id"]
    assert "route_id" not in cargo
    assert db.stocks.docs == stock
    assert db.users.docs[0]["rescue_id"] == "rescue"
    assert len(db.notifications.docs) == 2
    assert len(db.rescue_missions.docs[0]["notifications"]) == 2


@pytest.mark.parametrize("change", ["inactive", "capacity", "driver", "busy", "closed", "delivered", "duplicate", "empty"])
def test_stale_approval_rejected_without_resource_reservation(scenario, change):
    db, _, _ = scenario
    if change == "inactive":
        db.users.docs[0]["is_active"] = False
    elif change == "capacity":
        db.vehicles.docs[0]["capacity"] = 8  # 3 boxes * 3 units, not 3 units.
    elif change == "driver":
        db.vehicles.docs[0]["driver_id"] = ObjectId()
    elif change == "busy":
        db.orders.docs.append({"_id": "other", "vehicle_code": "OTHER", "driver_id": db.users.docs[0]["_id"], "status": "loaded"})
    elif change == "closed":
        db.incidents.docs[0]["status"] = "recovered"
    elif change == "delivered":
        db.orders.docs[0]["status"] = "delivered"
    elif change == "duplicate":
        db.rescue_missions.docs[0]["order_ids"] *= 2
    else:
        db.rescue_missions.docs[0]["order_ids"] = []
    with pytest.raises(HTTPException) as error:
        approve(scenario)
    assert error.value.status_code == 409
    assert "rescue_id" not in db.users.docs[0]
    assert db.rescue_missions.docs[0]["status"] == "proposed"


def test_second_rescue_cannot_reserve_same_driver_or_incident(scenario):
    db, _, _ = scenario
    second = {**db.rescue_missions.docs[0], "_id": "second"}
    db.rescue_missions.docs.append(second)
    approve(scenario)
    with pytest.raises(HTTPException):
        approve(scenario, "second")
    assert second["status"] == "proposed"


@pytest.mark.parametrize("change", ["source", "capacity", "inactive", "incident_owner"])
def test_transfer_revalidates_every_resource(scenario, change):
    db, _, _ = scenario
    approve(scenario)
    if change == "source":
        db.orders.docs[0]["vehicle_code"] = "UNRELATED"
    elif change == "capacity":
        db.vehicles.docs[0]["capacity"] = 8
    elif change == "inactive":
        db.users.docs[0]["is_active"] = False
    else:
        db.incidents.docs[0]["rescue_id"] = "another-rescue"
    before = deepcopy(db.orders.docs)
    with pytest.raises(HTTPException):
        transfer(scenario)
    assert db.orders.docs == before
    assert db.rescue_missions.docs[0]["status"] == "approved"


def test_late_transfer_failure_rolls_back_cargo_and_notifications(scenario):
    db, _, _ = scenario
    approve(scenario)
    before = deepcopy(db.orders.docs)
    db.incidents.fail = True
    with pytest.raises(RuntimeError, match="injected"):
        transfer(scenario)
    assert db.orders.docs == before
    assert db.rescue_missions.docs[0]["status"] == "approved"
    assert len(db.rescue_missions.docs[0]["notifications"]) == 1
    assert db.users.docs[0]["rescue_id"] == "rescue"


def prepare_load(scenario):
    db, request, manager = scenario
    db.orders.docs[0].update(status="stock_reserved", vehicle_code="RESCUE", driver_id=db.users.docs[0]["_id"])
    return db, request, manager


def test_loading_debits_stock_once(scenario):
    db, request, manager = prepare_load(scenario)
    assert orders.load_order("cargo", request, Response(), manager)["status"] == "loaded"
    assert orders.load_order("cargo", request, Response(), manager)["status"] == "loaded"
    assert db.stocks.docs[0]["physical_quantity"] == 17
    assert db.stocks.docs[0]["reserved_quantity"] == 2


def test_loading_checks_aggregate_capacity_and_authorization(scenario):
    db, request, manager = prepare_load(scenario)
    db.orders.docs.append({"_id": "loaded", "vehicle_code": "RESCUE", "product_code": "BOX", "quantity": 1, "status": "loaded"})
    stock = deepcopy(db.stocks.docs)
    with pytest.raises(HTTPException) as error:
        orders.load_order("cargo", request, Response(), manager)
    assert error.value.status_code == 409
    assert db.stocks.docs == stock
    with pytest.raises(HTTPException) as error:
        orders.load_order("cargo", request, Response(), {"role": "chauffeur", "_id": ObjectId()})
    assert error.value.status_code == 403


def test_loading_failure_rolls_back_stock(scenario):
    db, request, manager = prepare_load(scenario)
    db.orders.fail = True
    before = deepcopy(db.stocks.docs)
    with pytest.raises(RuntimeError):
        orders.load_order("cargo", request, Response(), manager)
    assert db.stocks.docs == before


def test_assignment_checks_product_capacity_and_depot(scenario):
    db, request, manager = prepare_load(scenario)
    db.orders.docs[0].pop("driver_id")
    db.orders.docs[0].pop("vehicle_code")
    db.vehicles.docs[0]["capacity"] = 8
    payload = fleet.DriverAssignment(driver_id=str(db.users.docs[0]["_id"]))
    with pytest.raises(HTTPException):
        fleet.assign_order_driver("cargo", payload, request, Response(), manager)
    db.vehicles.docs[0].update(capacity=10, depot_code="WRONG")
    with pytest.raises(HTTPException):
        fleet.assign_order_driver("cargo", payload, request, Response(), manager)


def test_proposal_skips_inactive_and_busy_drivers(scenario):
    db, request, manager = scenario
    db.users.docs[0]["is_active"] = False
    result = fleet.propose_rescue(fleet.RescueInput(incident_id="incident"), request, Response(), manager)
    assert result["status"] == "blocked"
    db.users.docs[0]["is_active"] = True
    db.orders.docs.append({"_id": "busy", "driver_id": db.users.docs[0]["_id"], "status": "stock_reserved"})
    result = fleet.propose_rescue(fleet.RescueInput(incident_id="incident"), request, Response(), manager)
    assert result["status"] == "blocked"


def test_incident_coordinates_require_pair():
    with pytest.raises(ValueError):
        fleet.IncidentInput(kind="panne", description="moteur bloque", latitude=33)


def test_mutation_routes_keep_auth_and_csrf_dependencies():
    for router in [fleet.router, orders.router, routing.router]:
        for route in router.routes:
            if "POST" not in route.methods:
                continue
            dependencies = [dep.call for dep in route.dependant.dependencies]
            assert check_write_request in dependencies, route.path
            assert any(dep in dependencies for dep in [require_responsable, require_chauffeur, orders.require_client, orders.require_operator]), route.path
    with pytest.raises(HTTPException) as error:
        current_user(Request({"type": "http", "headers": []}))
    assert error.value.status_code == 401
    for dependency in [require_responsable, require_chauffeur, orders.require_operator]:
        with pytest.raises(HTTPException) as error:
            dependency({"role": "client"})
        assert error.value.status_code == 403


def test_publication_rollback_on_stale_order(scenario):
    db, request, manager = scenario
    db.routes.docs.append({"_id": "route", "status": "proposed", "order_ids": ["cargo", "missing"],
        "created_at": datetime.now(timezone.utc), "vehicle_code": "RESCUE", "driver_id": db.users.docs[0]["_id"],
        "depot_code": "DEP", "depot_coordinates": [-7.65, 33.58]})
    db.orders.docs[0].update(status="stock_reserved")
    db.orders.docs[0].pop("route_id")
    before = deepcopy(db.orders.docs)
    with pytest.raises(HTTPException):
        routing.publish_route("route", request, Response(), manager)
    assert db.orders.docs == before
    assert db.routes.docs[0]["status"] == "proposed"
    assert "active_route_id" not in db.vehicles.docs[0]
    assert "active_route_id" not in db.users.docs[0]

@pytest.mark.parametrize("resource", ["driver", "vehicle"])
def test_rescue_respects_publication_resource_claims(scenario, resource):
    db, request, manager = scenario
    target = db.users.docs[0] if resource == "driver" else db.vehicles.docs[0]
    target["active_route_id"] = "published-route"
    result = fleet.propose_rescue(fleet.RescueInput(incident_id="incident"), request, Response(), manager)
    assert result["status"] == "blocked"
    with pytest.raises(HTTPException):
        approve(scenario)


def test_proposal_uses_capacity_units_and_excludes_delivered(scenario):
    db, request, manager = scenario
    db.orders.docs.append({"_id": "delivered", "vehicle_code": "BROKEN", "status": "delivered", "quantity": 100})
    db.vehicles.docs[0]["capacity"] = 8
    payload = fleet.RescueInput(incident_id="incident")
    assert fleet.propose_rescue(payload, request, Response(), manager)["status"] == "blocked"
    db.vehicles.docs[0]["capacity"] = 9
    result = fleet.propose_rescue(payload, request, Response(), manager)
    assert result["status"] == "proposed"
    assert result["orders"] == ["cargo"]
    assert db.orders.docs[1]["status"] == "delivered"


def test_driver_cannot_be_assigned_to_two_vehicles(scenario):
    db, request, manager = scenario
    db.vehicles.docs.append({"code": "SECOND", "status": "available"})
    payload = fleet.DriverAssignment(driver_id=str(db.users.docs[0]["_id"]))
    with pytest.raises(HTTPException):
        fleet.assign_driver("SECOND", payload, request, Response(), manager)
    assert "driver_id" not in db.vehicles.docs[1]


def test_new_breakdown_after_transfer_gets_a_new_incident(scenario):
    db, request, _ = scenario
    approve(scenario)
    transfer(scenario)
    driver = db.users.docs[0]
    payload = fleet.IncidentInput(kind="panne", description="moteur bloque")
    first = fleet.report_incident("cargo", payload, request, Response(), driver)
    repeated = fleet.report_incident("cargo", payload, request, Response(), driver)
    assert first["incident_id"] != "incident"
    assert repeated == first
    assert db.incidents.find_one({"_id": "incident"})["status"] == "recovered"
    assert db.incidents.find_one({"_id": first["incident_id"]})["status"] == "open"


def test_departure_is_blocked_after_vehicle_breakdown(scenario):
    db, request, manager = prepare_load(scenario)
    db.orders.docs[0]["status"] = "loaded"
    db.vehicles.docs[0]["status"] = "unavailable"
    with pytest.raises(HTTPException) as error:
        orders.depart_order("cargo", request, Response(), manager)
    assert error.value.status_code == 409
    assert db.orders.docs[0]["status"] == "loaded"


def test_source_route_claim_does_not_block_new_rescue_pair(scenario):
    db, request, manager = scenario
    broken = db.orders.docs[0]["driver_id"]
    db.users.docs.append({"_id": broken, "role": "chauffeur", "is_active": True, "active_route_id": "source-route"})
    db.vehicles.docs.append({"code": "BROKEN", "driver_id": broken, "status": "unavailable", "active_route_id": "source-route"})
    db.orders.docs[0]["route_id"] = "source-route"
    db.routes.docs.append({"_id": "source-route", "status": "published"})
    proposal = fleet.propose_rescue(fleet.RescueInput(incident_id="incident"), request, Response(), manager)
    assert proposal["status"] == "proposed"
    approve(scenario)
    transfer(scenario)
    assert "active_route_id" not in db.vehicles.docs[1]
    assert "active_route_id" not in db.users.docs[1]
    assert db.vehicles.docs[1]["status"] == "unavailable"
    assert db.users.docs[0]["rescue_id"] == "rescue"
    assert db.routes.docs[0]["status"] == "completed"


def test_rescue_pair_stays_reserved_until_last_delivery(scenario):
    db, request, manager = scenario
    db.orders.docs.append({**db.orders.docs[0], "_id": "second", "quantity": 1})
    db.vehicles.docs[0]["capacity"] = 12
    db.rescue_missions.docs[0]["order_ids"].append("second")
    approve(scenario)
    transfer(scenario)
    orders.deliver_order("cargo", request, Response(), manager)
    assert db.vehicles.docs[0]["rescue_id"] == "rescue"
    orders.deliver_order("second", request, Response(), manager)
    assert "rescue_id" not in db.vehicles.docs[0]
    assert "rescue_id" not in db.users.docs[0]


def test_published_route_released_only_after_last_order(scenario):
    db, request, manager = prepare_load(scenario)
    db.orders.docs[0].update(status="in_transit", route_id="route")
    db.orders.docs.append({**db.orders.docs[0], "_id": "second"})
    db.vehicles.docs[0]["active_route_id"] = "route"
    db.users.docs[0]["active_route_id"] = "route"
    db.routes.docs.append({"_id": "route", "status": "published"})
    orders.deliver_order("cargo", request, Response(), manager)
    assert db.users.docs[0]["active_route_id"] == "route"
    orders.deliver_order("second", request, Response(), manager)
    assert "active_route_id" not in db.users.docs[0]
    assert "active_route_id" not in db.vehicles.docs[0]
    assert db.routes.docs[0]["status"] == "completed"


def test_last_cancellation_releases_published_resources(scenario):
    db, request, manager = prepare_load(scenario)
    client = ObjectId()
    db.orders.docs[0].update(route_id="route", client_id=client)
    db.users.docs[0]["active_route_id"] = "route"
    db.vehicles.docs[0]["active_route_id"] = "route"
    orders.cancel_order("cargo", request, Response(), {"_id": client, "role": "client"})
    assert "active_route_id" not in db.users.docs[0]
    assert "active_route_id" not in db.vehicles.docs[0]
    assert db.stocks.docs[0]["reserved_quantity"] == 2


def test_source_with_unloaded_reserved_order_keeps_route_claim(scenario):
    db, _, _ = scenario
    db.orders.docs[0]["route_id"] = "source-route"
    db.vehicles.docs.append({"code": "BROKEN", "active_route_id": "source-route", "status": "unavailable"})
    db.orders.docs.append({"_id": "unloaded", "route_id": "source-route", "vehicle_code": "BROKEN", "status": "stock_reserved"})
    approve(scenario)
    transfer(scenario)
    assert db.vehicles.docs[1]["active_route_id"] == "source-route"

@pytest.mark.parametrize("status, claim, allowed", [
    ("available", None, True), ("assigned", None, True),
    ("assigned", "active_route_id", False), ("assigned", "rescue_id", False),
    ("unavailable", None, False),
])
def test_stock_reservation_accepts_only_free_vehicle_capacity(scenario, status, claim, allowed):
    from datetime import timedelta

    db, request, manager = scenario
    db.orders.docs[0].update(status="pending_assignment", city="Casa", window_end=datetime.now(timezone.utc) + timedelta(hours=2))
    db.vehicles.docs[0]["status"] = status
    if claim:
        db.vehicles.docs[0][claim] = "reserved"
    before = deepcopy(db.stocks.docs)
    if allowed:
        assert orders.assign_order("cargo", request, Response(), manager)["status"] == "stock_reserved"
        assert db.stocks.docs[0]["reserved_quantity"] == 8
        orders.assign_order("cargo", request, Response(), manager)
        assert db.stocks.docs[0]["reserved_quantity"] == 8
    else:
        with pytest.raises(HTTPException):
            orders.assign_order("cargo", request, Response(), manager)
        assert db.stocks.docs == before


def test_publication_blocked_during_rescue_then_allowed_after_last_delivery(scenario):
    db, request, manager = scenario
    approve(scenario)
    transfer(scenario)
    db.orders.docs.append({"_id": "new-cargo", "product_code": "BOX", "quantity": 1, "status": "stock_reserved"})
    db.routes.docs.append({"_id": "next-route", "status": "proposed", "order_ids": ["new-cargo"],
        "created_at": datetime.now(timezone.utc), "vehicle_code": "RESCUE", "driver_id": db.users.docs[0]["_id"],
        "depot_code": "DEP", "depot_coordinates": [-7.65, 33.58]})
    with pytest.raises(HTTPException) as error:
        routing.publish_route("next-route", request, Response(), manager)
    assert error.value.status_code == 409
    assert db.users.docs[0]["rescue_id"] == "rescue"
    assert db.vehicles.docs[0]["rescue_id"] == "rescue"
    assert "active_route_id" not in db.users.docs[0]
    orders.deliver_order("cargo", request, Response(), manager)
    assert routing.publish_route("next-route", request, Response(), manager)["status"] == "published"
    assert db.users.docs[0]["active_route_id"] == "next-route"
    assert "rescue_id" not in db.users.docs[0]


def tracking_fix(scenario, **overrides):
    from datetime import timedelta
    db, _, _ = prepare_load(scenario)
    db.orders.docs[0].update(status="in_transit", latitude=1, longitude=2)
    now = datetime.now(timezone.utc)
    fix = {"_id": "cargo", "driver_id": db.users.docs[0]["_id"], "source": "gps",
           "latitude": 33.6, "longitude": -7.7, "accuracy": 15,
           "captured_at": now - timedelta(seconds=10), "received_at": now - timedelta(seconds=5),
           "expires_at": now + timedelta(seconds=100)}
    fix.update(overrides)
    db.tracking_positions.docs.append(fix)
    return db, fix


@pytest.mark.parametrize("source", ["gps", "simulation"])
def test_incident_uses_recent_driver_tracking_not_destination(scenario, source):
    db, fix = tracking_fix(scenario, source=source)
    _, request, _ = scenario
    if source == "simulation":
        db.tracking_positions.docs.clear()
        fix.update(_id="demo:cargo", order_id="cargo", scenario_id="demo")
        db.tracking_simulations.docs.append(fix)
    payload = fleet.IncidentInput(kind="panne", description="moteur bloque", position_source=source,
                                 scenario_id="demo" if source == "simulation" else None)
    result = fleet.report_incident("cargo", payload,
                                   request, Response(), db.users.docs[0])
    location = db.incidents.find_one({"_id": result["incident_id"]})["breakdown_location"]
    assert location["latitude"] == fix["latitude"] != db.orders.docs[0]["latitude"]
    assert location["longitude"] == fix["longitude"]
    assert location["source"] == source
    assert location["tracking_order_id"] == "cargo"


@pytest.mark.parametrize("invalid", ["missing", "expired", "old_capture", "old_received", "future", "coordinates", "accuracy", "other_driver", "other_vehicle"])
def test_incident_without_usable_tracking_has_no_location(scenario, invalid):
    from datetime import timedelta
    db, fix = tracking_fix(scenario)
    _, request, manager = scenario
    if invalid == "missing":
        db.tracking_positions.docs.clear()
    else:
        record = db.tracking_positions.docs[0]
        now = datetime.now(timezone.utc)
        if invalid == "expired":
            record["expires_at"] = now - timedelta(seconds=1)
        elif invalid == "old_capture":
            record["captured_at"] = now - timedelta(days=1)
        elif invalid == "old_received":
            record["received_at"] = now - timedelta(days=1)
        elif invalid == "future":
            record["captured_at"] = now + timedelta(minutes=1)
        elif invalid == "coordinates":
            record["latitude"] = float("nan")
        elif invalid == "accuracy":
            record["accuracy"] = 1001
        elif invalid == "other_driver":
            record["driver_id"] = ObjectId()
        else:
            record["_id"] = "other-order"
            db.orders.docs.append({"_id": "other-order", "driver_id": fix["driver_id"], "status": "in_transit", "vehicle_code": "OTHER"})
    result = fleet.report_incident("cargo", fleet.IncidentInput(kind="panne", description="moteur bloque"),
                                   request, Response(), db.users.docs[0])
    assert db.incidents.find_one({"_id": result["incident_id"]})["breakdown_location"] is None
    proposal = fleet.propose_rescue(fleet.RescueInput(incident_id=result["incident_id"]), request, Response(), manager)
    assert proposal["reason"] == "position_panne_manquante"
    assert len(db.rescue_missions.docs) == 1  # No proposal inserted.


def test_explicit_breakdown_coordinates_override_tracking(scenario):
    db, _ = tracking_fix(scenario)
    _, request, _ = scenario
    result = fleet.report_incident("cargo", fleet.IncidentInput(kind="panne", description="moteur bloque", latitude=34, longitude=-6),
                                   request, Response(), db.users.docs[0])
    location = db.incidents.find_one({"_id": result["incident_id"]})["breakdown_location"]
    assert location["latitude"] == 34
    assert location["longitude"] == -6
    assert location["source"] == "explicit"


@pytest.mark.parametrize("source", ["osrm", "simulation"])
def test_recovery_uses_road_route_and_exposes_provenance(scenario, monkeypatch, source):
    from unittest.mock import Mock
    db, request, manager = scenario
    route = Mock(return_value={"distance_meters": 12345, "duration_minutes": 27, "source": source,
        "warning": "fallback" if source == "simulation" else None,
        "geometry": {"type": "LineString", "coordinates": [[-7.65, 33.58], [-7.6, 33.5]]}})
    monkeypatch.setattr(fleet.road_service, "route", route)
    proposal = fleet.propose_rescue(fleet.RescueInput(incident_id="incident"), request, Response(), manager)
    route.assert_called_once_with([[-7.65, 33.58], [-7.6, 33.5]])
    assert proposal["recovery_distance_km"] == 12.35
    assert proposal["recovery_minutes"] == 27
    assert proposal["transfer_minutes"] == 47
    assert proposal["recovery_source"] == source
    assert proposal["recovery_simulated"] == (source == "simulation")
    assert proposal["breakdown_position_source"] == "explicit"
    assert db.rescue_missions.docs[-1]["recovery_source"] == source


def test_recovery_blocks_missing_depot_or_unavailable_road(scenario, monkeypatch):
    db, request, manager = scenario
    db.depots.docs[0].pop("location")
    payload = fleet.RescueInput(incident_id="incident")
    assert fleet.propose_rescue(payload, request, Response(), manager)["reason"] == "position_secours_manquante"
    db.depots.docs[0]["location"] = {"coordinates": [-7.65, 33.58]}
    def unavailable(points):
        raise fleet.RoutingUnavailable("offline")
    monkeypatch.setattr(fleet.road_service, "route", unavailable)
    result = fleet.propose_rescue(payload, request, Response(), manager)
    assert result["reason"] == "routage_secours_indisponible"
    assert len(db.rescue_missions.docs) == 1


def notification_audience(scenario):
    db, _, manager = scenario
    first, second, outsider, inactive = ObjectId(), ObjectId(), ObjectId(), ObjectId()
    db.users.docs.extend([
        {"_id": first, "role": "client", "is_active": True},
        {"_id": second, "role": "client", "is_active": True},
        {"_id": outsider, "role": "client", "is_active": True},
        {"_id": inactive, "role": "responsable", "is_active": False},
        {**manager, "is_active": True},
    ])
    db.orders.docs[0]["client_id"] = first
    return first, second, outsider, inactive


def test_incident_notifies_affected_clients_and_active_managers_once(scenario):
    db, request, manager = prepare_load(scenario)
    first, second, outsider, inactive = notification_audience(scenario)
    db.orders.docs[0]["status"] = "in_transit"
    db.orders.docs.extend([
        {**db.orders.docs[0], "_id": "second", "client_id": second},
        {**db.orders.docs[0], "_id": "delivered", "client_id": outsider, "status": "delivered"},
    ])
    driver = db.users.docs[0]
    payload = fleet.IncidentInput(kind="panne", description="moteur bloque", latitude=33, longitude=-7)
    fleet.report_incident("cargo", payload, request, Response(), driver)
    fleet.report_incident("cargo", payload, request, Response(), driver)
    events = db.notifications.docs
    assert len(events) == 4
    assert {item["user_id"] for item in events} == {first, second, manager["_id"], driver["_id"]}
    assert {item["kind"] for item in events} == {"incident_reported"}
    assert all("description" not in item and "order_ids" not in item for item in events)


@pytest.mark.parametrize("stage", ["approved", "transferred"])
def test_rescue_notifies_clients_and_managers_without_cross_client_payload(scenario, stage):
    db, _, manager = scenario
    first, second, outsider, inactive = notification_audience(scenario)
    db.orders.docs.append({**db.orders.docs[0], "_id": "second", "client_id": second, "quantity": 1})
    db.rescue_missions.docs[0]["order_ids"].append("second")
    db.vehicles.docs[0]["capacity"] = 12
    approve(scenario)
    approve(scenario)
    if stage == "transferred":
        transfer(scenario)
        transfer(scenario)
    events = [event for event in db.notifications.docs if event["kind"] == f"rescue_{stage}"]
    assert len(events) == 4
    assert {item["user_id"] for item in events} == {first, second, manager["_id"], db.users.docs[0]["_id"]}
    for event in events:
        assert "order_ids" not in event and "client_id" not in event
        if event["user_id"] in {first, second}:
            assert "votre" in event["message"].lower()


def test_notification_failure_rolls_back_rescue_approval(scenario):
    db, _, _ = scenario
    notification_audience(scenario)
    db.notifications.fail = True
    with pytest.raises(RuntimeError):
        approve(scenario)
    assert db.rescue_missions.docs[0]["status"] == "proposed"
    assert "rescue_id" not in db.vehicles.docs[0]
    assert "rescue_id" not in db.users.docs[0]
    assert db.notifications.docs == []


def test_incident_simulation_requires_explicit_scenario_unless_coordinates_supplied():
    with pytest.raises(ValueError, match="Scenario"):
        fleet.IncidentInput(kind="panne", description="moteur bloque", position_source="simulation")
    payload = fleet.IncidentInput(kind="panne", description="moteur bloque", position_source="simulation", latitude=33, longitude=-7)
    assert payload.scenario_id is None
    with pytest.raises(ValueError):
        fleet.IncidentInput(kind="panne", description="moteur bloque", position_source="anything")


@pytest.mark.parametrize("mode", ["default_gps", "simulation", "wrong_scenario", "simulation_in_gps_collection", "expired_simulation"])
def test_incident_position_collections_are_strictly_separated(scenario, mode):
    from datetime import timedelta
    db, gps = tracking_fix(scenario)
    simulated = {**gps, "_id": "demo:cargo", "order_id": "cargo", "scenario_id": "demo",
                 "source": "simulation", "latitude": 34.1}
    db.tracking_simulations.docs.append(simulated)
    now = datetime.now(timezone.utc)
    options = {}
    if mode == "simulation":
        options = {"position_source": "simulation", "scenario_id": "demo"}
    elif mode == "wrong_scenario":
        options = {"position_source": "simulation", "scenario_id": "other"}
    elif mode == "simulation_in_gps_collection":
        db.tracking_positions.docs[0]["source"] = "simulation"
    elif mode == "expired_simulation":
        options = {"position_source": "simulation", "scenario_id": "demo"}
        simulated["expires_at"] = now - timedelta(seconds=1)
    payload = fleet.IncidentInput(kind="panne", description="moteur bloque", **options)
    location = fleet._breakdown_position(db, db.orders.docs[0], payload, now, None)
    if mode == "default_gps":
        assert location["source"] == "gps"
        assert location["latitude"] == gps["latitude"]
    elif mode == "simulation":
        assert location["source"] == "simulation"
        assert location["latitude"] == 34.1
        assert location["scenario_id"] == "demo"
        assert location["tracking_order_id"] == "cargo"
    else:
        assert location is None  # Never fall back to another source or scenario.


def test_explicit_incident_coordinates_take_precedence_over_simulation_source(scenario):
    db, _ = tracking_fix(scenario)
    payload = fleet.IncidentInput(kind="panne", description="moteur bloque", position_source="simulation", latitude=35, longitude=-6)
    location = fleet._breakdown_position(db, db.orders.docs[0], payload, datetime.now(timezone.utc), None)
    assert location["source"] == "explicit"
    assert location["latitude"] == 35
    assert "scenario_id" not in location


def test_rescue_proposal_requires_compatible_zone_for_every_order(scenario):
    db, request, manager = scenario
    db.orders.docs[0]["zone"] = "CASA-CENTRE"
    db.orders.docs.append({**db.orders.docs[0], "_id": "second-zone", "quantity": 1, "zone": "CASA-NORD"})
    db.vehicles.docs[0].update(capacity=12, zones=["CASA-CENTRE"])
    before = deepcopy(db.rescue_missions.docs)
    result = fleet.propose_rescue(fleet.RescueInput(incident_id="incident"), request, Response(), manager)
    assert result["status"] == "blocked"
    assert db.rescue_missions.docs == before
    assert "rescue_id" not in db.vehicles.docs[0]
    db.vehicles.docs[0]["zones"].append("CASA-NORD")
    result = fleet.propose_rescue(fleet.RescueInput(incident_id="incident"), request, Response(), manager)
    assert result["status"] == "proposed"
    assert set(result["orders"]) == {"cargo", "second-zone"}


def test_rescue_approval_revalidates_zone_changed_after_proposal(scenario):
    db, request, manager = scenario
    db.orders.docs[0]["zone"] = "CASA-CENTRE"
    db.vehicles.docs[0]["zones"] = ["CASA-CENTRE"]
    proposal = fleet.propose_rescue(fleet.RescueInput(incident_id="incident"), request, Response(), manager)
    assert proposal["status"] == "proposed"
    db.vehicles.docs[0]["zones"] = ["CASA-NORD"]
    before_stock = deepcopy(db.stocks.docs)
    with pytest.raises(HTTPException) as error:
        approve(scenario, proposal["rescue_id"])
    assert error.value.status_code == 409
    assert "Zones" in error.value.detail
    assert db.rescue_missions.find_one({"_id": proposal["rescue_id"]})["status"] == "proposed"
    assert "rescue_id" not in db.vehicles.docs[0]
    assert "rescue_id" not in db.users.docs[0]
    assert "rescue_id" not in db.incidents.docs[0]
    assert db.notifications.docs == []
    assert db.stocks.docs == before_stock
