from fastapi import APIRouter, Depends, Request, Response

from backend.auth import require_responsable


router = APIRouter(
    prefix="/dashboard",
    tags=["Dashboard responsable"],
    dependencies=[Depends(require_responsable)],
)


@router.get("/summary")
def dashboard_summary(request: Request, response: Response):
    database = request.app.state.database
    response.headers["Cache-Control"] = "no-store"

    stock_totals = next(
        database.stocks.aggregate(
            [
                {
                    "$group": {
                        "_id": None,
                        "physical": {"$sum": "$physical_quantity"},
                        "reserved": {"$sum": "$reserved_quantity"},
                    }
                }
            ]
        ),
        {"physical": 0, "reserved": 0},
    )

    return {
        "depots": database.depots.count_documents({"active": True}),
        "products": database.products.count_documents({}),
        "vehicles": {
            "total": database.vehicles.count_documents({}),
            "available": database.vehicles.count_documents(
                {"status": "available"}
            ),
        },
        "stock": {
            "physical": stock_totals["physical"],
            "reserved": stock_totals["reserved"],
            "available": (
                stock_totals["physical"] - stock_totals["reserved"]
            ),
        },
        "orders": database.orders.count_documents({}),
    }


@router.get("/depots")
def list_depots(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"

    depots = list(
        request.app.state.database.depots.find(
            {},
            {
                "_id": 0,
                "code": 1,
                "name": 1,
                "city": 1,
                "location": 1,
                "active": 1,
            },
        )
        .sort("code", 1)
        .limit(100)
    )

    return {"items": depots}
@router.get("/stocks")
def list_stocks(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"

    stocks = list(
        request.app.state.database.stocks.find(
            {},
            {
                "_id": 0,
                "depot_code": 1,
                "product_code": 1,
                "physical_quantity": 1,
                "reserved_quantity": 1,
            },
        )
        .sort([("depot_code", 1), ("product_code", 1)])
        .limit(100)
    )

    for stock in stocks:
        stock["available_quantity"] = (
            stock["physical_quantity"] - stock["reserved_quantity"]
        )

    return {"items": stocks}

@router.get("/orders")
def list_orders(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"

    orders = list(
        request.app.state.database.orders.find(
            {},
            {
                "_id": 1,
                "product_code": 1,
                "quantity": 1,
                "address": 1,
                "city": 1,
                "window_start": 1,
                "window_end": 1,
                "status": 1,
                "depot_code": 1,
                "driver_id": 1,
                "vehicle_code": 1,
                "route_id": 1,
                "incident_id": 1,
                "zone": 1,
                "latitude": 1,
                "longitude": 1,
            },
        )
        .sort([("created_at", -1), ("_id", -1)])
        .limit(50)
    )

    for order in orders:
        order["id"] = str(order.pop("_id"))

        if order.get("driver_id") is not None:
            order["driver_id"] = str(order["driver_id"])

    return {"items": orders}
