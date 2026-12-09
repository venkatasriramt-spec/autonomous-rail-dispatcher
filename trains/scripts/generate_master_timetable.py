#!/usr/bin/env python3
"""
generate_master_timetable.py
Algorithmic, graph-driven timetable and multi-day rake roster generator for
tracks/network_data/rail_network.json and any zero-shot regional slice (slices/*.json).

Produces:
- 24h integrated clockface baseline (Taktfahrplan) across all 5 regions
- Cross-midnight multi-day overnight passenger services (NightJet sleeper + Owl S-Bahn)
- Multi-day physical rake rotation cycles (cycle_days = 1 or 2)
- Daytime and nocturnal heavy freight (including GAR 4,400 t unit trains)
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
from trains.sim.physics import compute_minimum_runtime_sec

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
    service_type: str = "revenue",
) -> Dict[str, Any]:
    """Builds a canonical timetable service record from a physically verified RoutePlan."""
    consist = rolling_stock[consist_id]
    planned_runtime = round(route.min_runtime_sec + padding_sec + extra_overnight_hold_sec, 1)
    abs_dep = dep_day_offset * 86400.0 + dep_sec
    abs_arr = abs_dep + planned_runtime
    arr_day_offset = int(abs_arr // 86400.0)
    arr_sec_of_day = abs_arr % 86400.0

    # Integrate stop arrival/departure times from per-leg physics runtimes (not raw distance ratios)
    n_stops = len(stop_stations)
    total_dwell = sum(float(d) for d in dwells_sec[1:-1]) if len(dwells_sec) > 2 else 0.0
    run_budget = max(60.0, planned_runtime - total_dwell)

    leg_phys_sec: List[float] = []
    if n_stops > 2:
        tr_speeds_all = [
            float(graph.transition_map[(route.edge_ids[i], route.edge_ids[i + 1])]["max_speed_mps"])
            if (route.edge_ids[i], route.edge_ids[i + 1]) in graph.transition_map
            else float(graph.edges[route.edge_ids[i + 1]]["max_speed_mps"])
            for i in range(len(route.edge_ids) - 1)
        ]
        for k in range(n_stops - 1):
            i0 = route.stop_edge_indices[k]
            i1 = route.stop_edge_indices[k + 1]
            if i1 <= i0:
                leg_phys_sec.append(1.0)
            else:
                sub_edges = [graph.edges[eid] for eid in route.edge_ids[i0 : i1 + 1]]
                sub_tr = tr_speeds_all[i0:i1]
                leg_t = compute_minimum_runtime_sec(
                    sub_edges,
                    consist,
                    transition_speeds=sub_tr,
                    stop_edge_indices={0, len(sub_edges) - 1},
                )
                leg_phys_sec.append(max(10.0, leg_t))
    tot_phys = sum(leg_phys_sec) if leg_phys_sec else 1.0

    stops_out: List[Dict[str, Any]] = []
    acc_run = 0.0
    acc_dwell = 0.0
    for k, st_id in enumerate(stop_stations):
        e_idx = route.stop_edge_indices[k]
        if k == 0:
            s_arr = abs_dep
            s_dep = abs_dep
            dwell = 0.0
        elif k == n_stops - 1:
            s_arr = abs_arr
            s_dep = abs_arr
            dwell = 0.0
        else:
            acc_run += run_budget * (leg_phys_sec[k - 1] / tot_phys)
            dwell = float(dwells_sec[k]) if k < len(dwells_sec) else 60.0
            s_arr = abs_dep + acc_run + acc_dwell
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
        "service_type": service_type,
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
    start_edge_override: Optional[Sequence[str]] = None,
    goal_edge_override: Optional[Sequence[str]] = None,
    allow_pocket_endpoints: bool = False,
    edge_penalties: Optional[Dict[str, float]] = None,
    max_leg_cost: Optional[float] = None,
    extra_reversal_stations: Optional[set[str]] = None,
    prefer_thru_override: Optional[bool] = None,
    allow_shunt_reversals: bool = False,
) -> Optional[RoutePlan]:
    if not all(s in graph.stations_by_id for s in stops):
        return None
    prefer_thru = (
        prefer_thru_override
        if prefer_thru_override is not None
        else (rolling_stock[consist_id]["service_class"] in ("HighSpeed", "NightExpress", "Freight"))
    )
    return graph.find_route(
        stops,
        rolling_stock[consist_id],
        dwells_sec=dwells,
        allow_yard_endpoints=allow_yard_endpoints,
        prefer_thru=prefer_thru,
        start_edge_override=start_edge_override,
        goal_edge_override=goal_edge_override,
        allow_pocket_endpoints=allow_pocket_endpoints,
        edge_penalties=edge_penalties,
        max_leg_cost=max_leg_cost,
        extra_reversal_stations=extra_reversal_stations,
        allow_shunt_reversals=allow_shunt_reversals,
    )


def _edge_resource_id(graph: RailGraph, eid: str) -> str:
    bid = graph.block_of_edge.get(eid)
    if bid and bid in graph.blocks_by_id:
        return str(graph.blocks_by_id[bid].get("resource_id") or bid)
    rev = graph.edges[eid].get("reverse_edge_id") or eid
    return min(eid, rev)


def _same_physical_edge_pair(graph: RailGraph, eid: str) -> List[str]:
    rev = graph.edges[eid].get("reverse_edge_id")
    if rev and rev in graph.edges and rev != eid:
        return [eid, rev]
    return [eid]


def _canon_yard_edges(graph: RailGraph, stn_id: str, consist: Dict[str, Any]) -> List[str]:
    """Returns one canonical edge per compatible physical yard track at `stn_id`."""
    seen_res: set[str] = set()
    out: List[str] = []
    for eid in graph.station_candidate_edges(stn_id, consist, allow_platform=False, allow_yard=True):
        rid = _edge_resource_id(graph, eid)
        if rid not in seen_res:
            seen_res.add(rid)
            out.append(eid)
    return out


def _canon_pocket_edges(
    graph: RailGraph,
    stn_id: str,
    consist: Dict[str, Any],
    include_yards: bool = True,
) -> List[str]:
    """Returns one canonical edge per compatible physical pocket (and optionally yard) siding at `stn_id`."""
    seen_res: set[str] = set()
    out: List[str] = []
    for eid in graph.station_candidate_edges(stn_id, consist, allow_platform=False, allow_yard=include_yards, allow_pocket=True):
        rid = _edge_resource_id(graph, eid)
        if rid not in seen_res:
            seen_res.add(rid)
            out.append(eid)
    return out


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

    # Line definitions: (prefix, label, consist_id, stops_fw, dwells_fw, dep_hours_fw, dep_hours_bw, min_offset_fw, min_offset_bw, days, allow_yards)
    line_specs = [
        # 1. International & Border 25kV High-Speed Trunk (West <-> Capital <-> East Border)
        (
            "ICE1", "EW_Border_HS", "high_speed_intl_25kv",
            ["West_Metropolis", "Capital_Central_EW", "East_Lakes_Capital", "East_Border_Terminal"],
            [0, 150, 150, 0],
            [5, 6, 7, 8, 9, 10, 11, 13, 15, 16, 17, 18, 19, 20, 22],
            [6, 7, 8, 9, 10, 12, 14, 15, 16, 17, 18, 19, 20, 21, 22],
            0, 30, ["Daily"], False,
        ),
        (
            "IC_25K", "Border_Customs_Express", "high_speed_intl_25kv",
            ["East_Lakes_Capital", "Border_Customs_Pass", "East_Border_Terminal"],
            [0, 180, 0],
            [7, 11, 15, 19, 21],
            [8, 12, 16, 20, 22],
            15, 45, ["Daily"], False,
        ),
        # 2. North-South High-Speed Trunk
        (
            "ICE2", "NS_Trunk_HS", "high_speed_emu_300",
            ["Northport_Hub", "Capital_Central_NS", "Wittenberg_Elbe", "South_Gateway"],
            [0, 150, 90, 0],
            [6, 7, 8, 9, 10, 12, 14, 15, 16, 17, 18, 19, 20, 22],
            [6, 7, 8, 9, 11, 13, 15, 16, 17, 18, 19, 20, 21, 22],
            15, 45, ["Daily"], False,
        ),
        # 3. Alpine Gotthard Base Tunnel High-Speed Short EMU
        (
            "ICE3", "Gotthard_HS", "high_speed_emu_single",
            ["West_Metropolis", "Altdorf_Junction", "Gotthard_Summit", "Bayside_City"],
            [0, 120, 120, 0],
            [6, 7, 9, 11, 13, 15, 17, 18, 19, 21],
            [7, 8, 10, 12, 14, 16, 17, 18, 20, 22],
            20, 50, ["Daily"], False,
        ),
        # 4. Regional Express & InterRegio Stopping Corridors (All 5 Regions)
        (
            "RE10", "West_Capital_RE", "regional_emu_120",
            ["Rivermouth_Port", "West_Metropolis", "Magdeburg_Ost", "Brandenburg_Hbf", "Capital_Central_EW"],
            [0, 120, 60, 60, 0],
            [5, 7, 8, 9, 11, 13, 15, 17, 18, 20],
            [6, 7, 8, 10, 12, 14, 16, 17, 19, 21],
            10, 40, ["Daily"], False,
        ),
        (
            "IC_W", "West_AllStops_IR", "regional_emu_120",
            ["Rivermouth_Port", "Venlo_Rhein", "Oberhausen_West", "West_Metropolis", "Helmstedt_West", "Magdeburg_Ost", "Genthin_West", "Brandenburg_Hbf", "Capital_Central_EW"],
            [0, 45, 45, 120, 45, 60, 45, 60, 0],
            [6, 8, 10, 12, 14, 16, 18, 20],
            [7, 9, 11, 13, 15, 17, 19, 21],
            25, 55, ["Daily"], False,
        ),
        (
            "RE12", "East_Lakes_Regional", "regional_emu_120",
            ["Capital_Central_EW", "Ostkreuz_Radial", "Erkner_Spree", "Fürstenwalde_Spree", "Frankfurt_Oder", "Küstrin_See", "East_Lakes_Capital"],
            [0, 60, 45, 45, 60, 45, 0],
            [5, 7, 9, 11, 13, 15, 17, 19, 21],
            [6, 8, 10, 12, 14, 16, 18, 20, 22],
            5, 35, ["Daily"], False,
        ),
        (
            "RE20", "North_Capital_RE", "regional_emu_120",
            ["Northport_Hub", "Rostock_Hbf", "Bayside_City", "Schwerin_See", "Nordkreuz_Radial"],
            [0, 60, 90, 60, 0],
            [6, 8, 10, 12, 14, 16, 18, 20],
            [7, 9, 11, 13, 15, 17, 19, 21],
            25, 55, ["Daily"], False,
        ),
        (
            "RE21", "Kremmen_Diagonal_RE", "regional_emu_120",
            ["Nordkreuz_Radial", "Neuruppin_See", "Wittstock_Heide", "Parchim_Nord", "Bayside_City"],
            [0, 45, 45, 45, 0],
            [6, 9, 12, 15, 18, 20],
            [7, 10, 13, 16, 19, 21],
            10, 40, ["Daily"], False,
        ),
        (
            "RE22", "North_Coast_Cross_RE", "regional_emu_120",
            ["Rivermouth_Port", "Lüneburg_Heide", "Schwerin_See", "Bayside_City", "Wismar_Hafen", "Rostock_Hbf", "Stralsund_Ost", "Greifswald_See", "East_Lakes_Capital"],
            [0, 45, 60, 90, 45, 60, 45, 45, 0],
            [7, 13, 17],
            [8, 14, 18],
            30, 0, ["Daily"], False,
        ),
        (
            "RE23", "Uckermark_Ost_RE", "regional_emu_120",
            ["Ostkreuz_Radial", "Bernau_Nord", "Eberswalde_Hbf", "Angermünde_Ost", "Neustadt_Crossroads"],
            [0, 45, 45, 45, 0],
            [6, 8, 10, 13, 16, 18, 20],
            [7, 9, 11, 14, 17, 19, 21],
            20, 50, ["Daily"], False,
        ),
        (
            "RE25", "North_Mainline_RB", "regional_emu_120",
            ["Nordkreuz_Radial", "Oranienburg_Hbf", "Neustrelitz_Hbf", "Waren_Müritz", "Güstrow_Nord", "Northport_Hub"],
            [0, 45, 60, 45, 45, 0],
            [6, 8, 10, 12, 14, 16, 18, 20],
            [7, 9, 11, 13, 15, 17, 19, 21],
            15, 45, ["Daily"], False,
        ),
        (
            "RE30", "SouthEast_RE", "regional_emu_120",
            ["East_Lakes_Capital", "Cottbus_Hbf", "Donau_River_City", "Suncoast_Metropolis", "South_Gateway"],
            [0, 60, 90, 90, 0],
            [6, 12, 18],
            [9, 15, 21],
            0, 10, ["Daily"], False,
        ),
        (
            "RE31", "South_Maritime_Coast_RE", "regional_emu_120",
            ["South_Gateway", "Delta_Port_West", "Riviera_Bay", "Suncoast_Metropolis"],
            [0, 60, 60, 0],
            [6, 10, 14, 18],
            [8, 12, 16, 20],
            35, 5, ["Daily"], False,
        ),
        (
            "RE32", "Donau_Spreewald_RE", "regional_emu_120",
            ["Capital_Central_NS", "Lübbenau_Spreewald", "Cottbus_Hbf", "Donau_River_City", "Passau_Sued", "Regensburg_Coast", "Suncoast_Metropolis"],
            [0, 45, 60, 90, 45, 45, 0],
            [6, 8, 10, 12, 14, 16, 18, 20],
            [7, 9, 11, 13, 15, 17, 19, 21],
            20, 50, ["Daily"], False,
        ),
        (
            "RE35", "South_Mainline_RB", "regional_emu_120",
            ["Capital_Central_NS", "Südkreuz_Radial", "Ludwigsfelde_Süd", "Jüterbog_Hbf", "Wittenberg_Elbe", "Dessau_Delta", "South_Gateway"],
            [0, 60, 45, 45, 60, 45, 0],
            [5, 7, 9, 11, 13, 15, 17, 19, 21],
            [6, 8, 10, 12, 14, 16, 18, 20, 22],
            10, 40, ["Daily"], False,
        ),
        (
            "RE40", "West_Foothill_RE", "regional_emu_120",
            ["Rivermouth_Port", "Karlsruhe_West", "Offenburg_Tal", "Freiburg_Rhein"],
            [0, 45, 45, 0],
            [6, 8, 10, 12, 14, 16, 18, 20],
            [7, 9, 11, 13, 15, 17, 19, 21],
            5, 35, ["Daily"], False,
        ),
        (
            "RE41", "Alpine_Lakes_RE", "regional_emu_120",
            ["Capital_Central_EW", "Westkreuz_Radial", "Falkensee_Nord", "Nauen_Havelland", "Zug_See", "Schwyz_Tal", "Flüelen_See", "Altdorf_Junction"],
            [0, 60, 45, 45, 45, 45, 60, 0],
            [6, 8, 10, 12, 14, 16, 18, 20],
            [7, 9, 11, 13, 15, 17, 19, 21],
            15, 45, ["Daily"], False,
        ),
        # 5. Capital & Regional S-Bahn Networks (Full All-Stop Commuter + Ringbahn CW/CCW + Night Owls)
        (
            "S1", "Cap_SBahn_EW", "sbahn_emu_100",
            ["CapSBahn_West_Term", "CapS_W3", "CapS_W2", "CapS_W1", "Westkreuz_Radial", "Cap_Charlottenburg", "Cap_Zoo", "Capital_Central_EW", "Cap_Alex", "Cap_Warschauer", "Ostkreuz_Radial", "CapS_E1", "CapS_E2", "CapS_E3", "CapSBahn_East_Term"],
            [0, 30, 30, 30, 45, 30, 45, 60, 45, 30, 45, 30, 30, 30, 0],
            [5, 6, 7, 8, 9, 10, 12, 14, 16, 17, 18, 19, 21, 23],
            [5, 6, 7, 8, 9, 10, 12, 14, 16, 17, 18, 19, 21, 23],
            12, 42, ["Daily"], False,
        ),
        (
            "S2", "Cap_SBahn_NS", "sbahn_emu_100",
            ["CapSBahn_Airport_Term", "CapS_N2", "CapS_N1", "Nordkreuz_Radial", "Cap_Gesundbrunnen", "Cap_Friedrich", "Capital_Central_NS", "Cap_Potsdamer", "Cap_Yorck", "Südkreuz_Radial", "CapS_S1", "CapS_S2", "CapS_S3", "CapSBahn_South_Term"],
            [0, 30, 30, 45, 30, 30, 60, 45, 30, 45, 30, 30, 30, 0],
            [6, 7, 8, 9, 11, 13, 15, 16, 17, 18, 20, 22, 23],
            [6, 7, 8, 9, 11, 13, 15, 16, 17, 18, 20, 22, 23],
            18, 48, ["Daily"], False,
        ),
        (
            "S41", "Ringbahn_CW", "sbahn_emu_100",
            [f"Ringbahn_{i}" for i in range(1, 17)] + ["Ringbahn_1"],
            [0] + [25] * 15 + [0],
            [5, 6, 7, 8, 9, 11, 13, 15, 16, 17, 18, 20, 22, 23],
            [],
            5, 0, ["Daily"], False,
        ),
        (
            "S42", "Ringbahn_CCW", "sbahn_emu_100",
            ["Ringbahn_1"] + [f"Ringbahn_{i}" for i in range(16, 0, -1)],
            [0] + [25] * 15 + [0],
            [5, 6, 7, 8, 9, 11, 13, 15, 16, 17, 18, 20, 22, 23],
            [],
            35, 0, ["Daily"], False,
        ),
        (
            "S_OWL", "Cap_NightOwl_EW", "sbahn_emu_100",
            ["CapSBahn_West_Term", "Westkreuz_Radial", "Capital_Central_EW", "Ostkreuz_Radial", "CapSBahn_East_Term"],
            [0, 45, 60, 45, 0],
            [0, 1, 2, 3],
            [0, 1, 2, 3],
            15, 45, ["Daily"], False,
        ),
        (
            "S_OWL_NS", "Cap_NightOwl_NS", "sbahn_emu_100",
            ["CapSBahn_Airport_Term", "Nordkreuz_Radial", "Capital_Central_NS", "Südkreuz_Radial", "CapSBahn_South_Term"],
            [0, 45, 60, 45, 0],
            [0, 1, 2, 3],
            [0, 1, 2, 3],
            25, 55, ["Daily"], False,
        ),
        (
            "S_BALTIC", "North_Baltic_SBahn", "sbahn_emu_100",
            ["Güstrow_Nord", "NorthS_Hafen", "NorthS_Ostseebad", "NorthS_Warnemünde_Term"],
            [0, 30, 30, 0],
            [6, 8, 10, 12, 14, 16, 18, 20, 22],
            [6, 8, 10, 12, 14, 16, 18, 20, 22],
            0, 30, ["Daily"], False,
        ),
        (
            "S_WEST", "West_Krefeld_SBahn", "sbahn_emu_100",
            ["West_Metropolis", "WestS_Mülheim", "WestS_Moers", "WestS_Krefeld_Term"],
            [0, 30, 30, 0],
            [6, 7, 8, 10, 12, 14, 16, 17, 18, 20, 22],
            [6, 7, 8, 10, 12, 14, 16, 17, 18, 20, 22],
            10, 40, ["Daily"], False,
        ),
        (
            "S_LAKES", "EastLakes_Shore_SBahn", "sbahn_emu_100",
            ["Frankfurt_Oder", "LakesS_TechPark", "LakesS_Marina", "LakesS_Crystal_Term"],
            [0, 30, 30, 0],
            [6, 8, 10, 12, 14, 16, 18, 20, 22],
            [7, 9, 11, 13, 15, 17, 19, 21, 23],
            5, 5, ["Daily"], False,
        ),
        (
            "S_SUN", "Suncoast_Beaches_SBahn", "sbahn_emu_100",
            ["Regensburg_Coast", "SunS_Strand", "SunS_Dunes", "SunS_Beaches_Term"],
            [0, 30, 30, 0],
            [6, 8, 10, 12, 14, 16, 18, 20, 22],
            [6, 8, 10, 12, 14, 16, 18, 20, 22],
            15, 45, ["Daily"], False,
        ),
        # 6. Alpine Single-Track Panorama & Diesel Branches (conflict-free non-overlapping slots)
        (
            "ALP1", "Alpine_Panorama", "regional_dmu_120",
            ["Altdorf_Junction", "Gurtnellen_Pass", "Wassen_Spiral", "Göschenen_Pass", "Andermatt_Berg", "Gotthard_Summit"],
            [0, 60, 60, 60, 60, 0],
            [7, 10, 13, 16, 19],
            [8, 11, 14, 17, 20],
            10, 10, ["Daily"], False,
        ),
        (
            "ALP2", "Glacier_Branch", "regional_dmu_120",
            ["Altdorf_Junction", "Glacier_Peak_Term"],
            [0, 0],
            [6, 12, 21],
            [6, 12, 21],
            5, 37, ["Daily"], False,
        ),
        (
            "RB_SILVER", "SilverMine_Gorge_Diesel", "regional_dmu_120",
            ["Altdorf_Junction", "Uri_Gorge", "SilverMine_Gorge_Term"],
            [0, 45, 0],
            [8, 11, 14, 17, 20],
            [8, 11, 14, 17, 20],
            5, 35, ["Daily"], False,
        ),
        (
            "RB_FJORD", "North_Fjord_Diesel", "regional_dmu_120",
            ["Rostock_Hbf", "Fjord_Village", "NorthFjord_Term"],
            [0, 45, 0],
            [6, 9, 12, 15, 18, 21],
            [6, 9, 12, 15, 18, 21],
            0, 40, ["Daily"], False,
        ),
        (
            "RB_RIVIERA", "Riviera_Cape_Diesel", "regional_dmu_120",
            ["Suncoast_Metropolis", "Cape_Promenade", "Suncoast_Riviera_Term"],
            [0, 45, 0],
            [6, 8, 10, 12, 14, 16, 18, 20],
            [6, 8, 10, 12, 14, 16, 18, 20],
            5, 35, ["Daily"], False,
        ),
        (
            "RUHR1", "Ruhr_Diesel_Branch", "regional_dmu_120",
            ["West_Metropolis", "Ruhr_Essen_Mine", "Ruhr_Bochum_Mine", "Ruhr_Mining_Term"],
            [0, 45, 45, 0],
            [6, 8, 12, 16, 18],
            [7, 9, 13, 17, 19],
            15, 45, ["Mon-Fri"], False,
        ),
        # 7. Multi-Day Overnight Passenger Sleeper Trains (NightJet - 2-day closed cycles!)
        (
            "NJ101", "NightJet_EastWest", "nightjet_sleeper",
            ["East_Border_Terminal", "East_Lakes_Capital", "Capital_Central_EW", "West_Metropolis", "Rivermouth_Port"],
            [0, 3600, 9000, 3600, 0],
            [22],
            [22],
            15, 30, ["Daily"], False,
        ),
        (
            "NJ201", "NightJet_NorthSouth", "nightjet_sleeper",
            ["Northport_Hub", "Capital_Central_NS", "Donau_River_City", "Suncoast_Metropolis", "South_Gateway"],
            [0, 5400, 3600, 3600, 0],
            [22],
            [22],
            45, 45, ["Daily"], False,
        ),
        # 8. Daytime & Nocturnal Trunk, GAR Heavy Haul & Local Feeder Freight Waves
        (
            "FR_E", "Vectron_Trunk_Freight", "electric_trunk_freight",
            ["Depot_West_Steel", "Depot_Capital", "Depot_East_Lakes"],
            [0, 600, 0],
            [11, 20],
            [14, 23],
            10, 40, ["Daily"], True,
        ),
        (
            "FR_ALP", "Alpine_Ore_Freight", "heavy_freight_cargo",
            ["Depot_West_Steel", "Neustadt_Crossroads", "Depot_Northport"],
            [0, 600, 0],
            [10, 21],
            [15, 23],
            15, 30, ["Mon-Fri"], True,
        ),
        (
            "FR_PORT", "Port_Intermodal_Freight", "intermodal_container_freight",
            ["Depot_Rhine_Port", "Depot_South_Delta"],
            [0, 0],
            [12, 23],
            [15, 23],
            0, 30, ["Daily"], True,
        ),
        (
            "FR_GAR", "GAR_Heavy_Haul", "gar_heavy_ore_freight",
            ["Depot_Rhine_Port", "Depot_South_Delta"],
            [0, 0],
            [22],
            [22],
            40, 55, ["Daily"], True,
        ),
        (
            "FR_PORT_LOOP", "Rhine_Port_Refinery_Diesel", "heavy_freight_cargo",
            ["Depot_Rhine_Port", "Port_Oil_Refinery", "Port_Chem_Dock", "Depot_Rhine_Port"],
            [0, 600, 600, 0],
            [7, 13, 19],
            [],
            20, 0, ["Daily"], True,
        ),
        (
            "FR_ALP_ORE", "Alpine_Ore_Feeder", "local_pickup_freight",
            ["Rivermouth_Port", "Karlsruhe_West", "Offenburg_Tal", "Freiburg_Rhein", "Depot_Alpine_Ore"],
            [0, 300, 300, 300, 0],
            [5, 13, 21],
            [7, 15, 23],
            15, 15, ["Daily"], True,
        ),
        (
            "FR_GAR_MID", "GAR_Midland_Feeder", "local_pickup_freight",
            ["Depot_West_Steel", "Tangermünde_Elbe", "Stendal_Freight", "Kyritz_Freight", "Gransee_Freight", "Pasewalk_Freight", "Schwedt_Hafen", "Depot_East_Lakes"],
            [0, 240, 240, 240, 240, 240, 240, 0],
            [5, 16],
            [11, 22],
            0, 0, ["Daily"], True,
        ),
        (
            "FR_GAR_SW", "GAR_SouthWest_Plains_Feeder", "local_pickup_freight",
            ["Depot_Rhine_Port", "Paderborn_Plains", "Kassel_Freight", "Erfurt_Plains", "Depot_South_Delta"],
            [0, 240, 240, 240, 0],
            [6, 17],
            [11, 22],
            15, 15, ["Daily"], True,
        ),
        (
            "FR_GAR_SE", "GAR_SouthEast_Plains_Feeder", "local_pickup_freight",
            ["Depot_South_Delta", "Gera_Freight", "Zwickau_Plains", "Suncoast_Metropolis"],
            [0, 240, 240, 0],
            [7, 15],
            [11, 20],
            30, 30, ["Daily"], True,
        ),
        (
            "FR_EAST_EISEN", "East_Eisenhuetten_Freight", "local_pickup_freight",
            ["Depot_East_Lakes", "Eisenhüttenstadt", "Donau_River_City"],
            [0, 300, 0],
            [8, 17],
            [12, 22],
            0, 0, ["Daily"], True,
        ),
    ]

    # Time-indexed physical track occupancy registry: resource_id -> [(start_s, end_s, owner)]
    track_bookings: Dict[str, List[Tuple[float, float, str]]] = defaultdict(list)
    # Physical tracks currently occupied by an idle rake between legs: resource_id -> rake_id
    parked_on_res: Dict[str, str] = {}

    def is_res_free(res_id: str, start_s: float, end_s: float, ignore_owner: Optional[str] = None) -> bool:
        parked_owner = parked_on_res.get(res_id)
        if parked_owner is not None and parked_owner != ignore_owner:
            return False
        for a, b, owner in track_bookings.get(res_id, ()):
            if ignore_owner and owner == ignore_owner:
                continue
            if min(end_s, b) - max(start_s, a) > 0.0:
                return False
        return True

    def book_res(res_id: str, start_s: float, end_s: float, owner: str) -> None:
        track_bookings[res_id].append((start_s, end_s, owner))

    def book_route_yard_transits(route: RoutePlan, t_start: float, t_end: float, owner: str) -> None:
        total_m = max(1.0, float(route.total_length_m))
        dur_s = max(1.0, t_end - t_start)
        cum_m = 0.0
        n_edges = len(route.edge_ids)
        for idx_e, eid in enumerate(route.edge_ids):
            eo = graph.edges[eid]
            seg_m = float(eo["length_m"])
            st_id = eo.get("station_id") or ""
            if 0 < idx_e < n_edges - 1 and eo.get("role") == "yard" and not st_id.startswith("Depot_"):
                t_mid = t_start + dur_s * ((cum_m + 0.5 * seg_m) / total_m)
                book_res(_edge_resource_id(graph, eid), max(0.0, t_mid - 300.0), t_mid + 300.0, owner)
            cum_m += seg_m

    def build_stop_penalties(
        stop_windows: Sequence[Tuple[str, float, float]],
        consist: Dict[str, Any],
        allow_yards: bool,
        ignore_owner: Optional[str] = None,
    ) -> Dict[str, float]:
        penalties: Dict[str, float] = {}
        is_freight = consist.get("service_class") == "Freight"
        for st_id, w0, w1 in stop_windows:
            has_yard = allow_yards and bool(_canon_yard_edges(graph, st_id, consist))
            for eid in graph.station_candidate_edges(st_id, consist, allow_platform=True, allow_yard=allow_yards):
                rid = _edge_resource_id(graph, eid)
                pen = 0.0
                if is_freight and has_yard and graph.edges[eid].get("role") == "platform":
                    pen += 5000.0
                if not is_res_free(rid, w0 - 90.0, w1 + 90.0, ignore_owner=ignore_owner):
                    pen += 8000.0
                if pen > 0.0:
                    penalties[eid] = pen
                    rev = graph.edges[eid].get("reverse_edge_id")
                    if rev:
                        penalties[rev] = pen
        return penalties

    # 1. Pre-route baseline corridors & sort ALL trips globally by (dep_abs, priority, prefix)
    #    so NightJet / long-dwell bookings happen before later trains, letting Dijkstra pick free platforms!
    all_candidate_trips: List[Tuple[float, int, str, str, str, str, Sequence[str], Sequence[float], RoutePlan, int, int, int, Sequence[str], bool]] = []
    for (
        prefix, label, consist_id, stops_fw, dwells_fw,
        hours_fw, hours_bw, min_fw, min_bw, days, allow_yards
    ) in line_specs:
        route_fw = _route_for_line(graph, rolling_stock, stops_fw, dwells_fw, consist_id, allow_yard_endpoints=allow_yards)
        stops_bw = list(reversed(stops_fw))
        dwells_bw = list(reversed(dwells_fw))
        route_bw = _route_for_line(graph, rolling_stock, stops_bw, dwells_bw, consist_id, allow_yard_endpoints=allow_yards) if hours_bw else None

        if route_fw is None or (hours_bw and route_bw is None):
            raise RuntimeError(f"Failed to route line {prefix} ({label}) with consist {consist_id}: {stops_fw}")

        consist = rolling_stock[consist_id]
        prio = int(consist.get("priority", 3))
        is_night_express = consist["service_class"] == "NightExpress"
        day_offsets = [0, 1] if is_night_express else [0]
        for dep_day in day_offsets:
            for hr in hours_fw:
                all_candidate_trips.append((
                    dep_day * 86400.0 + hr * 3600.0 + min_fw * 60.0,
                    prio, prefix, label, "Forward", consist_id,
                    stops_fw, dwells_fw, route_fw, dep_day, hr, min_fw, days, allow_yards,
                ))
            if route_bw is not None:
                for hr in hours_bw:
                    all_candidate_trips.append((
                        dep_day * 86400.0 + hr * 3600.0 + min_bw * 60.0,
                        prio, prefix, label, "Reverse", consist_id,
                        stops_bw, dwells_bw, route_bw, dep_day, hr, min_bw, days, allow_yards,
                    ))

    all_candidate_trips.sort(key=lambda t: (t[0], t[1], t[2], t[4]))

    # 2. Chronological rake assignment + conflict-aware platform selection
    rakes_by_line: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    all_rakes_states: List[Dict[str, Any]] = []
    seq_num = 100
    padding_sec = 180.0

    for (
        dep_abs, _prio, prefix, label, direction, consist_id,
        stops, dwells, base_route, dep_day, hr, m_off, days, allow_yards
    ) in all_candidate_trips:
        consist = rolling_stock[consist_id]
        min_turnaround = float(consist.get("min_turnaround_sec", 600))
        pre_prep = float(consist.get("pre_departure_prep_sec", 120.0))
        post_clear = float(consist.get("post_arrival_clear_sec", 120.0))
        dep_sec = hr * 3600.0 + m_off * 60.0
        orig = stops[0]
        dest = stops[-1]

        line_rakes = rakes_by_line[prefix]
        # Estimate stop time windows from base_route, then re-route around busy platforms
        approx_svc = _build_service_record(
            graph, rolling_stock, "TMP", "TMP", label, direction,
            consist_id, stops, dwells, dep_sec, dep_day, days, prefix, base_route,
            padding_sec=padding_sec,
        )
        stop_windows = [
            (
                st["station_id"],
                st["arrival_day_offset"] * 86400.0 + st["arrival_sec"],
                st["departure_day_offset"] * 86400.0 + st["departure_sec"],
            )
            for st in approx_svc["stops"]
        ]

        def _plan_on_rake(cand_rk: Optional[Dict[str, Any]]) -> Optional[Tuple[RoutePlan, Optional[str], Optional[RoutePlan], Optional[RoutePlan], Optional[RoutePlan]]]:
            rk_tag = cand_rk["rake_id"] if cand_rk else "__NEW__"
            penalties = build_stop_penalties(stop_windows, consist, allow_yards, ignore_owner=rk_tag)
            if cand_rk is None or not cand_rk["legs"]:
                if not penalties:
                    return base_route, None, None, None, None
                r_plan = _route_for_line(
                    graph, rolling_stock, stops, dwells, consist_id,
                    allow_yard_endpoints=allow_yards,
                    edge_penalties=penalties,
                ) or base_route
                return r_plan, None, None, None, None

            prev_leg = cand_rk["legs"][-1]
            prev_arr_abs = prev_leg["arr_abs"]
            prev_dest_edge = prev_leg["route"].edge_ids[-1]
            prev_rid = _edge_resource_id(graph, prev_dest_edge)
            gap = dep_abs - prev_arr_abs

            # Option A: Dedicated pocket layover shunt if gap is large (keeps yard tracks clear for overnight stabling)
            if (
                gap >= min_turnaround + 900.0
                and consist.get("service_class") != "Freight"
                and graph.stations_by_id[orig].get("tier") != "freight_yard"
            ):
                pocket_cands = _canon_pocket_edges(graph, orig, consist, include_yards=False)
                if pocket_cands:
                    r_alt = base_route if not penalties else _route_for_line(
                        graph, rolling_stock, stops, dwells, consist_id,
                        allow_yard_endpoints=allow_yards,
                        edge_penalties=penalties,
                    )
                    if r_alt is not None:
                        cur_orig_e = r_alt.edge_ids[0]
                        cur_orig_rid = _edge_resource_id(graph, cur_orig_e)
                        for pe in pocket_cands:
                            p_rid = _edge_resource_id(graph, pe)
                            if p_rid in (prev_rid, cur_orig_rid):
                                continue
                            if not is_res_free(p_rid, prev_arr_abs + post_clear + 30.0, dep_abs - pre_prep - 30.0, ignore_owner=rk_tag):
                                continue
                            s1_r = _route_for_line(
                                graph, rolling_stock, [orig, orig], [0.0, 0.0], consist_id,
                                allow_yard_endpoints=True, allow_pocket_endpoints=True,
                                start_edge_override=_same_physical_edge_pair(graph, prev_dest_edge),
                                goal_edge_override=_same_physical_edge_pair(graph, pe),
                                max_leg_cost=1200.0,
                                allow_shunt_reversals=True,
                            )
                            s2_r = _route_for_line(
                                graph, rolling_stock, [orig, orig], [0.0, 0.0], consist_id,
                                allow_yard_endpoints=True, allow_pocket_endpoints=True,
                                start_edge_override=_same_physical_edge_pair(graph, pe),
                                goal_edge_override=_same_physical_edge_pair(graph, cur_orig_e),
                                max_leg_cost=1200.0,
                                allow_shunt_reversals=True,
                            ) if (s1_r is not None and len(s1_r.edge_ids) >= 2) else None
                            if (
                                s1_r is not None and s2_r is not None
                                and len(s1_r.edge_ids) >= 2 and len(s2_r.edge_ids) >= 2
                                and s1_r.total_length_m <= 3000.0 and s2_r.total_length_m <= 3000.0
                            ):
                                s1_dep = prev_arr_abs + post_clear + 30.0
                                s1_rt = round(s1_r.min_runtime_sec + 60.0, 1)
                                s2_rt = round(s2_r.min_runtime_sec + 60.0, 1)
                                s2_dep = dep_abs - pre_prep - s2_rt - 30.0
                                if s1_dep + s1_rt + 120.0 <= s2_dep:
                                    return r_alt, pe, s1_r, s2_r, None

            # Option B: Stay on the exact arrival track (prevent multi-hour platform hogs at megacity hubs)
            prev_role = graph.edges[prev_dest_edge].get("role")
            is_megacity = graph.stations_by_id.get(orig, {}).get("tier") == "megacity"
            allow_stay = (
                consist.get("service_class") in ("NightExpress", "Freight")
                or prev_role != "platform"
                or not is_megacity
                or gap <= 14400.0
            )
            if allow_stay and is_res_free(prev_rid, prev_arr_abs, dep_abs + 120.0, ignore_owner=rk_tag):
                if _edge_resource_id(graph, base_route.edge_ids[0]) == prev_rid and not penalties:
                    return base_route, None, None, None, None
                r_same = _route_for_line(
                    graph, rolling_stock, stops, dwells, consist_id,
                    allow_yard_endpoints=allow_yards,
                    start_edge_override=_same_physical_edge_pair(graph, prev_dest_edge),
                    edge_penalties=penalties,
                )
                if r_same is not None:
                    return r_same, None, None, None, None

            # Option C: Short intra-station shunt (<= 3000m) to a free track that fits inside gap
            r_free = _route_for_line(
                graph, rolling_stock, stops, dwells, consist_id,
                allow_yard_endpoints=allow_yards,
                edge_penalties=penalties,
            )
            if r_free is not None:
                cur_orig_e = r_free.edge_ids[0]
                cur_rid = _edge_resource_id(graph, cur_orig_e)
                if cur_rid == prev_rid:
                    if allow_stay and is_res_free(prev_rid, prev_arr_abs, dep_abs + 120.0, ignore_owner=rk_tag):
                        return r_free, None, None, None, None
                    return None
                sh_r = _route_for_line(
                    graph, rolling_stock, [orig, orig], [0.0, 0.0], consist_id,
                    allow_yard_endpoints=True,
                    start_edge_override=_same_physical_edge_pair(graph, prev_dest_edge),
                    goal_edge_override=_same_physical_edge_pair(graph, cur_orig_e),
                    max_leg_cost=1200.0,
                    allow_shunt_reversals=True,
                )
                if sh_r is not None and sh_r.total_length_m <= 3000.0:
                    sh_dep = prev_arr_abs + post_clear + 30.0
                    sh_rt = round(sh_r.min_runtime_sec + 60.0, 1)
                    if (
                        sh_dep + sh_rt + pre_prep <= dep_abs
                        and is_res_free(cur_rid, sh_dep + sh_rt - 30.0, dep_abs + 120.0, ignore_owner=rk_tag)
                    ):
                        return r_free, None, None, None, sh_r
            return None

        chosen_rk: Optional[Dict[str, Any]] = None
        chosen_plan = None
        cand_rakes = [
            rk_state for rk_state in line_rakes
            if rk_state["cur_station"] == orig and rk_state["free_after_sec"] <= dep_abs
        ]
        cand_rakes.sort(key=lambda r: -r["free_after_sec"])
        for rk_state in cand_rakes:
            plan = _plan_on_rake(rk_state)
            if plan is not None:
                chosen_rk = rk_state
                chosen_plan = plan
                break

        if chosen_rk is None:
            rk_id = f"{prefix}-Rake-{len(line_rakes) + 1:02d}"
            chosen_rk = {
                "rake_id": rk_id,
                "prefix": prefix,
                "consist_id": consist_id,
                "days": days,
                "allow_yards": allow_yards,
                "cur_station": orig,
                "cur_edge": None,
                "free_after_sec": dep_abs,
                "legs": [],
            }
            line_rakes.append(chosen_rk)
            all_rakes_states.append(chosen_rk)
            chosen_plan = _plan_on_rake(None)

        assert chosen_plan is not None
        rk_id = chosen_rk["rake_id"]
        route, chosen_pocket_edge, s1_r, s2_r, sh_r = chosen_plan
        prev_leg = chosen_rk["legs"][-1] if chosen_rk["legs"] else None
        if prev_leg is not None:
            old_parked_rid = _edge_resource_id(graph, prev_leg["route"].edge_ids[-1])
            if parked_on_res.get(old_parked_rid) == rk_id:
                del parked_on_res[old_parked_rid]
        if chosen_pocket_edge is not None and prev_leg is not None:
            book_res(
                _edge_resource_id(graph, chosen_pocket_edge),
                prev_leg["arr_abs"] + post_clear + 30.0,
                dep_abs - pre_prep - 30.0,
                rk_id,
            )

        seq_num += 1
        tnum = f"{prefix}-{seq_num}"
        name = f"{label} {hr:02d}:{m_off:02d}" if direction == "Forward" else f"{label} Return {hr:02d}:{m_off:02d}"
        svc = _build_service_record(
            graph, rolling_stock, tnum, name, label, direction,
            consist_id, stops, dwells, dep_sec, dep_day, days, rk_id, route,
            padding_sec=padding_sec, service_type="revenue",
        )
        arr_abs = svc["arrival_day_offset"] * 86400.0 + svc["arrival_sec"]

        # Book origin, intermediate, and destination track occupancy
        for idx_s, st in enumerate(svc["stops"]):
            s_rid = _edge_resource_id(graph, st["edge_id"])
            s_a = st["arrival_day_offset"] * 86400.0 + st["arrival_sec"]
            s_d = st["departure_day_offset"] * 86400.0 + st["departure_sec"]
            if idx_s == 0:
                book_res(s_rid, s_d - pre_prep, s_d + 90.0, rk_id)
            elif idx_s == len(svc["stops"]) - 1:
                book_res(s_rid, s_a - 60.0, s_a + post_clear, rk_id)
            else:
                book_res(s_rid, s_a - 60.0, s_d + 60.0, rk_id)

        # If staying at platform between prev_leg and this leg, book the turnaround occupancy window
        if prev_leg is not None and chosen_pocket_edge is None and sh_r is None:
            if _edge_resource_id(graph, prev_leg["route"].edge_ids[-1]) == _edge_resource_id(graph, route.edge_ids[0]):
                book_res(_edge_resource_id(graph, route.edge_ids[0]), prev_leg["arr_abs"], dep_abs, rk_id)

        # Also book intermediate yard roads traversed without stopping so later stabling won't block through freights
        book_route_yard_transits(route, dep_abs, arr_abs, rk_id)

        chosen_rk["legs"].append({
            "svc": svc,
            "route": route,
            "dep_abs": dep_abs,
            "arr_abs": arr_abs,
            "orig": orig,
            "dest": dest,
            "pocket_edge": chosen_pocket_edge,
            "s1_r": s1_r,
            "s2_r": s2_r,
            "sh_r": sh_r,
        })
        chosen_rk["cur_station"] = dest
        chosen_rk["cur_edge"] = route.edge_ids[-1]
        chosen_rk["free_after_sec"] = arr_abs + min_turnaround
        parked_on_res[_edge_resource_id(graph, route.edge_ids[-1])] = rk_id

    # Clear interim parked markers before assigning initial/final depot stabling
    parked_on_res.clear()

    # 3. Wrap every rake with hybrid depot/yard stabling, ECS pullout, pocket/platform shunts, and closed ECS return
    depot_ids = [s["id"] for s in graph.stations if s.get("tier") == "freight_yard"]
    hub_rev_stns = {s["id"] for s in graph.stations if s.get("tier") in ("megacity", "regional_city")}
    HORIZON_END = 220000.0
    used_stabling_rids: set[str] = set()

    def _route_ecs(
        src_stn: str,
        dst_stn: str,
        consist_id: str,
        src_edge: str,
        dst_edge: str,
        via_stops: Optional[Sequence[str]] = None,
        allow_pockets: bool = False,
        max_cost: Optional[float] = None,
    ) -> Optional[RoutePlan]:
        exempt_rids = {_edge_resource_id(graph, src_edge), _edge_resource_id(graph, dst_edge)}
        ecs_penalties: Dict[str, float] = {}
        if used_stabling_rids:
            for eid, eo in graph.edges.items():
                if eo.get("role") in ("yard", "pocket"):
                    erid = _edge_resource_id(graph, eid)
                    if erid in used_stabling_rids and erid not in exempt_rids:
                        ecs_penalties[eid] = 100000.0
        best_r = _route_for_line(
            graph, rolling_stock, [src_stn, dst_stn], [0.0, 0.0], consist_id,
            allow_yard_endpoints=True,
            allow_pocket_endpoints=allow_pockets,
            start_edge_override=_same_physical_edge_pair(graph, src_edge),
            goal_edge_override=_same_physical_edge_pair(graph, dst_edge),
            edge_penalties=ecs_penalties or None,
            max_leg_cost=max_cost,
            extra_reversal_stations=hub_rev_stns,
            allow_shunt_reversals=(src_stn == dst_stn),
        )
        # If direct path detours around a directional chord/Kreuz interchange, try via Capital Kreuz hubs
        if (best_r is None or best_r.min_runtime_sec > 3000.0) and (
            graph.stations_by_id[src_stn]["region_id"] == "capital_metro"
            or graph.stations_by_id[dst_stn]["region_id"] == "capital_metro"
        ):
            for hub in ("Ostkreuz_Radial", "Südkreuz_Radial", "Westkreuz_Radial", "Nordkreuz_Radial"):
                if hub in (src_stn, dst_stn) or hub not in graph.stations_by_id:
                    continue
                cand_r = _route_for_line(
                    graph, rolling_stock, [src_stn, hub, dst_stn], [0.0, 0.0, 0.0], consist_id,
                    allow_yard_endpoints=True,
                    allow_pocket_endpoints=allow_pockets,
                    start_edge_override=_same_physical_edge_pair(graph, src_edge),
                    goal_edge_override=_same_physical_edge_pair(graph, dst_edge),
                    edge_penalties=ecs_penalties or None,
                    max_leg_cost=max_cost,
                    extra_reversal_stations=hub_rev_stns,
                )
                if cand_r is not None and (best_r is None or cand_r.min_runtime_sec < best_r.min_runtime_sec):
                    best_r = cand_r
        if best_r is not None or not via_stops:
            return best_r
        rev_chain = [src_stn] + [st for st in reversed(via_stops) if st not in (src_stn, dst_stn)] + [dst_stn]
        return _route_for_line(
            graph, rolling_stock, rev_chain, [0.0] * len(rev_chain), consist_id,
            allow_yard_endpoints=True,
            allow_pocket_endpoints=allow_pockets,
            start_edge_override=_same_physical_edge_pair(graph, src_edge),
            goal_edge_override=_same_physical_edge_pair(graph, dst_edge),
            edge_penalties=ecs_penalties or None,
            max_cost=max_cost,
            extra_reversal_stations=hub_rev_stns,
        )

    def _pick_home_depot_and_stabling(rk_state: Dict[str, Any]) -> Tuple[str, str, Optional[RoutePlan], Optional[RoutePlan]]:
        rk_id = rk_state["rake_id"]
        consist_id = rk_state["consist_id"]
        consist = rolling_stock[consist_id]
        pre_prep = float(consist.get("pre_departure_prep_sec", 120.0))
        post_clear = float(consist.get("post_arrival_clear_sec", 120.0))
        first_leg = rk_state["legs"][0]
        last_leg = rk_state["legs"][-1]
        first_orig = first_leg["orig"]
        first_edge = first_leg["route"].edge_ids[0]
        last_dest = last_leg["dest"]
        last_edge = last_leg["route"].edge_ids[-1]
        last_stops = [st["station_id"] for st in last_leg["svc"]["stops"]]

        # If already originating on a dedicated yard track (prefer keeping non-Track-1 sidings so Track 1 stays a running road)
        if graph.edges[first_edge].get("role") == "yard" and (
            "_yard_1_" not in first_edge or len(_canon_yard_edges(graph, first_orig, consist)) < 2
        ):
            f_rid = _edge_resource_id(graph, first_edge)
            if f_rid not in used_stabling_rids and is_res_free(f_rid, 0.0, first_leg["dep_abs"] + 90.0, ignore_owner=rk_id):
                if last_dest == first_orig and _edge_resource_id(graph, last_edge) == f_rid:
                    if is_res_free(f_rid, max(0.0, last_leg["arr_abs"] - 1800.0), HORIZON_END, ignore_owner=rk_id):
                        return first_orig, first_edge, None, None
                else:
                    ret_r = _route_ecs(last_dest, first_orig, consist_id, last_edge, first_edge, via_stops=last_stops)
                    if ret_r is not None:
                        ret_arr = last_leg["arr_abs"] + post_clear + 60.0 + round(ret_r.min_runtime_sec + 120.0, 1)
                        if is_res_free(f_rid, max(0.0, ret_arr - 1800.0), HORIZON_END, ignore_owner=rk_id):
                            return first_orig, first_edge, None, ret_r

        orig_stn = graph.stations_by_id[first_orig]
        orig_reg = orig_stn["region_id"]
        ox, oy = float(orig_stn["x"]), float(orig_stn["y"])

        # Order candidate stations:
        # 1) Regional Depot_* yards in orig_reg (when departure >= 00:45)
        # 2) Endpoints & stops on this rake's route
        # 3) Other stations in orig_reg sorted by Euclidean proximity to first_orig
        # 4) Nearby stations in adjacent regions sorted by Euclidean proximity to first_orig
        cand_stations: List[str] = []
        if first_leg["dep_abs"] >= 2700.0:
            cand_stations.extend([d for d in depot_ids if graph.stations_by_id[d]["region_id"] == orig_reg])
        for st_id in [first_orig, last_dest] + [s["station_id"] for s in first_leg["svc"]["stops"]]:
            if st_id not in cand_stations:
                cand_stations.append(st_id)
        same_reg_others = sorted(
            [s for s in graph.stations if s["region_id"] == orig_reg and s["id"] not in cand_stations],
            key=lambda s: math.hypot(float(s["x"]) - ox, float(s["y"]) - oy),
        )
        cand_stations.extend(s["id"] for s in same_reg_others)
        other_reg_stns = sorted(
            [s for s in graph.stations if s["region_id"] != orig_reg and s["id"] not in cand_stations],
            key=lambda s: math.hypot(float(s["x"]) - ox, float(s["y"]) - oy),
        )
        cand_stations.extend(s["id"] for s in other_reg_stns[:60])

        # Pass 1: dedicated yard edges within <= 3800s deadhead (covers all Capital Depot_Capital pulls)
        # Pass 2: include pocket sidings in orig_reg as stabling sidings
        # Pass 3: relax deadhead cap to <= 6500s across neighboring yards/pockets
        search_tiers = [
            (False, 3800.0),
            (True, 3800.0),
            (True, 6500.0),
        ]
        for allow_pockets, max_pull_rt in search_tiers:
            for stn_id in cand_stations:
                if allow_pockets and graph.stations_by_id[stn_id]["region_id"] != orig_reg:
                    cands = _canon_yard_edges(graph, stn_id, consist)
                elif allow_pockets:
                    cands = _canon_pocket_edges(graph, stn_id, consist)
                else:
                    cands = _canon_yard_edges(graph, stn_id, consist)
                if not cands:
                    continue
                # Keep Track 1 (_yard_1_) free as a through-running road wherever other sidings exist
                cands.sort(key=lambda eid: (1 if "_yard_1_" in eid else 0, eid))
                for ye in cands:
                    y_rid = _edge_resource_id(graph, ye)
                    if y_rid in used_stabling_rids:
                        continue
                    if not is_res_free(y_rid, 0.0, min(first_leg["dep_abs"], 120.0), ignore_owner=rk_id):
                        continue
                    if not is_res_free(y_rid, max(0.0, last_leg["arr_abs"] - 1500.0), HORIZON_END, ignore_owner=rk_id):
                        continue

                    if stn_id == first_orig and y_rid == _edge_resource_id(graph, first_edge):
                        pull_r = None
                        pull_dep = first_leg["dep_abs"]
                    elif (
                        first_leg["dep_abs"] < 2700.0
                        and stn_id == first_orig
                        and is_res_free(_edge_resource_id(graph, first_edge), 0.0, first_leg["dep_abs"] + 90.0, ignore_owner=rk_id)
                    ):
                        # Night-owl services departing right after midnight start staged at their origin platform,
                        # then return to their station's yard/pocket stabling track after their shift.
                        pull_r = None
                        pull_dep = first_leg["dep_abs"]
                    else:
                        pull_r = _route_ecs(
                            stn_id, first_orig, consist_id, ye, first_edge,
                            allow_pockets=allow_pockets,
                        )
                        if pull_r is None:
                            continue
                        pull_rt = round(pull_r.min_runtime_sec + 180.0, 1)
                        if pull_rt > max_pull_rt:
                            continue
                        pull_dep = first_leg["dep_abs"] - pre_prep - pull_rt - 180.0
                        if pull_dep < 60.0:
                            continue

                    init_hold_end = (pull_dep + 60.0) if pull_r is not None else (first_leg["dep_abs"] + 90.0)
                    if not is_res_free(y_rid, 0.0, init_hold_end, ignore_owner=rk_id):
                        continue

                    if stn_id == last_dest and y_rid == _edge_resource_id(graph, last_edge):
                        ret_r = None
                        ret_arr = last_leg["arr_abs"]
                    else:
                        ret_r = _route_ecs(
                            last_dest, stn_id, consist_id, last_edge, ye,
                            via_stops=last_stops, allow_pockets=allow_pockets,
                        )
                        if ret_r is None:
                            continue
                        ret_dep = last_leg["arr_abs"] + post_clear + 60.0
                        ret_arr = ret_dep + round(ret_r.min_runtime_sec + 180.0, 1)

                    if not is_res_free(y_rid, max(0.0, ret_arr - 1800.0), HORIZON_END, ignore_owner=rk_id):
                        continue
                    return stn_id, ye, pull_r, ret_r

        raise RuntimeError(f"Unable to allocate dedicated yard/pocket stabling track for rake {rk_id} ({consist_id})")

    # Allocate local S-Bahn / Night-Owl stabling first so regional/long-distance rakes can use outer hubs if Capital is full
    all_rakes_states.sort(
        key=lambda rk: (
            0 if rolling_stock[rk["consist_id"]]["service_class"] == "SBahn" else 1,
            rk["legs"][0]["dep_abs"],
            rk["rake_id"],
        )
    )
    for rk_state in all_rakes_states:
        rk_id = rk_state["rake_id"]
        consist_id = rk_state["consist_id"]
        consist = rolling_stock[consist_id]
        days = rk_state["days"]
        pre_prep = float(consist.get("pre_departure_prep_sec", 120.0))
        post_clear = float(consist.get("post_arrival_clear_sec", 120.0))

        home_depot, stabling_edge, pull_r, ret_r = _pick_home_depot_and_stabling(rk_state)
        y_rid = _edge_resource_id(graph, stabling_edge)
        used_stabling_rids.add(y_rid)

        ensure_rake(rk_id, consist_id, home_depot, cycle_days=1)
        rakes_map[rk_id]["stabling_edge_id"] = stabling_edge

        rake_services: List[Dict[str, Any]] = []
        first_leg = rk_state["legs"][0]
        if pull_r is not None:
            pull_rt = round(pull_r.min_runtime_sec + 180.0, 1)
            pull_dep_abs = max(60.0, first_leg["dep_abs"] - pre_prep - pull_rt - 180.0)
            pull_stops = pull_r.stop_stations
            seq_num += 1
            pull_svc = _build_service_record(
                graph, rolling_stock, f"ECS-{seq_num}", f"ECS Pullout {rk_id}",
                "ECS_Pullout", "Pullout", consist_id,
                pull_stops, [0.0] * len(pull_stops),
                pull_dep_abs % 86400.0, int(pull_dep_abs // 86400.0),
                days, rk_id, pull_r, padding_sec=180.0, service_type="ecs_pullout",
            )
            rake_services.append(pull_svc)
            book_res(y_rid, 0.0, pull_dep_abs + 60.0, rk_id)
            book_res(_edge_resource_id(graph, first_leg["route"].edge_ids[0]), pull_dep_abs + pull_rt - 60.0, first_leg["dep_abs"] + 90.0, rk_id)
        else:
            f_eid = first_leg["route"].edge_ids[0]
            f_rid = _edge_resource_id(graph, f_eid)
            book_res(f_rid, 0.0, first_leg["dep_abs"] + 90.0, rk_id)
            if f_rid != y_rid:
                book_res(y_rid, 0.0, 60.0, rk_id)

        for idx_l, leg in enumerate(rk_state["legs"]):
            if idx_l > 0:
                prev_leg = rk_state["legs"][idx_l - 1]
                if leg["s1_r"] is not None and leg["s2_r"] is not None:
                    s1_dep = prev_leg["arr_abs"] + post_clear + 30.0
                    s2_rt = round(leg["s2_r"].min_runtime_sec + 60.0, 1)
                    s2_dep = leg["dep_abs"] - pre_prep - s2_rt - 30.0
                    seq_num += 1
                    rake_services.append(_build_service_record(
                        graph, rolling_stock, f"SH-{seq_num}", f"Pocket Shunt Out {rk_id}",
                        "Station_Shunt", "ShuntOut", consist_id,
                        [leg["orig"], leg["orig"]], [0.0, 0.0],
                        s1_dep % 86400.0, int(s1_dep // 86400.0),
                        days, rk_id, leg["s1_r"], padding_sec=60.0, service_type="shunt_to_pocket",
                    ))
                    seq_num += 1
                    rake_services.append(_build_service_record(
                        graph, rolling_stock, f"SH-{seq_num}", f"Pocket Shunt In {rk_id}",
                        "Station_Shunt", "ShuntIn", consist_id,
                        [leg["orig"], leg["orig"]], [0.0, 0.0],
                        s2_dep % 86400.0, int(s2_dep // 86400.0),
                        days, rk_id, leg["s2_r"], padding_sec=60.0, service_type="shunt_to_platform",
                    ))
                elif leg["sh_r"] is not None:
                    sh_dep = prev_leg["arr_abs"] + post_clear + 30.0
                    seq_num += 1
                    rake_services.append(_build_service_record(
                        graph, rolling_stock, f"SH-{seq_num}", f"Platform Shunt {rk_id}",
                        "Station_Shunt", "Shunt", consist_id,
                        [leg["orig"], leg["orig"]], [0.0, 0.0],
                        sh_dep % 86400.0, int(sh_dep // 86400.0),
                        days, rk_id, leg["sh_r"], padding_sec=60.0, service_type="shunt_to_platform",
                    ))
            rake_services.append(leg["svc"])

        last_leg = rk_state["legs"][-1]
        if ret_r is not None:
            ret_dep_abs = last_leg["arr_abs"] + post_clear + 60.0
            ret_stops = ret_r.stop_stations
            seq_num += 1
            ret_svc = _build_service_record(
                graph, rolling_stock, f"ECS-{seq_num}", f"ECS Return {rk_id}",
                "ECS_Return", "Return", consist_id,
                ret_stops, [0.0] * len(ret_stops),
                ret_dep_abs % 86400.0, int(ret_dep_abs // 86400.0),
                days, rk_id, ret_r, padding_sec=180.0, service_type="ecs_return",
            )
            rake_services.append(ret_svc)
            ret_arr_abs = ret_svc["arrival_day_offset"] * 86400.0 + ret_svc["arrival_sec"]
            book_res(_edge_resource_id(graph, last_leg["route"].edge_ids[-1]), last_leg["arr_abs"], ret_dep_abs + 90.0, rk_id)
            book_res(y_rid, ret_arr_abs - 30.0, HORIZON_END, rk_id)
        else:
            book_res(y_rid, last_leg["arr_abs"] - 30.0, HORIZON_END, rk_id)

        services.extend(rake_services)
        rakes_map[rk_id]["service_numbers"] = [s["train_number"] for s in rake_services]
        max_arr_day = max(int(s["arrival_day_offset"]) for s in rake_services)
        rakes_map[rk_id]["cycle_days"] = max(1, max_arr_day + 1)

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
