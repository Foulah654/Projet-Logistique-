"""Opt-in real Mongo/API checks; every run retains its unique database as evidence.

Run: ROUTEWISE_INTEGRATION=1 python -m pytest -v -s tests/test_integration_workflow.py
No lifespan, production client, dependency override, database reuse, drop or reset.
"""
import asyncio
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from uuid import uuid4

import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("ROUTEWISE_INTEGRATION") != "1", reason="Set ROUTEWISE_INTEGRATION=1"
)


@pytest.fixture(scope="module")
def env():
    import httpx
    from dotenv import dotenv_values
    from pymongo import MongoClient
    from backend.main import app
    from backend.seed import seed_demo_data
    from backend.security import hash_password

    values = dotenv_values(Path(__file__).resolve().parents[1] / ".env")
    name = "routewise_test_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_") + uuid4().hex
    assert name.startswith("routewise_test_") and name != values.get("MONGO_DB")
    mongo = MongoClient("127.0.0.1", 27018, username=values["MONGO_ROOT_USER"],
                        password=values["MONGO_ROOT_PASSWORD"], authSource="admin",
                        replicaSet="rs0", directConnection=True, tz_aware=True,
                        serverSelectionTimeoutMS=5000)
    mongo.admin.command("ping")
    assert name not in mongo.list_database_names()
    db = mongo[name]
    seed_demo_data(db)
    db.users.create_index("email_key", unique=True)
    db.sessions.create_index("token_hash", unique=True)
    # Deliberately no TTL indexes: proof documents remain available after the run.
    previous = getattr(app.state, "database", None)
    app.state.database = db
    print("\nRETAINED_DATABASE=" + name)
    password = uuid4().hex
    ids, cookies = {}, {}

    async def request(role, method, path, payload=None, headers=True):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                    base_url="https://test", cookies=cookies.get(role, {})) as client:
            return await client.request(method, path, json=payload,
                headers={"X-RouteWise-Request": "1"} if headers else {})

    for role in ("responsable", "client", "stranger", "driver", "backup"):
        email = role + "@integration.example.com"
        ids[role] = db.users.insert_one({"email": email, "email_key": email,
            "name": role, "role": "chauffeur" if role in {"driver", "backup"} else
            "client" if role == "stranger" else role, "is_active": True,
            "password_hash": hash_password(password)}).inserted_id
        async def login():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test") as client:
                r = await client.post("/auth/login", json={"email": email, "password": password},
                                      headers={"X-RouteWise-Request": "1"})
                assert r.status_code == 200
                return dict(client.cookies)
        cookies[role] = asyncio.run(login())

    class Harness:
        def call(self, role, method, path, payload=None, expected=200, headers=True):
            r = asyncio.run(request(role, method, path, payload, headers))
            assert r.status_code == expected, (method, path, r.status_code, r.text)
            return r.json()

        def race(self, calls, expected):
            async def run():
                gate = asyncio.Event()
                async def send(args):
                    await gate.wait()
                    return await request(*args)
                tasks = [asyncio.create_task(send(args)) for args in calls]
                gate.set()
                return await asyncio.gather(*tasks)
            responses = asyncio.run(run())
            codes = sorted(r.status_code for r in responses)
            print("RACE", [c[2] for c in calls], codes)
            assert codes == sorted(expected), [(r.status_code, r.text) for r in responses]
            return [r.json() for r in responses]

        def order(self, product="PRD-001", quantity=1):
            now = datetime.now(timezone.utc)
            payload = {"request_id": str(uuid4()), "product_code": product, "quantity": quantity,
                "address": "10 rue integration", "city": "Casablanca", "zone": "CASA-CENTRE",
                "latitude": 33.58, "longitude": -7.62,
                "window_start": (now + timedelta(hours=1)).isoformat(),
                "window_end": (now + timedelta(hours=8)).isoformat()}
            return self.call("client", "POST", "/orders", payload, 201)["id"]

    h = Harness()
    h.db, h.ids, h.app = db, ids, app
    try:
        yield h
    finally:
        print("EVIDENCE_COUNTS", {c: db[c].count_documents({}) for c in db.list_collection_names()})
        app.state.database = previous
        mongo.close()


def test_stock_reservation_race(env):
    h, db = env, env.db
    product = "RACE-" + uuid4().hex[:8]
    db.products.insert_one({"code": product, "capacity_units": 1})
    db.stocks.insert_one({"depot_code": "DEP-CASA", "product_code": product,
                          "physical_quantity": 1, "reserved_quantity": 0})
    orders = [h.order(product) for _ in range(2)]
    h.race([("responsable", "POST", f"/orders/{o}/assign") for o in orders], [200, 409])
    stock = db.stocks.find_one({"product_code": product})
    assert (stock["physical_quantity"], stock["reserved_quantity"]) == (1, 1)
    assert db.orders.count_documents({"_id": {"$in": orders}, "status": "stock_reserved"}) == 1


