from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError
from pymongo.errors import DuplicateKeyError

from backend.tracking import (PositionInput, ensure_tracking_indexes, locate,
                              publish, revoke, router, latest_driver_position,
                              mission_eta, SimulationInput, simulate, fleet_overview,
                              env_seconds, TTL_SECONDS, SIMULATION_TTL_SECONDS,
                              MIN_INTERVAL_SECONDS, POLL_INTERVAL_SECONDS)


@pytest.fixture
def context():
    db = MagicMock()
    db.orders.find_one.return_value = {
        "_id": "mission", "driver_id": "driver", "client_id": "client", "status": "in_transit",
    }
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(database=db)))
    return db, request, Response(), {"_id": "driver", "role": "chauffeur"}


def fix(**changes):
    return PositionInput(**{ "latitude": 33.57, "longitude": -7.59, "accuracy": 10,
                            "captured_at": datetime.now(timezone.utc), "consent": True, **changes})


@pytest.mark.parametrize("changes", [
    {"latitude": 91}, {"longitude": -181}, {"accuracy": -1}, {"accuracy": 1001},
    {"latitude": float("nan")}, {"longitude": float("inf")},
    {"captured_at": datetime.now()}, {"consent": "true"}, {"source": "simulation"},
])
def test_input_validation(changes):
    with pytest.raises(ValidationError):
        fix(**changes)


def test_publication_is_scoped_atomic_and_minimal(context):
    db, request, response, user = context
    assert publish("mission", fix(), request, response, user)["shared"]
    query, update = db.tracking_positions.update_one.call_args.args
    assert query["_id"] == "mission" and "$or" in query
    record = update["$set"]
    assert "consent" not in record
    assert record["expires_at"] - record["received_at"] == timedelta(seconds=TTL_SECONDS)
    assert response.headers["Cache-Control"] == "no-store"
    assert db.orders.find_one.call_args.args[0] == {"_id": "mission", "driver_id": "driver"}


@pytest.mark.parametrize("changes", [
    {"consent": False}, {"captured_at": datetime.now(timezone.utc) - timedelta(minutes=2)},
    {"captured_at": datetime.now(timezone.utc) + timedelta(minutes=1)},
])
def test_rejected_fix_does_not_write(context, changes):
    db, request, response, user = context
    with pytest.raises(HTTPException) as error:
        publish("mission", fix(**changes), request, response, user)
    assert error.value.status_code == 422
    db.tracking_positions.update_one.assert_not_called()


@pytest.mark.parametrize("status", ["loaded", "incident", "delivered", "cancelled"])
def test_no_tracking_outside_active_mission(context, status):
    db, request, response, user = context
    db.orders.find_one.return_value["status"] = status
    with pytest.raises(HTTPException) as error:
        publish("mission", fix(), request, response, user)
    assert error.value.status_code == 409
    assert locate("mission", request, response, user)["position"] is None
    db.tracking_positions.find_one.assert_not_called()


def test_frequency_conflict(context):
    db, request, response, user = context
    db.tracking_positions.update_one.side_effect = DuplicateKeyError("duplicate")
    with pytest.raises(HTTPException) as error:
        publish("mission", fix(), request, response, user)
    assert error.value.status_code == 429


def test_client_privacy_and_expiry_filter(context):
    db, request, response, _ = context
    db.tracking_positions.find_one.return_value = None
    assert locate("mission", request, response, {"_id": "client", "role": "client"})["position"] is None
    assert db.orders.find_one.call_args.args[0] == {"_id": "mission", "client_id": "client"}
    query = db.tracking_positions.find_one.call_args.args[0]
    assert query["driver_id"] == "driver" and "$gt" in query["expires_at"]
    db.orders.find_one.return_value = None
    with pytest.raises(HTTPException) as error:
        locate("mission", request, response, {"_id": "other", "role": "client"})
    assert error.value.status_code == 404


