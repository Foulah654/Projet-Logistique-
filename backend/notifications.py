"""Actor-scoped inbox for routing events and legacy embedded incident/rescue events."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request, Response

from backend.auth import current_user

router = APIRouter(prefix="/notifications", tags=["Notifications internes"])
PAGE_SIZE = 100


def _timestamp(value):
    if not isinstance(value, datetime):
        return datetime.min.replace(tzinfo=timezone.utc)
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _item(event, identifier, **context):
    # Never return recipient identifiers, incident descriptions, or arbitrary stored fields.
    return {
        "id": str(identifier),
        "kind": event.get("kind", "information"),
        "message": event.get("message", {
            "rescue_approved": "Secours approuve : rejoindre le vehicule en panne",
            "rescue_transferred": "Colis transferes : poursuivre les livraisons de secours",
        }.get(event.get("kind"), "Nouvel evenement logistique")),
        "created_at": _timestamp(event.get("created_at")),
        **{key: str(value) for key, value in {
            **context,
            **{key: event[key] for key in ("route_id", "rescue_id", "incident_id") if event.get(key) is not None},
        }.items() if value is not None},
    }


@router.get("")
def list_notifications(request: Request, response: Response, user=Depends(current_user)):
    """Latest 100 own events; an incident's reporter is not implicitly its recipient."""
    response.headers["Cache-Control"] = "no-store"
    database = request.app.state.database
    actor_ids = [user["_id"], str(user["_id"])]
    items = []
    documents = database.notifications.find({"user_id": {"$in": actor_ids}}, {
        "_id": 1, "user_id": 1, "kind": 1, "message": 1,
        "created_at": 1, "route_id": 1, "rescue_id": 1, "incident_id": 1,
    }).sort("created_at", -1).limit(PAGE_SIZE)
    for event in documents:
        if event.get("user_id") in actor_ids:
            items.append(_item(event, event["_id"]))
    # Preserve compatibility with previously persisted, explicitly addressed events.
    for collection_name, context_key in (("rescue_missions", "rescue_id"), ("incidents", "incident_id")):
        query = {"$or": [
            {"notifications.recipient_id": {"$in": actor_ids}},
            {"notifications.user_id": {"$in": actor_ids}},
        ]}
        documents = database[collection_name].find(query, {
            "_id": 1, "notifications": 1, "created_at": 1,
        }).sort("created_at", -1).limit(PAGE_SIZE)
        for document in documents:
            for index, event in enumerate(document.get("notifications", [])):
                recipient = event.get("recipient_id", event.get("user_id"))
                if recipient not in actor_ids:
                    continue
                items.append(_item(event, f"{collection_name}:{document['_id']}:{index}",
                                   **{context_key: document["_id"]}))
    unique = {}
    for item in items:
        key = ((item["kind"], item["rescue_id"]) if item["kind"] in {"rescue_approved", "rescue_transferred"}
               and item.get("rescue_id") else (item["id"],))
        # Canonical collection precedes embedded copies, so its stable ID wins.
        unique.setdefault(key, item)
    result = sorted(unique.values(), key=lambda item: (item["created_at"], item["id"]), reverse=True)
    return {"items": result[:PAGE_SIZE]}
