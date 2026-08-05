"""Catalog queries for properties, rooms, experiences, and event spaces."""

from __future__ import annotations

import re
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId

from database.mongo import CLIENT_ID, get_db, serialize_doc

# Voice-safe fields — never invent beyond these returned values.
PROPERTY_PROJECTION = {
    "embeddings": 0,
    "__v": 0,
}
ROOM_PROJECTION = {"embeddings": 0, "__v": 0}
EXPERIENCE_PROJECTION = {"embeddings": 0, "__v": 0}
EVENTSPACE_PROJECTION = {"embeddings": 0, "__v": 0}


def _as_object_id(value: str | ObjectId | None) -> ObjectId | str | None:
    if value is None or isinstance(value, ObjectId):
        return value
    try:
        return ObjectId(str(value))
    except (InvalidId, TypeError):
        return str(value)


def _client_filter() -> dict[str, Any]:
    if not CLIENT_ID:
        return {}
    oid = _as_object_id(CLIENT_ID)
    # Support either ObjectId or string storage
    return {"client_id": {"$in": [oid, str(CLIENT_ID)]}}


def _id_query(value: str) -> dict[str, Any]:
    oid = _as_object_id(value)
    return {"_id": {"$in": [oid, str(value)]}}


def _regex(term: str) -> dict[str, Any]:
    return {"$regex": re.escape(term.strip()), "$options": "i"}


def list_properties(*, location: str | None = None, limit: int = 4) -> list[dict[str, Any]]:
    db = get_db()
    query: dict[str, Any] = {**_client_filter()}
    if location:
        query["$or"] = [
            {"city": _regex(location)},
            {"state": _regex(location)},
            {"property_name": _regex(location)},
            {"full_address": _regex(location)},
            {"description": _regex(location)},
            {"ideal_for": _regex(location)},
        ]
    docs = (
        db.properties.find(query, PROPERTY_PROJECTION)
        .limit(max(1, min(limit, 4)))
    )
    return [serialize_doc(d) for d in docs if d]


def get_property(*, property_id: str | None = None, name: str | None = None) -> dict[str, Any] | None:
    db = get_db()
    query: dict[str, Any] = {**_client_filter()}
    if property_id:
        query.update(_id_query(property_id))
    elif name:
        query["property_name"] = _regex(name)
    else:
        return None
    return serialize_doc(db.properties.find_one(query, PROPERTY_PROJECTION))


def list_rooms(
    *,
    property_id: str | None = None,
    property_name: str | None = None,
    room_name: str | None = None,
    limit: int = 6,
) -> list[dict[str, Any]]:
    db = get_db()
    query: dict[str, Any] = {**_client_filter()}
    if property_id:
        oid = _as_object_id(property_id)
        query["property_id"] = {"$in": [oid, str(property_id)]}
    if property_name:
        query["property_name"] = _regex(property_name)
    if room_name:
        query["$or"] = [
            {"room_name": _regex(room_name)},
            {"room_type": _regex(room_name)},
        ]
    docs = db.rooms.find(query, ROOM_PROJECTION).limit(max(1, min(limit, 10)))
    return [serialize_doc(d) for d in docs if d]


def get_room(*, room_id: str | None = None, room_name: str | None = None, property_name: str | None = None) -> dict[str, Any] | None:
    db = get_db()
    query: dict[str, Any] = {**_client_filter()}
    if room_id:
        query.update(_id_query(room_id))
    else:
        if room_name:
            query["$or"] = [
                {"room_name": _regex(room_name)},
                {"room_type": _regex(room_name)},
            ]
        if property_name:
            query["property_name"] = _regex(property_name)
        if "$or" not in query and "property_name" not in query:
            return None
    return serialize_doc(db.rooms.find_one(query, ROOM_PROJECTION))