def test_responsable_response_omits_identity(context):
    db, request, response, _ = context
    db.tracking_positions.find_one.return_value = {
        "latitude": 1, "longitude": 2, "accuracy": 3,
        "captured_at": datetime.now(timezone.utc), "expires_at": datetime.now(timezone.utc),
        "driver_id": "secret", "_id": "secret",
    }
    result = locate("mission", request, response, {"_id": "manager", "role": "responsable"})
    assert "driver_id" not in result["position"] and "_id" not in result["position"]


def test_revoke_and_ttl(context):
    db, request, response, user = context
    revoke("mission", request, response, user)
    db.tracking_positions.delete_one.assert_called_once_with({"_id": "mission", "driver_id": "driver"})
    ensure_tracking_indexes(db)
    db.tracking_positions.create_index.assert_any_call("expires_at", expireAfterSeconds=0)
    db.tracking_simulations.create_index.assert_any_call("expires_at", expireAfterSeconds=0)


def test_route_dependencies():
    for route in router.routes:
        names = {dependency.call.__name__ for dependency in route.dependant.dependencies}
        if route.methods & {"PUT", "DELETE"}:
            role = "require_responsable" if route.path.startswith("/tracking/simulation/") else "require_chauffeur"
            assert {"check_write_request", role} <= names
        elif route.path == "/tracking/fleet/overview":
            assert "require_responsable" in names
        else:
            assert "current_user" in names


def route_fixture(db, now):
    orders = [
        {"_id": "done", "status": "delivered", "driver_id": "driver", "route_id": "route"},
        {"_id": "first", "status": "in_transit", "driver_id": "driver", "route_id": "route",
         "latitude": 33.6, "longitude": -7.6, "window_start": now + timedelta(minutes=40),
         "window_end": now + timedelta(minutes=45)},
        {"_id": "last", "status": "loaded", "driver_id": "driver", "route_id": "route",
         "latitude": 33.7, "longitude": -7.7, "window_start": now,
         "window_end": now + timedelta(minutes=55)},
    ]
    db.orders.find.return_value = orders
    db.routes.find_one.return_value = {"_id": "route", "stops": [
        {"order_id": "done", "sequence": 1, "service_minutes": 10},
        {"order_id": "first", "sequence": 2, "service_minutes": 10},
        {"order_id": "last", "sequence": 3, "service_minutes": 15},
    ]}
    position = {"_id": "first", "latitude": 33.5, "longitude": -7.5, "source": "gps",
                "accuracy": 10, "captured_at": now, "expires_at": now + timedelta(seconds=120)}
    return orders, position


def test_eta_propagates_waiting_service_to_last_stop(context, monkeypatch):
    from backend import tracking
    db, _, _, _ = context
    now = datetime.now(timezone.utc)
    orders, position = route_fixture(db, now)
    matrix = MagicMock(return_value=([], [[0, 5, 99], [5, 0, 20], [99, 20, 0]], "osrm", None))
    monkeypatch.setattr(tracking.road_service, "matrix", matrix)
    monkeypatch.setattr(tracking.road_service, "route", lambda points: {
        "geometry": {"type": "LineString", "coordinates": points}, "source": "osrm", "warning": None})
    result = mission_eta(db, orders[1], position, now=now)
    first, last = result["stops"]
    assert first["arrival_at"] == now + timedelta(minutes=5)
    assert first["waiting_minutes"] == 25
    assert first["completion_at"] == now + timedelta(minutes=40)
    assert last["arrival_at"] == now + timedelta(minutes=60)
    assert last["completion_at"] == now + timedelta(minutes=75)
    assert last["late_minutes"] == 20
    assert result["last_stop_completion_at"] == last["completion_at"]
    assert (result["completed"], result["total"], result["remaining"]) == (1, 3, 2)
    assert matrix.call_args.args[0] == [[-7.5, 33.5], [-7.6, 33.6], [-7.7, 33.7]]


