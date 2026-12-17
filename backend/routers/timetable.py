"""
backend/routers/timetable.py
Paginated SQLite endpoints for services (1,060), station schedule boards (149),
physical rakes (122), and rolling stock consist specifications (12).
"""

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query

from backend.core import database
from backend.core.network_geometry import network_repo

router = APIRouter(prefix="/api/timetable", tags=["Timetable"])


def _station_summary(st: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": st["id"],
        "name": st["name"],
        "tier": st.get("tier"),
        "region_id": st.get("region_id"),
        "platforms": st.get("platforms", 0),
        "platform_length_m": st.get("platform_length_m", 0),
        "yards": st.get("yards", 0),
        "thru_tracks": st.get("thru_tracks", 0),
        "is_terminal": bool(st.get("is_terminal", False)),
        "electrification": st.get("electrification", "none"),
    }


@router.get("/filters")
def get_timetable_filters() -> Dict[str, Any]:
    return {
        "corridors": database.get_distinct_corridors(),
        "service_classes": database.get_distinct_service_classes(),
    }


@router.get("/services")
def list_services(
    day: Optional[str] = Query(None),
    service_class: Optional[str] = Query(None),
    service_type: Optional[str] = Query(None),
    corridor: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    sort_by: str = Query("departure_sec"),
    sort_dir: str = Query("asc"),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=0, le=2000),
    include_meta: bool = Query(False),
) -> Dict[str, Any]:
    services, total = database.get_services(
        day=day,
        service_class=service_class,
        service_type=service_type,
        corridor=corridor,
        search=search,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=page,
        page_size=page_size,
    )
    payload: Dict[str, Any] = {
        "count": total,
        "page": page,
        "page_size": page_size,
        "services": services,
    }
    if include_meta:
        payload["corridors"] = database.get_distinct_corridors()
        payload["service_classes"] = database.get_distinct_service_classes()
    return payload


@router.get("/services/{train_number}")
def get_service_detail(train_number: str) -> Dict[str, Any]:
    detail = database.get_service_detail(train_number)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Service '{train_number}' not found.")
    return detail


@router.get("/station/{station_id}")
def get_station_schedule(
    station_id: str,
    day: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=0, le=500),
    include_station: bool = Query(True),
) -> Dict[str, Any]:
    st = network_repo.get_station(station_id)
    if st is None:
        raise HTTPException(status_code=404, detail=f"Station '{station_id}' not found.")
    movements, total = database.get_station_board(
        station_id,
        day=day,
        page=page,
        page_size=page_size,
    )
    payload: Dict[str, Any] = {
        "count": total,
        "page": page,
        "page_size": page_size,
        "movements": movements,
    }
    if include_station:
        payload["station"] = _station_summary(st)
    return payload


@router.get("/rakes")
def list_rakes(
    rolling_stock_type: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=0, le=500),
    include_services: bool = Query(False),
) -> Dict[str, Any]:
    rakes, total = database.get_rakes(
        rolling_stock_type=rolling_stock_type,
        search=search,
        page=page,
        page_size=page_size,
        include_services=include_services,
    )
    return {"count": total, "page": page, "page_size": page_size, "rakes": rakes}


@router.get("/rakes/{rake_id}/services")
def get_rake_services(rake_id: str) -> Dict[str, Any]:
    services = database.get_rake_services(rake_id)
    if services is None:
        raise HTTPException(status_code=404, detail=f"Physical rake '{rake_id}' not found.")
    return {"rake_id": rake_id, "count": len(services), "services": services}


@router.get("/rolling-stock")
def list_rolling_stock() -> Dict[str, Any]:
    specs = database.get_rolling_stock()
    return {"count": len(specs), "rolling_stock": specs}
