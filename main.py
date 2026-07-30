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
from session import (
    OPENAI_CLIENT_SECRETS_URL,
    OPENAI_REALTIME_CALLS_URL,
    build_client_secret_payload,
    build_webrtc_session_config,
)

app = FastAPI(
    title="Innowrap Voice Sales Agent API",
    description="Backend for OpenAI Realtime voice sales agent. Mint ephemeral tokens or proxy WebRTC SDP.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_origin_regex=CORS_ORIGIN_REGEX or None,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class SessionTokenRequest(BaseModel):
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
        description="Optional extra context appended to system prompt (e.g. selected service).",
        examples=["The user selected AI Agents & Automation."],
    )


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
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/config")
def public_config() -> dict[str, Any]:
    """Public settings the frontend can use before connecting."""
    return {
        "model": OPENAI_REALTIME_MODEL,
        "default_voice": OPENAI_REALTIME_VOICE,
        "connection_modes": ["webrtc_ephemeral", "webrtc_unified"],
        "recommended_mode": "webrtc_ephemeral",
        "realtime_calls_url": OPENAI_REALTIME_CALLS_URL,
        "audio": {
            "input_format": "browser_microphone",
            "output_format": "webrtc_audio_track",
            "events_channel": "oai-events",
        },
        "cors_origins": CORS_ORIGINS,
    }


@app.post("/api/session/token")
async def create_session_token(body: SessionTokenRequest | None = None) -> dict[str, Any]:
    """
    Mint an ephemeral OpenAI Realtime token (ek_...) for direct client WebRTC.

    Frontend flow:
    1. POST here → receive token
    2. Create RTCPeerConnection, add mic, create data channel "oai-events"
    3. POST SDP offer to OpenAI /v1/realtime/calls with Authorization: Bearer <token>
    """
    api_key = _require_api_key()
    req = body or SessionTokenRequest()

    payload = build_client_secret_payload(
        language=req.language,
        voice=req.voice,
        extra_instructions=req.context,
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
    return {
        "call_id": call_id,
        "token": data.get("value"),
        "expires_at": data.get("expires_at"),
        "session": data.get("session"),
        "events_url": f"/api/calls/{call_id}/events",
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
async def request_hangup(call_id: str, body: HangupRequest | None = None) -> dict[str, Any]:
    """
    Tell the frontend to hang up this call.
    The connected client should end WebRTC and stop the microphone.
    """
    try:
        return await call_registry.request_hangup(call_id, reason=body.reason if body else None)
    except KeyError:
        raise HTTPException(status_code=404, detail="Call not found.")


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
