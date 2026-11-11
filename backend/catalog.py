from fastapi import APIRouter, Depends, Request, Response

from backend.auth import current_user


router = APIRouter(
    prefix="/catalog",
    tags=["Catalogue"],
    dependencies=[Depends(current_user)],
)


@router.get("/products")
def list_products(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"

    products = list(
        request.app.state.database.products.find(
            {},
            {
                "_id": 0,
                "code": 1,
                "name": 1,
                "capacity_units": 1,
            },
        )
        .sort("code", 1)
        .limit(100)
    )

    return {"items": products}