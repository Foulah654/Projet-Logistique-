from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from backend.auth import check_write_request, token_digest
from backend.orders import OrderInput, order_fingerprint, order_identifier
from backend.fleet import DriverInput, VehicleInput
from backend.routing import RoutePlanInput, build_matrix, haversine_km, solve_order
from backend.prediction import TravelInput, estimate_duration, evaluate_history, evaluate_routing_strategies
from backend.security import hash_password, verify_password


def make_request(headers: list[tuple[bytes, bytes]]) -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/orders",
            "headers": headers,
            "client": ("127.0.0.1", 50000),
        }
    )


def test_write_request_requires_routewise_header() -> None:
    with pytest.raises(HTTPException) as error:
        check_write_request(make_request([]))

    assert error.value.status_code == 403


def test_write_request_rejects_unknown_origin() -> None:
    request = make_request(
        [
            (b"x-routewise-request", b"1"),
            (b"origin", b"https://evil.example"),
        ]
    )

    with pytest.raises(HTTPException) as error:
        check_write_request(request)

    assert error.value.status_code == 403


def test_argon2id_password_round_trip() -> None:
    password = "RouteWise-test-password"
    stored_hash = hash_password(password)

    assert stored_hash.startswith("$argon2id$")
    assert verify_password(password, stored_hash)
    assert not verify_password("wrong-password", stored_hash)


def test_order_window_is_aware_and_in_the_right_order() -> None:
    start = datetime.now(timezone.utc).replace(microsecond=0)
    order = OrderInput(
        request_id=uuid4(),
        product_code="PRD-001",
        quantity=2,
        address="10 rue de Casablanca",
        city="Casablanca",
        window_start=start,
        window_end=start + timedelta(hours=1),
    )

    assert order.window_start.tzinfo is not None


def test_token_digest_is_one_way_length_and_deterministic() -> None:
    token = "demo-token"
    digest = token_digest(token)

    assert digest == token_digest(token)
    assert digest != token
    assert len(digest) == 64


def test_order_idempotency_is_stable_and_scoped_to_client() -> None:
    request_id = uuid4()

    assert order_identifier("client-a", request_id) == order_identifier(
        "client-a", request_id
    )
    assert order_identifier("client-a", request_id) != order_identifier(
        "client-b", request_id
    )


def test_order_fingerprint_ignores_only_request_id() -> None:
    start = datetime.now(timezone.utc).replace(microsecond=0)
    first = OrderInput(
        request_id=uuid4(),
        product_code="PRD-001",
        quantity=1,
        address="10 rue de Casablanca",
        city="Casablanca",
        window_start=start,
        window_end=start + timedelta(hours=1),
    )
    second = first.model_copy(update={"request_id": uuid4()})
    changed = first.model_copy(update={"quantity": 2})

    assert order_fingerprint(first) == order_fingerprint(second)
    assert order_fingerprint(first) != order_fingerprint(changed)


def test_order_coordinates_must_be_a_complete_valid_pair() -> None:
    start = datetime.now(timezone.utc).replace(microsecond=0)
    common = {
        "request_id": uuid4(),
        "product_code": "PRD-001",
        "quantity": 1,
        "address": "10 rue de Casablanca",
        "city": "Casablanca",
        "window_start": start,
        "window_end": start + timedelta(hours=1),
    }

    with pytest.raises(ValueError):
        OrderInput(**common, latitude=33.58)
    with pytest.raises(ValueError):
        OrderInput(**common, latitude=91, longitude=-7.62)


def test_driver_input_cannot_self_assign_a_privileged_role() -> None:
    with pytest.raises(ValueError):
        DriverInput(
            name="Driver",
            email="driver@example.com",
            password="Driver-test-password-2026!",
            role="responsable",
        )


def test_vehicle_capacity_and_zone_contract() -> None:
    vehicle = VehicleInput(
        code="VEH-CASA-TEST",
        depot_code="DEP-CASA",
        capacity=50,
        zones=["CASA-CENTRE"],
    )

    assert vehicle.capacity == 50
    assert vehicle.zones == ["CASA-CENTRE"]


def test_demo_matrix_is_symmetric_and_has_zero_diagonal() -> None:
    locations = [(-7.625, 33.580), (-7.61, 33.59)]
    distances, durations = build_matrix(locations)

    assert distances[0][0] == 0
    assert distances[0][1] == distances[1][0]
    assert durations[0][1] > 0
    assert haversine_km(locations[0], locations[1]) > 0


def test_solver_uses_hard_time_windows_and_service_time() -> None:
    distances = [[0, 10, 10], [10, 0, 10], [10, 10, 0]]
    durations = distances
    sequence, arrivals = solve_order(
        ["order-a", "order-b"],
        distances,
        durations,
        [(0, 100), (10, 20), (30, 50)],
    )

    assert sequence == [0, 1]
    assert 20 <= arrivals[0] <= 30
    assert 40 <= arrivals[1] <= 50
    with pytest.raises(HTTPException):
        solve_order(["order-a", "order-b"], distances, durations, [(0, 100), (0, 5), (0, 5)])


def test_route_plan_accepts_multiple_vehicles_but_requires_one_selector() -> None:
    plan = RoutePlanInput(vehicle_codes=["VEH-CASA-01", "VEH-CASA-02"], order_ids=["order-a"])
    assert plan.selected_vehicle_codes == ["VEH-CASA-01", "VEH-CASA-02"]
    with pytest.raises(ValueError):
        RoutePlanInput(vehicle_code="VEH-CASA-01", vehicle_codes=["VEH-CASA-02"], order_ids=["order-a"])


def test_simulated_prediction_has_fallback_and_evaluation_metrics() -> None:
    estimate = estimate_duration(
        TravelInput(
            origin_city="Casablanca",
            destination_city="Rabat",
            departure_hour=8,
            distance_km=92,
        )
    )
    evaluation = evaluate_history()

    assert estimate["simulated"] is True
    assert estimate["median_minutes"] > 0
    assert estimate["p90_minutes"] >= estimate["median_minutes"]
    assert evaluation["chronological_split"]["test"] > 0
    assert 0 <= evaluation["metrics"]["p90_empirical_coverage"] <= 1
    assert evaluation["p90_calibration"]["test_not_used_for_calibration"] is True


def test_routing_evaluation_uses_realized_durations_and_renamed_metrics() -> None:
    evaluation = evaluate_routing_strategies()
    baseline = evaluation["strategies"]["baseline_median"]
    model = evaluation["strategies"]["trained_calibrated_gradient_boosting"]

    assert evaluation["historical_distance_km_total"] == 1283.0
    assert baseline["orders_unserved"] == 0
    assert "true_delay_minutes_total" in baseline
    assert baseline["orders_on_time"] == 11
    assert baseline["orders_served"] == 12
    assert baseline["on_time_served_rate"] == round(11 / 12, 3)
    assert baseline["on_time_global_rate"] == round(11 / 12, 3)
    assert model["orders_on_time"] == 11
    assert model["orders_served"] == 11
    assert model["on_time_served_rate"] == 1.0
    assert model["on_time_global_rate"] == round(11 / 12, 3)
    assert "p90_empirical_coverage" in model
    assert all("realized_travel_minutes" in item for item in baseline["execution_sample"])
    assert model["distance_km_total"] < baseline["distance_km_total"]
    assert evaluation["multi_stop_demo"]["orders"] == 4