@pytest.mark.parametrize("problem", ["expired", "missing", "incident", "coordinates"])
def test_eta_never_invents_progress_through_missing_data(context, monkeypatch, problem):
    from backend import tracking
    db, _, _, _ = context
    now = datetime.now(timezone.utc)
    orders, position = route_fixture(db, now)
    if problem == "expired":
        position["expires_at"] = now
    elif problem == "missing":
        position = None
    elif problem == "incident":
        orders[2]["status"] = "incident"
    else:
        del orders[2]["longitude"]
    provider = MagicMock()
    monkeypatch.setattr(tracking.road_service, "matrix", provider)
    result = mission_eta(db, orders[1], position, now=now)
    assert result["warning"] and not result["stops"]
    assert result["last_stop_completion_at"] is None
    provider.assert_not_called()


def test_eta_provider_failure_and_provenance(context, monkeypatch):
    from backend import tracking
    db, _, _, _ = context
    now = datetime.now(timezone.utc)
    orders, position = route_fixture(db, now)
    provider = MagicMock(side_effect=tracking.RoutingUnavailable("offline"))
    monkeypatch.setattr(tracking.road_service, "matrix", provider)
    assert mission_eta(db, orders[1], position, now=now)["warning"] == "offline"
    provider.side_effect = None
    provider.return_value = ([], [[0, 1, 1]] * 3, "simulation", "fallback")
    monkeypatch.setattr(tracking.road_service, "route", lambda points: {
        "geometry": {"type": "LineString", "coordinates": points}, "source": "osrm", "warning": None})
    result = mission_eta(db, orders[1], position, now=now)
    assert result["source"] == "mixed_simulation"
    assert result["position_source"] == "gps"
    assert result["warning"] == "fallback"


def test_latest_driver_position_defaults_only_to_active_gps(context):
    db, _, _, _ = context
    now = datetime.now(timezone.utc)
    _, position = route_fixture(db, now)
    db.orders.find.return_value = [{"_id": "first"}]
    db.tracking_positions.find_one.return_value = position
    result = latest_driver_position(db, "driver", now=now)
    assert result["location"]["coordinates"] == [-7.5, 33.5]
    query = db.tracking_positions.find_one.call_args.args[0]
    assert query["source"] == "gps" and query["_id"] == {"$in": ["first"]}
    assert query["expires_at"] == {"$gt": now}
    assert db.tracking_positions.find_one.call_args.kwargs["sort"] == [("received_at", -1)]
    db.tracking_simulations.find_one.assert_not_called()


def test_latest_simulation_is_explicit_and_never_reads_gps(context):
    db, _, _, _ = context
    with pytest.raises(ValueError):
        latest_driver_position(db, "driver", source="simulation")
    db.orders.find.return_value = [{"_id": "mission"}]
    db.tracking_simulations.find_one.return_value = None
    assert latest_driver_position(db, "driver", source="simulation", scenario_id="demo") is None
    query = db.tracking_simulations.find_one.call_args.args[0]
    assert query["source"] == "simulation" and query["scenario_id"] == "demo"
    db.tracking_positions.find_one.assert_not_called()


def test_latest_position_rejects_completed_or_reassigned_mission(context):
    db, _, _, _ = context
    db.orders.find.return_value = []
    assert latest_driver_position(db, "driver") is None
    db.tracking_positions.find_one.assert_not_called()
    assert db.orders.find.call_args.args[0] == {"driver_id": "driver", "status": "in_transit"}


