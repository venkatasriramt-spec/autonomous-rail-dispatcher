"""
trains/scripts/validate_timetable.py
Validates the generated master timetable, physical rakes roster, rolling stock specs,
and SQLite database against tracks/network_data/rail_network.json, then runs a
headless multi-day (60-hour) RailSimulator check asserting 0 collisions and 0 deadlocks.
"""

import json
import os
import sqlite3
import sys
from collections import Counter

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TRAINS_DIR = os.path.dirname(SCRIPT_DIR)
ROOT_DIR = os.path.dirname(TRAINS_DIR)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from trains.sim.network_graph import RailGraph  # noqa: E402
from trains.sim.simulator import RailSimulator  # noqa: E402


NET_PATH = os.path.join(ROOT_DIR, "tracks", "network_data", "rail_network.json")
RS_PATH = os.path.join(TRAINS_DIR, "data", "rolling_stock_types.json")
TT_PATH = os.path.join(TRAINS_DIR, "data", "timetable.json")
RAKES_PATH = os.path.join(TRAINS_DIR, "data", "rakes_roster.json")
DB_PATH = os.path.join(TRAINS_DIR, "data", "trains.db")


def validate_static(
    graph: RailGraph,
    rolling_stock: dict,
    services: list,
    rakes: list,
) -> dict:
    errors = []

    if not services:
        errors.append("Timetable is empty.")
    if not rakes:
        errors.append("Rakes roster is empty.")

    rake_ids = {r["rake_id"] for r in rakes}
    multi_day_rakes = [r for r in rakes if r.get("cycle_days", 1) >= 2]
    if not multi_day_rakes:
        errors.append("Expected at least one multi-day (cycle_days >= 2) physical rake.")

    multi_day_services = [s for s in services if s.get("is_multi_day")]
    nocturnal_passenger = [
        s for s in services if s.get("is_nocturnal") and s.get("service_class") != "Freight"
    ]
    if not multi_day_services:
        errors.append("Expected at least one cross-midnight multi-day service.")
    if not nocturnal_passenger:
        errors.append("Expected at least one nocturnal passenger service.")

    seen_numbers = set()
    class_counts = Counter()

    for svc in services:
        tn = svc["train_number"]
        if tn in seen_numbers:
            errors.append(f"Duplicate train_number: {tn}")
        seen_numbers.add(tn)
        class_counts[svc.get("service_class", "Unknown")] += 1

        cid = svc["rolling_stock_type"]
        if cid not in rolling_stock:
            errors.append(f"{tn}: unknown rolling_stock_type '{cid}'")
            continue
        consist = rolling_stock[cid]

        if svc.get("assigned_rake") not in rake_ids:
            errors.append(f"{tn}: assigned_rake '{svc.get('assigned_rake')}' not in rakes_roster.json")

        route = svc.get("route_edges", [])
        if len(route) < 2:
            errors.append(f"{tn}: route_edges too short ({len(route)})")
            continue

        # Physical compatibility & continuity along every edge and transition
        for i, eid in enumerate(route):
            if not graph.is_edge_compatible(eid, consist):
                errors.append(f"{tn}: edge '{eid}' incompatible with consist '{cid}'")
                break
            if i + 1 < len(route):
                if (eid, route[i + 1]) not in graph.transition_map:
                    errors.append(f"{tn}: missing transition '{eid}' -> '{route[i + 1]}'")
                    break

        # Platform / yard / pocket length check at each stop
        train_len = float(consist.get("total_length_m", 0.0))
        is_freight = consist.get("service_class") == "Freight"
        is_non_rev = svc.get("service_type", "revenue") != "revenue"
        for st_stop in svc.get("stops", []):
            sid = st_stop["station_id"]
            st_obj = graph.stations_by_id.get(sid)
            if st_obj is None:
                errors.append(f"{tn}: unknown stop station '{sid}'")
                continue
            eid = st_stop.get("edge_id", "")
            e_role = graph.edges.get(eid, {}).get("role", "platform")
            if e_role in ("yard", "pocket"):
                e_len = float(graph.edges.get(eid, {}).get("length_m", 0.0))
                if e_len < train_len:
                    errors.append(f"{tn}: {e_role} edge '{eid}' length={e_len} < train_length={train_len}")
            else:
                plat_len = float(st_obj.get("platform_length_m", 0.0))
                if not is_freight and not is_non_rev and plat_len < train_len:
                    errors.append(
                        f"{tn}: station '{sid}' platform_length_m={plat_len} < train_length={train_len}"
                    )

        # Runtime feasibility: T_planned >= T_min
        min_rt = float(svc.get("min_runtime_sec", 0.0))
        plan_rt = float(svc.get("planned_runtime_sec", 0.0))
        if plan_rt < min_rt - 1e-6:
            errors.append(f"{tn}: planned_runtime_sec={plan_rt} < min_runtime_sec={min_rt}")

        # Arrival after departure (accounting for cross-midnight day offsets)
        dep_abs = float(svc["departure_sec"]) + float(svc.get("departure_day_offset", 0)) * 86400.0
        arr_abs = float(svc["arrival_sec"]) + float(svc.get("arrival_day_offset", 0)) * 86400.0
        if arr_abs <= dep_abs:
            errors.append(f"{tn}: abs arrival ({arr_abs}) <= abs departure ({dep_abs})")

    # Physical rake roster consistency: no empty rakes, overlaps, teleports, or turnaround/cycle violations
    svc_by_num = {s["train_number"]: s for s in services}
    for rk in rakes:
        rk_id = rk["rake_id"]
        assigned = [svc_by_num[tn] for tn in rk.get("service_numbers", []) if tn in svc_by_num]
        if len(assigned) != len(rk.get("service_numbers", [])):
            errors.append(f"Rake '{rk_id}' references unknown train_number(s).")
        if not assigned:
            errors.append(f"Rake '{rk_id}' has 0 assigned services.")
            continue
        assigned.sort(key=lambda s: float(s["departure_day_offset"]) * 86400.0 + float(s["departure_sec"]))
        min_turn = float(rolling_stock.get(rk["rolling_stock_type"], {}).get("min_turnaround_sec", 0.0))
        max_arr_day = max(int(s.get("arrival_day_offset", 0)) for s in assigned)
        if max_arr_day + 1 > int(rk.get("cycle_days", 1)):
            errors.append(
                f"Rake '{rk_id}' spans arrival_day_offset={max_arr_day} exceeding cycle_days={rk.get('cycle_days')}"
            )
        home_dep = rk.get("home_depot")
        if home_dep and (assigned[0]["origin_station"] != home_dep or assigned[-1]["dest_station"] != home_dep):
            errors.append(
                f"Rake '{rk_id}' cycle not closed to home_depot '{home_dep}': starts={assigned[0]['origin_station']}, ends={assigned[-1]['dest_station']}"
            )
        for idx in range(len(assigned) - 1):
            a, b = assigned[idx], assigned[idx + 1]
            if a.get("assigned_rake") != rk_id or b.get("assigned_rake") != rk_id:
                errors.append(f"Rake '{rk_id}' mismatch with service.assigned_rake.")
            a_arr = float(a.get("arrival_day_offset", 0)) * 86400.0 + float(a["arrival_sec"])
            b_dep = float(b.get("departure_day_offset", 0)) * 86400.0 + float(b["departure_sec"])
            req_gap = min_turn if (a.get("service_type", "revenue") == "revenue" and b.get("service_type", "revenue") == "revenue") else 30.0
            if b_dep < a_arr:
                errors.append(f"Rake '{rk_id}' overlaps: {a['train_number']} arr={a_arr}s > {b['train_number']} dep={b_dep}s")
            elif (b_dep - a_arr) < (req_gap - 1.0):
                errors.append(
                    f"Rake '{rk_id}' insufficient turnaround {b_dep - a_arr:.0f}s < {req_gap:.0f}s between {a['train_number']} and {b['train_number']}"
                )
            if a["dest_station"] != b["origin_station"]:
                errors.append(
                    f"Rake '{rk_id}' teleports from {a['dest_station']} ({a['train_number']}) to {b['origin_station']} ({b['train_number']})"
                )
            a_bid = graph.block_of_edge.get(a["dest_edge"])
            b_bid = graph.block_of_edge.get(b["origin_edge"])
            a_res = graph.blocks_by_id.get(a_bid, {}).get("resource_id") if a_bid else a["dest_edge"]
            b_res = graph.blocks_by_id.get(b_bid, {}).get("resource_id") if b_bid else b["origin_edge"]
            if a_res != b_res:
                errors.append(
                    f"Rake '{rk_id}' edge-level teleport from {a['dest_edge']} ({a_res}) to {b['origin_edge']} ({b_res})"
                )

    # Validate SQLite DB parity if present
    if os.path.exists(DB_PATH):
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        db_svcs = cur.execute("SELECT COUNT(*) FROM train_services").fetchone()[0]
        db_rakes = cur.execute("SELECT COUNT(*) FROM physical_rakes").fetchone()[0]
        db_rs = cur.execute("SELECT COUNT(*) FROM rolling_stock_types").fetchone()[0]
        conn.close()
        if db_svcs != len(services):
            errors.append(f"SQLite train_services count ({db_svcs}) != timetable.json ({len(services)})")
        if db_rakes != len(rakes):
            errors.append(f"SQLite physical_rakes count ({db_rakes}) != rakes_roster.json ({len(rakes)})")
        if db_rs != len(rolling_stock):
            errors.append(f"SQLite rolling_stock_types count ({db_rs}) != rolling_stock_types.json ({len(rolling_stock)})")
    else:
        errors.append(f"Missing SQLite DB at {DB_PATH}")

    return {
        "errors": errors,
        "services_count": len(services),
        "rakes_count": len(rakes),
        "multi_day_rakes": len(multi_day_rakes),
        "multi_day_services": len(multi_day_services),
        "nocturnal_passenger": len(nocturnal_passenger),
        "class_counts": dict(class_counts),
    }