def test_workflow_plans_publication_gps_and_rescue(env):
    h, db = env, env.db
    db.vehicles.insert_one({"code": "TEST-RESERVATION-CASA", "depot_code": "DEP-CASA",
                            "capacity": 100, "status": "available"})
    h.call("responsable", "POST", "/fleet/vehicles/VEH-CASA-01/driver", {"driver_id": str(h.ids["driver"])})
    h.call("responsable", "POST", "/fleet/vehicles/VEH-CASA-02/driver", {"driver_id": str(h.ids["backup"])})
    order = h.order()
    h.race([("responsable", "POST", f"/orders/{order}/assign")] * 2, [200, 200])
    h.call("responsable", "POST", f"/fleet/orders/{order}/assign", {"driver_id": str(h.ids["driver"])})
    payload = {"vehicle_code": "VEH-CASA-01", "order_ids": [order]}
    plans = h.race([("responsable", "POST", "/routes/plan", payload)] * 2, [200, 200])
    routes = [p["route_id"] for p in plans]
    assert all(routes), plans
    h.race([("responsable", "POST", f"/routes/{r}/publish") for r in routes], [200, 409])
    winner = db.orders.find_one({"_id": order})["route_id"]
    h.race([("responsable", "POST", f"/routes/{winner}/publish")] * 2, [200, 200])
    assert db.vehicles.find_one({"code": "VEH-CASA-01"})["active_route_id"] == winner
    assert db.users.find_one({"_id": h.ids["driver"]})["active_route_id"] == winner
    for transition in ("load", "depart"):
        h.race([("driver", "POST", f"/orders/{order}/{transition}")] * 2, [200, 200])
    assert db.orders.find_one({"_id": order})["status"] == "in_transit"
    h.call("responsable", "POST", f"/routes/{winner}/replan", expected=409)
    gps = {"latitude": 33.58, "longitude": -7.62, "accuracy": 5,
           "captured_at": datetime.now(timezone.utc).isoformat(), "consent": True}
    h.call(None, "GET", f"/tracking/{order}", expected=401)
    h.call("client", "PUT", f"/tracking/{order}", gps, 403)
    h.call("backup", "PUT", f"/tracking/{order}", gps, 404)
    h.call("driver", "PUT", f"/tracking/{order}", gps, 403, headers=False)
    for change in ({"latitude": 91}, {"longitude": -181}, {"accuracy": -1},
                   {"consent": False}, {"consent": "true"},
                   {"captured_at": (datetime.now(timezone.utc)-timedelta(minutes=3)).isoformat()}):
        h.call("driver", "PUT", f"/tracking/{order}", {**gps, **change}, 422)
    assert db.tracking_positions.count_documents({"_id": order}) == 0
    h.race([("driver", "PUT", f"/tracking/{order}", gps)] * 2, [200, 429])
    position = h.call("client", "GET", f"/tracking/{order}")["position"]
    assert position and "driver_id" not in position and "_id" not in position
    h.call("stranger", "GET", f"/tracking/{order}", expected=404)
    replans = h.race([("responsable", "POST", f"/routes/{winner}/replan")] * 2, [200, 200])
    stocks_before = list(db.stocks.find({}).sort("_id", 1))
    h.race([("responsable", "POST", f"/routes/{r['route_id']}/publish") for r in replans], [200, 409])
    assert list(db.stocks.find({}).sort("_id", 1)) == stocks_before
    reparented = db.orders.find_one({"_id": order})["route_id"]
    assert reparented in {r["route_id"] for r in replans}
    assert db.vehicles.find_one({"code": "VEH-CASA-01"})["active_route_id"] == reparented
    assert db.users.find_one({"_id": h.ids["driver"]})["active_route_id"] == reparented
    assert db.routes.find_one({"_id": winner})["status"] == "superseded"
    for role in ("driver", "client"):
        assert db.notifications.count_documents({"kind": "replanned", "user_id": h.ids[role]}) == 1
        own = h.call(role, "GET", "/notifications")["items"]
        expected_ids = {str(n["_id"]) for n in db.notifications.find({"user_id": h.ids[role]})}
        assert {n["id"] for n in own} == expected_ids
        assert sum(n["kind"] == "replanned" for n in own) == 1
        assert all("user_id" not in n and "recipient_id" not in n for n in own)
    assert h.call("stranger", "GET", "/notifications")["items"] == []
    h.call(None, "GET", "/notifications", expected=401)
    incident = h.call("driver", "POST", f"/fleet/driver/missions/{order}/incident",
        {"kind": "breakdown", "description": "Integration breakdown", "latitude": 33.58, "longitude": -7.62})
    assert h.call("client", "GET", f"/tracking/{order}")["position"] is None
    rescue = h.call("responsable", "POST", "/fleet/rescue/proposals", {"incident_id": incident["incident_id"]})
    rescue_id = rescue["rescue_id"]
    h.race([("responsable", "POST", f"/fleet/rescue/{rescue_id}/approve")] * 2, [200, 200])
    h.race([("responsable", "POST", f"/fleet/rescue/{rescue_id}/transfer")] * 2, [200, 200])
    updated = db.orders.find_one({"_id": order})
    assert updated["status"] == "in_transit" and updated["driver_id"] == h.ids["backup"]
    assert db.rescue_missions.find_one({"_id": rescue_id})["status"] == "transferred"
    assert h.call("client", "GET", f"/tracking/{order}")["position"] is None
    stocks_before_delivery = list(db.stocks.find({}).sort("_id", 1))
    h.race([("backup", "POST", f"/orders/{order}/deliver")] * 2, [200, 200])
    assert db.orders.find_one({"_id": order})["status"] == "delivered"
    assert list(db.stocks.find({}).sort("_id", 1)) == stocks_before_delivery
    for collection, query in ((db.vehicles, {"code": "VEH-CASA-02"}),
                              (db.users, {"_id": h.ids["backup"]})):
        resource = collection.find_one(query)
        assert "rescue_id" not in resource and "active_route_id" not in resource
    assert "active_route_id" not in db.users.find_one({"_id": h.ids["driver"]})
    assert "active_route_id" not in db.vehicles.find_one({"code": "VEH-CASA-01"})