def test_simulation_storage_separated_from_gps(context):
    db, request, response, _ = context
    result = simulate("demo", "mission", SimulationInput(latitude=33, longitude=-7), request,
                      response, {"_id": "manager", "role": "responsable"})
    assert result["source"] == "simulation" and result["ttl_seconds"] == SIMULATION_TTL_SECONDS
    query, update = db.tracking_simulations.update_one.call_args.args
    assert query == {"_id": "demo:mission"}
    assert update["$set"]["driver_id"] == "driver"
    record = update["$set"]
    assert record["scenario_id"] == "demo" and record["accuracy"] == 0
    assert record["captured_at"].tzinfo is not None
    assert record["expires_at"] - record["captured_at"] == timedelta(seconds=SIMULATION_TTL_SECONDS)
    db.tracking_positions.update_one.assert_not_called()
    with pytest.raises(ValidationError):
        SimulationInput(latitude=33, longitude=-7, source="gps")


def test_client_eta_does_not_leak_other_stops(context, monkeypatch):
    from backend import tracking
    db, request, response, _ = context
    now = datetime.now(timezone.utc)
    _, position = route_fixture(db, now)
    db.tracking_positions.find_one.return_value = position
    monkeypatch.setattr(tracking, "mission_eta", lambda *args: {
        "stops": [{"order_id": "mission", "completion_at": now,
                   "geometry": "private-geometry", "history": ["private-history"], "sequence": 5},
                  {"order_id": "private"}],
        "source": "osrm", "position_source": "gps", "computed_at": now, "warning": None,
        "geometry": {"private": "geometry"}, "completed": 1, "total": 5,
        "history": ["private-history"], "replan_recommended": True,
    })
    result = locate("mission", request, response, {"_id": "client", "role": "client"})
    assert result["eta"]["stop"]["order_id"] == "mission"
    assert "geometry" not in result["eta"] and "stops" not in result["eta"]
    assert "total" not in result["eta"]
    assert "history" not in result["eta"] and "replan_recommended" not in result["eta"]
    assert set(result["eta"]["stop"]) == {"order_id", "completion_at"}


def test_overview_requires_explicit_simulation_scenario(context):
    _, request, response, _ = context
    with pytest.raises(HTTPException) as error:
        fleet_overview(request, response, source="simulation", scenario_id=None,
                       user={"_id": "manager", "role": "responsable"})
    assert error.value.status_code == 422


def test_client_can_use_shared_fix_only_within_same_route(context, monkeypatch):
    from backend import tracking
    db, request, response, _ = context
    now = datetime.now(timezone.utc)
    _, position = route_fixture(db, now)
    db.orders.find_one.side_effect = [
        {"_id": "mission", "route_id": "route", "driver_id": "driver", "status": "in_transit"},
        {"_id": "first", "route_id": "route", "driver_id": "driver", "status": "in_transit"},
    ]
    db.tracking_positions.find_one.return_value = None
    monkeypatch.setattr(tracking, "latest_driver_position", lambda *args: {**position, "order_id": "first"})
    monkeypatch.setattr(tracking, "mission_eta", lambda *args: {
        "stops": [], "source": "osrm", "position_source": "gps", "computed_at": now, "warning": None,
    })
    assert locate("mission", request, response, {"_id": "client", "role": "client"})["position"]
    assert db.orders.find_one.call_args.args[0] == {
        "_id": "first", "route_id": "route", "driver_id": "driver", "status": "in_transit"}
    db.orders.find_one.side_effect = [
        {"_id": "mission", "route_id": "route", "driver_id": "driver", "status": "in_transit"}, None,
    ]
    assert locate("mission", request, response, {"_id": "client", "role": "client"})["position"] is None


@pytest.fixture
def http_app(context):
    pytest.importorskip("httpx")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from backend.auth import current_user
    db, _, _, _ = context
    app = FastAPI()
    app.state.database = db
    app.include_router(router)
    with TestClient(app) as client:
        yield client, app, db, current_user


@pytest.mark.parametrize("role", ["client", "chauffeur"])
def test_http_simulation_and_fleet_require_responsable(http_app, role):
    client, app, db, auth = http_app
    app.dependency_overrides[auth] = lambda: {"_id": "user", "role": role}
    assert client.get("/tracking/fleet/overview").status_code == 403
    assert client.put("/tracking/simulation/demo/mission", json={"latitude": 33, "longitude": -7},
                      headers={"X-RouteWise-Request": "1"}).status_code == 403
    db.tracking_simulations.update_one.assert_not_called()


