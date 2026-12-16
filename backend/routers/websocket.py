"""
backend/routers/websocket.py
Per-session WebSocket telemetry endpoint (/ws/telemetry?sessionId=...).
"""

import logging
from typing import Optional

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from backend.core.session_manager import session_manager

logger = logging.getLogger("ws_router")
router = APIRouter(tags=["WebSocket"])


@router.websocket("/ws/telemetry")
async def websocket_telemetry(
    websocket: WebSocket,
    sessionId: Optional[str] = Query(None),
) -> None:
    session = session_manager.get_or_create(sessionId)
    session.touch()
    await session.streamer.connect(websocket)

    # Ensure an initial telemetry frame is pushed right away on connect
    if session.streamer.get_latest_frame() is None:
        try:
            frame = session.sim_manager.get_telemetry_frame().model_dump()
            session.streamer._latest_frame = frame
            await websocket.send_json(frame)
        except Exception as e:
            logger.warning(f"Failed initial frame push for session '{session.session_id}': {e}")

    try:
        while True:
            msg = await websocket.receive_text()
            session.touch()
            if msg == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        await session.streamer.disconnect(websocket)
    except Exception:
        await session.streamer.disconnect(websocket)
