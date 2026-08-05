"""LangChain tools for Radisson Hotel Goa stay catalog (MongoDB-backed)."""

from __future__ import annotations

import json
from typing import Any

from langchain_core.tools import tool

from database.catalog import (
    get_eventspace,
    get_property,
    get_room,
    list_eventspaces,
    list_experiences,
    list_properties,
    list_rooms,
    summarize_eventspace,
    summarize_experience,
    summarize_property,
    summarize_room,
)
from database.rag import retrieval_query


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


@tool
def discover(
    intent: str = "stay",
    location: str = "",
    guests: int = 2,
    discover_eligible: bool = True,
) -> str:
    """First-browse catalog tool. Call silently — do not speak before results.
    Use only when the guest has not narrowed a location/property
    and query_rewrite.discover_eligible is true. Returns 2–4 suitable options only
    (never the full catalog). Intent may be stay, rooms, experiences, or eventspaces
    (wedding / venue / corporate / reception).
    """
    if not discover_eligible:
        return _json(
            {
                "ok": False,
                "error": "discover_not_eligible",
                "message": "Guest has already narrowed preference. Use showcase instead.",
            }
        )

    location = (location or "").strip() or None
    intent = (intent or "stay").lower()
    options: list[dict[str, Any]] = []

    if intent in {"experience", "experiences"}:
        for exp in list_experiences(property_name=location, query_text=location, limit=4):
            options.append({"type": "experience", **summarize_experience(exp)})
    elif intent in {
        "event",
        "events",
        "eventspace",
        "eventspaces",
        "venue",
        "venues",
        "wedding",
        "reception",
        "corporate",
    }:
        ideal = None
        if intent in {"wedding", "reception", "corporate"}:
            ideal = intent
        for venue in list_eventspaces(
            property_name=location,
            ideal_for=ideal,
            limit=4,
        ):
            options.append({"type": "eventspace", **summarize_eventspace(venue)})
        if not options:
            for venue in list_eventspaces(limit=4):
                options.append({"type": "eventspace", **summarize_eventspace(venue)})
    else:
        props = list_properties(location=location, limit=3)
        for prop in props:
            item: dict[str, Any] = {"type": "property", **summarize_property(prop)}
            rooms = list_rooms(property_id=prop.get("id") or prop.get("_id"), limit=2)
            item["sample_rooms"] = [summarize_room(r) for r in rooms]
            options.append(item)

        if intent in {"room", "rooms"} and not options:
            for room in list_rooms(property_name=location, limit=4):
                options.append({"type": "room", **summarize_room(room)})

    # Cap strictly to 2–4
    options = options[:4]
    if len(options) < 2 and not options:
        # Fallback: show up to 3 properties without location filter
        for prop in list_properties(limit=3):
            options.append({"type": "property", **summarize_property(prop)})

    return _json(
        {
            "ok": True,
            "mode": "discover",
            "intent": intent,
            "guests": guests,
            "count": len(options),
            "options": options[:4],
            "note": "Show only these options. Do not invent names, amenities, photos, or policies.",
        }
    )


