import json
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from starlette.responses import Response

from call_registry import call_registry
from config import (
    CORS_ORIGIN_REGEX,
    CORS_ORIGINS,
    OPENAI_API_KEY,
    OPENAI_REALTIME_MODEL,
    OPENAI_REALTIME_VOICE,
)
from database.catalog import append_voice_turn, get_recent_conversation_memory
from database.mongo import mongo_ready
from database.rag import rag_ready, retrieval_query
from firebase_store import (
    build_memory_context,
    end_call as firebase_end_call,
    get_user_memory,
    is_enabled as firebase_enabled,
    save_message,
    start_call as firebase_start_call,
    update_profile,
)
from session import (
    OPENAI_CLIENT_SECRETS_URL,
    OPENAI_REALTIME_CALLS_URL,
    build_client_secret_payload,
    build_webrtc_session_config,
)
from twilio_voice import router as twilio_router, twilio_enabled
from voice_agent import (
    agent_tool_names,
    build_voice_agent,
    execute_agent_tool,
    tools_as_openai_realtime,
)

app = FastAPI(
    title="Radisson Hotel Goa Voice Sales Agent API",
    description=(
        "OpenAI Agents SDK RealtimeAgent for Radisson Goa stays — "
        "WebRTC ephemeral tokens + Twilio phone + MongoDB catalog tools."
    ),
    version="2.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_origin_regex=CORS_ORIGIN_REGEX or None,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(twilio_router)


class SessionTokenRequest(BaseModel):
    user_id: str | None = Field(
        default=None,
        description="Stable user id from localStorage. Loads Firebase memory if configured.",
        examples=["anon-uuid-or-email-hash"],
    )
    user_phone: str | None = Field(
        default=None,
        description="Optional phone to load prior MongoDB conversation memory.",
        examples=["919518945191"],
    )
    language: str | None = Field(
        default=None,
        description="ISO-639-1 code, e.g. en, hi. Guides transcription and replies.",
        examples=["en"],
    )
    voice: str | None = Field(
        default=None,
        description="OpenAI voice name, e.g. marin, cedar, alloy.",
        examples=["marin"],
    )
    context: str | None = Field(
        default=None,
        description="Optional extra context appended to system prompt.",
        examples=["Internal test call."],
    )


class ToolExecuteRequest(BaseModel):
    name: str = Field(
        ...,
        description="Tool name: discover | showcase | get_catalog_info | get_booking | rag_search",
    )
    arguments: dict[str, Any] | str | None = Field(
        default=None,
        description="Tool arguments object or JSON string from Realtime function call.",
    )


class RagSearchRequest(BaseModel):
    query: str = Field(..., min_length=1)
    collection_name: str = Field(default="properties")
    k: int = Field(default=3, ge=1, le=5)


class SaveMessageRequest(BaseModel):
    user_id: str | None = Field(default=None, description="Optional Firebase user id")
    user_phone: str | None = Field(default=None, description="Optional phone for Mongo conversations")
    role: str = Field(..., pattern="^(user|agent)$")
    text: str = Field(..., min_length=1)


class UpdateProfileRequest(BaseModel):
    name: str | None = None
    company: str | None = None
    email: str | None = None
    phone: str | None = None
    industry: str | None = None
    service: str | None = None
    project_type: str | None = None
    budget: str | None = None
    timeline: str | None = None
    challenges: str | None = None
    language: str | None = None


class HangupRequest(BaseModel):
    reason: str | None = Field(
        default=None,
        description="Optional message shown to the user when the call ends.",
        examples=["Thank you. Our team will follow up shortly."],
    )


def _require_api_key() -> str:
    if not OPENAI_API_KEY:
        raise HTTPException(
            status_code=500,
            detail="OPENAI_API_KEY is not configured on the server.",
        )
    return OPENAI_API_KEY


@app.get("/health")
def health() -> dict[str, Any]:
    agent = build_voice_agent()
    return {
        "status": "ok",
        "firebase": "enabled" if firebase_enabled() else "disabled",
        "mongodb": "enabled" if mongo_ready() else "disabled",
        "rag": "enabled" if rag_ready() else "disabled",
        "twilio": "enabled" if twilio_enabled() else "disabled",
        "agents_sdk": "openai-agents",
        "agent": agent.name,
        "tools": agent_tool_names(),
    }


@app.get("/api/config")
def public_config() -> dict[str, Any]:
    """Public settings the frontend can use before connecting."""
    agent = build_voice_agent()
    return {
        "brand": "Radisson Hotel Goa",
        "model": OPENAI_REALTIME_MODEL,
        "default_voice": OPENAI_REALTIME_VOICE,
        "connection_modes": ["webrtc_ephemeral", "webrtc_unified", "twilio_phone"],
        "recommended_mode": "webrtc_ephemeral",
        "agents_sdk": {
            "python": "openai-agents (RealtimeAgent + RealtimeRunner)",
            "browser": "@openai/agents/realtime (RealtimeAgent + RealtimeSession) with ek_ token",
            "agent_name": agent.name,
        },
        "twilio_enabled": twilio_enabled(),
        "twilio_incoming_webhook": "/twilio/incoming-call",
        "realtime_calls_url": OPENAI_REALTIME_CALLS_URL,
        "firebase_enabled": firebase_enabled(),
        "mongodb_enabled": mongo_ready(),
        "tools": agent_tool_names(),
        "tool_schemas": tools_as_openai_realtime(agent),
        "memory": {
            "firebase": firebase_enabled(),
            "mongodb_conversations": mongo_ready(),
            "user_id_source": "localStorage",
            "message_limit": 20,
        },
        "audio": {
            "input_format": "browser_microphone",
            "output_format": "webrtc_audio_track",
            "events_channel": "oai-events",
        },
        "cors_origins": CORS_ORIGINS,
        "greeting": "Hello, welcome to Radisson Hotel Goa. In which language would you like to continue?",
    }


@app.post("/api/session/token")
async def create_session_token(body: SessionTokenRequest | None = None) -> dict[str, Any]:
    """
    Mint an ephemeral OpenAI Realtime token (ek_...) from Agents SDK RealtimeAgent.

    Frontend (JS Agents SDK):
    1. POST here → receive token
    2. new RealtimeAgent({ name, instructions/tools from /api/config })
    3. new RealtimeSession(agent).connect({ apiKey: token })

    Or raw WebRTC:
    1. POST here → token
    2. RTCPeerConnection + oai-events data channel
    3. POST SDP to OpenAI /v1/realtime/calls with Bearer <token>
    """
    api_key = _require_api_key()
    req = body or SessionTokenRequest()

    memory_context = ""
    if req.user_id and firebase_enabled():
        memory_context = build_memory_context(req.user_id)

    mongo_memory = ""
    if req.user_phone and mongo_ready():
        turns = get_recent_conversation_memory(req.user_phone, limit=10)
        if turns:
            lines = ["# PRIOR CONVERSATION MEMORY (MongoDB)"]
            for turn in turns:
                role = "Guest" if turn.get("role") == "user" else "Agent"
                lines.append(f"- {role}: {turn.get('content')}")
            mongo_memory = "\n".join(lines)

    extra_instructions = req.context or ""
    if memory_context:
        extra_instructions = f"{extra_instructions}\n\n{memory_context}".strip()
    if mongo_memory:
        extra_instructions = f"{extra_instructions}\n\n{mongo_memory}".strip()

    agent = build_voice_agent(
        extra_instructions=extra_instructions or None,
        language=req.language,
    )
    payload = build_client_secret_payload(
        language=req.language,
        voice=req.voice,
        extra_instructions=extra_instructions or None,
    )

    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(
            OPENAI_CLIENT_SECRETS_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
        )

    if response.status_code >= 400:
        raise HTTPException(
            status_code=response.status_code,
            detail={"message": "Failed to create realtime session token", "openai": response.json()},
        )

    data = response.json()
    call_id = call_registry.create_call()

    if req.user_id and firebase_enabled():
        firebase_start_call(req.user_id, call_id)

    return {
        "call_id": call_id,
        "token": data.get("value"),
        "expires_at": data.get("expires_at"),
        "session": data.get("session"),
        "events_url": f"/api/calls/{call_id}/events",
        "memory_loaded": bool(memory_context or mongo_memory),
        "firebase_enabled": firebase_enabled(),
        "mongodb_enabled": mongo_ready(),
        "agents_sdk": "openai-agents",
        "agent": agent.name,
        "tools": agent_tool_names(),
    }


@app.websocket("/api/calls/{call_id}/events")
async def call_events(websocket: WebSocket, call_id: str) -> None:
    """
    Frontend connects here while the call is live.
    Backend pushes {"type": "hangup"} when POST /api/calls/{call_id}/hangup is called.
    """
    await websocket.accept()
    await call_registry.register_socket(call_id, websocket)
    try:
        while True:
            # Keep connection open; ignore client pings/text.
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        await call_registry.unregister_socket(call_id, websocket)


@app.get("/api/calls/{call_id}/status")
def get_call_status(call_id: str) -> dict[str, Any]:
    """Polling fallback if WebSocket is unavailable."""
    try:
        return call_registry.get_status(call_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Call not found.")


@app.post("/api/calls/{call_id}/hangup")
async def request_hangup(
    call_id: str,
    body: HangupRequest | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """
    Tell the frontend to hang up this call.
    The connected client should end WebRTC and stop the microphone.
    Optional query param: user_id — marks call ended in Firebase.
    """
    try:
        result = await call_registry.request_hangup(call_id, reason=body.reason if body else None)
        if user_id and firebase_enabled():
            firebase_end_call(user_id, call_id, reason=body.reason if body else None)
        return result
    except KeyError:
        raise HTTPException(status_code=404, detail="Call not found.")


@app.post("/api/tools/execute")
def run_tool(body: ToolExecuteRequest) -> dict[str, Any]:
    """
    Execute an Agents SDK voice tool (MongoDB-backed hotel catalog).

    Frontend: when Realtime emits a function call on oai-events, POST here,
    then send function_call_output back on the data channel.
    (JS RealtimeSession can also run tools client-side if tools are registered.)
    """
    if not mongo_ready():
        raise HTTPException(status_code=503, detail="MongoDB is not configured or unreachable.")

    result = execute_agent_tool(body.name, body.arguments)
    return {"name": body.name, "result": result, "agents_sdk": True}


@app.post("/api/rag/search")
def rag_search_endpoint(body: RagSearchRequest) -> dict[str, Any]:
    """Direct RAG retrieval (MongoDB Atlas Vector Search). Same as rag_search tool."""
    if not mongo_ready():
        raise HTTPException(status_code=503, detail="MongoDB is not configured or unreachable.")
    try:
        results = retrieval_query(body.query, body.collection_name, k=body.k)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {
        "ok": True,
        "query": body.query,
        "collection": body.collection_name,
        "count": len(results),
        "results": results,
    }


@app.post("/api/calls/{call_id}/messages")
def save_call_message(call_id: str, body: SaveMessageRequest) -> dict[str, Any]:
    """Save a transcript line to Firebase and/or MongoDB conversations."""
    saved_firebase = False
    message_id = None
    if body.user_id and firebase_enabled():
        message_id = save_message(body.user_id, call_id, body.role, body.text)
        saved_firebase = bool(message_id)

    saved_mongo = False
    if mongo_ready():
        try:
            append_voice_turn(
                call_id=call_id,
                role=body.role,
                text=body.text,
                user_phone=body.user_phone,
            )
            saved_mongo = True
        except Exception:
            saved_mongo = False

    return {
        "saved": saved_firebase or saved_mongo,
        "firebase": saved_firebase,
        "mongodb": saved_mongo,
        "message_id": message_id,
    }


@app.post("/api/users/{user_id}/profile")
def save_user_profile(user_id: str, body: UpdateProfileRequest) -> dict[str, Any]:
    """Save or update lead fields (name, email, company, etc.)."""
    if not firebase_enabled():
        return {"saved": False, "reason": "firebase_not_configured"}

    updated = update_profile(user_id, body.model_dump())
    return {"saved": bool(updated), "profile": updated}


@app.get("/api/users/{user_id}/memory")
def read_user_memory(user_id: str) -> dict[str, Any]:
    """Return stored profile + recent messages for a returning user."""
    if not firebase_enabled():
        return {"firebase_enabled": False, "user_id": user_id, "profile": {}, "messages": []}

    memory = get_user_memory(user_id)
    memory["firebase_enabled"] = True
    return memory


@app.post("/api/session/webrtc")
async def create_webrtc_session(request: Request) -> Response:
    """
    Unified WebRTC interface: client sends SDP offer, server returns SDP answer.

    Request body: raw SDP text (Content-Type: application/sdp or text/plain).
    Optional query params: language, voice, context
    """
    api_key = _require_api_key()
    sdp_offer = (await request.body()).decode("utf-8")
    if not sdp_offer.strip():
        raise HTTPException(status_code=400, detail="SDP offer body is required.")

    language = request.query_params.get("language")
    voice = request.query_params.get("voice")
    context = request.query_params.get("context")

    session_config = build_webrtc_session_config(
        language=language,
        voice=voice,
        extra_instructions=context,
    )

    form_data = {
        "sdp": sdp_offer,
        "session": json.dumps(session_config),
    }

    async with httpx.AsyncClient(timeout=60.0) as client:
        response = await client.post(
            OPENAI_REALTIME_CALLS_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            data=form_data,
        )

    if response.status_code >= 400:
        try:
            detail = response.json()
        except Exception:
            detail = response.text
        raise HTTPException(
            status_code=response.status_code,
            detail={"message": "Failed to establish WebRTC session", "openai": detail},
        )

    return Response(
        content=response.text,
        media_type="application/sdp",
    )
