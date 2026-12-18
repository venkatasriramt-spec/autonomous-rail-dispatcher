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


@router.get("/corridors")
def get_corridors() -> Dict[str, Any]:
    bank = network_repo.get_bank()
    net = bank.get_network("full")
    corrs: Dict[str, Dict[str, Any]] = {}
    for eid, ed in net.get("edges", {}).items():
        cid = ed.get("corridor_id")
        if not cid or ed.get("role") not in ("mainline", "fast", "slow", "passing_loop"):
            continue
        entry = corrs.get(cid)
        if entry is None:
            entry = {
                "corridor_id": cid,
                "label": cid.replace("_", " "),
                "region_id": ed.get("region_id", ""),
                "length_m": 0.0,
                "max_speed_kmh": 0.0,
                "edge_count": 0,
                "sample_edge_id": eid,
            }
            corrs[cid] = entry
        if ed.get("nominal_direction", True):
            entry["length_m"] += float(ed.get("length_m", 0.0))
        entry["max_speed_kmh"] = max(entry["max_speed_kmh"], float(ed.get("max_speed_mps", 0.0)) * 3.6)
        entry["edge_count"] += 1

    out = [
        {
            "corridor_id": c["corridor_id"],
            "label": c["label"],
            "region_id": c["region_id"],
            "length_km": round(c["length_m"] / 1000.0, 1),
            "max_speed_kmh": round(c["max_speed_kmh"], 0),
            "edge_count": c["edge_count"],
            "sample_edge_id": c["sample_edge_id"],
        }
        for c in corrs.values()
    ]
    out.sort(key=lambda x: (x["region_id"], x["label"]))
    return {"count": len(out), "corridors": out}


@router.get("/stations/{station_id}/platforms")
def get_station_platforms(station_id: str) -> Dict[str, Any]:
    bank = network_repo.get_bank()
    net = bank.get_network("full")
    if network_repo.get_station(station_id) is None:
        raise HTTPException(status_code=404, detail=f"Station '{station_id}' not found.")

    by_plat: Dict[str, Dict[str, Any]] = {}
    for eid, ed in net.get("edges", {}).items():
        if ed.get("station_id") != station_id or ed.get("role") != "platform":
            continue
        pid = str(ed.get("platform_id") or eid.replace("_fw", "").replace("_bw", ""))
        item = by_plat.get(pid)
        if item is None:
            short = pid.replace(f"{station_id}_", "").replace("plat_", "Platform ")
            item = {
                "platform_id": pid,
                "label": short,
                "length_m": round(float(ed.get("length_m", 0.0)), 1),
                "electrification": ed.get("electrification", "none"),
                "is_terminal_platform": bool(ed.get("is_terminal_platform", False)),
                "edge_ids": [],
            }
            by_plat[pid] = item
        item["edge_ids"].append(eid)

    platforms = sorted(by_plat.values(), key=lambda p: p["platform_id"])
    return {"station_id": station_id, "count": len(platforms), "platforms": platforms}
