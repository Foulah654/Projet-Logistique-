import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from types import SimpleNamespace

import pytest

from backend.road import RoadService, RoutingUnavailable
from backend.routing import eligibility_reasons, solve_order
from backend import routing


class Reply:
    def __init__(self, data):
        self.raw = json.dumps(data).encode()
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass
    def read(self, limit):
        return self.raw[:limit]


def test_osrm_lon_lat_units_and_cache(monkeypatch):
    monkeypatch.setenv("OSRM_BASE_URL", "http://localhost:5000")
    service = RoadService()
    data = {"code": "Ok", "distances": [[0, 1200], [1400, 0]], "durations": [[0, 61], [120, 0]]}
    with patch("backend.road.urlopen", return_value=Reply(data)) as call:
        first = service.matrix([(-7.62, 33.58), (-7.60, 33.60)])
        assert first[:3] == ([[0, 1200], [1400, 0]], [[0, 2], [2, 0]], "osrm")
        assert "-7.620000,33.580000;-7.600000,33.600000" in call.call_args.args[0]
        service.matrix([(-7.62, 33.58), (-7.60, 33.60)])
        assert call.call_count == 1


def test_no_provider_is_explicit_simulation(monkeypatch):
    monkeypatch.setenv("OSRM_BASE_URL", "")
    monkeypatch.setenv("ROUTING_ALLOW_SIMULATION", "true")
    result = RoadService().matrix([(-7.62, 33.58), (-7.60, 33.60)])
    assert result[2] == "simulation"
    assert "non configure" in result[3]


def test_routing_failure_without_fallback(monkeypatch):
    monkeypatch.setenv("OSRM_BASE_URL", "http://localhost:5000")
    monkeypatch.setenv("ROUTING_ALLOW_SIMULATION", "false")
    with patch("backend.road.urlopen", side_effect=TimeoutError):
        with pytest.raises(RoutingUnavailable):
            RoadService().matrix([(0, 0), (1, 1)])


def test_unreachable_osrm_cells_are_never_zero(monkeypatch):
    monkeypatch.setenv("OSRM_BASE_URL", "http://localhost:5000")
    monkeypatch.setenv("ROUTING_ALLOW_SIMULATION", "false")
    with patch("backend.road.urlopen", return_value=Reply({"code": "Ok", "distances": [[0, None], [None, 0]], "durations": [[0, None], [None, 0]]})):
        with pytest.raises(RoutingUnavailable):
            RoadService().matrix([(0, 0), (1, 1)])


def test_actual_missing_assignment_and_expired_window_explained():
    now = datetime.now(timezone.utc)
    reasons = eligibility_reasons({"status": "stock_reserved", "window_start": now-timedelta(days=2), "window_end": now-timedelta(days=1)}, None, now)
    assert set(reasons) == {"chauffeur_non_affecte", "vehicule_non_affecte", "creneau_expire", "coordonnees_manquantes_ou_invalides"}


def test_replan_solver_ends_at_depot_not_current_position():
    distances = [[0, 100, 300], [100, 0, 200], [300, 200, 0]]
    sequence, arrivals = solve_order(["order"], distances, [[0, 5, 15], [5, 0, 10], [15, 10, 0]], [(0, 100), (0, 50), (0, 100)], end_node=2)
    assert sequence == [0]
    assert arrivals[0] == 15


def test_selected_ai_durations_enter_solver_and_use_segment_origins():
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    orders = [{"_id": "a", "city": "City A", "latitude": 33.58, "longitude": -7.61,
               "window_start": now, "window_end": now+timedelta(hours=6)},
              {"_id": "b", "city": "City B", "latitude": 33.59, "longitude": -7.60,
               "window_start": now, "window_end": now+timedelta(hours=6)}]
    stored = []
    db = SimpleNamespace(depots=SimpleNamespace(find_one=lambda query: {"city": "Depot City", "location": {"coordinates": [-7.62, 33.57]}}), routes=SimpleNamespace(insert_one=lambda route: stored.append(route)))
    calls = []
    def prediction(payload):
        calls.append(payload)
        return {"median_minutes": 17, "p90_minutes": 23, "source": "synthetic_test"}
    distance = [[0, 1000, 2000], [1000, 0, 1000], [2000, 1000, 0]]
    with patch.object(routing.road_service, "matrix", return_value=(distance, [[0,1,2],[1,0,1],[2,1,0]], "osrm", None)), patch.object(routing.road_service, "route", return_value={"geometry": {"type":"LineString", "coordinates":[[-7.62,33.57],[-7.61,33.58],[-7.60,33.59],[-7.62,33.57]]}, "source":"osrm", "warning":None, "duration_minutes":4}), patch.object(routing, "estimate_duration", side_effect=prediction), patch.object(routing, "solve_order", wraps=solve_order) as solve:
        route = routing._make_route(db, {"code":"v", "depot_code":"d", "driver_id":"driver"}, orders, "plan", "manager", "p90", planning_start_override=now)
    assert all(row[i] == 0 for i,row in enumerate(solve.call_args.args[2]))
    assert solve.call_args.args[2][1][2] == 23
    assert all(s["solver_travel_minutes"] == 23 for s in route["stops"])
    assert route["solver_duration_minutes"] == 69
    second = route["stops"][1]
    first = route["stops"][0]
    first_city = next(o["city"] for o in orders if o["_id"] == first["order_id"])
    second_city = next(o["city"] for o in orders if o["_id"] == second["order_id"])
    assert any(p.origin_city == first_city and p.destination_city == second_city for p in calls)
    assert second["segment_origin"] == [first["longitude"],first["latitude"]]
    assert route["traffic_source"] is None