def test_authentication_and_permissions(env):
    env.call(None, "GET", "/auth/me", expected=401)
    env.call("client", "GET", "/auth/responsable-check", expected=403)
    env.call("responsable", "GET", "/auth/responsable-check")


def test_concurrent_assignments_respect_vehicle_capacity(env):
    from backend.security import hash_password
    h, db = env, env.db
    suffix = uuid4().hex
    driver = db.users.insert_one({"email_key": suffix + "@example.com",
        "email": suffix + "@example.com", "name": "Capacity race", "role": "chauffeur",
        "is_active": True, "password_hash": hash_password(uuid4().hex)}).inserted_id
    code = "TEST-CAP-" + suffix[:8].upper()
    db.vehicles.insert_one({"code": code, "depot_code": "DEP-CASA", "capacity": 1,
                            "status": "available"})
    orders = [h.order() for _ in range(2)]
    for order in orders:
        h.call("responsable", "POST", f"/orders/{order}/assign")
    h.call("responsable", "POST", f"/fleet/vehicles/{code}/driver", {"driver_id": str(driver)})
    h.race([("responsable", "POST", f"/fleet/orders/{o}/assign", {"driver_id": str(driver)})
            for o in orders], [200, 409])
    assigned = list(db.orders.find({"vehicle_code": code}))
    assert len(assigned) == 1 and sum(o["quantity"] for o in assigned) == 1


def test_disjoint_plans_compete_for_same_resources(env):
    from backend.security import hash_password
    h, db = env, env.db
    suffix = uuid4().hex
    driver = db.users.insert_one({"email_key": suffix + "@example.com",
        "email": suffix + "@example.com", "name": "Disjoint plans", "role": "chauffeur",
        "is_active": True, "password_hash": hash_password(uuid4().hex)}).inserted_id
    code = "TEST-DISJOINT-" + suffix[:8].upper()
    h.call("responsable", "POST", "/fleet/vehicles",
           {"code": code, "depot_code": "DEP-CASA", "capacity": 10}, 201)
    orders = [h.order() for _ in range(2)]
    for order in orders:
        h.call("responsable", "POST", f"/orders/{order}/assign")
    h.call("responsable", "POST", f"/fleet/vehicles/{code}/driver", {"driver_id": str(driver)})
    for order in orders:
        h.call("responsable", "POST", f"/fleet/orders/{order}/assign", {"driver_id": str(driver)})
    eligible = h.call("responsable", "GET", f"/routes/eligibility?vehicle_code={code}")
    assert all(item["eligible"] for item in eligible["items"] if item["id"] in orders)
    plans = h.race([("responsable", "POST", "/routes/plan",
                     {"vehicle_code": code, "order_ids": [order]}) for order in orders], [200, 200])
    route_ids = [p["route_id"] for p in plans]
    assert all(route_ids) and len(set(route_ids)) == 2, plans
    routes = list(db.routes.find({"_id": {"$in": route_ids}}))
    assert set(routes[0]["order_ids"]).isdisjoint(routes[1]["order_ids"])
    stocks_before = list(db.stocks.find({}).sort("_id", 1))
    h.race([("responsable", "POST", f"/routes/{r}/publish") for r in route_ids], [200, 409])
    published = list(db.routes.find({"_id": {"$in": route_ids}, "status": "published"}))
    assert len(published) == 1
    winner = published[0]["_id"]
    assert db.vehicles.find_one({"code": code})["active_route_id"] == winner
    assert db.users.find_one({"_id": driver})["active_route_id"] == winner
    linked = list(db.orders.find({"_id": {"$in": orders}, "route_id": {"$exists": True}}))
    assert len(linked) == 1 and linked[0]["route_id"] == winner
    assert list(db.stocks.find({}).sort("_id", 1)) == stocks_before
    losing = next(r for r in route_ids if r != winner)
    assert db.routes.find_one({"_id": losing})["status"] == "proposed"
    h.call("responsable", "POST", f"/routes/{losing}/publish", expected=409)