def test_http_no_session_and_no_csrf(http_app):
    client, app, _, auth = http_app
    assert client.get("/tracking/fleet/overview").status_code == 401
    app.dependency_overrides[auth] = lambda: {"_id": "manager", "role": "responsable"}
    assert client.put("/tracking/simulation/demo/mission", json={"latitude": 33, "longitude": -7}).status_code == 403


def test_http_simulation_and_overview_contract(http_app):
    client, app, db, auth = http_app
    app.dependency_overrides[auth] = lambda: {"_id": "manager", "role": "responsable"}
    response = client.put("/tracking/simulation/demo/mission", json={"latitude": 33, "longitude": -7},
                          headers={"X-RouteWise-Request": "1"})
    assert response.status_code == 200
    assert response.json()["position"]["source"] == "simulation"
    assert response.headers["cache-control"] == "no-store"
    db.orders.find.return_value.limit.return_value = []
    response = client.get("/tracking/fleet/overview?source=simulation&scenario_id=demo")
    assert response.status_code == 200
    assert response.json()["items"] == [] and response.json()["source"] == "simulation"
    assert client.get("/tracking/fleet/overview?source=simulation").status_code == 422
    assert client.get("/tracking/fleet/overview?source=unknown").status_code == 422


def test_config_uses_environment_with_validation(monkeypatch):
    monkeypatch.delenv("TRACKING_TEST_SECONDS", raising=False)
    assert env_seconds("TRACKING_TEST_SECONDS", 40, 15, 900) == 40
    monkeypatch.setenv("TRACKING_TEST_SECONDS", "75")
    assert env_seconds("TRACKING_TEST_SECONDS", 40, 15, 900) == 75
    for invalid in ["0", "-1", "901", "nan", "10.5", ""]:
        monkeypatch.setenv("TRACKING_TEST_SECONDS", invalid)
        with pytest.raises(ValueError):
            env_seconds("TRACKING_TEST_SECONDS", 40, 15, 900)


def test_http_config_exposes_actual_timers_and_requires_session(http_app):
    client, app, _, auth = http_app
    assert client.get("/tracking/settings/config").status_code == 401
    app.dependency_overrides[auth] = lambda: {"_id": "driver", "role": "chauffeur"}
    response = client.get("/tracking/settings/config")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["ttl_seconds"] == TTL_SECONDS
    assert data["min_interval_seconds"] == MIN_INTERVAL_SECONDS
    assert data["poll_interval_seconds"] == POLL_INTERVAL_SECONDS
    assert data["publish_interval_seconds"] >= MIN_INTERVAL_SECONDS
    assert data["simulation_ttl_seconds"] == SIMULATION_TTL_SECONDS


@pytest.mark.parametrize("late,threshold,expected", [(9, 10, False), (10, 10, True), (11, 10, True), (11, 20, False)])
def test_replan_recommendation_threshold_inclusive(context, monkeypatch, late, threshold, expected):
    from backend import tracking
    db, _, _, _ = context
    now = datetime.now(timezone.utc)
    orders, position = route_fixture(db, now)
    orders[2]["window_end"] = now + timedelta(minutes=75 - late)
    monkeypatch.setattr(tracking, "REPLAN_LATE_MINUTES", threshold)
    monkeypatch.setattr(tracking.road_service, "matrix", lambda points: (
        [], [[0, 5, 99], [5, 0, 20], [99, 20, 0]], "osrm", None))
    monkeypatch.setattr(tracking.road_service, "route", lambda points: {
        "geometry": {"type": "LineString", "coordinates": points}, "source": "osrm", "warning": None})
    result = mission_eta(db, orders[1], position, now=now)
    assert result["replan_recommended"] is expected
    assert result["replan_late_threshold_minutes"] == threshold
    position["expires_at"] = now
    assert mission_eta(db, orders[1], position, now=now)["replan_recommended"] is False


