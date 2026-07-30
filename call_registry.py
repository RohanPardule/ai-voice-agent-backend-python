import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from fastapi import WebSocket


@dataclass
class CallSession:
    call_id: str
    status: str = "active"
    hangup_reason: str | None = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    sockets: set[WebSocket] = field(default_factory=set)


class CallRegistry:
    def __init__(self) -> None:
        self._calls: dict[str, CallSession] = {}
        self._lock = asyncio.Lock()

    def create_call(self) -> str:
        call_id = str(uuid.uuid4())
        self._calls[call_id] = CallSession(call_id=call_id)
        return call_id

    async def register_socket(self, call_id: str, websocket: WebSocket) -> None:
        async with self._lock:
            session = self._calls.get(call_id)
            if not session:
                session = CallSession(call_id=call_id)
                self._calls[call_id] = session
            session.sockets.add(websocket)

            if session.status == "hangup_requested":
                await self._send_hangup(websocket, session.hangup_reason)

    async def unregister_socket(self, call_id: str, websocket: WebSocket) -> None:
        async with self._lock:
            session = self._calls.get(call_id)
            if not session:
                return
            session.sockets.discard(websocket)
            if not session.sockets and session.status != "active":
                self._calls.pop(call_id, None)

    async def request_hangup(self, call_id: str, reason: str | None = None) -> dict[str, Any]:
        async with self._lock:
            session = self._calls.get(call_id)
            if not session:
                raise KeyError(call_id)

            session.status = "hangup_requested"
            session.hangup_reason = reason

            dead: list[WebSocket] = []
            for socket in list(session.sockets):
                try:
                    await self._send_hangup(socket, reason)
                except Exception:
                    dead.append(socket)

            for socket in dead:
                session.sockets.discard(socket)

            return {
                "call_id": call_id,
                "status": session.status,
                "notified_clients": len(session.sockets),
                "reason": reason,
            }

    def get_status(self, call_id: str) -> dict[str, Any]:
        session = self._calls.get(call_id)
        if not session:
            raise KeyError(call_id)

        return {
            "call_id": call_id,
            "status": session.status,
            "reason": session.hangup_reason,
            "connected_clients": len(session.sockets),
            "created_at": session.created_at,
        }

    async def _send_hangup(self, websocket: WebSocket, reason: str | None) -> None:
        await websocket.send_json(
            {
                "type": "hangup",
                "reason": reason or "Call ended by server.",
            }
        )


call_registry = CallRegistry()