def list_experiences(
    *,
    property_id: str | None = None,
    property_name: str | None = None,
    query_text: str | None = None,
    limit: int = 4,
) -> list[dict[str, Any]]:
    db = get_db()
    query: dict[str, Any] = {**_client_filter()}
    if property_id:
        oid = _as_object_id(property_id)
        query["property_id"] = {"$in": [oid, str(property_id)]}
    if property_name:
        query["property_name"] = _regex(property_name)
    if query_text:
        query["$or"] = [
            {"experience_name": _regex(query_text)},
            {"experience_category": _regex(query_text)},
            {"description": _regex(query_text)},
        ]
    docs = db.experiences.find(query, EXPERIENCE_PROJECTION).limit(max(1, min(limit, 6)))
    return [serialize_doc(d) for d in docs if d]


def list_eventspaces(
    *,
    property_id: str | None = None,
    property_name: str | None = None,
    venue_name: str | None = None,
    venue_type: str | None = None,
    ideal_for: str | None = None,
    min_capacity: int | None = None,
    limit: int = 4,
) -> list[dict[str, Any]]:
    db = get_db()
    query: dict[str, Any] = {**_client_filter()}
    if property_id:
        oid = _as_object_id(property_id)
        query["property_id"] = {"$in": [oid, str(property_id)]}
    if property_name:
        query["property_name"] = _regex(property_name)
    if venue_name:
        query["venue_name"] = _regex(venue_name)
    if venue_type:
        query["venue_type"] = _regex(venue_type)
    if ideal_for:
        query["ideal_for"] = _regex(ideal_for)
    if min_capacity is not None:
        query["capacity_max"] = {"$gte": int(min_capacity)}
    docs = db.eventspaces.find(query, EVENTSPACE_PROJECTION).limit(max(1, min(limit, 6)))
    return [serialize_doc(d) for d in docs if d]


def get_eventspace(
    *,
    venue_id: str | None = None,
    venue_name: str | None = None,
    property_name: str | None = None,
) -> dict[str, Any] | None:
    db = get_db()
    query: dict[str, Any] = {**_client_filter()}
    if venue_id:
        query.update(_id_query(venue_id))
    else:
        if venue_name:
            query["venue_name"] = _regex(venue_name)
        if property_name:
            query["property_name"] = _regex(property_name)
        if "venue_name" not in query and "property_name" not in query:
            return None
    return serialize_doc(db.eventspaces.find_one(query, EVENTSPACE_PROJECTION))


def _trim_images(images: Any, limit: int = 3) -> list[dict[str, Any]]:
    out = []
    for img in images or []:
        if isinstance(img, dict) and img.get("url"):
            out.append({"url": img.get("url"), "label": img.get("label") or ""})
        if len(out) >= limit:
            break
    return out


def summarize_eventspace(doc: dict[str, Any], *, detail: bool = False) -> dict[str, Any]:
    """Summarize an eventspace / venue document from MongoDB."""
    base = {
        "id": doc.get("id") or doc.get("_id"),
        "property_id": str(doc.get("property_id")) if doc.get("property_id") is not None else None,
        "property_name": doc.get("property_name"),
        "venue_name": doc.get("venue_name"),
        "venue_type": doc.get("venue_type"),
        "description": (doc.get("description") or "")[:450],
        "ideal_for": doc.get("ideal_for") or [],
        "capacity_min": doc.get("capacity_min"),
        "capacity_max": doc.get("capacity_max"),
        "amenities": (doc.get("amenities") or [])[:10],
        "is_available": doc.get("is_available"),
        "is_active": doc.get("is_active", True),
        "image_urls": _trim_images(doc.get("image_urls"), 3),
    }
    if not detail:
        return base

    packages = []
    for pkg in doc.get("packages") or []:
        if not isinstance(pkg, dict):
            continue
        packages.append(
            {
                "package_name": pkg.get("package_name"),
                "package_description": (pkg.get("package_description") or pkg.get("description") or "")[:250],
                "weekday_price": pkg.get("weekday_price"),
                "weekend_price": pkg.get("weekend_price"),
                "is_active": pkg.get("is_active", True),
            }
        )

    base.update(
        {
            "packages": packages,
            "min_price": doc.get("min_price"),
        }
    )
    return base