@tool
def showcase(
    property_name: str = "",
    room_name: str = "",
    location: str = "",
    focus: str = "property",
    venue_name: str = "",
) -> str:
    """Detail showcase when guest mentions a property/room/venue, narrows location
    (e.g. South Goa, Candolim), or wants more details on suggested options.
    Call silently — do not speak filler before results.
    focus: property | room | experience | eventspace (venue/wedding/corporate).
    Returns catalog facts only from MongoDB.
    """
    focus = (focus or "property").lower()
    location = (location or "").strip()
    property_name = (property_name or "").strip()
    room_name = (room_name or "").strip()
    venue_name = (venue_name or "").strip()

    result: dict[str, Any] = {"ok": True, "mode": "showcase", "focus": focus}

    if focus in {
        "eventspace",
        "eventspaces",
        "venue",
        "venues",
        "event",
        "events",
        "wedding",
        "reception",
        "corporate",
    } or venue_name:
        venue = get_eventspace(
            venue_name=venue_name or room_name or None,
            property_name=property_name or None,
        )
        if venue:
            result["eventspace"] = summarize_eventspace(venue, detail=True)
            prop = get_property(property_id=venue.get("property_id"))
            if prop:
                result["property"] = summarize_property(prop, detail=False)
        else:
            ideal = focus if focus in {"wedding", "reception", "corporate"} else None
            venues = list_eventspaces(
                property_name=property_name or location or None,
                venue_name=venue_name or None,
                ideal_for=ideal,
                limit=4,
            )
            result["eventspaces"] = [summarize_eventspace(v, detail=True) for v in venues]
            if not venues:
                result["ok"] = False
                result["error"] = "eventspace_not_found"
        return _json(result)

    if focus in {"room", "rooms"} or room_name:
        room = get_room(room_name=room_name or None, property_name=property_name or None)
        if not room and property_name:
            rooms = list_rooms(property_name=property_name, limit=4)
            result["rooms"] = [summarize_room(r, detail=True) for r in rooms]
        elif room:
            result["room"] = summarize_room(room, detail=True)
            prop = get_property(property_id=room.get("property_id"))
            if prop:
                result["property"] = summarize_property(prop, detail=False)
        else:
            result["ok"] = False
            result["error"] = "room_not_found"
        return _json(result)

    if focus in {"experience", "experiences"}:
        exps = list_experiences(
            property_name=property_name or location or None,
            query_text=room_name or None,
            limit=4,
        )
        result["experiences"] = [summarize_experience(e) for e in exps]
        if not exps:
            result["ok"] = False
            result["error"] = "experience_not_found"
        return _json(result)

    # Property / location focus
    prop = None
    if property_name:
        prop = get_property(name=property_name)
    if not prop and location:
        props = list_properties(location=location, limit=3)
        result["properties"] = [summarize_property(p) for p in props]
        if props:
            prop = props[0]
    if prop:
        result["property"] = summarize_property(prop, detail=True)
        pid = prop.get("id") or prop.get("_id")
        result["rooms"] = [summarize_room(r, detail=True) for r in list_rooms(property_id=pid, limit=4)]
        result["experiences"] = [
            summarize_experience(e) for e in list_experiences(property_id=pid, limit=3)
        ]
        result["eventspaces"] = [
            summarize_eventspace(v) for v in list_eventspaces(property_id=pid, limit=3)
        ]
    elif "properties" not in result:
        result["ok"] = False
        result["error"] = "property_not_found"

    return _json(result)


