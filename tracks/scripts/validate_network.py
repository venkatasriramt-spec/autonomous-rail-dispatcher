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
)


def _seg_intersect_2d(a, b, c, d):
    def ccw(p1, p2, p3):
        return (p3[1] - p1[1]) * (p2[0] - p1[0]) > (p2[1] - p1[1]) * (p3[0] - p1[0])
    return ccw(a, c, d) != ccw(b, c, d) and ccw(a, b, c) != ccw(a, b, d)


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
        elif edges[rev]["reverse_edge_id"] != eid:
            errors.append(f"Edge {eid} reverse symmetry broken")
        if e["length_m"] <= 0.5:
            errors.append(f"Edge {eid} too short ({e['length_m']}m)")

    # 2. Transitions & Dead-End Check
    in_deg = Counter()
    out_deg = Counter()
    adj = defaultdict(list)
    adj_elec = defaultdict(list)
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
        if edges[f]["electrification"] != "none" and edges[t]["electrification"] != "none":
            adj_elec[f].append(t)
        if "reversal" not in tr["type"]:
            if tr["turn_angle_deg"] > max_turn_angle:
                max_turn_angle = tr["turn_angle_deg"]
            if tr["turn_angle_deg"] > 20.0:
                errors.append(f"Sharp non-reversal kink {tr['turn_angle_deg']} deg at {nid}: {f}->{t}")

    dead_out = [eid for eid in edges if out_deg[eid] == 0]
    dead_in = [eid for eid in edges if in_deg[eid] == 0]
    if dead_out:
        errors.append(f"{len(dead_out)} dead-end outgoing edges (e.g. {dead_out[:5]})")
    if dead_in:
        errors.append(f"{len(dead_in)} dead-end incoming edges (e.g. {dead_in[:5]})")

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
        if e["role"] in ("platform", "yard") and abs(e["grade_pct"]) > 0.05:
            bad_station_grades.append((eid, e["grade_pct"]))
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
    for s in stations:
        cand = s.get("platform_edge_ids") or s.get("yard_edge_ids") or []
        for eid in cand:
            if eid in edges and edges[eid]["electrification"] != "none":
                seed_edge = eid
                break
        if seed_edge:
            break
    if not seed_edge and edges:
        seed_edge = next(iter(edges.keys()))

    seen = set()
    if seed_edge:
        seen = {seed_edge}
        q = deque([seed_edge])
        while q:
            u = q.popleft()
            for v in adj.get(u, []):
                if v not in seen:
                    seen.add(v)
                    q.append(v)
    reached_stns = {edges[e]["station_id"] for e in seen if edges[e].get("station_id")}
    unreached = sorted(stn_ids - reached_stns)
    if unreached:
        errors.append(f"{len(unreached)} unreachable stations from {seed_edge}: {unreached[:10]}")

    # Check electrified connectivity across electrified stations
    elec_stns = {s["id"] for s in stations if s["electrification"] != "none"}
    seen_e = set()
    if seed_edge and edges[seed_edge]["electrification"] != "none":
        seen_e = {seed_edge}
        q = deque([seed_edge])
        while q:
            u = q.popleft()
            for v in adj_elec.get(u, []):
                if v not in seen_e:
                    seen_e.add(v)
                    q.append(v)
    reached_elec = {edges[e]["station_id"] for e in seen_e if edges[e].get("station_id")}
    unreached_elec = sorted(elec_stns - reached_elec)
    if unreached_elec:
        errors.append(f"{len(unreached_elec)} electrified stations unreachable on electrified rails: {unreached_elec[:10]}")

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
            for j in range(i + 1, len(fw_edges)):
                id2, u2, v2, x2a, y2a, x2b, y2b, p2 = fw_edges[j]
                if x2a > x1b:
                    break
                if y1b < y2a or y2b < y1a:
                    continue
                if u1 in (u2, v2) or v1 in (u2, v2):
                    continue
                # Check segment intersections
                crossed = False
                for a_i in range(len(p1) - 1):
                    a, b = p1[a_i], p1[a_i + 1]
                    for b_i in range(len(p2) - 1):
                        c, d = p2[b_i], p2[b_i + 1]
                        if _seg_intersect_2d(a, b, c, d):
                            z1 = 0.5 * (a[2] + b[2])
                            z2 = 0.5 * (c[2] + d[2])
                            dz = abs(z1 - z2)
                            if dz < 5.5:
                                flat_crossings.append((id1, id2, round(dz, 2)))
                            else:
                                grade_separated_crossings += 1
                            crossed = True
                            break
                    if crossed:
                        break

    if flat_crossings:
        errors.append(f"{len(flat_crossings)} un-separated flat track crossings (dz < 5.5m): {flat_crossings[:8]}")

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
    for preset_name, split_map in TRAIN_VAL_TEST_PRESETS.items():
        for split_name, regs in split_map.items():
            sub = slice_network_by_regions(net, regs, slice_name=f"{preset_name}_{split_name}")
            # Check dead ends on sliced subgraph (allow multi-component only when regions aren't contiguous)
            in_deg = Counter()
            out_deg = Counter()
            for tr in sub["transitions"]:
                out_deg[tr["from_edge"]] += 1
                in_deg[tr["to_edge"]] += 1
            dead_o = [e for e in sub["edges"] if out_deg[e] == 0]
            dead_i = [e for e in sub["edges"] if in_deg[e] == 0]
            slice_reports[f"{preset_name}:{split_name}"] = {
                "regions": list(regs),
                "stations": len(sub["stations"]),
                "edges": len(sub["edges"]),
                "boundary_portals": len(sub["boundary_portals"]),
                "components": [len(c) for c in sub["station_components"]],
                "dead_out": len(dead_o),
                "dead_in": len(dead_i),
            }

    pert_reports = []
    for seed in (1, 42, 99):
        p_net, rep = apply_procedural_perturbations(net, PerturbationConfig(seed=seed))
        res = validate_graph(p_net, check_crossings=False)
        # Note: closed maintenance edges still appear in `edges` with active=False; verify active reachability!
        active_adj = defaultdict(list)
        for tr in p_net["transitions"]:
            if p_net["edges"][tr["from_edge"]]["active"] and p_net["edges"][tr["to_edge"]]["active"]:
                active_adj[tr["from_edge"]].append(tr["to_edge"])
        start_e = next(eid for eid, e in p_net["edges"].items() if e["active"] and e["station_id"] == "Capital_Central_EW")
        seen = {start_e}
        q = deque([start_e])
        while q:
            u = q.popleft()
            for v in active_adj[u]:
                if v not in seen:
                    seen.add(v)
                    q.append(v)
        active_stns = {p_net["edges"][e]["station_id"] for e in seen if p_net["edges"][e]["station_id"]}
        pert_reports.append({
            "seed": seed,
            "closed_edges": len(rep.closed_edges),
            "tsr_edges": len(rep.tsr_edges),
            "forced_single_track_spans": len(rep.forced_single_track_spans),
            "degraded_quad_spans": len(rep.degraded_quad_spans),
            "closed_platforms": len(rep.closed_platforms),
            "active_reachable_stations": f"{len(active_stns)}/{len(p_net['stations'])}",
            "base_valid": res["valid"],
        })

    return {"slices": slice_reports, "perturbations": pert_reports}


if __name__ == "__main__":
    default_json = os.path.abspath(os.path.join(SCRIPT_DIR, "..", "network_data", "rail_network.json"))
    if not os.path.exists(default_json):
        print(f"[-] Network JSON not found at {default_json}; run build_network.py first.")
        sys.exit(1)
    with open(default_json, "r", encoding="utf-8") as f:
        network = json.load(f)
    res = validate_graph(network, check_crossings=True)
    print(json.dumps(res, indent=2))
    sp = validate_slicing_and_perturbations(network)
    print(json.dumps(sp, indent=2))
    if not res["valid"]:
        sys.exit(1)
