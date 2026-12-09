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

    async def emit(self, type_: str, data: Any, buffer: bool = True) -> None:
        self.seq += 1
        event = {"type": type_, "seq": self.seq, "ts": db.utcnow(), "data": data}
        if buffer:
            self.buffer.append(event)
        if not self.clients:
            return
        text = json.dumps(event, default=str)
        results = await asyncio.gather(*[self._send(ws, text) for ws in list(self.clients)])
        for ws, ok in zip(list(self.clients), results):
            if not ok:
                self.clients.discard(ws)

    @staticmethod
    async def _send(ws: WebSocket, text: str) -> bool:
        """Send to one client; sends run concurrently so one slow browser tab cannot delay the others.
        A slow client is NOT dropped (it would keep a connected-looking socket that never receives again);
        only a hard send error removes it, and the client then reconnects."""
        try:
            await asyncio.wait_for(ws.send_text(text), timeout=5)
            return True
        except asyncio.TimeoutError:
            return True
        except Exception:  # noqa: BLE001
            return False

    async def heartbeat(self, every: float = 8.0) -> None:
        """Lets clients detect a dead socket (they reconnect and resync when heartbeats stop)."""
        while True:
            await asyncio.sleep(every)
            if self.clients:
                await self.emit("ping", None, buffer=False)


HUB = EventHub()