@tool
def get_catalog_info(
    topic: str,
    property_name: str = "",
    room_name: str = "",
) -> str:
    """Call silently before discussing any stay/venue detail. topic options:
    property | room | experience | eventspace | venue | amenities | policies |
    dining | faqs | activities | services | nearby | attractions | photos | packages.
    For venues, pass venue name in room_name or property_name as available.
    Returns only MongoDB facts — never invent missing fields.
    """
    topic = (topic or "property").lower()
    property_name = (property_name or "").strip()
    room_name = (room_name or "").strip()

    if topic in {
        "eventspace",
        "eventspaces",
        "venue",
        "venues",
        "wedding",
        "reception",
        "corporate",
        "capacity",
    }:
        venue = get_eventspace(
            venue_name=room_name or None,
            property_name=property_name or None,
        )
        if venue:
            summary = summarize_eventspace(venue, detail=True)
            if topic in {"amenities"}:
                return _json(
                    {
                        "ok": True,
                        "topic": topic,
                        "venue_name": summary.get("venue_name"),
                        "amenities": summary.get("amenities"),
                    }
                )
            if topic in {"capacity"}:
                return _json(
                    {
                        "ok": True,
                        "topic": topic,
                        "venue_name": summary.get("venue_name"),
                        "capacity_min": summary.get("capacity_min"),
                        "capacity_max": summary.get("capacity_max"),
                    }
                )
            if topic in {"packages", "package"}:
                return _json(
                    {
                        "ok": True,
                        "topic": topic,
                        "venue_name": summary.get("venue_name"),
                        "packages": summary.get("packages"),
                        "min_price": summary.get("min_price"),
                        "note": "Do not confirm live availability or final pricing on call.",
                    }
                )
            return _json({"ok": True, "topic": topic, "eventspace": summary})

        ideal = topic if topic in {"wedding", "reception", "corporate"} else None
        venues = list_eventspaces(
            property_name=property_name or None,
            venue_name=room_name or None,
            ideal_for=ideal,
            limit=4,
        )
        if venues:
            return _json(
                {
                    "ok": True,
                    "topic": topic,
                    "eventspaces": [summarize_eventspace(v, detail=True) for v in venues],
                }
            )
        return _json({"ok": False, "error": "eventspace_not_found"})

    if topic in {"room", "rooms"} or room_name:
        room = get_room(room_name=room_name or None, property_name=property_name or None)
        if not room and property_name:
            rooms = list_rooms(property_name=property_name, limit=4)
            if rooms:
                return _json(
                    {
                        "ok": True,
                        "topic": topic,
                        "rooms": [summarize_room(r, detail=True) for r in rooms],
                    }
                )
        if not room:
            return _json({"ok": False, "error": "room_not_found"})
        summary = summarize_room(room, detail=True)
        if topic in {"amenities"}:
            return _json(
                {
                    "ok": True,
                    "topic": topic,
                    "room_name": summary.get("room_name"),
                    "amenities": summary.get("amenities"),
                }
            )
        if topic in {"policies"}:
            return _json(
                {
                    "ok": True,
                    "topic": topic,
                    "room_name": summary.get("room_name"),
                    "policies": summary.get("policies"),
                }
            )
        if topic in {"packages", "package", "meal_plan"}:
            return _json(
                {
                    "ok": True,
                    "topic": topic,
                    "room_name": summary.get("room_name"),
                    "packages": summary.get("packages"),
                    "note": "Do not confirm live availability or final pricing on call.",
                }
            )
        return _json({"ok": True, "topic": topic, "room": summary})

    if topic in {"experience", "experiences"}:
        exps = list_experiences(property_name=property_name or None, limit=4)
        return _json(
            {
                "ok": True,
                "topic": topic,
                "experiences": [summarize_experience(e) for e in exps],
            }
        )

    prop = get_property(name=property_name) if property_name else None
    if not prop and property_name:
        props = list_properties(location=property_name, limit=1)
        prop = props[0] if props else None
    if not prop:
        props = list_properties(limit=3)
        return _json(
            {
                "ok": True,
                "topic": topic,
                "properties": [summarize_property(p) for p in props],
                "note": "Ask which property they mean before going deeper.",
            }
        )

    summary = summarize_property(prop, detail=True)
    name = summary.get("property_name")

    topic_map = {
        "amenities": {"amenities": summary.get("amenities")},
        "policies": {"policies": summary.get("policies")},
        "dining": {"dining": summary.get("dining")},
        "faqs": {"faqs": summary.get("faqs")},
        "faq": {"faqs": summary.get("faqs")},
        "activities": {"activities": summary.get("activities")},
        "services": {"services": summary.get("services")},
        "nearby": {"nearby_attractions": summary.get("nearby_attractions")},
        "attractions": {"nearby_attractions": summary.get("nearby_attractions")},
        "photos": {"image_urls": summary.get("image_urls")},
        "images": {"image_urls": summary.get("image_urls")},
    }
    if topic in topic_map:
        return _json({"ok": True, "topic": topic, "property_name": name, **topic_map[topic]})

    return _json({"ok": True, "topic": topic, "property": summary})


@tool
def get_booking(
    property_name: str,
    room_name: str,
    check_in: str,
    check_out: str,
    guests: int,
    guest_name: str = "",
    experience_name: str = "",
) -> str:
    """Capture a stay enquiry when the guest is ready.
    Prefer calling when you have: guest name, property, room, guests, dates,
    and experience (or 'none' if they skipped).
    Does NOT confirm live availability, final pricing, payments, or booking.
    After success, tell the guest our team will reach out for booking.
    """
    missing = [
        name
        for name, val in [
            ("property", property_name),
            ("room", room_name),
            ("check_in", check_in),
            ("check_out", check_out),
            ("guests", guests),
            ("guest_name", guest_name),
        ]
        if not val
    ]
    if missing:
        return _json(
            {
                "ok": False,
                "error": "incomplete_enquiry_state",
                "message": (
                    "Need guest name, property, room, dates, and guests before get_booking. "
                    "Experience is optional (pass 'none' if skipped)."
                ),
                "missing": missing,
            }
        )

    prop = get_property(name=property_name)
    if not prop:
        props = list_properties(location=property_name, limit=1)
        prop = props[0] if props else None

    room = None
    if prop:
        rooms = list_rooms(
            property_id=prop.get("id") or prop.get("_id"),
            room_name=room_name,
            limit=3,
        )
        room = rooms[0] if rooms else None
    if not room:
        room = get_room(room_name=room_name, property_name=property_name)

    if not prop or not room:
        return _json(
            {
                "ok": False,
                "error": "catalog_mismatch",
                "message": "Property or room not found in catalog. Confirm names with guest.",
            }
        )

    experience = (experience_name or "").strip()
    if experience.lower() in {"", "none", "no", "n/a", "na", "skip"}:
        experience = None
    elif prop:
        # Soft-validate experience against property catalog when possible
        matches = list_experiences(
            property_id=prop.get("id") or prop.get("_id"),
            query_text=experience,
            limit=1,
        )
        if matches:
            experience = matches[0].get("experience_name") or matches[0].get("name") or experience

    display_name = (guest_name or "").strip()
    return _json(
        {
            "ok": True,
            "mode": "get_booking",
            "can_confirm_on_call": False,
            "enquiry": {
                "guest_name": display_name,
                "property": prop.get("property_name"),
                "room": room.get("room_name"),
                "experience": experience,
                "check_in": check_in,
                "check_out": check_out,
                "guests": guests,
                "max_guests_for_room": room.get("max_guests"),
            },
            "booking_url": prop.get("booking_url"),
            "spoken_close": (
                f"Thank you, {display_name}. Our team will reach out shortly "
                "to help with your booking."
                if display_name
                else "Thank you. Our team will reach out shortly to help with your booking."
            ),
            "guidance": (
                "Do not confirm final pricing, live availability, payments, refunds, "
                "or that the booking is done. Use spoken_close (adapt to guest language). "
                "Say our team will reach out for booking. Optionally share booking_url."
            ),
        }
    )


