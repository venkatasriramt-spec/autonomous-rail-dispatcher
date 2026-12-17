"""
backend/core/database.py
Read-only SQLite query engine for trains/data/trains.db with server-side
pagination, cached filter metadata, and on-demand rake service-leg loading.
"""

from functools import lru_cache
import json
import sqlite3
from typing import Any, Dict, List, Optional, Tuple

from backend.config import DB_PATH


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


@lru_cache(maxsize=1)
def get_rolling_stock() -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT type_id, name, service_class, supported_voltages_json, is_electric,
                   power_supply, track_gauge_mm, max_speed_kmh, max_speed_ms,
                   max_power_kw, max_tractive_effort_kn, service_decel_mps2,
                   emergency_decel_mps2, total_length_m, carriages_count,
                   gross_weight_tons, passenger_capacity, priority,
                   davis_a_kn, davis_b_kn_per_mps, davis_c_kn_per_mps2,
                   min_turnaround_sec, pre_departure_prep_sec, post_arrival_clear_sec,
                   cab_reversal_sec, shunt_speed_mps, servicing_sec
            FROM rolling_stock_types
            ORDER BY priority ASC, max_speed_kmh DESC
            """
        ).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["supported_voltages"] = json.loads(d.pop("supported_voltages_json", "[]"))
        d["is_electric"] = bool(d["is_electric"])
        out.append(d)
    return out


def get_rake_services(rake_id: str) -> Optional[List[Dict[str, Any]]]:
    with _connect() as conn:
        exists = conn.execute(
            "SELECT 1 FROM physical_rakes WHERE rake_id = ?",
            (rake_id,),
        ).fetchone()
        if exists is None:
            return None
        rows = conn.execute(
            """
            SELECT train_number, train_name, service_type, service_class,
                   origin_station, dest_station, departure_time,
                   departure_day_offset, departure_sec, arrival_time,
                   arrival_day_offset, total_distance_km
            FROM train_services
            WHERE assigned_rake = ?
            ORDER BY departure_day_offset ASC, departure_sec ASC
            """,
            (rake_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_rakes(
    rolling_stock_type: Optional[str] = None,
    search: Optional[str] = None,
    page: int = 1,
    page_size: int = 25,
    include_services: bool = False,
) -> Tuple[List[Dict[str, Any]], int]:
    where = " WHERE 1=1 "
    params: List[Any] = []
    if rolling_stock_type and rolling_stock_type.lower() != "all":
        where += " AND r.rolling_stock_type = ?"
        params.append(rolling_stock_type)
    if search:
        like = f"%{search.strip()}%"
        where += " AND (r.rake_id LIKE ? OR r.home_depot LIKE ? OR r.stabling_edge_id LIKE ? OR rs.name LIKE ?)"
        params.extend([like, like, like, like])

    base_from = """
        FROM physical_rakes r
        LEFT JOIN rolling_stock_types rs ON rs.type_id = r.rolling_stock_type
    """

    with _connect() as conn:
        total = int(conn.execute(f"SELECT COUNT(*) {base_from} {where}", params).fetchone()[0])
        sql = f"""
            SELECT r.rake_id, r.rolling_stock_type, r.home_depot, r.stabling_edge_id,
                   r.cycle_days, r.assigned_services_count,
                   rs.name AS rolling_stock_name, rs.service_class
            {base_from}
            {where}
            ORDER BY r.rake_id ASC
        """
        q_params = list(params)
        if page_size > 0:
            offset = max(0, (page - 1) * page_size)
            sql += " LIMIT ? OFFSET ?"
            q_params.extend([page_size, offset])

        rakes = [dict(r) for r in conn.execute(sql, q_params).fetchall()]
        if include_services and rakes:
            rake_ids = [rk["rake_id"] for rk in rakes]
            placeholders = ",".join("?" for _ in rake_ids)
            svc_rows = conn.execute(
                f"""
                SELECT assigned_rake, train_number, service_type, origin_station, dest_station,
                       departure_time, departure_day_offset, departure_sec
                FROM train_services
                WHERE assigned_rake IN ({placeholders})
                ORDER BY departure_day_offset ASC, departure_sec ASC
                """,
                rake_ids,
            ).fetchall()
            by_rake: Dict[str, List[Dict[str, Any]]] = {}
            for sr in svc_rows:
                by_rake.setdefault(sr["assigned_rake"], []).append(dict(sr))
            for rk in rakes:
                rk["services"] = by_rake.get(rk["rake_id"], [])
    return rakes, total


_SVC_SORT_SQL: Dict[str, str] = {
    "train_number": "ts.train_number",
    "service_class": "ts.service_class",
    "origin_station": "ts.origin_station",
    "departure_sec": "(ts.departure_day_offset * 86400.0 + ts.departure_sec)",
    "total_distance_km": "ts.total_distance_km",
}


def get_services(
    day: Optional[str] = None,
    service_class: Optional[str] = None,
    service_type: Optional[str] = None,
    corridor: Optional[str] = None,
    search: Optional[str] = None,
    sort_by: str = "departure_sec",
    sort_dir: str = "asc",
    page: int = 1,
    page_size: int = 25,
) -> Tuple[List[Dict[str, Any]], int]:
    is_weekend = bool(day and day.strip().lower()[:3] in ("sat", "sun"))
    where = " WHERE 1=1 "
    params: List[Any] = []
    if is_weekend:
        where += " AND (sod.day_label IS NULL OR sod.day_label != 'Mon-Fri')"
    if service_class and service_class.lower() != "all":
        where += " AND ts.service_class = ?"
        params.append(service_class)
    if service_type and service_type.lower() != "all":
        where += " AND ts.service_type = ?"
        params.append(service_type)
    if corridor and corridor.lower() != "all":
        where += " AND ts.corridor = ?"
        params.append(corridor)
    if search:
        like = f"%{search.strip()}%"
        where += (
            " AND (ts.train_number LIKE ? OR ts.train_name LIKE ? OR ts.origin_station LIKE ? "
            "OR ts.dest_station LIKE ? OR ts.corridor LIKE ? OR ts.assigned_rake LIKE ?)"
        )
        params.extend([like, like, like, like, like, like])

    base_from = """
        FROM train_services ts
        LEFT JOIN service_operating_days sod ON sod.train_number = ts.train_number
    """

    sort_col = _SVC_SORT_SQL.get(sort_by, "(ts.departure_day_offset * 86400.0 + ts.departure_sec)")
    dir_sql = "DESC" if sort_dir.lower() == "desc" else "ASC"

    with _connect() as conn:
        total = int(conn.execute(f"SELECT COUNT(*) {base_from} {where}", params).fetchone()[0])
        sql = f"""
            SELECT ts.train_number, ts.train_name, ts.service_type, ts.service_class,
                   ts.rolling_stock_type, ts.assigned_rake, ts.corridor, ts.direction,
                   ts.origin_station, ts.origin_edge, ts.dest_station, ts.dest_edge,
                   ts.departure_time, ts.departure_day_offset, ts.departure_sec,
                   ts.arrival_time, ts.arrival_day_offset, ts.arrival_sec,
                   ts.is_multi_day, ts.is_nocturnal, ts.total_distance_km,
                   ts.min_runtime_sec, ts.planned_runtime_sec,
                   sod.day_label AS operating_days,
                   (SELECT COUNT(*) FROM service_stops ss WHERE ss.train_number = ts.train_number) AS stops_count
            {base_from}
            {where}
            ORDER BY {sort_col} {dir_sql}, ts.train_number ASC
        """
        q_params = list(params)
        if page_size > 0:
            offset = max(0, (page - 1) * page_size)
            sql += " LIMIT ? OFFSET ?"
            q_params.extend([page_size, offset])

        rows = conn.execute(sql, q_params).fetchall()

    out: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["is_multi_day"] = bool(d["is_multi_day"])
        d["is_nocturnal"] = bool(d["is_nocturnal"])
        out.append(d)
    return out, total


def get_service_detail(train_number: str) -> Optional[Dict[str, Any]]:
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT ts.*, sod.day_label AS operating_days
            FROM train_services ts
            LEFT JOIN service_operating_days sod ON sod.train_number = ts.train_number
            WHERE ts.train_number = ?
            """,
            (train_number,),
        ).fetchone()
        if row is None:
            return None
        stops = conn.execute(
            """
            SELECT stop_seq, station_id, edge_id, route_edge_idx,
                   arrival_time, arrival_day_offset, arrival_sec,
                   departure_time, departure_day_offset, departure_sec, dwell_sec
            FROM service_stops
            WHERE train_number = ?
            ORDER BY stop_seq ASC
            """,
            (train_number,),
        ).fetchall()
    d = dict(row)
    d["route_edges_count"] = len(json.loads(d.pop("route_edges_json", "[]")))
    d["is_multi_day"] = bool(d["is_multi_day"])
    d["is_nocturnal"] = bool(d["is_nocturnal"])
    d["stops"] = [dict(s) for s in stops]
    return d


