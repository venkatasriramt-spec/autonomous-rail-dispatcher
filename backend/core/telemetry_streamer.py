"""
backend/core/telemetry_streamer.py
Async WebSocket telemetry broadcaster with debounced auto-pause on zero active clients.
"""

import asyncio
import logging
from typing import Any, Callable, Dict, Optional, Set
from fastapi import WebSocket

from backend.config import WS_AUTOPAUSE_DEBOUNCE_SEC

logger = logging.getLogger("telemetry_streamer")


class TelemetryStreamer:
    """Broadcasts live SimulationManager telemetry frames to subscribed WebSocket clients."""

    def __init__(self, debounce_sec: float = WS_AUTOPAUSE_DEBOUNCE_SEC) -> None:
        self.active_connections: Set[WebSocket] = set()
        self._lock = asyncio.Lock()
        self._latest_frame: Optional[Dict[str, Any]] = None
        self.debounce_sec: float = float(debounce_sec)
        self._empty_timer_task: Optional[asyncio.Task] = None
        self._on_empty_callback: Optional[Callable[[], Any]] = None
        self._on_active_callback: Optional[Callable[[], Any]] = None

    def set_subscriber_callbacks(
        self,
        on_empty: Optional[Callable[[], Any]] = None,
        on_active: Optional[Callable[[], Any]] = None,
    ) -> None:
        self._on_empty_callback = on_empty
        self._on_active_callback = on_active

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        if self._empty_timer_task and not self._empty_timer_task.done():
            self._empty_timer_task.cancel()
            self._empty_timer_task = None

        first_client = False
        async with self._lock:
            if len(self.active_connections) == 0:
                first_client = True
            self.active_connections.add(websocket)

        if first_client and self._on_active_callback:
            try:
                self._on_active_callback()
            except Exception as e:
                logger.error(f"Error in on_active_callback: {e}")

        if self._latest_frame is not None:
            try:
                await websocket.send_json(self._latest_frame)
            except Exception:
                pass

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self.active_connections.discard(websocket)
            remaining = len(self.active_connections)
        if remaining == 0:
            self._schedule_empty_check()

    def _schedule_empty_check(self) -> None:
        if self._empty_timer_task and not self._empty_timer_task.done():
            self._empty_timer_task.cancel()
        try:
            loop = asyncio.get_running_loop()
            self._empty_timer_task = loop.create_task(self._empty_grace_period())
        except RuntimeError:
            pass

    async def _empty_grace_period(self) -> None:
        try:
            await asyncio.sleep(self.debounce_sec)
            async with self._lock:
                is_empty = len(self.active_connections) == 0
            if is_empty and self._on_empty_callback:
                try:
                    self._on_empty_callback()
                except Exception as e:
                    logger.error(f"Error in on_empty_callback: {e}")
        except asyncio.CancelledError:
            pass

    async def broadcast(self, frame: Dict[str, Any]) -> None:
        self._latest_frame = frame
        async with self._lock:
            if not self.active_connections:
                return
            subscribers = list(self.active_connections)

        async def _send(ws: WebSocket) -> Optional[WebSocket]:
            try:
                await asyncio.wait_for(ws.send_json(frame), timeout=1.0)
                return None
            except Exception:
                return ws

        results = await asyncio.gather(*[_send(ws) for ws in subscribers], return_exceptions=False)
        dead = [ws for ws in results if ws is not None]
        if dead:
            async with self._lock:
                for ws in dead:
                    self.active_connections.discard(ws)
                remaining = len(self.active_connections)
            for ws in dead:
                try:
                    await ws.close(code=1011)
                except Exception:
                    pass
            if remaining == 0:
                self._schedule_empty_check()

    def get_latest_frame(self) -> Optional[Dict[str, Any]]:
        return self._latest_frame
