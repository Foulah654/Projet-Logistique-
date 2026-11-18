from contextlib import asynccontextmanager
from backend.dashboard import router as dashboard_router
from fastapi import FastAPI, HTTPException, Request
from pymongo.errors import PyMongoError
from starlette.concurrency import run_in_threadpool
from backend.catalog import router as catalog_router
from backend.auth import router as auth_router
from backend.database import Settings, create_mongo_client
from backend.orders import router as orders_router
from backend.fleet import router as fleet_router
from backend.routing import router as routing_router
from backend.prediction import router as prediction_router
from backend.tracking import router as tracking_router, ensure_tracking_indexes
from backend.notifications import router as notifications_router

@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings()
    client = create_mongo_client(settings)

    try:
        database = client[settings.mongo_db]

        try:
            await run_in_threadpool(database.command, "ping")
        except PyMongoError:
            raise RuntimeError(
                "Connexion MongoDB impossible. Vérifie Docker et .env."
            ) from None

        app.state.database = database
        await run_in_threadpool(ensure_tracking_indexes, database)

        await run_in_threadpool(
            database.sessions.create_index,
            "token_hash",
            unique=True,
        )

        await run_in_threadpool(
            database.sessions.create_index,
            "expires_at",
            expireAfterSeconds=0,
        )

        yield

    finally:
        client.close()


app = FastAPI(
    title="RouteWise API",
    version="0.1.0",
    debug=False,
    lifespan=lifespan,
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "geolocation=(self)")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: https://*.tile.openstreetmap.org; "
        "connect-src 'self'; frame-ancestors 'none'",
    )
    return response

app.include_router(auth_router)
app.include_router(dashboard_router)
app.include_router(catalog_router)
app.include_router(orders_router)
app.include_router(fleet_router)
app.include_router(routing_router)
app.include_router(prediction_router)
app.include_router(tracking_router)
app.include_router(notifications_router)

@app.get("/health")
def health():
    return {
        "status": "ok",
        "application": "RouteWise",
    }


@app.get("/health/db")
def database_health(request: Request):
    try:
        request.app.state.database.command("ping")
    except PyMongoError:
        raise HTTPException(
            status_code=503,
            detail="Base de données indisponible",
        ) from None

    return {
        "status": "ok",
        "database": "connected",
    }
