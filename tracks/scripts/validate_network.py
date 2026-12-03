#!/usr/bin/env python3
"""
validate_network.py
Merciless physical, geometric, topological, signalling, slicing, and perturbation
validator for the custom rail infrastructure graph.
"""

import json
import math
import os
import sys
from collections import Counter, defaultdict, deque
from typing import Dict, Any, List, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from rail_engine import (
    TRAIN_VAL_TEST_PRESETS,
    slice_network_by_regions,
    PerturbationConfig,
    apply_procedural_perturbations,
    segment_intersection_min_dz,
    shared_edge_interior_min_dz,
)


_GEOM_EPS = 1e-9
_seg_intersection_min_dz = segment_intersection_min_dz
_EXPECTED_MULTI_COMPONENT_SPLITS = {
    "alpine_east_holdout:test",
    "coastal_industrial_split:test",
}


def validate_graph(net: Dict[str, Any], check_crossings: bool = True) -> Dict[str, Any]:
    """Validates a full or sliced rail network graph and returns a summary dictionary."""
    nodes = net["nodes"]
    edges = net["edges"]
    transitions = net["transitions"]
    signals = net["signals"]
    switches = net["switches"]
    stations = net["stations"]

    errors: List[str] = []
    warnings: List[str] = []

    # 1. Edge & reverse symmetry
    for eid, e in edges.items():
        if e["from_node"] not in nodes or e["to_node"] not in nodes:
            errors.append(f"Edge {eid} references missing node")
        rev = e.get("reverse_edge_id")
        if not rev or rev not in edges:
            errors.append(f"Edge {eid} missing valid reverse_edge_id")
        elif rev == eid:
            errors.append(f"Edge {eid} has self-referential reverse_edge_id")
        elif edges[rev].get("reverse_edge_id") != eid:
            errors.append(f"Edge {eid} reverse symmetry broken")
        elif edges[rev]["from_node"] != e["to_node"] or edges[rev]["to_node"] != e["from_node"]:
            errors.append(f"Edge {eid} reverse endpoints mismatch with {rev}")
        if e["length_m"] <= 0.5:
            errors.append(f"Edge {eid} too short ({e['length_m']}m)")

    # 2. Transitions & Dead-End Check
    in_deg = Counter()
    out_deg = Counter()
    adj = defaultdict(list)
    rev_adj = defaultdict(list)
    adj_elec = defaultdict(list)
    rev_elec = defaultdict(list)
    max_turn_angle = 0.0

    for tr in transitions:
        f, t, nid = tr["from_edge"], tr["to_edge"], tr["node_id"]
        if f not in edges or t not in edges or nid not in nodes:
            errors.append(f"Transition references missing edge/node: {tr}")
            continue
        if edges[f]["to_node"] != nid or edges[t]["from_node"] != nid:
            errors.append(f"Transition endpoint mismatch at {nid}: {f}->{t}")
        out_deg[f] += 1
        in_deg[t] += 1
        adj[f].append(t)
        rev_adj[t].append(f)
        if edges[f]["electrification"] != "none" and edges[t]["electrification"] != "none":
            adj_elec[f].append(t)
            rev_elec[t].append(f)
        if "reversal" not in tr["type"]:
            if tr["turn_angle_deg"] > max_turn_angle:
                max_turn_angle = tr["turn_angle_deg"]
            if tr["turn_angle_deg"] > 20.0:
                errors.append(f"Sharp non-reversal kink {tr['turn_angle_deg']} deg at {nid}: {f}->{t}")

    dead_out = [
        eid for eid, e in edges.items()
        if e.get("routable", True)
        and e.get("boundary_portal_role") != "external_sink"
        and out_deg[eid] == 0
    ]
    dead_in = [
        eid for eid, e in edges.items()
        if e.get("routable", True)
        and e.get("boundary_portal_role") != "external_source"
        and in_deg[eid] == 0
    ]
    unexpected_routable = [
        eid for eid, e in edges.items()
        if not e.get("routable", True) and (out_deg[eid] > 0 or in_deg[eid] > 0)
    ]
    if dead_out:
        errors.append(f"{len(dead_out)} dead-end outgoing edges (e.g. {dead_out[:5]})")
    if dead_in:
        errors.append(f"{len(dead_in)} dead-end incoming edges (e.g. {dead_in[:5]})")
    if unexpected_routable:
        errors.append(f"{len(unexpected_routable)} non-routable edges have transitions (e.g. {unexpected_routable[:5]})")

    # 3. Signals separated from switches
    for sg in signals:
        nid = sg["node_id"]
        if nid not in nodes:
            errors.append(f"Signal {sg['id']} missing node {nid}")
        elif nodes[nid]["type"] == "switch":
            errors.append(f"Signal {sg['id']} placed directly on switch node {nid}")
        if sg["approach_edge_id"] not in edges or sg["protected_edge_id"] not in edges:
            errors.append(f"Signal {sg['id']} references missing edge")

    for sw in switches:
        if sw["node_id"] not in nodes or nodes[sw["node_id"]]["type"] != "switch":
            errors.append(f"Switch {sw['id']} missing switch node")

    # 4. Civil grade & speed consistency
    max_grade = 0.0
    bad_station_grades = []
    slow_hs = []
    for eid, e in edges.items():
        g = abs(e["max_segment_grade_pct"])
        if g > max_grade:
            max_grade = g
        if g > 2.55:
            errors.append(f"Edge {eid} exceeds 2.55% grade ({g:.2f}%)")
        if e["role"] in ("platform", "yard") and abs(e["max_segment_grade_pct"]) > 0.05:
            bad_station_grades.append((eid, e["max_segment_grade_pct"]))
        if e["track_class"] in ("high_speed", "high_speed_25kv") and e["role"] in ("fast", "mainline", "thru"):
            # Validate static alignment speed (ignore intentional procedural TSR reductions when tsr_restricted/closed)
            geom_mps = min(e.get("design_speed_mps", e["max_speed_mps"]), e.get("curve_speed_mps", e["max_speed_mps"]))
            check_mps = e["max_speed_mps"] if e.get("operational_status", "open") == "open" else geom_mps
            kmh = check_mps * 3.6
            if kmh < 120.0:
                errors.append(f"HS edge {eid} clamped severely to {kmh:.1f} km/h (R={e['min_radius_m']}m)")
            elif kmh < 220.0:
                slow_hs.append((eid, round(kmh, 1), e["min_radius_m"]))

    if bad_station_grades:
        errors.append(f"{len(bad_station_grades)} station/yard edges not flat: {bad_station_grades[:5]}")
    if slow_hs:
        warnings.append(f"{len(slow_hs)} HS edges have curvature speed 120-220 km/h (e.g. {slow_hs[:5]})")

    # 5. Reachability across all stations (full diesel/hybrid + electrified-only)
    stn_ids = {s["id"] for s in stations}
    seed_edge = None
    first_routable_station_edge = None
    for s in stations:
        cand = list(s.get("platform_edge_ids") or ()) + list(s.get("yard_edge_ids") or ())
        for eid in cand:
            if eid in edges and edges[eid].get("routable", True):
                if first_routable_station_edge is None:
                    first_routable_station_edge = eid
                if edges[eid]["electrification"] != "none":
                    seed_edge = eid
                    break
        if seed_edge:
            break
    if not seed_edge:
        seed_edge = first_routable_station_edge
    if not seed_edge and edges:
        seed_edge = next((eid for eid, e in edges.items() if e.get("routable", True)), next(iter(edges.keys())))

    def _bfs_stations(graph):
        if not seed_edge:
            return set()
        seen_edges = {seed_edge}
        q = deque([seed_edge])
        while q:
            u = q.popleft()
            for v in graph.get(u, []):
                if v not in seen_edges:
                    seen_edges.add(v)
                    q.append(v)
        return {edges[e]["station_id"] for e in seen_edges if edges[e].get("station_id")}

    reached_stns = _bfs_stations(adj)
    unreached = sorted(stn_ids - reached_stns)
    if unreached:
        errors.append(f"{len(unreached)} unreachable stations from {seed_edge}: {unreached[:10]}")
    no_return = sorted(stn_ids - _bfs_stations(rev_adj))
    if no_return:
        errors.append(f"{len(no_return)} stations cannot return to {seed_edge}: {no_return[:10]}")

    # Check mutual electrified connectivity across electrified stations
    elec_stns = {s["id"] for s in stations if s["electrification"] != "none"}
    if seed_edge and edges[seed_edge]["electrification"] != "none":
        reached_elec = _bfs_stations(adj_elec)
        return_elec = _bfs_stations(rev_elec)
    else:
        reached_elec = set()
        return_elec = set()
    unreached_elec = sorted(elec_stns - reached_elec)
    if unreached_elec:
        errors.append(f"{len(unreached_elec)} electrified stations unreachable on electrified rails: {unreached_elec[:10]}")
    no_return_elec = sorted(elec_stns - return_elec)
    if no_return_elec:
        errors.append(f"{len(no_return_elec)} electrified stations cannot return on electrified rails: {no_return_elec[:10]}")

    # 6. Planar 2D intersection check (verify vertical clearance >= 6.0m wherever two non-adjacent tracks cross!)
    flat_crossings = []
    grade_separated_crossings = 0
    if check_crossings:
        # Check physical edges (skip _bw duplicates and skip edges sharing a node)
        fw_edges = []
        for eid, e in edges.items():
            if eid.endswith("_bw"):
                continue
            pts = e["geometry"]
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            fw_edges.append((eid, e["from_node"], e["to_node"], min(xs), min(ys), max(xs), max(ys), pts))

        fw_edges.sort(key=lambda item: item[3])  # Sort by min_x for sweep-line pruning
        for i in range(len(fw_edges)):
            id1, u1, v1, x1a, y1a, x1b, y1b, p1 = fw_edges[i]
            if u1 not in nodes or v1 not in nodes:
                continue
            for j in range(i + 1, len(fw_edges)):
                id2, u2, v2, x2a, y2a, x2b, y2b, p2 = fw_edges[j]
                if x2a > x1b + _GEOM_EPS:
                    break
                if u2 not in nodes or v2 not in nodes:
                    continue
                if y1b < y2a - _GEOM_EPS or y2b < y1a - _GEOM_EPS:
                    continue
                shared_nids = {u1, v1} & {u2, v2}
                shared_pts_2d = [(nodes[nid]["x"], nodes[nid]["y"]) for nid in shared_nids]
                pair_min_dz = shared_edge_interior_min_dz(p1, p2, shared_pts_2d)
                if pair_min_dz is not None:
                    if pair_min_dz < 6.0:
                        flat_crossings.append((id1, id2, round(pair_min_dz, 2)))
                    else:
                        grade_separated_crossings += 1

    if flat_crossings:
        errors.append(f"{len(flat_crossings)} un-separated flat track crossings (dz < 6.0m): {flat_crossings[:8]}")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "stations": len(stations),
            "junctions": len(net.get("junctions", [])),
            "corridors": len(net.get("corridors", [])),
            "nodes": len(nodes),
            "edges": len(edges),
            "switches": len(switches),
            "signals": len(signals),
            "blocks": len(net.get("blocks", [])),
            "transitions": len(transitions),
            "max_turn_angle_deg": round(max_turn_angle, 2),
            "max_grade_pct": round(max_grade, 3),
            "reachable_stations": f"{len(reached_stns)}/{len(stn_ids)}",
            "reachable_electrified": f"{len(reached_elec)}/{len(elec_stns)}",
            "grade_separated_crossings": grade_separated_crossings,
            "flat_crossings": len(flat_crossings),
        },
    }


