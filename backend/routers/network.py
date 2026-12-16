"""
backend/routers/network.py
Serves the full 149-station / 12,588-lane network geometry (pre-gzipped in memory
for instant delivery) and lightweight station & edge metadata endpoints.
"""

import gzip
import json
import threading
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request, Response

from backend.core.network_geometry import network_repo

router = APIRouter(prefix="/api/network", tags=["Network"])

_CACHE_LOCK = threading.Lock()
_CACHED_RAW_BYTES: Optional[bytes] = None
_CACHED_GZ_BYTES: Optional[bytes] = None
_CACHED_STATIONS_SUMMARY: Optional[List[Dict[str, Any]]] = None


def _ensure_network_bytes() -> None:
    global _CACHED_RAW_BYTES, _CACHED_GZ_BYTES
    if _CACHED_RAW_BYTES is not None and _CACHED_GZ_BYTES is not None:
        return
    with _CACHE_LOCK:
        if _CACHED_RAW_BYTES is None:
            geom = network_repo.get_geometry()
            raw = json.dumps(geom, separators=(",", ":")).encode("utf-8")
            _CACHED_RAW_BYTES = raw
            _CACHED_GZ_BYTES = gzip.compress(raw, compresslevel=5)


@router.get("")
def get_full_network(request: Request) -> Response:
    _ensure_network_bytes()
    accept_enc = request.headers.get("accept-encoding", "")
    if "gzip" in accept_enc and _CACHED_GZ_BYTES is not None:
        return Response(
            content=_CACHED_GZ_BYTES,
            media_type="application/json",
            headers={"Content-Encoding": "gzip", "Cache-Control": "public, max-age=3600"},
        )
    return Response(
        content=_CACHED_RAW_BYTES,
        media_type="application/json",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/stations")
def get_stations() -> Dict[str, Any]:
    global _CACHED_STATIONS_SUMMARY
    geom = network_repo.get_geometry()
    with _CACHE_LOCK:
        if _CACHED_STATIONS_SUMMARY is None:
            _CACHED_STATIONS_SUMMARY = [
                {
                    "id": s["id"],
                    "name": s["name"],
                    "tier": s.get("tier"),
                    "region_id": s.get("region_id"),
                    "platforms": s.get("platforms", 0),
                    "platform_length_m": s.get("platform_length_m", 0),
                    "yards": s.get("yards", 0),
                    "thru_tracks": s.get("thru_tracks", 0),
                    "is_terminal": bool(s.get("is_terminal", False)),
                    "electrification": s.get("electrification", "none"),
                    "x": s.get("x"),
                    "y": s.get("y"),
                    "z": s.get("z"),
                }
                for s in geom.get("stations", [])
            ]
    return {
        "count": len(_CACHED_STATIONS_SUMMARY),
        "regions": geom.get("regions", {}),
        "stations": _CACHED_STATIONS_SUMMARY,
    }


@router.get("/edge/{edge_id}")
def get_edge_detail(edge_id: str) -> Dict[str, Any]:
    info = network_repo.get_edge_info(edge_id)
    if info is None:
        raise HTTPException(status_code=404, detail=f"Track edge '{edge_id}' not found.")
    return info