def summarize_property(doc: dict[str, Any], *, detail: bool = False) -> dict[str, Any]:
    """Summarize a property document. detail=True includes dining/faqs/activities/services/attractions."""
    base = {
        "id": doc.get("id") or doc.get("_id"),
        "property_name": doc.get("property_name"),
        "city": doc.get("city"),
        "state": doc.get("state"),
        "full_address": doc.get("full_address"),
        "description": (doc.get("description") or "")[:500],
        "ideal_for": doc.get("ideal_for") or [],
        "amenities": (doc.get("amenities") or [])[:12],
        "policies": doc.get("policies") or [],
        "parking_available": doc.get("parking_available"),
        "booking_url": doc.get("booking_url"),
        "image_urls": _trim_images(doc.get("image_urls"), 3),
        "is_active": doc.get("is_active", True),
    }
    if not detail:
        return base

    dining = []
    for item in doc.get("dining") or []:
        if not isinstance(item, dict):
            continue
        dining.append(
            {
                "name": item.get("name"),
                "cuisine": item.get("cuisine"),
                "hours": item.get("hours"),
                "description": item.get("description"),
            }
        )

    faqs = []
    for item in doc.get("faqs") or []:
        if not isinstance(item, dict):
            continue
        faqs.append(
            {
                "question": item.get("question"),
                "answer": item.get("answer"),
            }
        )

    activities = []
    for item in doc.get("activities") or []:
        if not isinstance(item, dict):
            continue
        activities.append(
            {
                "name": item.get("name"),
                "description": (item.get("description") or "")[:250],
                "availability": item.get("availability"),
                "image_urls": _trim_images(item.get("image_urls"), 1),
            }
        )

    services = []
    for item in doc.get("services") or []:
        if not isinstance(item, dict):
            continue
        services.append(
            {
                "name": item.get("name"),
                "description": (item.get("description") or "")[:250],
                "availability": item.get("availability"),
                "how_to_avail": item.get("how_to_avail"),
                "charges": item.get("charges"),
            }
        )

    nearby = []
    for item in doc.get("nearby_attractions") or []:
        if not isinstance(item, dict):
            continue
        nearby.append(
            {
                "name": item.get("name"),
                "description": (item.get("description") or "")[:200],
                "distance": item.get("distance"),
                "travel_time": item.get("travel_time"),
                "notes": item.get("notes"),
            }
        )

    base.update(
        {
            "dining": dining,
            "faqs": faqs,
            "activities": activities,
            "services": services,
            "nearby_attractions": nearby,
        }
    )
    return base


def summarize_room(doc: dict[str, Any], *, detail: bool = False) -> dict[str, Any]:
    """Summarize a room document. detail=True includes packages + room policies."""
    base = {
        "id": doc.get("id") or doc.get("_id"),
        "property_id": str(doc.get("property_id")) if doc.get("property_id") is not None else None,
        "property_name": doc.get("property_name"),
        "room_name": doc.get("room_name"),
        "room_type": doc.get("room_type"),
        "room_code": doc.get("room_code"),
        "description": (doc.get("description") or "")[:450],
        "max_guests": doc.get("max_guests"),
        "bed_type": doc.get("bed_type"),
        "view": doc.get("view"),
        "ideal_for": doc.get("ideal_for") or [],
        "amenities": (doc.get("amenities") or [])[:10],
        "room_count": doc.get("room_count"),
        "is_available": doc.get("is_available"),
        "is_active": doc.get("is_active", True),
        "image_urls": _trim_images(doc.get("image_urls"), 3),
    }
    if not detail:
        return base

    packages = []
    for pkg in doc.get("packages") or []:
        if not isinstance(pkg, dict):
            continue
        packages.append(
            {
                "package_name": pkg.get("package_name"),
                "meal_plan": pkg.get("meal_plan"),
                "price_unit": pkg.get("price_unit"),
                "base_occupancy": pkg.get("base_occupancy"),
                "extra_adult_charge": pkg.get("extra_adult_charge"),
                # Catalog may include indicative charges; never invent live rates.
                "weekday_price": pkg.get("weekday_price"),
                "weekend_price": pkg.get("weekend_price"),
                "holiday_price": pkg.get("holiday_price"),
                "is_active": pkg.get("is_active", True),
            }
        )

    policies = []
    for item in doc.get("policies") or []:
        if not isinstance(item, dict):
            continue
        policies.append(
            {
                "category": item.get("category"),
                "description": item.get("description"),
            }
        )

    base.update(
        {
            "packages": packages,
            "policies": policies,
            "min_price": doc.get("min_price"),
        }
    )
    return base


