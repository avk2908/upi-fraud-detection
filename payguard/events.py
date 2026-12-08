"""Real-time event hub (WebSocket fan-out) and shared runtime knobs."""
from __future__ import annotations

import asyncio
import json
from collections import deque
from typing import Any

from fastapi import WebSocket

from payguard import db


class Runtime:
    """Presentation knobs. ``stage_dwell_ms`` only slows the *display* between pipeline stages so
    an audience can follow; measured model latencies are always reported separately."""
    speed: float = 1.0
    stage_dwell_ms: int = 350
    paused: bool = False


RUNTIME = Runtime()


class EventHub:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()
        self.buffer: deque[dict[str, Any]] = deque(maxlen=300)
        self.seq = 0

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)
        await ws.send_text(json.dumps({"type": "hello", "seq": self.seq, "server_time": db.utcnow()}))

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.discard(ws)

    async def emit(self, type_: str, data: Any) -> None:
        self.seq += 1
        event = {"type": type_, "seq": self.seq, "ts": db.utcnow(), "data": data}
        self.buffer.append(event)
        if not self.clients:
            return
        text = json.dumps(event, default=str)
        dead = []
        for ws in list(self.clients):
            try:
                await asyncio.wait_for(ws.send_text(text), timeout=2)
            except Exception:  # noqa: BLE001
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


HUB = EventHub()
