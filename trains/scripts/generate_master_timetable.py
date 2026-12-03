#!/usr/bin/env python3
"""
generate_master_timetable.py
Algorithmic, graph-driven timetable and multi-day rake roster generator for
tracks/network_data/rail_network.json and any zero-shot regional slice (slices/*.json).

Produces:
- 24h integrated clockface baseline (Taktfahrplan) across all 5 regions
- Cross-midnight multi-day overnight passenger services (NightJet sleeper + Owl S-Bahn)
- Multi-day physical rake rotation cycles (cycle_days = 1 or 2)
- Daytime and nocturnal heavy freight (including GAR 8,500 t unit trains)
- Procedural episode schedule synthesizer for RL training & held-out slice generalization
"""

import argparse
import json
import math
import os
import random
import sys
from collections import defaultdict
from typing import Any, Dict, List, Optional, Sequence, Tuple

TRAINS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.dirname(TRAINS_DIR)
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from trains.sim.network_graph import RailGraph, RoutePlan

DATA_DIR = os.path.join(TRAINS_DIR, "data")
DEFAULT_NET_PATH = os.path.join(REPO_ROOT, "tracks", "network_data", "rail_network.json")
DEFAULT_RS_PATH = os.path.join(DATA_DIR, "rolling_stock_types.json")