def summarize_experience(doc: dict[str, Any]) -> dict[str, Any]:
    packages = []
    for pkg in doc.get("packages") or []:
        if not isinstance(pkg, dict):
            continue
        packages.append(
            {
                "package_name": pkg.get("package_name"),
                "package_description": (pkg.get("package_description") or "")[:250],
                "pricing_unit": pkg.get("pricing_unit"),
                "group_size_min": pkg.get("group_size_min"),
                "group_size_max": pkg.get("group_size_max"),
                "weekday_price": pkg.get("weekday_price"),
                "weekend_price": pkg.get("weekend_price"),
            }
        )
    return {
        "id": doc.get("id") or doc.get("_id"),
        "property_id": doc.get("property_id"),
        "property_name": doc.get("property_name"),
        "experience_name": doc.get("experience_name"),
        "experience_category": doc.get("experience_category"),
        "description": (doc.get("description") or "")[:300],
        "duration": doc.get("duration"),
        "packages": packages[:2],
        "image_urls": [
            {"url": img.get("url"), "label": img.get("label")}
            for img in (doc.get("image_urls") or [])[:2]
            if isinstance(img, dict) and img.get("url")
        ],
    }


def get_recent_conversation_memory(user_phone: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
    """Load recent chat turns from MongoDB conversations collection."""
    if not user_phone:
        return []
    db = get_db()
    query = {**_client_filter(), "user_phone": {"$regex": re.escape(user_phone[-10:])}}
    doc = db.conversations.find_one(query, sort=[("updated_at", -1)])
    if not doc:
        return []
    messages = doc.get("messages") or []
    recent = messages[-limit:]
    return [
        {
            "role": m.get("role"),
            "content": (m.get("content") or "")[:300],
            "timestamp": str(m.get("timestamp") or ""),
        }
        for m in recent
        if isinstance(m, dict) and m.get("content")
    ]


def append_voice_turn(
    *,
    call_id: str,
    role: str,
    text: str,
    user_phone: str | None = None,
) -> str | None:
    """Append a voice transcript turn into conversations (channel=voice)."""
    from datetime import datetime, timezone

    db = get_db()
    now = datetime.now(timezone.utc)
    message = {
        "role": "assistant" if role == "agent" else role,
        "content": text.strip(),
        "type": "voice",
        "meta": {"call_id": call_id},
        "timestamp": now,
        "llm_usage": None,
    }
    query = {**_client_filter(), "channel": "voice", "call_id": call_id}
    result = db.conversations.update_one(
        query,
        {
            "$setOnInsert": {
                "client_id": _as_object_id(CLIENT_ID),
                "channel": "voice",
                "call_id": call_id,
                "user_phone": user_phone,
                "lead_id": None,
                "channel_thread_id": None,
                "created_at": now,
            },
            "$set": {"updated_at": now},
            "$push": {"messages": message},
        },
        upsert=True,
    )
    return str(result.upserted_id) if result.upserted_id else call_id