@tool
def rag_search(
    query: str,
    collection_name: str = "properties",
    k: int = 3,
) -> str:
    """Semantic RAG over MongoDB Atlas Vector Search (enrich_text + embeddings).
    Call silently — do not say you are searching or bringing information.
    Use during voice conversation for natural questions about stays, rooms,
    amenities, dining, nearby places, experiences, venues, or policies.

    collection_name: properties | rooms | experiences | eventspaces
    Returns top-k similar catalog snippets. Answer ONLY from returned text.
    """
    query = (query or "").strip()
    if not query:
        return _json({"ok": False, "error": "empty_query"})

    collection_name = (collection_name or "properties").strip().lower()
    try:
        hits = retrieval_query(query, collection_name, k=k)
    except Exception as exc:
        return _json({"ok": False, "error": str(exc)})

    return _json(
        {
            "ok": True,
            "mode": "rag_search",
            "query": query,
            "collection": collection_name,
            "count": len(hits),
            "results": hits,
            "note": "Use only these retrieved facts. Never invent property/room details.",
        }
    )


HOTEL_TOOLS = [discover, showcase, get_catalog_info, get_booking, rag_search]
TOOL_MAP = {t.name: t for t in HOTEL_TOOLS}


def tools_as_openai_realtime() -> list[dict[str, Any]]:
    """Convert LangChain tools to OpenAI Realtime function tool schemas."""
    schemas: list[dict[str, Any]] = []
    for tool_obj in HOTEL_TOOLS:
        schema = tool_obj.args_schema.model_json_schema() if tool_obj.args_schema else {}
        properties = schema.get("properties") or {}
        # Remove title noise; keep type/description/default
        clean_props: dict[str, Any] = {}
        for key, meta in properties.items():
            clean_props[key] = {
                k: v for k, v in meta.items() if k in {"type", "description", "default", "enum"}
            }
            if "type" not in clean_props[key]:
                clean_props[key]["type"] = "string"
        schemas.append(
            {
                "type": "function",
                "name": tool_obj.name,
                "description": tool_obj.description or tool_obj.name,
                "parameters": {
                    "type": "object",
                    "properties": clean_props,
                    "required": schema.get("required") or [],
                    "additionalProperties": False,
                },
            }
        )
    return schemas


def execute_tool(name: str, arguments: dict[str, Any] | str | None = None) -> dict[str, Any]:
    """Execute a LangChain hotel tool by name."""
    tool_obj = TOOL_MAP.get(name)
    if not tool_obj:
        return {"ok": False, "error": f"Unknown tool: {name}"}

    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments) if arguments.strip() else {}
        except json.JSONDecodeError:
            return {"ok": False, "error": "Invalid JSON arguments"}

    args = arguments or {}
    try:
        raw = tool_obj.invoke(args)
        if isinstance(raw, str):
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                return {"ok": True, "result": raw}
        return raw if isinstance(raw, dict) else {"ok": True, "result": raw}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
