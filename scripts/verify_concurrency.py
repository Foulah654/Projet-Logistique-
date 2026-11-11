"""Run destructive concurrency checks on a dedicated RouteWise database.

The API must already be running with MONGO_DB pointing to the dedicated DB.
The script creates uniquely named test documents and never touches the demo DB.
"""

from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import requests
from bson import ObjectId

from backend.database import Settings, create_mongo_client

BASE_URL = "http://127.0.0.1:8000"
RESPONSABLE_EMAIL = "browser-responsable@example.com"
RESPONSABLE_PASSWORD = "RouteWiseBrowserResponsible-2026!"
CLIENT_EMAIL = "browser-client@example.com"
CLIENT_PASSWORD = "RouteWiseBrowserClient-2026!"
HEADERS = {"X-RouteWise-Request": "1"}


def session(email: str, password: str) -> requests.Session:
    client = requests.Session()
    result = client.post(
        f"{BASE_URL}/auth/login",
        headers=HEADERS,
        json={"email": email, "password": password},
        timeout=10,
    )
    result.raise_for_status()
    return client


def concurrent_post(path: str, payload: dict | None = None):
    client = session(RESPONSABLE_EMAIL, RESPONSABLE_PASSWORD)
    result = client.post(
        f"{BASE_URL}{path}",
        headers={**HEADERS, "Content-Type": "application/json"},
        json=payload,
        timeout=20,
    )
    return result.status_code, result.json()


def database():
    settings = Settings()
    client = create_mongo_client(settings)
    return client, client[settings.mongo_db]


