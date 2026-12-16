"""
backend/core/database.py
Read-only SQLite query engine for trains/data/trains.db (1,060 services, 122 rakes, 12 consists).
"""

import json
import sqlite3
from typing import Any, Dict, List, Optional

from backend.config import DB_PATH


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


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


def get_rakes(
    rolling_stock_type: Optional[str] = None,
    search: Optional[str] = None,
) -> List[Dict[str, Any]]:
    query = """
        SELECT r.rake_id, r.rolling_stock_type, r.home_depot, r.stabling_edge_id,
               r.cycle_days, r.assigned_services_count,
               rs.name AS rolling_stock_name, rs.service_class
        FROM physical_rakes r
        LEFT JOIN rolling_stock_types rs ON rs.type_id = r.rolling_stock_type
        WHERE 1=1
    """
    params: List[Any] = []
    if rolling_stock_type and rolling_stock_type.lower() != "all":
        query += " AND r.rolling_stock_type = ?"
        params.append(rolling_stock_type)
    if search:
        like = f"%{search.strip()}%"
        query += " AND (r.rake_id LIKE ? OR r.home_depot LIKE ? OR r.stabling_edge_id LIKE ? OR rs.name LIKE ?)"
        params.extend([like, like, like, like])
    query += " ORDER BY r.rake_id ASC"

    with _connect() as conn:
        rakes = [dict(r) for r in conn.execute(query, params).fetchall()]
        svc_rows = conn.execute(
            """
            SELECT assigned_rake, train_number, service_type, origin_station, dest_station,
                   departure_time, departure_day_offset, departure_sec
            FROM train_services
            ORDER BY departure_day_offset ASC, departure_sec ASC
            """
        ).fetchall()

    by_rake: Dict[str, List[Dict[str, Any]]] = {}
    for sr in svc_rows:
        by_rake.setdefault(sr["assigned_rake"], []).append(dict(sr))
    for rk in rakes:
        rk["services"] = by_rake.get(rk["rake_id"], [])
    return rakes


def get_services(
    day: Optional[str] = None,
    service_class: Optional[str] = None,
    service_type: Optional[str] = None,
    corridor: Optional[str] = None,
    search: Optional[str] = None,
) -> List[Dict[str, Any]]:
    is_weekend = bool(day and day.strip().lower()[:3] in ("sat", "sun"))
    query = """
        SELECT ts.train_number, ts.train_name, ts.service_type, ts.service_class,
               ts.rolling_stock_type, ts.assigned_rake, ts.corridor, ts.direction,
               ts.origin_station, ts.origin_edge, ts.dest_station, ts.dest_edge,
               ts.departure_time, ts.departure_day_offset, ts.departure_sec,
               ts.arrival_time, ts.arrival_day_offset, ts.arrival_sec,
               ts.is_multi_day, ts.is_nocturnal, ts.total_distance_km,
               ts.min_runtime_sec, ts.planned_runtime_sec,
               sod.day_label AS operating_days,
               (SELECT COUNT(*) FROM service_stops ss WHERE ss.train_number = ts.train_number) AS stops_count
        FROM train_services ts
        LEFT JOIN service_operating_days sod ON sod.train_number = ts.train_number
        WHERE 1=1
    """
    params: List[Any] = []
    if is_weekend:
        query += " AND (sod.day_label IS NULL OR sod.day_label != 'Mon-Fri')"
    if service_class and service_class.lower() != "all":
        query += " AND ts.service_class = ?"
        params.append(service_class)
    if service_type and service_type.lower() != "all":
        query += " AND ts.service_type = ?"
        params.append(service_type)
    if corridor and corridor.lower() != "all":
        query += " AND ts.corridor = ?"
        params.append(corridor)
    if search:
        like = f"%{search.strip()}%"
        query += (
            " AND (ts.train_number LIKE ? OR ts.train_name LIKE ? OR ts.origin_station LIKE ? "
            "OR ts.dest_station LIKE ? OR ts.corridor LIKE ? OR ts.assigned_rake LIKE ?)"
        )
        params.extend([like, like, like, like, like, like])
    query += " ORDER BY ts.departure_day_offset ASC, ts.departure_sec ASC, ts.train_number ASC"

    with _connect() as conn:
        rows = conn.execute(query, params).fetchall()
    out: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["is_multi_day"] = bool(d["is_multi_day"])
        d["is_nocturnal"] = bool(d["is_nocturnal"])
        out.append(d)
    return out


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


def get_station_board(station_id: str, day: Optional[str] = None) -> List[Dict[str, Any]]:
    is_weekend = bool(day and day.strip().lower()[:3] in ("sat", "sun"))
    query = """
        SELECT ss.train_number, ss.stop_seq, ss.station_id, ss.edge_id,
               ss.arrival_time, ss.arrival_day_offset, ss.arrival_sec,
               ss.departure_time, ss.departure_day_offset, ss.departure_sec, ss.dwell_sec,
               ts.train_name, ts.service_class, ts.service_type, ts.corridor,
               ts.origin_station, ts.dest_station, ts.assigned_rake,
               sod.day_label AS operating_days
        FROM service_stops ss
        JOIN train_services ts ON ts.train_number = ss.train_number
        LEFT JOIN service_operating_days sod ON sod.train_number = ts.train_number
        WHERE ss.station_id = ?
    """
    params: List[Any] = [station_id]
    if is_weekend:
        query += " AND (sod.day_label IS NULL OR sod.day_label != 'Mon-Fri')"
    query += " ORDER BY ss.departure_day_offset ASC, ss.departure_sec ASC, ss.train_number ASC"

    with _connect() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def get_distinct_corridors() -> List[str]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT DISTINCT corridor FROM train_services WHERE corridor != '' ORDER BY corridor ASC"
        ).fetchall()
    return [r[0] for r in rows]
