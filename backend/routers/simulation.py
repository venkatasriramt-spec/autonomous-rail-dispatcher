"""
backend/routers/simulation.py
Simulation lifecycle, telemetry snapshot, policy hot-swap, calendar day switching,
and Model B multi-user session endpoints.
"""

import asyncio
import csv
import io
import json
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from backend.config import DAY_METADATA, MODEL_METADATA, VALID_DAYS, VALID_MODELS
from backend.core.session_manager import UserSession, get_session_dep, session_manager
from backend.schemas.models import (
    DaySwitchRequest,
    ModelSwitchRequest,
    SimulationControlRequest,
)

router = APIRouter(prefix="/api/sim", tags=["Simulation"])


@router.get("/status")
def get_sim_status(session: UserSession = Depends(get_session_dep)) -> Dict[str, Any]:
    mgr = session.sim_manager
    return {
        "session_id": session.session_id,
        "sim_status": mgr.state.value,
        "dispatcher_model": mgr.bridge.active_model_name,
        "calendar_day": mgr.day,
        "start_day": mgr.day,
        "end_day": mgr.end_day,
        "end_time_sec": mgr.end_time_sec,
        "window_end_sec": mgr.window_end_sec,
        "pure_timetable": mgr.pure_timetable,
        "speed_multiplier": mgr.speed_multiplier,
        "start_time_sec": mgr.start_time_sec,
        "sim_time_sec": round(mgr.sim_time_sec, 1),
        "auto_paused": mgr.auto_paused,
        "available_days": VALID_DAYS,
        "day_metadata": DAY_METADATA,
        "available_models": VALID_MODELS,
        "model_metadata": MODEL_METADATA,
    }


@router.get("/telemetry")
async def get_telemetry(session: UserSession = Depends(get_session_dep)) -> Dict[str, Any]:
    frame = await asyncio.to_thread(session.sim_manager.get_telemetry_frame)
    return frame.model_dump()


@router.get("/logs/export")
async def export_operations_log(
    format: str = Query("json", pattern="^(json|csv)$"),
    session: UserSession = Depends(get_session_dep),
) -> Response:
    try:
        report = await asyncio.to_thread(session.sim_manager.get_operations_report, True)
    except PermissionError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except LookupError as e:
        raise HTTPException(status_code=410, detail=str(e))
    win = report["window"]
    tag = f"{win['start_day'] or 'sim'}_{win['start_time'].replace(':', '')}".strip("_")
    if format == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["timestamp_sec", "time_24h", "event_type", "vehicle_or_target", "dispatcher_model", "details"])
        for ev in report["operations_log"]:
            writer.writerow([
                ev["timestamp_sec"],
                ev["time_formatted"],
                ev["action_type"],
                ev["vehicle_id"],
                ev["dispatcher_model"],
                ev["details"],
            ])
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="rail_dispatch_log_{tag}.csv"'},
        )
    return Response(
        content=json.dumps(report, indent=2),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="rail_dispatch_report_{tag}.json"'},
    )


@router.post("/control")
async def control_simulation(
    req: SimulationControlRequest,
    session: UserSession = Depends(get_session_dep),
) -> Dict[str, Any]:
    mgr = session.sim_manager
    try:
        if req.action == "play":
            await asyncio.to_thread(mgr.play)
        elif req.action == "pause":
            await asyncio.to_thread(mgr.pause)
        elif req.action == "step":
            frame = await asyncio.to_thread(mgr.step_once)
            return {"ok": True, "session_id": session.session_id, "sim_status": mgr.state.value, "frame": frame.model_dump()}
        elif req.action == "reset":
            frame = await asyncio.to_thread(
                mgr.reset,
                day=req.start_day or req.calendar_day,
                start_time_sec=req.start_time_sec,
                model=req.model,
                pure_timetable=req.pure_timetable,
                end_day=req.end_day,
                end_time_sec=req.end_time_sec,
            )
            return {"ok": True, "session_id": session.session_id, "sim_status": mgr.state.value, "frame": frame.model_dump()}
        elif req.action in ("set_speed", "speed"):
            if req.speed is None:
                raise HTTPException(status_code=400, detail="Missing 'speed' for set_speed action.")
            await asyncio.to_thread(mgr.set_speed, req.speed)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return {
        "ok": True,
        "session_id": session.session_id,
        "sim_status": mgr.state.value,
        "speed_multiplier": mgr.speed_multiplier,
        "dispatcher_model": mgr.bridge.active_model_name,
        "calendar_day": mgr.day,
    }


@router.post("/model")
async def switch_model(
    req: ModelSwitchRequest,
    session: UserSession = Depends(get_session_dep),
) -> Dict[str, Any]:
    try:
        active = await asyncio.to_thread(session.sim_manager.switch_model, req.model)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, "session_id": session.session_id, "dispatcher_model": active}


@router.post("/day")
async def switch_day(
    req: DaySwitchRequest,
    session: UserSession = Depends(get_session_dep),
) -> Dict[str, Any]:
    try:
        frame = await asyncio.to_thread(
            session.sim_manager.reset,
            day=req.start_day or req.day,
            start_time_sec=req.start_time_sec,
            pure_timetable=req.pure_timetable,
            end_day=req.end_day,
            end_time_sec=req.end_time_sec,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {
        "ok": True,
        "session_id": session.session_id,
        "calendar_day": session.sim_manager.day,
        "start_day": session.sim_manager.day,
        "end_day": session.sim_manager.end_day,
        "frame": frame.model_dump(),
    }


@router.get("/sessions")
def list_sessions() -> Dict[str, Any]:
    return {"sessions": session_manager.list_sessions()}


@router.post("/sessions/new")
def create_session() -> Dict[str, Any]:
    sess = session_manager.create_new_session()
    return {"ok": True, "session": sess.to_dict()}


@router.delete("/sessions/{session_id}")
def delete_session(session_id: str) -> Dict[str, Any]:
    if session_id == "default":
        raise HTTPException(status_code=400, detail="Cannot delete the default session.")
    if not session_manager.delete(session_id):
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found.")
    return {"ok": True, "deleted": session_id}


@router.post("/sessions/{session_id}/close")
def close_session_beacon(session_id: str) -> Dict[str, Any]:
    """Safe idempotent cleanup endpoint usable by navigator.sendBeacon on tab close/reload."""
    if session_id == "default":
        return {"ok": True, "closed": False}
    closed = session_manager.delete(session_id)
    return {"ok": True, "closed": closed}