def validate_slicing_and_perturbations(net: Dict[str, Any]) -> Dict[str, Any]:
    """Tests all zero-shot region presets and procedural episode perturbations."""
    slice_reports = {}
    sp_errors: List[str] = []
    for preset_name, split_map in TRAIN_VAL_TEST_PRESETS.items():
        for split_name, regs in split_map.items():
            sub = slice_network_by_regions(net, regs, slice_name=f"{preset_name}_{split_name}")
            # Check dead ends on sliced subgraph (allow multi-component only when regions aren't contiguous)
            in_deg = Counter()
            out_deg = Counter()
            for tr in sub["transitions"]:
                out_deg[tr["from_edge"]] += 1
                in_deg[tr["to_edge"]] += 1
            dead_o = [
                eid for eid, e in sub["edges"].items()
                if e.get("routable", True)
                and e.get("boundary_portal_role") != "external_sink"
                and out_deg[eid] == 0
            ]
            dead_i = [
                eid for eid, e in sub["edges"].items()
                if e.get("routable", True)
                and e.get("boundary_portal_role") != "external_source"
                and in_deg[eid] == 0
            ]
            slice_key = f"{preset_name}:{split_name}"
            if dead_o or dead_i:
                sp_errors.append(f"Slice {slice_key} has dead edges: dead_out={len(dead_o)}, dead_in={len(dead_i)}")
            comp_sizes = [len(c) for c in sub["station_components"]]
            if sub["stations"] and len(comp_sizes) != 1 and slice_key not in _EXPECTED_MULTI_COMPONENT_SPLITS:
                sp_errors.append(
                    f"Slice {slice_key} unexpectedly fragmented into {len(comp_sizes)} station components: {comp_sizes}"
                )
            slice_reports[slice_key] = {
                "regions": list(regs),
                "stations": len(sub["stations"]),
                "edges": len(sub["edges"]),
                "boundary_portals": len(sub["boundary_portals"]),
                "components": comp_sizes,
                "dead_out": len(dead_o),
                "dead_in": len(dead_i),
            }

    pert_reports = []
    for seed in (1, 42, 99):
        p_net, rep = apply_procedural_perturbations(net, PerturbationConfig(seed=seed))
        res = validate_graph(p_net, check_crossings=False)
        # Note: closed maintenance edges still appear in `edges` with active=False; verify active reachability!
        active_adj = defaultdict(list)
        active_rev_adj = defaultdict(list)
        for tr in p_net["transitions"]:
            if p_net["edges"][tr["from_edge"]]["active"] and p_net["edges"][tr["to_edge"]]["active"]:
                active_adj[tr["from_edge"]].append(tr["to_edge"])
                active_rev_adj[tr["to_edge"]].append(tr["from_edge"])
        start_e = next(
            (eid for eid, e in p_net["edges"].items() if e["active"] and e.get("station_id") == "Capital_Central_EW"),
            None,
        )
        if not start_e:
            start_e = next((eid for eid, e in p_net["edges"].items() if e["active"] and e.get("station_id")), None)

        def _active_bfs_stations(graph):
            if not start_e:
                return set()
            seen = {start_e}
            q = deque([start_e])
            while q:
                u = q.popleft()
                for v in graph[u]:
                    if v not in seen:
                        seen.add(v)
                        q.append(v)
            return {p_net["edges"][e]["station_id"] for e in seen if p_net["edges"][e].get("station_id")}

        active_stns = _active_bfs_stations(active_adj)
        active_return_stns = _active_bfs_stations(active_rev_adj)
        if not res["valid"]:
            sp_errors.append(f"Perturbation seed={seed} failed base_valid: {res['errors'][:3]}")
        if len(active_stns) < len(p_net["stations"]):
            sp_errors.append(f"Perturbation seed={seed} lost active reachability: {len(active_stns)}/{len(p_net['stations'])}")
        if len(active_return_stns) < len(p_net["stations"]):
            sp_errors.append(f"Perturbation seed={seed} lost active return reachability: {len(active_return_stns)}/{len(p_net['stations'])}")
        pert_reports.append({
            "seed": seed,
            "closed_edges": len(rep.closed_edges),
            "tsr_edges": len(rep.tsr_edges),
            "forced_single_track_spans": len(rep.forced_single_track_spans),
            "degraded_quad_spans": len(rep.degraded_quad_spans),
            "closed_platforms": len(rep.closed_platforms),
            "active_reachable_stations": f"{len(active_stns)}/{len(p_net['stations'])}",
            "active_return_stations": f"{len(active_return_stns)}/{len(p_net['stations'])}",
            "base_valid": res["valid"],
        })

    return {
        "valid": len(sp_errors) == 0,
        "errors": sp_errors,
        "slices": slice_reports,
        "perturbations": pert_reports,
    }


if __name__ == "__main__":
    default_json = os.path.abspath(os.path.join(SCRIPT_DIR, "..", "network_data", "rail_network.json"))
    if not os.path.exists(default_json):
        print(f"[-] Network JSON not found at {default_json}; run build_network.py first.")
        sys.exit(1)
    with open(default_json, "r", encoding="utf-8") as f:
        network = json.load(f)
    res = validate_graph(network, check_crossings=True)
    print(json.dumps(res, indent=2))
    if not res["valid"]:
        sys.exit(1)
    sp = validate_slicing_and_perturbations(network)
    print(json.dumps(sp, indent=2))
    if not sp["valid"]:
        sys.exit(1)
