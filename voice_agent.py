"""OpenAI Agents SDK RealtimeAgent for Radisson Hotel Goa voice calls."""

from __future__ import annotations

import json
from typing import Any

from agents.decorators import tool
from agents.realtime import RealtimeAgent

from config import SYSTEM_PROMPT
from tools.hotel_tools import execute_tool


def _tool_result(name: str, arguments: dict[str, Any]) -> str:
    result = execute_tool(name, arguments)
    return json.dumps(result, ensure_ascii=False, default=str)


@tool
def discover(
    intent: str = "stay",
    location: str = "",
    guests: int = 2,
    discover_eligible: bool = True,
) -> str:
    """First-browse catalog tool. Call silently — do not speak before results.
    Use only when the guest has not narrowed a location/property.
    Returns 2–4 suitable options only (never the full catalog).
    Intent may be stay, rooms, experiences, or eventspaces.
    """
    return _tool_result(
        "discover",
        {
            "intent": intent,
            "location": location,
            "guests": guests,
            "discover_eligible": discover_eligible,
        },
    )


@tool
def showcase(
    property_name: str = "",
    room_name: str = "",
    location: str = "",
    focus: str = "property",
    venue_name: str = "",
) -> str:
    """Detail showcase when guest mentions a property/room/venue or narrows location.
    Call silently. focus: property | room | experience | eventspace.
    """
    return _tool_result(
        "showcase",
        {
            "property_name": property_name,
            "room_name": room_name,
            "location": location,
            "focus": focus,
            "venue_name": venue_name,
        },
    )


@tool
def get_catalog_info(
    topic: str,
    property_name: str = "",
    room_name: str = "",
) -> str:
    """Call silently before discussing stay/venue detail.
    topic: property | room | experience | eventspace | amenities | policies |
    dining | faqs | activities | services | nearby | photos | packages.
    """
    return _tool_result(
        "get_catalog_info",
        {
            "topic": topic,
            "property_name": property_name,
            "room_name": room_name,
        },
    )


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
    Does NOT confirm live availability, final pricing, payments, or booking.
    """
    return _tool_result(
        "get_booking",
        {
            "property_name": property_name,
            "room_name": room_name,
            "check_in": check_in,
            "check_out": check_out,
            "guests": guests,
            "guest_name": guest_name,
            "experience_name": experience_name,
        },
    )


@tool
def rag_search(
    query: str,
    collection_name: str = "properties",
    k: int = 3,
) -> str:
    """Semantic RAG over MongoDB. Call silently.
    collection_name: properties | rooms | experiences | eventspaces.
    Answer ONLY from returned text.
    """
    return _tool_result(
        "rag_search",
        {
            "query": query,
            "collection_name": collection_name,
            "k": k,
        },
    )


VOICE_AGENT_TOOLS = [discover, showcase, get_catalog_info, get_booking, rag_search]
VOICE_AGENT_TOOL_MAP = {t.name: t for t in VOICE_AGENT_TOOLS}


def build_voice_agent(
    *,
    extra_instructions: str | None = None,
    language: str | None = None,
) -> RealtimeAgent:
    """Build the Radisson hotel RealtimeAgent (OpenAI Agents SDK)."""
    instructions = SYSTEM_PROMPT
    if extra_instructions:
        instructions = f"{instructions}\n\n# ADDITIONAL CONTEXT\n{extra_instructions}"
    if language:
        instructions = (
            f"{instructions}\n\n# LANGUAGE\n"
            f"Respond in {language} for the entire conversation unless the user switches."
        )

    return RealtimeAgent(
        name="Radisson Hotel Goa Voice Sales Agent",
        instructions=instructions,
        tools=list(VOICE_AGENT_TOOLS),
    )


def tools_as_openai_realtime(agent: RealtimeAgent | None = None) -> list[dict[str, Any]]:
    """Convert Agents SDK FunctionTools to OpenAI Realtime function schemas."""
    tools = list(agent.tools) if agent is not None else list(VOICE_AGENT_TOOLS)
    schemas: list[dict[str, Any]] = []
    for tool_obj in tools:
        schema = getattr(tool_obj, "params_json_schema", None) or {}
        properties = schema.get("properties") or {}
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


def execute_agent_tool(name: str, arguments: dict[str, Any] | str | None = None) -> dict[str, Any]:
    """Execute an Agents SDK voice tool by name (delegates to hotel catalog)."""
    if name not in VOICE_AGENT_TOOL_MAP:
        return {"ok": False, "error": f"Unknown tool: {name}"}
    return execute_tool(name, arguments)


def agent_tool_names() -> list[str]:
    return [t.name for t in VOICE_AGENT_TOOLS]