def validate_simulation(net_dict: dict, rolling_stock: dict, services: list, rakes: list | None = None) -> dict:
    # Run 60-hour horizon (0..216000s) so Day-0 + Day-1 cross-midnight Day-2 arrivals & ECS returns all complete.
    sim = RailSimulator(
        net_dict=net_dict,
        rolling_stock=rolling_stock,
        services=services,
        start_sec=0.0,
        horizon_sec=60.0 * 3600.0,
        dt_sec=4.0,
        deadlock_timeout_sec=1800.0,
        rakes=rakes,
        chain_rakes=bool(rakes),
    )
    return sim.run_until_complete()


def main() -> None:
    for p in (NET_PATH, RS_PATH, TT_PATH, RAKES_PATH):
        if not os.path.exists(p):
            raise FileNotFoundError(f"Required input not found: {p}")

    with open(NET_PATH, "r", encoding="utf-8") as f:
        net_dict = json.load(f)
    with open(RS_PATH, "r", encoding="utf-8") as f:
        rolling_stock = json.load(f)
    with open(TT_PATH, "r", encoding="utf-8") as f:
        services = json.load(f)
    with open(RAKES_PATH, "r", encoding="utf-8") as f:
        rakes = json.load(f)

    graph = RailGraph(net_dict)
    static_res = validate_static(graph, rolling_stock, services, rakes)
    print(f"[Static] Services: {static_res['services_count']}, Rakes: {static_res['rakes_count']} "
          f"(multi-day rakes={static_res['multi_day_rakes']})")
    print(f"[Static] Multi-day services: {static_res['multi_day_services']}, "
          f"Nocturnal passenger: {static_res['nocturnal_passenger']}")
    print(f"[Static] Classes: {static_res['class_counts']}")

    if static_res["errors"]:
        for err in static_res["errors"][:25]:
            print(f"[FAIL] {err}")
        raise SystemExit(f"Static validation failed with {len(static_res['errors'])} error(s).")

    sim_res = validate_simulation(net_dict, rolling_stock, services, rakes=rakes)
    print(f"[Sim 60h] Completed: {sim_res['completed_trains']}/{sim_res['total_trains']} "
          f"(revenue={sim_res.get('revenue_completed', sim_res['completed_trains'])}), "
          f"Collisions: {sim_res['collisions']}, Deadlocks: {sim_res['deadlocks']}, "
          f"Mean delay: {sim_res['mean_delay_sec']}s, On-time: {sim_res['on_time_pct']}%, "
          f"Sim time: {sim_res['time_sec']:.0f}s")

    if sim_res["collisions"] > 0 or sim_res["deadlocks"] > 0 or sim_res["completed_trains"] != sim_res["total_trains"]:
        raise SystemExit(
            f"Simulation validation failed: completed={sim_res['completed_trains']}/{sim_res['total_trains']}, "
            f"collisions={sim_res['collisions']}, deadlocks={sim_res['deadlocks']}"
        )

    print("[+] Timetable, physical rakes, SQLite DB, and 60h physics simulation PASSED!")


if __name__ == "__main__":
    main()
