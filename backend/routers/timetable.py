"""
backend/routers/timetable.py
Relational SQLite endpoints for services (1,060), station schedule boards (149),
physical rakes (122), and rolling stock consist specifications (12).
"""

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query

from backend.core import database
from backend.core.network_geometry import network_repo

router = APIRouter(prefix="/api/timetable", tags=["Timetable"])


@router.get("/services")
def list_services(
    day: Optional[str] = Query(None),
    service_class: Optional[str] = Query(None),
    service_type: Optional[str] = Query(None),
    corridor: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
) -> Dict[str, Any]:
    services = database.get_services(
        day=day,
        service_class=service_class,
        service_type=service_type,
        corridor=corridor,
        search=search,
    )
    return {
        "count": len(services),
        "corridors": database.get_distinct_corridors(),
        "services": services,
    }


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
) -> Dict[str, Any]:
    st = network_repo.get_station(station_id)
    if st is None:
        raise HTTPException(status_code=404, detail=f"Station '{station_id}' not found.")
    movements = database.get_station_board(station_id, day=day)
    return {
        "station": st,
        "count": len(movements),
        "movements": movements,
    }


@router.get("/rakes")
def list_rakes(
    rolling_stock_type: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
) -> Dict[str, Any]:
    rakes = database.get_rakes(rolling_stock_type=rolling_stock_type, search=search)
    return {"count": len(rakes), "rakes": rakes}


@router.get("/rolling-stock")
def list_rolling_stock() -> Dict[str, Any]:
    specs = database.get_rolling_stock()
    return {"count": len(specs), "rolling_stock": specs}
