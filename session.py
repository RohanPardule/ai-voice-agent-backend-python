from typing import Any

from config import (
    CLIENT_SECRET_TTL_SECONDS,
    OPENAI_API_BASE,
    OPENAI_REALTIME_MODEL,
    OPENAI_REALTIME_VOICE,
    SYSTEM_PROMPT,
)


def build_realtime_session(
    *,
    language: str | None = None,
    voice: str | None = None,
    extra_instructions: str | None = None,
) -> dict[str, Any]:
    """Build the OpenAI Realtime session object sent with client_secrets."""
    instructions = SYSTEM_PROMPT
    if extra_instructions:
        instructions = f"{instructions}\n\n# ADDITIONAL CONTEXT\n{extra_instructions}"
    if language:
        instructions = (
            f"{instructions}\n\n# LANGUAGE\n"
            f"Respond in {language} for the entire conversation unless the user switches."
        )

    return {
        "type": "realtime",
        "model": OPENAI_REALTIME_MODEL,
        "instructions": instructions,
        "audio": {
            "input": {
                "turn_detection": {
                    "type": "semantic_vad",
                    "eagerness": "low",
                    "create_response": True,
                    "interrupt_response": True,
                },
                "transcription": {
                    "model": "gpt-4o-mini-transcribe",
                    **({"language": language} if language else {}),
                },
            },
            "output": {
                "voice": voice or OPENAI_REALTIME_VOICE,
                "speed": 1.0,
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