def fmt_hhmmss(total_sec: float) -> str:
    sec = int(round(total_sec)) % 86400
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def _build_service_record(
    graph: RailGraph,
    rolling_stock: Dict[str, Dict[str, Any]],
    train_number: str,
    train_name: str,
    corridor_label: str,
    direction: str,
    consist_id: str,
    stop_stations: Sequence[str],
    dwells_sec: Sequence[float],
    dep_sec: float,
    dep_day_offset: int,
    service_days: Sequence[str],
    assigned_rake: str,
    route: RoutePlan,
    padding_sec: float = 120.0,
    extra_overnight_hold_sec: float = 0.0,
) -> Dict[str, Any]:
    """Builds a canonical timetable service record from a physically verified RoutePlan."""
    consist = rolling_stock[consist_id]
    planned_runtime = round(route.min_runtime_sec + padding_sec + extra_overnight_hold_sec, 1)
    abs_dep = dep_day_offset * 86400.0 + dep_sec
    abs_arr = abs_dep + planned_runtime
    arr_day_offset = int(abs_arr // 86400.0)
    arr_sec_of_day = abs_arr % 86400.0

    # Distribute stop arrival/departure times proportionally by cumulative edge length
    cum_len = [0.0]
    for eid in route.edge_ids:
        cum_len.append(cum_len[-1] + float(graph.edges[eid]["length_m"]))
    tot_len = max(1.0, cum_len[-1])
    total_dwell = sum(dwells_sec[1:-1]) if len(dwells_sec) > 2 else 0.0
    run_budget = max(60.0, planned_runtime - total_dwell)

    stops_out: List[Dict[str, Any]] = []
    acc_dwell = 0.0
    for k, st_id in enumerate(stop_stations):
        e_idx = route.stop_edge_indices[k]
        frac = cum_len[e_idx + 1] / tot_len if k > 0 else 0.0
        if k == 0:
            s_arr = abs_dep
            s_dep = abs_dep
            dwell = 0.0
        elif k == len(stop_stations) - 1:
            s_arr = abs_arr
            s_dep = abs_arr
            dwell = 0.0
        else:
            dwell = float(dwells_sec[k]) if k < len(dwells_sec) else 60.0
            s_arr = abs_dep + run_budget * frac + acc_dwell
            s_dep = s_arr + dwell
            acc_dwell += dwell
        stops_out.append({
            "stop_seq": k + 1,
            "station_id": st_id,
            "edge_id": route.edge_ids[e_idx],
            "route_edge_idx": e_idx,
            "arrival_time": fmt_hhmmss(s_arr),
            "arrival_day_offset": int(s_arr // 86400.0),
            "arrival_sec": round(s_arr % 86400.0, 1),
            "departure_time": fmt_hhmmss(s_dep),
            "departure_day_offset": int(s_dep // 86400.0),
            "departure_sec": round(s_dep % 86400.0, 1),
            "dwell_sec": round(dwell, 1),
        })

    is_nocturnal = (dep_sec >= 21.5 * 3600) or (dep_sec < 5.0 * 3600) or (arr_day_offset > dep_day_offset)
    return {
        "train_number": train_number,
        "train_name": train_name,
        "service_class": consist["service_class"],
        "rolling_stock_type": consist_id,
        "assigned_rake": assigned_rake,
        "corridor": corridor_label,
        "direction": direction,
        "origin_station": stop_stations[0],
        "origin_edge": route.edge_ids[0],
        "dest_station": stop_stations[-1],
        "dest_edge": route.edge_ids[-1],
        "departure_time": fmt_hhmmss(dep_sec),
        "departure_day_offset": dep_day_offset,
        "departure_sec": round(dep_sec, 1),
        "arrival_time": fmt_hhmmss(arr_sec_of_day),
        "arrival_day_offset": arr_day_offset,
        "arrival_sec": round(arr_sec_of_day, 1),
        "is_multi_day": arr_day_offset > dep_day_offset,
        "is_nocturnal": is_nocturnal,
        "service_days": list(service_days),
        "total_distance_km": round(route.total_length_m / 1000.0, 2),
        "min_runtime_sec": route.min_runtime_sec,
        "planned_runtime_sec": planned_runtime,
        "route_edges": route.edge_ids,
        "stops": stops_out,
    }


def _route_for_line(
    graph: RailGraph,
    rolling_stock: Dict[str, Dict[str, Any]],
    stops: Sequence[str],
    dwells: Sequence[float],
    consist_id: str,
    allow_yard_endpoints: bool = False,
) -> Optional[RoutePlan]:
    if not all(s in graph.stations_by_id for s in stops):
        return None
    return graph.find_route(
        stops,
        rolling_stock[consist_id],
        dwells_sec=dwells,
        allow_yard_endpoints=allow_yard_endpoints,
        prefer_thru=(rolling_stock[consist_id]["service_class"] in ("HighSpeed", "NightExpress", "Freight")),
    )


def generate_master_timetable(
    net_dict: Dict[str, Any],
    rolling_stock: Dict[str, Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Generates the curated 24h national Taktfahrplan + cross-midnight multi-day
    overnight passenger & freight services and physical rake cycles.
    """
    graph = RailGraph(net_dict)
    services: List[Dict[str, Any]] = []
    rakes_map: Dict[str, Dict[str, Any]] = {}

    def ensure_rake(rake_id: str, consist_id: str, home_depot: str, cycle_days: int = 1) -> str:
        if rake_id not in rakes_map:
            rakes_map[rake_id] = {
                "rake_id": rake_id,
                "rolling_stock_type": consist_id,
                "home_depot": home_depot,
                "cycle_days": cycle_days,
                "service_numbers": [],
            }
        return rake_id

    # Line definitions: (prefix, label, consist_id, stops_fw, dwells_fw, dep_hours_fw, dep_hours_bw, min_offset_fw, min_offset_bw, days, rakes_count, allow_yards, is_sleeper)
    line_specs = [
        # 1. International 25kV High-Speed Trunk (West <-> Capital <-> East Border)
        (
            "ICE1", "EW_Border_HS", "high_speed_intl_25kv",
            ["West_Metropolis", "Capital_Central_EW", "East_Lakes_Capital", "East_Border_Terminal"],
            [0, 150, 150, 0],
            [6, 7, 8, 9, 10, 12, 14, 16, 17, 18, 20],
            [6, 7, 8, 10, 12, 14, 16, 17, 18, 19, 21],
            0, 30, ["Daily"], 4, False, False,
        ),
        # 2. North-South High-Speed Trunk
        (
            "ICE2", "NS_Trunk_HS", "high_speed_emu_300",
            ["Northport_Hub", "Capital_Central_NS", "Donau_River_City", "South_Gateway"],
            [0, 150, 120, 0],
            [6, 7, 8, 10, 12, 14, 16, 17, 18, 20],
            [6, 7, 9, 11, 13, 15, 16, 17, 19, 21],
            15, 45, ["Daily"], 4, False, False,
        ),
        # 3. Alpine Gotthard Base Tunnel High-Speed Short EMU
        (
            "ICE3", "Gotthard_HS", "high_speed_emu_single",
            ["West_Metropolis", "Altdorf_Junction", "Gotthard_Summit", "Bayside_City"],
            [0, 120, 120, 0],
            [7, 9, 11, 13, 15, 17, 19],
            [8, 10, 12, 14, 16, 18, 20],
            20, 50, ["Daily"], 3, False, False,
        ),
        # 4. Regional Express lines across all 5 regions
        (
            "RE10", "West_Capital_RE", "regional_emu_120",
            ["Rivermouth_Port", "West_Metropolis", "Magdeburg_Ost", "Brandenburg_Hbf", "Capital_Central_EW"],
            [0, 120, 60, 60, 0],
            [5, 7, 8, 9, 11, 13, 15, 17, 18, 20],
            [6, 7, 8, 10, 12, 14, 16, 17, 19, 21],
            10, 40, ["Daily"], 3, False, False,
        ),
        (
            "RE20", "North_Capital_RE", "regional_emu_120",
            ["Northport_Hub", "Rostock_Hbf", "Bayside_City", "Schwerin_See", "Nordkreuz_Radial"],
            [0, 60, 90, 60, 0],
            [6, 8, 10, 12, 14, 16, 18, 20],
            [7, 9, 11, 13, 15, 17, 19, 21],
            25, 55, ["Daily"], 3, False, False,
        ),
        (
            "RE30", "SouthEast_RE", "regional_emu_120",
            ["East_Lakes_Capital", "Cottbus_Hbf", "Donau_River_City", "Suncoast_Metropolis", "South_Gateway"],
            [0, 60, 90, 90, 0],
            [6, 12, 18],
            [9, 15, 21],
            0, 10, ["Daily"], 3, False, False,
        ),
        # 5. Capital S-Bahn Stammstrecken & Ringbahn + Night Owl S-Bahn (non-freight nocturnal!)
        (
            "S1", "Cap_SBahn_EW", "sbahn_emu_100",
            ["CapSBahn_West_Term", "Cap_Zoo", "Capital_Central_EW", "Cap_Alex", "CapSBahn_East_Term"],
            [0, 45, 60, 45, 0],
            [5, 6, 7, 8, 9, 11, 13, 15, 16, 17, 18, 20, 22, 23],
            [5, 6, 7, 8, 9, 11, 13, 15, 16, 17, 18, 20, 22, 23],
            12, 42, ["Daily"], 3, False, False,
        ),
        (
            "S2", "Cap_SBahn_NS", "sbahn_emu_100",
            ["CapSBahn_Airport_Term", "Capital_Central_NS", "Cap_Potsdamer", "CapSBahn_South_Term"],
            [0, 60, 45, 0],
            [6, 7, 8, 10, 12, 14, 16, 17, 18, 20, 23],
            [6, 7, 8, 10, 12, 14, 16, 17, 18, 20, 23],
            18, 48, ["Daily"], 2, False, False,
        ),
        (
            "S41", "Ringbahn_CW", "sbahn_emu_100",
            ["Ringbahn_1", "Ringbahn_5", "Ringbahn_9", "Ringbahn_13", "Ringbahn_1"],
            [0, 40, 40, 40, 0],
            [6, 7, 8, 9, 12, 15, 17, 18, 21, 23],
            [],
            5, 0, ["Daily"], 2, False, False,
        ),
        (
            "S_OWL", "Cap_NightOwl_SBahn", "sbahn_emu_100",
            ["CapSBahn_West_Term", "Capital_Central_EW", "CapSBahn_East_Term"],
            [0, 60, 0],
            [0, 1, 2, 3],
            [0, 1, 2, 3],
            15, 45, ["Daily"], 1, False, False,
        ),
        # 6. Alpine Single-Track Panorama & Diesel Glacier Branches
        (
            "ALP1", "Alpine_Panorama", "regional_dmu_120",
            ["Altdorf_Junction", "Gurtnellen_Pass", "Wassen_Spiral", "Göschenen_Pass", "Andermatt_Berg", "Gotthard_Summit"],
            [0, 60, 60, 60, 60, 0],
            [7, 10, 13, 16, 19],
            [8, 11, 14, 17, 20],
            10, 10, ["Daily"], 2, False, False,
        ),
        (
            "ALP2", "Glacier_Branch", "regional_dmu_120",
            ["Altdorf_Junction", "Glacier_Peak_Term"],
            [0, 0],
            [6, 12, 21],
            [6, 12, 21],
            5, 37, ["Daily"], 1, False, False,
        ),
        (
            "RUHR1", "Ruhr_Diesel_Branch", "regional_dmu_120",
            ["West_Metropolis", "Ruhr_Essen_Mine", "Ruhr_Bochum_Mine", "Ruhr_Mining_Term"],
            [0, 45, 45, 0],
            [6, 8, 12, 16, 18],
            [7, 9, 13, 17, 19],
            15, 45, ["Mon-Fri"], 1, False, False,
        ),
        # 7. Multi-Day Overnight Passenger Sleeper Trains (NightJet - cross midnight!)
        (
            "NJ101", "NightJet_EastWest", "nightjet_sleeper",
            ["East_Border_Terminal", "East_Lakes_Capital", "Capital_Central_EW", "West_Metropolis", "Rivermouth_Port"],
            [0, 600, 900, 600, 0],
            [22],
            [22],
            15, 30, ["Daily"], 2, False, True,
        ),
        (
            "NJ201", "NightJet_NorthSouth", "nightjet_sleeper",
            ["Northport_Hub", "Capital_Central_NS", "Donau_River_City", "South_Gateway"],
            [0, 900, 600, 0],
            [22],
            [22],
            45, 45, ["Daily"], 2, False, True,
        ),
        # 8. Daytime & Cross-Midnight Heavy Freight Wave
        (
            "FR_E", "Vectron_Trunk_Freight", "electric_trunk_freight",
            ["Depot_West_Steel", "Depot_Capital", "Depot_East_Lakes"],
            [0, 600, 0],
            [11, 22],
            [13, 23],
            10, 20, ["Daily"], 2, True, True,
        ),
        (
            "FR_ALP", "Alpine_Ore_Freight", "heavy_freight_cargo",
            ["Depot_West_Steel", "Neustadt_Crossroads", "Depot_Northport"],
            [0, 300, 0],
            [10, 22],
            [14, 23],
            30, 15, ["Mon-Fri"], 2, True, True,
        ),
        (
            "FR_PORT", "Port_Intermodal_Freight", "intermodal_container_freight",
            ["Depot_Rhine_Port", "Depot_South_Delta"],
            [0, 0],
            [12, 23],
            [15, 1],
            0, 30, ["Daily"], 2, True, False,
        ),
        (
            "FR_GAR", "GAR_Heavy_Haul", "gar_heavy_ore_freight",
            ["Depot_Rhine_Port", "Depot_South_Delta"],
            [0, 0],
            [22],
            [23],
            40, 10, ["Daily"], 2, True, True,
        ),
    ]

    seq_num = 100
    for (
        prefix, label, consist_id, stops_fw, dwells_fw,
        hours_fw, hours_bw, min_fw, min_bw, days, n_rakes, allow_yards, cross_midnight_pad
    ) in line_specs:
        route_fw = _route_for_line(graph, rolling_stock, stops_fw, dwells_fw, consist_id, allow_yard_endpoints=allow_yards)
        stops_bw = list(reversed(stops_fw))
        dwells_bw = list(reversed(dwells_fw))
        route_bw = _route_for_line(graph, rolling_stock, stops_bw, dwells_bw, consist_id, allow_yard_endpoints=allow_yards) if hours_bw else None

        if route_fw is None or (hours_bw and route_bw is None):
            raise RuntimeError(f"Failed to route line {prefix} ({label}) with consist {consist_id}: {stops_fw}")

        cycle_days = 2 if cross_midnight_pad else 1
        home_depot = stops_fw[0]
        rake_ids = [ensure_rake(f"{prefix}-Rake-{i+1:02d}", consist_id, home_depot, cycle_days=cycle_days) for i in range(n_rakes)]

        for idx_h, hr in enumerate(hours_fw):
            dep_sec = hr * 3600.0 + min_fw * 60.0
            # For NightJet / cross-midnight sleepers, add realistic overnight technical cruise/hold so arrival lands at ~05:30 (+1d)
            extra_hold = max(0.0, (25200.0 - route_fw.min_runtime_sec)) if (cross_midnight_pad and rolling_stock[consist_id]["service_class"] == "NightExpress") else (
                max(0.0, (16200.0 - route_fw.min_runtime_sec)) if (cross_midnight_pad and dep_sec >= 22 * 3600) else 0.0
            )
            seq_num += 1
            tnum = f"{prefix}-{seq_num}"
            rk = rake_ids[idx_h % len(rake_ids)]
            svc = _build_service_record(
                graph, rolling_stock, tnum, f"{label} {hr:02d}:{min_fw:02d}", label, "Forward",
                consist_id, stops_fw, dwells_fw, dep_sec, 0, days, rk, route_fw,
                padding_sec=180.0, extra_overnight_hold_sec=extra_hold,
            )
            services.append(svc)
            rakes_map[rk]["service_numbers"].append(tnum)

        if route_bw is not None:
            for idx_h, hr in enumerate(hours_bw):
                dep_sec = hr * 3600.0 + min_bw * 60.0
                # Multi-day return leg for NightJet rakes starts on Day 1 (cycle_days = 2)!
                dep_day = 1 if (cycle_days == 2 and rolling_stock[consist_id]["service_class"] == "NightExpress") else 0
                extra_hold = max(0.0, (25200.0 - route_bw.min_runtime_sec)) if (cross_midnight_pad and rolling_stock[consist_id]["service_class"] == "NightExpress") else (
                    max(0.0, (16200.0 - route_bw.min_runtime_sec)) if (cross_midnight_pad and dep_sec >= 22 * 3600) else 0.0
                )
                seq_num += 1
                tnum = f"{prefix}-{seq_num}"
                rk = rake_ids[idx_h % len(rake_ids)]
                svc = _build_service_record(
                    graph, rolling_stock, tnum, f"{label} Return {hr:02d}:{min_bw:02d}", label, "Reverse",
                    consist_id, stops_bw, dwells_bw, dep_sec, dep_day, days, rk, route_bw,
                    padding_sec=180.0, extra_overnight_hold_sec=extra_hold,
                )
                services.append(svc)
                rakes_map[rk]["service_numbers"].append(tnum)

    services.sort(key=lambda s: (s["departure_day_offset"], s["departure_sec"], s["train_number"]))
    rakes = sorted(rakes_map.values(), key=lambda r: r["rake_id"])
    return services, rakes


def generate_episode_timetable(
    net_dict: Dict[str, Any],
    rolling_stock: Dict[str, Dict[str, Any]],
    seed: int = 42,
    window_start_sec: float = 25200.0,  # 07:00 default
    window_hours: float = 3.0,
    num_passenger_services: int = 16,
    num_adhoc_freight: int = 4,
) -> List[Dict[str, Any]]:
    """
    Procedural episode schedule generator that works on ANY full network or held-out
    regional slice (`slices/*.json`), sampling valid consist-compatible routes and
    injecting ad-hoc freight extras (*Bedarfsgüterzüge*) and randomized departure jitter.
    """
    rng = random.Random(seed)
    graph = RailGraph(net_dict)
    stns = list(graph.stations)
    if len(stns) < 2:
        return []

    psgr_consists = [
        cid for cid, c in rolling_stock.items()
        if c["service_class"] in ("HighSpeed", "NightExpress", "Regional", "SBahn")
    ]
    freight_consists = [
        cid for cid, c in rolling_stock.items()
        if c["service_class"] == "Freight"
    ]

    services: List[Dict[str, Any]] = []
    window_sec = window_hours * 3600.0

    def _sample_service(idx: int, pool: Sequence[str], label_prefix: str) -> Optional[Dict[str, Any]]:
        for _ in range(18):
            cid = rng.choice(pool)
            consist = rolling_stock[cid]
            allow_yards = consist["service_class"] == "Freight"
            eligible = [
                s["id"] for s in stns
                if graph.station_candidate_edges(s["id"], consist, allow_platform=True, allow_yard=allow_yards)
            ]
            if len(eligible) < 2:
                continue
            orig, dest = rng.sample(eligible, 2)
            stops = [orig, dest]
            dwells = [0.0, 0.0]
            route = graph.find_route(stops, consist, dwells_sec=dwells, allow_yard_endpoints=allow_yards)
            if route is None or route.total_length_m < 800.0:
                continue
            dep = window_start_sec + rng.uniform(0.0, max(60.0, window_sec - 1800.0))
            return _build_service_record(
                graph, rolling_stock,
                f"{label_prefix}-{seed}-{idx:03d}",
                f"Episode {label_prefix} {idx}",
                f"EP_{label_prefix}",
                "Episode",
                cid,
                stops,
                dwells,
                dep % 86400.0,
                int(dep // 86400.0),
                ["Episode"],
                f"EP-Rake-{idx:03d}",
                route,
                padding_sec=120.0,
            )
        return None

    for i in range(num_passenger_services):
        svc = _sample_service(i + 1, psgr_consists, "EPP")
        if svc is not None:
            services.append(svc)

    for j in range(num_adhoc_freight):
        svc = _sample_service(j + 1, freight_consists, "EPF")
        if svc is not None:
            services.append(svc)

    services.sort(key=lambda s: (s["departure_day_offset"], s["departure_sec"], s["train_number"]))
    return services


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate v2 custom-physics master timetable & rake roster")
    parser.add_argument("--network", type=str, default=DEFAULT_NET_PATH)
    parser.add_argument("--rolling-stock", type=str, default=DEFAULT_RS_PATH)
    parser.add_argument("--out-dir", type=str, default=DATA_DIR)
    args = parser.parse_args()

    with open(args.network, "r", encoding="utf-8") as f:
        net_dict = json.load(f)
    with open(args.rolling_stock, "r", encoding="utf-8") as f:
        rs = json.load(f)

    services, rakes = generate_master_timetable(net_dict, rs)
    os.makedirs(args.out_dir, exist_ok=True)
    tt_path = os.path.join(args.out_dir, "timetable.json")
    rk_path = os.path.join(args.out_dir, "rakes_roster.json")
    with open(tt_path, "w", encoding="utf-8") as f:
        json.dump(services, f, indent=2)
    with open(rk_path, "w", encoding="utf-8") as f:
        json.dump(rakes, f, indent=2)

    multi_day = sum(1 for s in services if s["is_multi_day"])
    nocturnal_psgr = sum(1 for s in services if s["is_nocturnal"] and s["service_class"] != "Freight")
    nocturnal_fr = sum(1 for s in services if s["is_nocturnal"] and s["service_class"] == "Freight")
    print(f"[+] Generated {len(services)} services across {len(rakes)} physical rakes")
    print(f"    - Multi-day cross-midnight runs : {multi_day}")
    print(f"    - Nocturnal passenger services  : {nocturnal_psgr}")
    print(f"    - Nocturnal freight services    : {nocturnal_fr}")
    print(f"[+] Wrote {tt_path} and {rk_path}")


if __name__ == "__main__":
    main()
