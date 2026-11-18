"""Local browser API for a retained integration DB; never starts the demo lifespan.

Copy the last RETAINED_DATABASE value printed by the integration tests, then run
from the repository root (PowerShell):
    $testDatabase = '<last RETAINED_DATABASE value>'
    .venv/Scripts/python.exe scripts/serve_test_workspace.py --database $testDatabase
    .venv/Scripts/python.exe scripts/serve_test_workspace.py --database $testDatabase --check
Use --check to prepare accounts and verify all three logins without starting a server.
"""
import argparse
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# Public, disposable test credentials. These are never production credentials.
TEST_PASSWORD = "RouteWise-Browser-Test-2026!"
ACCOUNTS = {
    "responsable": "browser-responsable@integration.example.com",
    "client": "browser-client@integration.example.com",
    "chauffeur": "browser-chauffeur@integration.example.com",
}


def create_test_app(database_name):
    if not re.fullmatch(r"routewise_test_[A-Za-z0-9_]+", database_name):
        raise ValueError("Only routewise_test_* database names are allowed")
    from dotenv import dotenv_values
    from pymongo import MongoClient
    from backend.main import app
    from backend.auth import ALLOWED_ORIGINS
    from backend.security import hash_password, verify_password
    from backend.tracking import ensure_tracking_indexes

    @asynccontextmanager
    async def test_lifespan(application):
        values = dotenv_values(ROOT / ".env")
        if database_name == values.get("MONGO_DB"):
            raise RuntimeError("Configured application database is forbidden")
        client = MongoClient("127.0.0.1", 27018,
            username=values["MONGO_ROOT_USER"], password=values["MONGO_ROOT_PASSWORD"],
            authSource="admin", replicaSet="rs0", directConnection=True,
            tz_aware=True, serverSelectionTimeoutMS=5000)
        previous = getattr(application.state, "database", None)
        try:
            client.admin.command("ping")
            if database_name not in client.list_database_names():
                raise RuntimeError("Retained integration database must already exist")
            db = client[database_name]
            if not db.products.count_documents({}) or not db.depots.count_documents({}):
                raise RuntimeError("Expected integration seed is missing")
            ensure_tracking_indexes(db)
            for role, email in ACCOUNTS.items():
                # Add browser-only fixtures; preserve integration users and evidence.
                db.users.update_one({"email_key": email}, {"$setOnInsert": {
                    "email": email, "email_key": email, "name": "Browser " + role,
                    "role": role, "is_active": True, "browser_test_fixture": True,
                    "password_hash": hash_password(TEST_PASSWORD)}}, upsert=True)
                account = db.users.find_one({"email_key": email})
                if (not account.get("browser_test_fixture") or account["role"] != role
                        or not account.get("is_active")
                        or not verify_password(TEST_PASSWORD, account["password_hash"])):
                    raise RuntimeError("Browser fixture conflicts with an existing account")
            application.state.database = db
            # Browser writes through the frontend proxy retain its Origin header.
            ALLOWED_ORIGINS.update({f"{scheme}://{host}:5174"
                for scheme in ("http", "https") for host in ("127.0.0.1", "localhost")})
            print("TEST_DATABASE=" + database_name)
            yield
        finally:
            application.state.database = previous
            client.close()

    app.router.lifespan_context = test_lifespan
    return app


async def check(app):
    import httpx
    async with app.router.lifespan_context(app):
        indexes = app.state.database.tracking_positions.index_information()
        assert any(index.get("key") == [("expires_at", 1)]
                   and index.get("expireAfterSeconds") == 0 for index in indexes.values())
        print("TRACKING_TTL_OK")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://test") as api:
            for role, email in ACCOUNTS.items():
                response = await api.post("/auth/login", json={"email": email, "password": TEST_PASSWORD},
                    headers={"X-RouteWise-Request": "1", "Origin": "http://127.0.0.1:5174"})
                assert response.status_code == 200 and response.json()["role"] == role
                print("LOGIN_OK=" + role)
            response = await api.get("/health/db")
            assert response.status_code == 200
            print("DATABASE_HEALTH_OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True,
                        help="Last RETAINED_DATABASE value printed by the integration tests")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"routewise_test_[A-Za-z0-9_]+", args.database):
        parser.error("Only routewise_test_* database names are allowed")
    application = create_test_app(args.database)
    if args.check:
        asyncio.run(check(application))
    else:
        import uvicorn
        uvicorn.run(application, host="127.0.0.1", port=8001)
