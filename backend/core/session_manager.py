"""
backend/core/session_manager.py
Model B isolated multi-user simulation sandbox coordinator.
Each client session receives its own SimulationManager & TelemetryStreamer with
debounced auto-pause on zero WebSocket subscribers and idle session reaping.
"""

import asyncio
import logging
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

from fastapi import Header, Query, Request

from backend.config import MAX_SESSIONS, SESSION_IDLE_TIMEOUT_SEC
from backend.core.sim_manager import SimulationManager
from backend.core.telemetry_streamer import TelemetryStreamer

logger = logging.getLogger("session_manager")


class UserSession:
    """Encapsulates an isolated user's simulation runtime and WebSocket hub."""

    def __init__(self, session_id: str, event_loop: Optional[asyncio.AbstractEventLoop] = None) -> None:
        self.session_id: str = session_id
        self.created_at: float = time.time()
        self.last_active: float = time.time()

        self.streamer: TelemetryStreamer = TelemetryStreamer()
        self.sim_manager: SimulationManager = SimulationManager(streamer=self.streamer)
        if event_loop and not event_loop.is_closed():
            self.sim_manager.set_event_loop(event_loop)

        self.streamer.set_subscriber_callbacks(
            on_empty=self.sim_manager.auto_pause_simulation,
            on_active=self.sim_manager.auto_resume_simulation,
        )
        logger.info(f"Created isolated UserSession '{session_id}'")

    def touch(self) -> None:
        self.last_active = time.time()

    def cleanup(self) -> None:
        logger.info(f"Cleaning up UserSession '{self.session_id}'")
        try:
            self.sim_manager.stop_and_cleanup()
        except Exception as e:
            logger.warning(f"Cleanup error for session '{self.session_id}': {e}")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "created_at": self.created_at,
            "last_active": self.last_active,
            "active_subscribers": len(self.streamer.active_connections),
            "sim_status": self.sim_manager.state.value,
            "calendar_day": self.sim_manager.day,
            "dispatcher_model": self.sim_manager.bridge.active_model_name,
            "speed_multiplier": self.sim_manager.speed_multiplier,
            "sim_time_sec": round(self.sim_manager.sim_time_sec, 1),
            "auto_paused": self.sim_manager.auto_paused,
        }


class SessionManager:
    """Thread-safe registry and reaper for Model B user sessions."""

    def __init__(
        self,
        idle_timeout_sec: float = SESSION_IDLE_TIMEOUT_SEC,
        max_sessions: int = MAX_SESSIONS,
    ) -> None:
        self._sessions: Dict[str, UserSession] = {}
        self._lock = threading.Lock()
        self.idle_timeout_sec: float = float(idle_timeout_sec)
        self.max_sessions: int = int(max_sessions)
        self.event_loop: Optional[asyncio.AbstractEventLoop] = None
        self._reaper_task: Optional[asyncio.Task] = None

    def set_event_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.event_loop = loop
        with self._lock:
            for s in self._sessions.values():
                s.sim_manager.set_event_loop(loop)
        if self._reaper_task is None or self._reaper_task.done():
            self._reaper_task = loop.create_task(self._reaper_loop())

    def get_or_create(self, session_id: Optional[str] = None) -> UserSession:
        sid = (session_id or "").strip() or "default"
        evicted: Optional[UserSession] = None
        with self._lock:
            if sid in self._sessions:
                sess = self._sessions[sid]
                sess.touch()
                return sess

            if len(self._sessions) >= self.max_sessions:
                # Evict oldest idle session without active WebSocket subscribers (preferring non-default)
                candidates = [
                    s for k, s in self._sessions.items()
                    if k != "default" and len(s.streamer.active_connections) == 0
                ] or [s for k, s in self._sessions.items() if k != "default"]
                if candidates:
                    candidates.sort(key=lambda s: s.last_active)
                    evicted = self._sessions.pop(candidates[0].session_id)

            sess = UserSession(session_id=sid, event_loop=self.event_loop)
            self._sessions[sid] = sess
            sess.touch()

        if evicted is not None:
            evicted.cleanup()
        return sess

    def create_new_session(self) -> UserSession:
        sid = f"room_{uuid.uuid4().hex[:8]}"
        return self.get_or_create(sid)

    def get(self, session_id: str) -> Optional[UserSession]:
        with self._lock:
            return self._sessions.get(session_id)

    def delete(self, session_id: str) -> bool:
        with self._lock:
            sess = self._sessions.pop(session_id, None)
        if sess is None:
            return False
        sess.cleanup()
        return True

    def list_sessions(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [s.to_dict() for s in self._sessions.values()]

    def cleanup_all(self) -> None:
        if self._reaper_task and not self._reaper_task.done():
            self._reaper_task.cancel()
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for s in sessions:
            s.cleanup()

    async def _reaper_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(60.0)
                now = time.time()
                to_evict: List[UserSession] = []
                with self._lock:
                    for sid, sess in list(self._sessions.items()):
                        if sid == "default":
                            continue
                        if (
                            len(sess.streamer.active_connections) == 0
                            and (now - sess.last_active) > self.idle_timeout_sec
                        ):
                            to_evict.append(self._sessions.pop(sid))
                for sess in to_evict:
                    logger.info(f"Reaping idle session '{sess.session_id}'")
                    sess.cleanup()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in session reaper: {e}")


session_manager = SessionManager()


def get_session_dep(
    request: Request,
    sessionId: Optional[str] = Query(None),
    x_session_id: Optional[str] = Header(None, alias="X-Session-Id"),
) -> UserSession:
    """FastAPI dependency resolving the caller's isolated UserSession."""
    sid = sessionId or x_session_id or request.headers.get("X-Session-Id") or "default"
    return session_manager.get_or_create(sid)