def test_reproducible_simulation_delay_replan_breakdown_rescue_delivery(env, monkeypatch):
    from backend.road import road_service
    # Exercise the real local simulation adapter deterministically, without OSRM.
    monkeypatch.setattr(road_service, "base_url", "")
    monkeypatch.setattr(road_service, "fallback", True)
    h, db = env, env.db
    scenario = "integration-complete-" + uuid4().hex[:8]
    backup_vehicle = db.vehicles.find_one({"driver_id": h.ids["backup"]})
    if backup_vehicle is None:
        h.call("responsable", "POST", "/fleet/vehicles/VEH-CASA-02/driver",
               {"driver_id": str(h.ids["backup"])})
    code = "TEST-SIM-" + uuid4().hex[:8].upper()
    h.call("responsable", "POST", "/fleet/vehicles",
           {"code": code, "depot_code": "DEP-CASA", "capacity": 10}, 201)
    h.call("responsable", "POST", f"/fleet/vehicles/{code}/driver", {"driver_id": str(h.ids["driver"])})
    order = h.order()
    h.call("responsable", "POST", f"/orders/{order}/assign")
    h.call("responsable", "POST", f"/fleet/orders/{order}/assign", {"driver_id": str(h.ids["driver"])})
    plan = h.call("responsable", "POST", "/routes/plan", {"vehicle_code": code, "order_ids": [order]})
    route = plan["route_id"]
    assert route, plan
    h.call("responsable", "POST", f"/routes/{route}/publish")
    for transition in ("load", "depart"):
        h.call("driver", "POST", f"/orders/{order}/{transition}")
    stock_after_load = list(db.stocks.find({}).sort("_id", 1))
    sim_path = f"/tracking/simulation/{scenario}/{order}"
    h.call("responsable", "PUT", sim_path, {"latitude": 43.0, "longitude": -5.0})
    overview = h.call("responsable", "GET", f"/tracking/fleet/overview?source=simulation&scenario_id={scenario}")
    mission = next(item for item in overview["items"] if item["order_id"] == order)
    assert mission["eta"]["replan_recommended"], mission
    assert mission["eta"]["stops"][0]["late_minutes"] > 0
    assert h.call("client", "GET", f"/tracking/{order}")["position"] is None
    # Reproduce movement back within a feasible distance, then replan explicitly.
    h.call("responsable", "PUT", sim_path, {"latitude": 33.59, "longitude": -7.63})
    replanned = h.call("responsable", "POST",
        f"/routes/{route}/replan?position_source=simulation&scenario_id={scenario}")
    assert replanned["position_source"] == "simulation"
    h.call("responsable", "POST", f"/routes/{replanned['route_id']}/publish")
    incident = h.call("driver", "POST", f"/fleet/driver/missions/{order}/incident",
        {"kind": "breakdown", "description": "Reproducible simulation breakdown",
         "position_source": "simulation", "scenario_id": scenario})
    stored = db.incidents.find_one({"_id": incident["incident_id"]})
    assert stored["breakdown_location"]["source"] == "simulation"
    assert stored["breakdown_location"]["latitude"] == 33.59
    rescue = h.call("responsable", "POST", "/fleet/rescue/proposals", {"incident_id": incident["incident_id"]})
    assert rescue["driver_id"] == str(h.ids["backup"]), rescue
    rescue_id = rescue["rescue_id"]
    for transition in ("approve", "transfer"):
        h.call("responsable", "POST", f"/fleet/rescue/{rescue_id}/{transition}")
    h.call("backup", "POST", f"/orders/{order}/deliver")
    assert db.orders.find_one({"_id": order})["status"] == "delivered"
    assert list(db.stocks.find({}).sort("_id", 1)) == stock_after_load
    for driver in (h.ids["driver"], h.ids["backup"]):
        resource = db.users.find_one({"_id": driver})
        assert "rescue_id" not in resource and "active_route_id" not in resource
    for vehicle in (code, rescue["vehicle_code"]):
        resource = db.vehicles.find_one({"code": vehicle})
        assert "rescue_id" not in resource and "active_route_id" not in resource
    print("COMPLETE_SCENARIO", scenario, order, "delivered")
