"""
backend/routers/overrides.py
Human-in-the-loop manual train interventions: hold, release hold, inject delay,
breakdown, repair, speed cap, reroute (detour / alt platform / passing loop).
"""

import asyncio
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException

from backend.core.session_manager import UserSession, get_session_dep
from backend.schemas.models import TrainInterventionRequest

router = APIRouter(prefix="/api/override", tags=["Manual Overrides"])


@router.get("/train/{train_id}/candidates")
async def get_train_route_candidates(
    train_id: str,
    session: UserSession = Depends(get_session_dep),
) -> Dict[str, Any]:
    try:
        candidates = await asyncio.to_thread(session.sim_manager.get_train_candidates, train_id)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"train_id": train_id, "candidates": candidates}


@router.post("/train")
async def intervene_train(
    req: TrainInterventionRequest,
    session: UserSession = Depends(get_session_dep),
) -> Dict[str, Any]:
    try:
        res = await asyncio.to_thread(
            session.sim_manager.apply_train_intervention,
            train_id=req.train_id,
            action=req.action,
            duration_sec=req.duration_sec,
            delay_sec=req.delay_sec,
            speed_cap_kmh=req.speed_cap_kmh,
        )
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return res
