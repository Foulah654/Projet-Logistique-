"""Inbox auth is exercised over ASGI; database cursors are controlled test doubles."""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from bson import ObjectId
from fastapi import FastAPI, Response
import httpx
import pytest

from backend.auth import token_digest
from backend.notifications import list_notifications, router


class Cursor(list):
    def sort(self, key, direction):
        return Cursor(sorted(self, key=lambda doc: doc.get(key, datetime.min.replace(tzinfo=timezone.utc)), reverse=direction < 0))

    def limit(self, count):
        return Cursor(self[:count])


class Database(dict):
    def __getattr__(self, name):
        return self[name]


def collection(documents):
    result = MagicMock()
    result.find.side_effect = lambda *args, **kwargs: Cursor(documents)
    return result


@pytest.fixture
def inbox():
    actor, other = ObjectId(), ObjectId()
    now = datetime.now(timezone.utc)
    user = {"_id": actor, "role": "chauffeur", "is_active": True}
    db = Database(
        notifications=collection([
            {"_id": "rescue:approved", "user_id": actor, "kind": "rescue_approved", "rescue_id": "rescue", "created_at": now},
            {"_id": "route-event", "user_id": actor, "kind": "replanned", "route_id": "route", "message": "Nouvelle tournee", "created_at": now},
            {"_id": "private", "user_id": other, "message": "SECRET", "created_at": now},
        ]),
        rescue_missions=collection([{"_id": "rescue", "created_at": now, "created_by": other, "notifications": [
            {"kind": "rescue_approved", "recipient_id": actor, "created_at": now},
            {"kind": "rescue_transferred", "recipient_id": str(actor), "created_at": now},
            {"kind": "secret", "recipient_id": other, "message": "SECRET", "created_at": now},
        ]}]),
        incidents=collection([{"_id": "incident", "driver_id": actor, "created_at": now, "notifications": [
            {"kind": "incident_update", "user_id": actor, "message": "Incident pris en charge", "created_at": now},
            {"kind": "private", "recipient_id": other, "message": "SECRET", "created_at": now},
            {"kind": "unaddressed", "message": "SECRET", "created_at": now},
        ]}]),
        sessions=MagicMock(), users=MagicMock(),
    )
    db.sessions.find_one.side_effect = lambda query: {
        "user_id": actor, "expires_at": now + timedelta(hours=1),
    } if query["token_hash"] == token_digest("valid") else None
    db.users.find_one.side_effect = lambda query: user if query == {"_id": actor, "is_active": True} and user["is_active"] else None
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(database=db)))
    return db, request, user


def test_inbox_merges_legacy_events_without_duplicates_or_other_actors(inbox):
    db, request, user = inbox
    response = Response()
    result = list_notifications(request, response, user)
    assert response.headers["Cache-Control"] == "no-store"
    items = result["items"]
    assert len(items) == 4
    assert {item["kind"] for item in items} == {"replanned", "rescue_approved", "rescue_transferred", "incident_update"}
    assert [item["id"] for item in items if item["kind"] == "rescue_approved"] == ["rescue:approved"]
    assert "SECRET" not in str(items)
    for item in items:
        assert not ({"user_id", "recipient_id", "created_by", "driver_id", "notifications"} & item.keys())
    actor_ids = [user["_id"], str(user["_id"])]
    assert db.notifications.find.call_args.args[0] == {"user_id": {"$in": actor_ids}}
    for name in ("rescue_missions", "incidents"):
        assert db[name].find.call_args.args[0] == {"$or": [
            {"notifications.recipient_id": {"$in": actor_ids}},
            {"notifications.user_id": {"$in": actor_ids}},
        ]}


@pytest.mark.parametrize("token, active, status", [(None, True, 401), ("invalid", True, 401), ("valid", False, 401), ("valid", True, 200)])
def test_get_notifications_requires_actual_actor_session(inbox, token, active, status):
    db, _, user = inbox
    user["is_active"] = active
    app = FastAPI()
    app.state.database = db
    app.include_router(router)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                cookies={"routewise_session": token} if token else {}) as client:
            return await client.get("/notifications?user_id=someone-else")

    response = asyncio.run(run())
    assert response.status_code == status
    if status == 200:
        assert "SECRET" not in response.text
        assert response.headers["Cache-Control"] == "no-store"
    else:
        db.notifications.find.assert_not_called()


def test_empty_inbox_and_limit(inbox):
    db, request, user = inbox
    db["rescue_missions"] = collection([])
    db["incidents"] = collection([])
    db["notifications"] = collection([])
    assert list_notifications(request, Response(), user) == {"items": []}
    now = datetime.now(timezone.utc)
    db["notifications"] = collection([
        {"_id": str(index), "user_id": user["_id"], "created_at": now + timedelta(seconds=index)}
        for index in range(150)
    ])
    result = list_notifications(request, Response(), user)["items"]
    assert len(result) == 100
    assert result[0]["id"] == "149"
    assert result[-1]["id"] == "50"
