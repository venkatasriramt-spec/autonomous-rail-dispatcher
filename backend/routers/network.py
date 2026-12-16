"""
backend/routers/network.py
Serves the full 149-station / 12,588-lane network geometry and per-edge metadata.
"""

from typing import Any, Dict

from fastapi import APIRouter, HTTPException

from backend.core.network_geometry import network_repo

router = APIRouter(prefix="/api/network", tags=["Network"])


@router.get("")
def get_full_network() -> Dict[str, Any]:
    return network_repo.get_geometry()


@router.get("/stations")
def get_stations() -> Dict[str, Any]:
    geom = network_repo.get_geometry()
    return {
        "count": len(geom.get("stations", [])),
        "regions": geom.get("regions", {}),
        "stations": geom.get("stations", []),
    }


@router.get("/edge/{edge_id}")
def get_edge_detail(edge_id: str) -> Dict[str, Any]:
    info = network_repo.get_edge_info(edge_id)
    if info is None:
        raise HTTPException(status_code=404, detail=f"Track edge '{edge_id}' not found.")
    return info
