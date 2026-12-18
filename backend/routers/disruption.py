"""
backend/routers/disruption.py
Track section closures, temporary speed restrictions (TSRs), platform closures,
custom durations, and instant clearing for live simulation stress testing.
"""

import asyncio
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException

from backend.core.session_manager import UserSession, get_session_dep
from backend.core.sim_manager import DisruptionConflictError
from backend.schemas.models import (
    CorridorDisruptionRequest,
    StationDisruptionRequest,
    TrackDisruptionRequest,
)

router = APIRouter(prefix="/api/disruption", tags=["Disruptions"])


@router.get("/active")
def get_active_disruptions(session: UserSession = Depends(get_session_dep)) -> Dict[str, Any]:
    items = session.sim_manager.get_active_disruptions()
    return {"count": len(items), "disruptions": [d.model_dump() for d in items]}


@router.post("/track")
async def disrupt_track(
    req: TrackDisruptionRequest,
    session: UserSession = Depends(get_session_dep),
) -> Dict[str, Any]:
    try:
        disruption = await asyncio.to_thread(
            session.sim_manager.apply_track_disruption,
            edge_id=req.edge_id,
            disruption_type=req.disruption_type,
            duration_sec=req.duration_sec,
            speed_cap_kmh=req.speed_cap_kmh,
            include_reverse=req.include_reverse,
            force=req.force,
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except DisruptionConflictError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return {"ok": True, "disruption": disruption.model_dump()}


@router.post("/station")
async def disrupt_station(
    req: StationDisruptionRequest,
    session: UserSession = Depends(get_session_dep),
) -> Dict[str, Any]:
    try:
        disruption = await asyncio.to_thread(
            session.sim_manager.apply_station_disruption,
            station_id=req.station_id,
            platform_id=req.platform_id,
            duration_sec=req.duration_sec,
            force=req.force,
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except DisruptionConflictError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return {"ok": True, "disruption": disruption.model_dump()}


@router.post("/corridor")
async def disrupt_corridor(
    req: CorridorDisruptionRequest,
    session: UserSession = Depends(get_session_dep),
) -> Dict[str, Any]:
    try:
        disruption = await asyncio.to_thread(
            session.sim_manager.apply_corridor_disruption,
            corridor_id=req.corridor_id,
            disruption_type=req.disruption_type,
            direction=req.direction,
            duration_sec=req.duration_sec,
            speed_cap_kmh=req.speed_cap_kmh,
            force=req.force,
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except DisruptionConflictError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return {"ok": True, "disruption": disruption.model_dump()}


@router.delete("/clear/{disruption_id}")
async def clear_disruption(
    disruption_id: str,
    session: UserSession = Depends(get_session_dep),
) -> Dict[str, Any]:
    ok = await asyncio.to_thread(session.sim_manager.clear_disruption, disruption_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Disruption '{disruption_id}' not found.")
    return {"ok": True, "cleared": disruption_id}


@router.post("/clear-all")
async def clear_all_disruptions(
    session: UserSession = Depends(get_session_dep),
) -> Dict[str, Any]:
    count = await asyncio.to_thread(session.sim_manager.clear_all_disruptions)
    return {"ok": True, "cleared_count": count}