def test_rescue_eta_includes_all_manifest_stops_and_services(context, monkeypatch):
    from backend import tracking
    db, _, _, _ = context
    now = datetime.now(timezone.utc)
    orders, position = route_fixture(db, now)
    for order in orders:
        order.pop("route_id", None)
        order["rescue_id"] = "rescue"
    orders[2]["status"] = "in_transit"
    db.rescue_missions.find_one.return_value = {
        "_id": "rescue", "driver_id": "driver", "status": "transferred",
        "order_ids": ["done", "first", "last"],
    }
    matrix = MagicMock(return_value=([], [[0, 5, 99], [5, 0, 20], [99, 20, 0]], "osrm", None))
    monkeypatch.setattr(tracking.road_service, "matrix", matrix)
    monkeypatch.setattr(tracking.road_service, "route", lambda points: {
        "geometry": {"type": "LineString", "coordinates": points}, "source": "osrm", "warning": None})
    result = mission_eta(db, orders[1], position, now=now)
    assert [stop["order_id"] for stop in result["stops"]] == ["first", "last"]
    assert result["stops"][0]["completion_at"] == now + timedelta(minutes=40)
    assert result["stops"][1]["completion_at"] == now + timedelta(minutes=70)
    assert result["last_stop_completion_at"] == now + timedelta(minutes=70)
    assert (result["completed"], result["remaining"], result["total"]) == (1, 2, 3)
    assert result["rescue_id"] == "rescue" and result["route_id"] is None
    assert result["stop_order_source"] == "rescue_manifest"
    assert db.orders.find.call_args.args[0] == {
        "_id": {"$in": ["done", "first", "last"]}, "driver_id": "driver", "rescue_id": "rescue"}
    db.rescue_missions.find_one.assert_called_once_with({
        "_id": "rescue", "driver_id": "driver", "status": "transferred"})
    db.routes.find_one.assert_not_called()


@pytest.mark.parametrize("problem", ["missing_manifest", "wrong_membership", "changed_assignment"])
def test_rescue_never_falls_back_to_incomplete_single_order_eta(context, monkeypatch, problem):
    from backend import tracking
    db, _, _, _ = context
    now = datetime.now(timezone.utc)
    orders, position = route_fixture(db, now)
    order = {**orders[1], "rescue_id": "rescue"}
    order.pop("route_id")
    db.rescue_missions.find_one.return_value = {
        "_id": "rescue", "order_ids": ["first", "last"], "driver_id": "driver", "status": "transferred"}
    if problem == "missing_manifest":
        db.rescue_missions.find_one.return_value = None
    elif problem == "wrong_membership":
        db.rescue_missions.find_one.return_value["order_ids"] = ["other"]
    else:
        db.orders.find.return_value = [order]
    provider = MagicMock()
    monkeypatch.setattr(tracking.road_service, "matrix", provider)
    result = mission_eta(db, order, position, now=now)
    assert result["warning"] and result["stops"] == []
    assert result["last_stop_completion_at"] is None
    provider.assert_not_called()


def test_rescue_shared_position_is_scoped_to_same_rescue(context, monkeypatch):
    from backend import tracking
    db, request, response, _ = context
    now = datetime.now(timezone.utc)
    _, position = route_fixture(db, now)
    mission = {"_id": "mission", "rescue_id": "rescue", "driver_id": "driver", "status": "in_transit"}
    db.orders.find_one.side_effect = [mission, None]
    db.tracking_positions.find_one.return_value = None
    monkeypatch.setattr(tracking, "latest_driver_position", lambda *args: {**position, "order_id": "first"})
    result = locate("mission", request, response, {"_id": "client", "role": "client"})
    assert result["position"] is None and result["eta"] is None
    assert db.orders.find_one.call_args.args[0] == {
        "_id": "first", "rescue_id": "rescue", "driver_id": "driver", "status": "in_transit"}


