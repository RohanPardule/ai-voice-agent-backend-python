"""Session payloads for OpenAI Realtime — driven by Agents SDK RealtimeAgent."""

from __future__ import annotations

from typing import Any

from config import (
    CLIENT_SECRET_TTL_SECONDS,
    OPENAI_API_BASE,
    OPENAI_REALTIME_MODEL,
    OPENAI_REALTIME_VOICE,
    TURN_DETECTION_EAGERNESS,
    TURN_DETECTION_SILENCE_MS,
    TURN_DETECTION_TYPE,
)
from voice_agent import build_voice_agent, tools_as_openai_realtime


def _turn_detection() -> dict[str, Any]:
    """Auto-reply when the guest finishes speaking (create_response=True)."""
    if TURN_DETECTION_TYPE == "semantic_vad":
        return {
            "type": "semantic_vad",
            "eagerness": TURN_DETECTION_EAGERNESS,
            "create_response": True,
            "interrupt_response": True,
        }
    return {
        "type": "server_vad",
        "threshold": 0.5,
        "prefix_padding_ms": 300,
        "silence_duration_ms": max(300, min(TURN_DETECTION_SILENCE_MS, 1200)),
        "create_response": True,
        "interrupt_response": True,
    }


def build_realtime_session(
    *,
    language: str | None = None,
    voice: str | None = None,
    extra_instructions: str | None = None,
) -> dict[str, Any]:
    """Build OpenAI Realtime session config from Agents SDK RealtimeAgent."""
    agent = build_voice_agent(
        extra_instructions=extra_instructions,
        language=language,
    )
    instructions = agent.instructions
    if not isinstance(instructions, str):
        instructions = str(instructions or "")

    return {
        "type": "realtime",
        "model": OPENAI_REALTIME_MODEL,
        "instructions": instructions,
        "tools": tools_as_openai_realtime(agent),
        "tool_choice": "auto",
        "audio": {
            "input": {
                "turn_detection": _turn_detection(),
                "transcription": {
                    "model": "gpt-4o-mini-transcribe",
                    **({"language": language} if language else {}),
                },
            },
            "output": {
                "voice": voice or OPENAI_REALTIME_VOICE,
                "speed": 1.05,
            },
        },
    }


def build_client_secret_payload(
    *,
    language: str | None = None,
    voice: str | None = None,
    extra_instructions: str | None = None,
) -> dict[str, Any]:
    return {
        "expires_after": {
            "anchor": "created_at",
            "seconds": CLIENT_SECRET_TTL_SECONDS,
        },
        "session": build_realtime_session(
            language=language,
            voice=voice,
            extra_instructions=extra_instructions,
        ),
    }


def build_webrtc_session_config(
    *,
    language: str | None = None,
    voice: str | None = None,
    extra_instructions: str | None = None,
) -> dict[str, Any]:
    """Session config for POST /v1/realtime/calls (unified WebRTC interface)."""
    return build_realtime_session(
        language=language,
        voice=voice,
        extra_instructions=extra_instructions,
    )


OPENAI_CLIENT_SECRETS_URL = f"{OPENAI_API_BASE}/realtime/client_secrets"
OPENAI_REALTIME_CALLS_URL = f"{OPENAI_API_BASE}/realtime/calls"