def get_station_board(
    station_id: str,
    day: Optional[str] = None,
    page: int = 1,
    page_size: int = 25,
) -> Tuple[List[Dict[str, Any]], int]:
    is_weekend = bool(day and day.strip().lower()[:3] in ("sat", "sun"))
    where = " WHERE ss.station_id = ? "
    params: List[Any] = [station_id]
    if is_weekend:
        where += " AND (sod.day_label IS NULL OR sod.day_label != 'Mon-Fri')"

    base_from = """
        FROM service_stops ss
        JOIN train_services ts ON ts.train_number = ss.train_number
        LEFT JOIN service_operating_days sod ON sod.train_number = ts.train_number
    """
    with _connect() as conn:
        total = int(conn.execute(f"SELECT COUNT(*) {base_from} {where}", params).fetchone()[0])
        sql = f"""
            SELECT ss.train_number, ss.stop_seq, ss.station_id, ss.edge_id,
                   ss.arrival_time, ss.arrival_day_offset, ss.arrival_sec,
                   ss.departure_time, ss.departure_day_offset, ss.departure_sec, ss.dwell_sec,
                   ts.train_name, ts.service_class, ts.service_type, ts.corridor,
                   ts.origin_station, ts.dest_station, ts.assigned_rake,
                   sod.day_label AS operating_days
            {base_from}
            {where}
            ORDER BY ss.departure_day_offset ASC, ss.departure_sec ASC, ss.train_number ASC
        """
        q_params = list(params)
        if page_size > 0:
            offset = max(0, (page - 1) * page_size)
            sql += " LIMIT ? OFFSET ?"
            q_params.extend([page_size, offset])
        rows = conn.execute(sql, q_params).fetchall()
    return [dict(r) for r in rows], total


@lru_cache(maxsize=1)
def get_distinct_corridors() -> List[str]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT DISTINCT corridor FROM train_services WHERE corridor != '' ORDER BY corridor ASC"
        ).fetchall()
    return [r[0] for r in rows]


@lru_cache(maxsize=1)
def get_distinct_service_classes() -> List[str]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT DISTINCT service_class FROM rolling_stock_types ORDER BY service_class ASC"
        ).fetchall()
    return [r[0] for r in rows]