def test_schedule_delay_triggers_replan_with_wide_windows_and_clears_on_updated_plan(context, monkeypatch):
    from backend import tracking
    db, _, _, _ = context
    now = datetime.now(timezone.utc)
    orders, position = route_fixture(db, now)
    orders[1]["window_end"] = now + timedelta(minutes=100)
    orders[2]["window_end"] = now + timedelta(minutes=120)
    planned = db.routes.find_one.return_value["stops"]
    planned[1].update(planning_start=now, service_completion_minutes_from_plan_start=40)
    planned[2].update(planning_start=now, service_completion_minutes_from_plan_start=65)
    monkeypatch.setattr(tracking, "REPLAN_LATE_MINUTES", 10)
    monkeypatch.setattr(tracking.road_service, "matrix", lambda points: (
        [], [[0, 5, 99], [5, 0, 20], [99, 20, 0]], "osrm", None))
    monkeypatch.setattr(tracking.road_service, "route", lambda points: {
        "geometry": {"type": "LineString", "coordinates": points}, "source": "osrm", "warning": None})
    result = mission_eta(db, orders[1], position, now=now)
    assert [stop["late_minutes"] for stop in result["stops"]] == [0, 0]
    assert [stop["schedule_delay_minutes"] for stop in result["stops"]] == [0, 10]
    assert result["stops"][1]["scheduled_completion_at"] == now + timedelta(minutes=65)
    assert result["replan_recommended"] is True
    # A newly published feasible reference clears the recommendation.
    planned[2]["service_completion_minutes_from_plan_start"] = 75
    updated = mission_eta(db, orders[1], position, now=now)
    assert [stop["schedule_delay_minutes"] for stop in updated["stops"]] == [0, 0]
    assert updated["replan_recommended"] is False


def test_absent_schedule_is_not_invented(context, monkeypatch):
    from backend import tracking
    db, _, _, _ = context
    now = datetime.now(timezone.utc)
    orders, position = route_fixture(db, now)
    monkeypatch.setattr(tracking.road_service, "matrix", lambda points: (
        [], [[0, 5, 99], [5, 0, 20], [99, 20, 0]], "osrm", None))
    monkeypatch.setattr(tracking.road_service, "route", lambda points: {
        "geometry": {"type": "LineString", "coordinates": points}, "source": "osrm", "warning": None})
    result = mission_eta(db, orders[1], position, now=now)
    assert all(stop["schedule_delay_minutes"] is None for stop in result["stops"])


@pytest.mark.parametrize("accuracy,suspended", [(200, False), (200.1, True), (1000, True)])
def test_eta_accuracy_limit_preserves_measurement(context, monkeypatch, accuracy, suspended):
    from backend import tracking
    db, _, _, _ = context
    now = datetime.now(timezone.utc)
    orders, position = route_fixture(db, now)
    position["accuracy"] = accuracy
    provider = MagicMock(return_value=([], [[0, 5, 99], [5, 0, 20], [99, 20, 0]], "osrm", None))
    monkeypatch.setattr(tracking.road_service, "matrix", provider)
    monkeypatch.setattr(tracking.road_service, "route", lambda points: {
        "geometry": {"type": "LineString", "coordinates": points}, "source": "osrm", "warning": None})
    result = mission_eta(db, orders[1], position, now=now)
    assert position["accuracy"] == accuracy
    if suspended:
        assert "200 m" in result["warning"]
        assert result["stops"] == [] and result["geometry"] is None
        assert result["last_stop_completion_at"] is None and result["replan_recommended"] is False
        provider.assert_not_called()
    else:
        assert len(result["stops"]) == 2
        provider.assert_called_once()