def main():
    client, db = database()
    suffix = uuid4().hex[:8].upper()
    now = datetime.now(timezone.utc)
    product = f"PRD-CONC-{suffix}"
    vehicle = f"CONC-VEH-{suffix}"
    client_user = db.users.find_one({"email_key": CLIENT_EMAIL})
    responsable = db.users.find_one({"email_key": RESPONSABLE_EMAIL})
    assert client_user and responsable

    db.products.insert_one({"code": product, "name": "Concurrency test", "capacity_units": 1})
    db.stocks.insert_one({"depot_code": "DEP-CASA", "product_code": product, "physical_quantity": 1, "reserved_quantity": 0})
    db.vehicles.insert_one({"code": vehicle, "depot_code": "DEP-CASA", "capacity": 100, "status": "available"})
    orders = []
    for index in range(2):
        order_id = f"concurrency-order-{suffix}-{index}"
        orders.append(order_id)
        db.orders.insert_one({
            "_id": order_id,
            "client_id": client_user["_id"],
            "request_fingerprint": f"fingerprint-{suffix}-{index}",
            "product_code": product,
            "quantity": 1,
            "address": f"{index + 1} rue concurrency",
            "city": "Casablanca",
            "zone": "CASA-CENTRE",
            "latitude": 33.58,
            "longitude": -7.62,
            "window_start": now + timedelta(hours=2),
            "window_end": now + timedelta(hours=4),
            "status": "pending_assignment",
            "created_at": now,
        })

    with ProcessPoolExecutor(max_workers=2) as pool:
        reservation_results = list(pool.map(concurrent_post, [f"/orders/{order_id}/assign" for order_id in orders]))
    stock = db.stocks.find_one({"product_code": product, "depot_code": "DEP-CASA"})
    states = list(db.orders.find({"_id": {"$in": orders}}, {"status": 1, "depot_code": 1}))
    assert sum(status == 200 for status, _ in reservation_results) == 1
    assert sum(status == 409 for status, _ in reservation_results) == 1
    assert stock["reserved_quantity"] == 1
    assert stock["physical_quantity"] == 1
    assert all(order["status"] in {"stock_reserved", "pending_assignment"} for order in states)

    client_api = session(CLIENT_EMAIL, CLIENT_PASSWORD)
    response = client_api.post(
        f"{BASE_URL}/orders",
        headers={**HEADERS, "Content-Type": "application/json"},
        json={
            "request_id": str(uuid4()), "product_code": "PRD-001", "quantity": 1,
            "address": "Concurrency route", "city": "Casablanca", "zone": "CASA-CENTRE",
            "latitude": 33.58, "longitude": -7.62,
            "window_start": (now + timedelta(days=2)).isoformat(),
            "window_end": (now + timedelta(days=2, hours=2)).isoformat(),
        }, timeout=10,
    )
    response.raise_for_status()
    route_order = response.json()["id"]
    manager = session(RESPONSABLE_EMAIL, RESPONSABLE_PASSWORD)
    manager.post(f"{BASE_URL}/orders/{route_order}/assign", headers={**HEADERS, "Content-Type": "application/json"}, json={"depot_code": "DEP-CASA"}).raise_for_status()
    planned = manager.post(f"{BASE_URL}/routes/plan", headers={**HEADERS, "Content-Type": "application/json"}, json={"vehicle_code": "VEH-CASA-01", "order_ids": [route_order]})
    planned.raise_for_status()
    route_id = planned.json()["route_id"]
    with ProcessPoolExecutor(max_workers=2) as pool:
        publication_results = list(pool.map(concurrent_post, [f"/routes/{route_id}/publish", f"/routes/{route_id}/publish"]))
    assert all(status == 200 for status, _ in publication_results)
    assert db.routes.find_one({"_id": route_id})["status"] == "published"
    assert db.orders.find_one({"_id": route_order})["route_id"] == route_id

    rescue_driver = ObjectId()
    old_vehicle = f"CONC-OLD-{suffix}"
    rescue_vehicle = f"CONC-RESCUE-{suffix}"
    db.users.insert_one({"_id": rescue_driver, "name": "Concurrency rescue", "email": f"{suffix}@example.com", "email_key": f"{suffix}@example.com", "password_hash": "unused", "role": "chauffeur", "is_active": True})
    db.vehicles.insert_many([
        {"code": old_vehicle, "depot_code": "DEP-CASA", "capacity": 10, "status": "unavailable", "driver_id": rescue_driver},
        {"code": rescue_vehicle, "depot_code": "DEP-CASA", "capacity": 10, "status": "assigned", "driver_id": rescue_driver},
    ])
    rescue_order = f"rescue-order-{suffix}"
    incident_id = f"incident-{suffix}"
    db.orders.insert_one({"_id": rescue_order, "client_id": client_user["_id"], "product_code": "PRD-001", "quantity": 1, "address": "Rescue concurrency", "city": "Casablanca", "latitude": 33.58, "longitude": -7.62, "window_start": now + timedelta(hours=2), "window_end": now + timedelta(hours=4), "status": "incident", "vehicle_code": old_vehicle, "driver_id": rescue_driver, "incident_id": incident_id})
    db.incidents.insert_one({"_id": incident_id, "vehicle_code": old_vehicle, "status": "open", "breakdown_location": {"latitude": 33.58, "longitude": -7.62}})
    rescue_id = f"rescue-{suffix}"
    db.rescue_missions.insert_one({"_id": rescue_id, "incident_id": incident_id, "order_ids": [rescue_order], "vehicle_code": rescue_vehicle, "driver_id": rescue_driver, "status": "approved", "transfer_minutes": 20})
    with ProcessPoolExecutor(max_workers=2) as pool:
        transfer_results = list(pool.map(concurrent_post, [f"/fleet/rescue/{rescue_id}/transfer", f"/fleet/rescue/{rescue_id}/transfer"]))
    assert all(status == 200 for status, _ in transfer_results)
    assert db.rescue_missions.find_one({"_id": rescue_id})["status"] == "transferred"
    assert db.orders.find_one({"_id": rescue_order})["status"] == "in_transit"
    client.close()
    print({"reservation": reservation_results, "publication": publication_results, "transfer": transfer_results, "stock_reserved": stock["reserved_quantity"], "stock_physical": stock["physical_quantity"]})


if __name__ == "__main__":
    main()
