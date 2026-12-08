#!/usr/bin/env python3
"""
export_to_db.py
Synchronizes trains/data/rolling_stock_types.json, timetable.json, and rakes_roster.json
into a normalized SQLite database (trains/data/trains.db).
"""

import json
import os
import sqlite3

TRAINS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(TRAINS_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "trains.db")


def convert_to_sqlite(data_dir: str = DATA_DIR, db_path: str = DB_PATH) -> None:
    with open(os.path.join(data_dir, "rolling_stock_types.json"), "r", encoding="utf-8") as f:
        rs_types = json.load(f)
    with open(os.path.join(data_dir, "timetable.json"), "r", encoding="utf-8") as f:
        timetable = json.load(f)
    with open(os.path.join(data_dir, "rakes_roster.json"), "r", encoding="utf-8") as f:
        rakes = json.load(f)

    if os.path.exists(db_path):
        os.remove(db_path)

    conn = sqlite3.connect(db_path)
    try:
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys = ON;")

        cur.execute("""
        CREATE TABLE rolling_stock_types (
            type_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            service_class TEXT NOT NULL,
            supported_voltages_json TEXT NOT NULL,
            is_electric INTEGER NOT NULL,
            power_supply TEXT NOT NULL,
            track_gauge_mm INTEGER NOT NULL,
            max_speed_kmh INTEGER NOT NULL,
            max_speed_ms REAL NOT NULL,
            max_power_kw REAL NOT NULL,
            max_tractive_effort_kn REAL NOT NULL,
            service_decel_mps2 REAL NOT NULL,
            emergency_decel_mps2 REAL NOT NULL,
            total_length_m REAL NOT NULL,
            carriages_count INTEGER NOT NULL,
            gross_weight_tons REAL NOT NULL,
            passenger_capacity INTEGER NOT NULL,
            priority INTEGER NOT NULL,
            davis_a_kn REAL NOT NULL,
            davis_b_kn_per_mps REAL NOT NULL,
            davis_c_kn_per_mps2 REAL NOT NULL,
            min_turnaround_sec REAL NOT NULL,
            pre_departure_prep_sec REAL NOT NULL,
            post_arrival_clear_sec REAL NOT NULL,
            cab_reversal_sec REAL NOT NULL,
            shunt_speed_mps REAL NOT NULL,
            servicing_sec REAL NOT NULL
        );
        """)

        cur.execute("""
        CREATE TABLE physical_rakes (
            rake_id TEXT PRIMARY KEY,
            rolling_stock_type TEXT NOT NULL,
            home_depot TEXT NOT NULL,
            stabling_edge_id TEXT NOT NULL,
            cycle_days INTEGER NOT NULL,
            assigned_services_count INTEGER NOT NULL,
            FOREIGN KEY (rolling_stock_type) REFERENCES rolling_stock_types(type_id)
        );
        """)

        cur.execute("""
        CREATE TABLE train_services (
            train_number TEXT PRIMARY KEY,
            train_name TEXT NOT NULL,
            service_type TEXT NOT NULL,
            service_class TEXT NOT NULL,
            rolling_stock_type TEXT NOT NULL,
            assigned_rake TEXT NOT NULL,
            corridor TEXT NOT NULL,
            direction TEXT NOT NULL,
            origin_station TEXT NOT NULL,
            origin_edge TEXT NOT NULL,
            dest_station TEXT NOT NULL,
            dest_edge TEXT NOT NULL,
            departure_time TEXT NOT NULL,
            departure_day_offset INTEGER NOT NULL,
            departure_sec REAL NOT NULL,
            arrival_time TEXT NOT NULL,
            arrival_day_offset INTEGER NOT NULL,
            arrival_sec REAL NOT NULL,
            is_multi_day INTEGER NOT NULL,
            is_nocturnal INTEGER NOT NULL,
            total_distance_km REAL NOT NULL,
            min_runtime_sec REAL NOT NULL,
            planned_runtime_sec REAL NOT NULL,
            route_edges_json TEXT NOT NULL,
            FOREIGN KEY (rolling_stock_type) REFERENCES rolling_stock_types(type_id),
            FOREIGN KEY (assigned_rake) REFERENCES physical_rakes(rake_id)
        );
        """)

        cur.execute("""
        CREATE TABLE service_operating_days (
            train_number TEXT NOT NULL,
            day_label TEXT NOT NULL,
            PRIMARY KEY (train_number, day_label),
            FOREIGN KEY (train_number) REFERENCES train_services(train_number)
        );
        """)

        cur.execute("""
        CREATE TABLE service_stops (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            train_number TEXT NOT NULL,
            stop_seq INTEGER NOT NULL,
            station_id TEXT NOT NULL,
            edge_id TEXT NOT NULL,
            route_edge_idx INTEGER NOT NULL,
            arrival_time TEXT NOT NULL,
            arrival_day_offset INTEGER NOT NULL,
            arrival_sec REAL NOT NULL,
            departure_time TEXT NOT NULL,
            departure_day_offset INTEGER NOT NULL,
            departure_sec REAL NOT NULL,
            dwell_sec REAL NOT NULL,
            FOREIGN KEY (train_number) REFERENCES train_services(train_number)
        );
        """)

        for tid, rs in rs_types.items():
            cur.execute(
                """INSERT INTO rolling_stock_types VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    tid, rs["name"], rs["service_class"], json.dumps(rs["supported_voltages"]),
                    1 if rs["is_electric"] else 0, rs["power_supply"], rs["track_gauge_mm"],
                    rs["max_speed_kmh"], rs["max_speed_mps"], rs["max_power_kw"], rs["max_tractive_effort_kn"],
                    rs["service_decel_mps2"], rs["emergency_decel_mps2"], rs["total_length_m"],
                    rs["carriages_count"], rs["gross_weight_tons"], rs["passenger_capacity"], rs["priority"],
                    rs.get("davis_a_kn", 5.0), rs.get("davis_b_kn_per_mps", 0.15), rs.get("davis_c_kn_per_mps2", 0.006),
                    rs.get("min_turnaround_sec", 600), rs.get("pre_departure_prep_sec", 120),
                    rs.get("post_arrival_clear_sec", 120), rs.get("cab_reversal_sec", 90),
                    rs.get("shunt_speed_mps", 11.11), rs.get("servicing_sec", 1800),
                ),
            )

        for rk in rakes:
            cur.execute(
                """INSERT INTO physical_rakes VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    rk["rake_id"], rk["rolling_stock_type"], rk["home_depot"],
                    rk.get("stabling_edge_id", ""), rk.get("cycle_days", 1),
                    len(rk.get("service_numbers", [])),
                ),
            )

        for svc in timetable:
            tnum = svc["train_number"]
            cur.execute(
                """INSERT INTO train_services VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    tnum, svc["train_name"], svc.get("service_type", "revenue"), svc["service_class"], svc["rolling_stock_type"],
                    svc["assigned_rake"], svc["corridor"], svc["direction"],
                    svc["origin_station"], svc["origin_edge"], svc["dest_station"], svc["dest_edge"],
                    svc["departure_time"], svc["departure_day_offset"], svc["departure_sec"],
                    svc["arrival_time"], svc["arrival_day_offset"], svc["arrival_sec"],
                    1 if svc["is_multi_day"] else 0, 1 if svc["is_nocturnal"] else 0,
                    svc["total_distance_km"], svc["min_runtime_sec"], svc["planned_runtime_sec"],
                    json.dumps(svc["route_edges"]),
                ),
            )
            for d in svc.get("service_days", []):
                cur.execute("INSERT INTO service_operating_days VALUES (?, ?)", (tnum, d))
            for st in svc.get("stops", []):
                cur.execute(
                    """INSERT INTO service_stops
                    (train_number, stop_seq, station_id, edge_id, route_edge_idx,
                     arrival_time, arrival_day_offset, arrival_sec,
                     departure_time, departure_day_offset, departure_sec, dwell_sec)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        tnum, st["stop_seq"], st["station_id"], st["edge_id"], st["route_edge_idx"],
                        st["arrival_time"], st["arrival_day_offset"], st["arrival_sec"],
                        st["departure_time"], st["departure_day_offset"], st["departure_sec"], st["dwell_sec"],
                    ),
                )

        cur.execute("CREATE INDEX idx_stops_station ON service_stops(station_id);")
        cur.execute("CREATE INDEX idx_services_rake ON train_services(assigned_rake);")
        conn.commit()
    finally:
        conn.close()

    print(f"[+] Synced {len(timetable)} services and {len(rakes)} rakes into {db_path}")


if __name__ == "__main__":
    convert_to_sqlite()
