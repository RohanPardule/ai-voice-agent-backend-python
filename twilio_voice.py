"""Twilio Media Streams ↔ OpenAI Agents SDK RealtimeAgent."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import time
from typing import Any

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from starlette.responses import Response

from agents.realtime import (
    RealtimePlaybackTracker,
    RealtimeRunner,
    RealtimeSession,
    RealtimeSessionEvent,
)
from agents.realtime.model_inputs import RealtimeModelSendRawMessage

from config import (
    OPENAI_API_KEY,
    OPENAI_REALTIME_MODEL,
    OPENAI_REALTIME_VOICE,
    PUBLIC_BASE_URL,
    TURN_DETECTION_EAGERNESS,
    TURN_DETECTION_SILENCE_MS,
    TURN_DETECTION_TYPE,
)
from database.catalog import get_recent_conversation_memory
from database.mongo import mongo_ready
from voice_agent import build_voice_agent

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/twilio", tags=["twilio"])

GREETING_INSTRUCTION = (
    "Say exactly: Hello, welcome to Radisson Hotel Goa. "
    "In which language would you like to continue? Do not narrate any process."
)


def twilio_enabled() -> bool:
    return bool(OPENAI_API_KEY)


def _wss_base(request: Request) -> str:
    if PUBLIC_BASE_URL:
        base = PUBLIC_BASE_URL.rstrip("/")
        if base.startswith("https://"):
            return "wss://" + base.removeprefix("https://")
        if base.startswith("http://"):
            return "ws://" + base.removeprefix("http://")
        if base.startswith("wss://") or base.startswith("ws://"):
            return base
        return f"wss://{base}"

    host = request.headers.get("x-forwarded-host") or request.url.hostname or ""
    proto = request.headers.get("x-forwarded-proto", "https")
    scheme = "wss" if proto == "https" else "ws"
    return f"{scheme}://{host}"


def _extra_instructions(*, caller_phone: str | None = None) -> str:
    parts = [
        "# CHANNEL",
        "This is a phone call via Twilio. Keep replies short and natural.",
    ]
    if caller_phone and mongo_ready():
        turns = get_recent_conversation_memory(caller_phone, limit=10)
        if turns:
            lines = ["# PRIOR CONVERSATION MEMORY (MongoDB)"]
            for turn in turns:
                role = "Guest" if turn.get("role") == "user" else "Agent"
                lines.append(f"- {role}: {turn.get('content')}")
            parts.append("\n".join(lines))
    return "\n\n".join(parts)


def _turn_detection() -> dict[str, Any]:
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


def _model_settings() -> dict[str, Any]:
    return {
        "model_name": OPENAI_REALTIME_MODEL or "gpt-realtime",
        "voice": OPENAI_REALTIME_VOICE,
        "input_audio_format": "g711_ulaw",
        "output_audio_format": "g711_ulaw",
        "input_audio_transcription": {"model": "gpt-4o-mini-transcribe"},
        "turn_detection": _turn_detection(),
        "tool_choice": "auto",
    }


class TwilioHandler:
    """Bridge Twilio Media Streams to RealtimeAgent (OpenAI Agents SDK)."""

    def __init__(self, twilio_websocket: WebSocket, *, caller_phone: str | None = None):
        self.twilio_websocket = twilio_websocket
        self.caller_phone = caller_phone
        self.session: RealtimeSession | None = None
        self.playback_tracker = RealtimePlaybackTracker()

        self.CHUNK_LENGTH_S = 0.05
        self.SAMPLE_RATE = 8000
        self.BUFFER_SIZE_BYTES = int(self.SAMPLE_RATE * self.CHUNK_LENGTH_S)

        self._stream_sid: str | None = None
        self._audio_buffer = bytearray()
        self._last_buffer_send_time = time.time()
        self._mark_counter = 0
        self._mark_data: dict[str, tuple[str, int, int]] = {}
        self._greeting_sent = False

        try:
            self.STARTUP_BUFFER_CHUNKS = max(0, int(os.getenv("TWILIO_STARTUP_BUFFER_CHUNKS", "3")))
        except Exception:
            self.STARTUP_BUFFER_CHUNKS = 3
        self._startup_buffer = bytearray()
        self._startup_warmed = self.STARTUP_BUFFER_CHUNKS == 0

        self._realtime_session_task: asyncio.Task[None] | None = None
        self._message_loop_task: asyncio.Task[None] | None = None
        self._buffer_flush_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if not OPENAI_API_KEY:
            raise ValueError("OPENAI_API_KEY is required")

        agent = build_voice_agent(extra_instructions=_extra_instructions(caller_phone=self.caller_phone))
        runner = RealtimeRunner(starting_agent=agent)

        self.session = await runner.run(
            model_config={
                "api_key": OPENAI_API_KEY,
                "initial_model_settings": _model_settings(),
                "playback_tracker": self.playback_tracker,
            }
        )
        await self.session.enter()
        await self.twilio_websocket.accept()

        self._realtime_session_task = asyncio.create_task(self._realtime_session_loop())
        self._message_loop_task = asyncio.create_task(self._twilio_message_loop())
        self._buffer_flush_task = asyncio.create_task(self._buffer_flush_loop())

    async def wait_until_done(self) -> None:
        assert self._message_loop_task is not None
        await self._message_loop_task

    async def close(self) -> None:
        for task in (self._buffer_flush_task, self._realtime_session_task, self._message_loop_task):
            if task and not task.done():
                task.cancel()
        if self.session:
            try:
                await self.session.close()
            except Exception:
                logger.exception("Error closing RealtimeSession")

    async def _trigger_greeting(self) -> None:
        if not self.session or self._greeting_sent:
            return
        self._greeting_sent = True
        await self.session.model.send_event(
            RealtimeModelSendRawMessage(
                message={
                    "type": "response.create",
                    "response": {"instructions": GREETING_INSTRUCTION},
                }
            )
        )

    async def _realtime_session_loop(self) -> None:
        assert self.session is not None
        try:
            async for event in self.session:
                await self._handle_realtime_event(event)
        except Exception:
            logger.exception("Error in realtime session loop")

    async def _twilio_message_loop(self) -> None:
        try:
            while True:
                message_text = await self.twilio_websocket.receive_text()
                message = json.loads(message_text)
                await self._handle_twilio_message(message)
        except WebSocketDisconnect:
            logger.info("Twilio WebSocket disconnected")
        except json.JSONDecodeError:
            logger.exception("Invalid Twilio JSON")
        except Exception:
            logger.exception("Error in Twilio message loop")

    async def _handle_realtime_event(self, event: RealtimeSessionEvent) -> None:
        if event.type == "audio":
            if not self._stream_sid:
                return
            payload = base64.b64encode(event.audio.data).decode("utf-8")
            await self.twilio_websocket.send_text(
                json.dumps(
                    {
                        "event": "media",
                        "streamSid": self._stream_sid,
                        "media": {"payload": payload},
                    }
                )
            )
            self._mark_counter += 1
            mark_id = str(self._mark_counter)
            self._mark_data[mark_id] = (
                event.audio.item_id,
                event.audio.content_index,
                len(event.audio.data),
            )
            await self.twilio_websocket.send_text(
                json.dumps(
                    {
                        "event": "mark",
                        "streamSid": self._stream_sid,
                        "mark": {"name": mark_id},
                    }
                )
            )
        elif event.type == "audio_interrupted" and self._stream_sid:
            await self.twilio_websocket.send_text(
                json.dumps({"event": "clear", "streamSid": self._stream_sid})
            )
        elif event.type == "error":
            logger.error("Realtime session error: %s", event)

    async def _handle_twilio_message(self, message: dict[str, Any]) -> None:
        event = message.get("event")
        if event == "start":
            start = message.get("start", {})
            self._stream_sid = start.get("streamSid")
            custom = start.get("customParameters") or {}
            self.caller_phone = (
                custom.get("From")
                or start.get("from")
                or self.caller_phone
            )
            logger.info("Twilio stream started sid=%s from=%s", self._stream_sid, self.caller_phone)
            await self._trigger_greeting()
        elif event == "media":
            await self._handle_media_event(message)
        elif event == "mark":
            await self._handle_mark_event(message)
        elif event == "stop":
            logger.info("Twilio media stream stopped")

    async def _handle_media_event(self, message: dict[str, Any]) -> None:
        payload = (message.get("media") or {}).get("payload", "")
        if not payload:
            return
        try:
            self._audio_buffer.extend(base64.b64decode(payload))
            if len(self._audio_buffer) >= self.BUFFER_SIZE_BYTES:
                await self._flush_audio_buffer()
        except Exception:
            logger.exception("Error processing Twilio audio")

    async def _handle_mark_event(self, message: dict[str, Any]) -> None:
        mark_id = (message.get("mark") or {}).get("name", "")
        if mark_id not in self._mark_data:
            return
        item_id, content_index, byte_count = self._mark_data.pop(mark_id)
        self.playback_tracker.on_play_bytes(item_id, content_index, b"\x00" * byte_count)

    async def _flush_audio_buffer(self) -> None:
        if not self._audio_buffer or not self.session:
            return
        buffer_data = bytes(self._audio_buffer)
        self._audio_buffer.clear()
        self._last_buffer_send_time = time.time()

        try:
            if not self._startup_warmed:
                self._startup_buffer.extend(buffer_data)
                target = self.BUFFER_SIZE_BYTES * max(0, self.STARTUP_BUFFER_CHUNKS)
                if len(self._startup_buffer) < target:
                    return
                await self.session.send_audio(bytes(self._startup_buffer))
                self._startup_buffer.clear()
                self._startup_warmed = True
            else:
                await self.session.send_audio(buffer_data)
        except Exception:
            logger.exception("Error sending audio to RealtimeSession")

    async def _buffer_flush_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(self.CHUNK_LENGTH_S)
                if (
                    self._audio_buffer
                    and time.time() - self._last_buffer_send_time > self.CHUNK_LENGTH_S * 2
                ):
                    await self._flush_audio_buffer()
        except asyncio.CancelledError:
            return
        except Exception:
            logger.exception("Error in buffer flush loop")


@router.get("/status")
def twilio_status() -> dict[str, Any]:
    return {
        "enabled": twilio_enabled(),
        "sdk": "openai-agents",
        "agent": "RealtimeAgent",
        "incoming_call_webhook": "/twilio/incoming-call",
        "media_stream_websocket": "/twilio/media-stream",
        "public_base_url_configured": bool(PUBLIC_BASE_URL),
    }


@router.api_route("/incoming-call", methods=["GET", "POST"])
async def incoming_call(request: Request) -> Response:
    """Twilio Voice webhook — A call comes in → Webhook (HTTP POST)."""
    if not twilio_enabled():
        return Response(
            content='<?xml version="1.0" encoding="UTF-8"?><Response><Say>Service unavailable.</Say></Response>',
            media_type="text/xml",
            status_code=503,
        )

    form = {}
    try:
        form = dict(await request.form())
    except Exception:
        form = {}
    caller = form.get("From") or ""

    stream_url = f"{_wss_base(request)}/twilio/media-stream"
    # Pass caller via Stream Parameter so the WS handler can load memory.
    twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Connect>
    <Stream url="{stream_url}">
      <Parameter name="From" value="{caller}" />
    </Stream>
  </Connect>
</Response>"""
    return Response(content=twiml, media_type="text/xml")


@router.websocket("/media-stream")
async def media_stream(websocket: WebSocket) -> None:
    """Twilio Media Stream WebSocket → RealtimeAgent session."""
    if not OPENAI_API_KEY:
        await websocket.close(code=1011)
        return

    handler = TwilioHandler(websocket)
    try:
        await handler.start()
        await handler.wait_until_done()
    except WebSocketDisconnect:
        logger.info("Twilio media-stream disconnected")
    except Exception:
        logger.exception("Twilio media-stream error")
    finally:
        await handler.close()
