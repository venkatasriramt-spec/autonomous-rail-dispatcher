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
from typing import Dict, Any, List, Optional, Sequence, Set, Tuple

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


def validate_graph(
    net: Dict[str, Any],
    check_crossings: bool = True,
    expected_components: Optional[Sequence[Sequence[str]]] = None,
) -> Dict[str, Any]:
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
    transition_triples: Set[Tuple[str, str, str]] = set()
    out_by_from: Dict[str, Dict[str, Set[str]]] = defaultdict(lambda: defaultdict(set))
    in_by_to: Dict[str, Dict[str, Set[str]]] = defaultdict(lambda: defaultdict(set))
    switch_typed_nodes: Set[str] = set()
    max_turn_angle = 0.0

    for tr in transitions:
        f, t, nid = tr.get("from_edge"), tr.get("to_edge"), tr.get("node_id")
        if (
            not isinstance(f, str)
            or not isinstance(t, str)
            or not isinstance(nid, str)
            or f not in edges
            or t not in edges
            or nid not in nodes
        ):
            errors.append(f"Transition references missing edge/node: {tr}")
            continue
        if edges[f]["to_node"] != nid or edges[t]["from_node"] != nid:
            errors.append(f"Transition endpoint mismatch at {nid}: {f}->{t}")
        transition_triples.add((nid, f, t))
        out_deg[f] += 1
        in_deg[t] += 1
        adj[f].append(t)
        rev_adj[t].append(f)
        if edges[f]["electrification"] != "none" and edges[t]["electrification"] != "none":
            adj_elec[f].append(t)
            rev_elec[t].append(f)
        tr_type = tr.get("type", "")
        if "reversal" not in tr_type:
            out_by_from[nid][f].add(t)
            in_by_to[nid][t].add(f)
            if tr_type in ("switch_normal", "switch_diverging", "switch_merge"):
                switch_typed_nodes.add(nid)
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

    registered_switch_nodes: Set[str] = set()
    for sw in switches:
        sw_id = sw.get("id", "<unknown>")
        nid = sw.get("node_id")
        if not isinstance(nid, str) or nid not in nodes or nodes[nid].get("type") != "switch":
            errors.append(f"Switch {sw_id} missing switch node")
            continue
        registered_switch_nodes.add(nid)

        stem = sw.get("stem_edge_id")
        normal = sw.get("normal_edge_id")
        div = sw.get("diverging_edge_id")

        raw_stems = sw.get("stem_edge_ids")
        if raw_stems is not None and not isinstance(raw_stems, (list, tuple)):
            errors.append(f"Switch {sw_id} has invalid stem_edge_ids")
            extra_stems: List[Any] = []
        else:
            extra_stems = list(raw_stems) if raw_stems is not None else []

        raw_divs = sw.get("diverging_edge_ids")
        if raw_divs is not None and not isinstance(raw_divs, (list, tuple)):
            errors.append(f"Switch {sw_id} has invalid diverging_edge_ids")
            extra_divs: List[Any] = []
        else:
            extra_divs = list(raw_divs) if raw_divs is not None else []

        stem_list: List[str] = []
        for label, eid in [("stem_edge_id", stem)] + [("stem_edge_ids", se) for se in extra_stems]:
            if not isinstance(eid, str) or eid not in edges:
                errors.append(f"Switch {sw_id} {label} references missing edge {eid!r}")
            else:
                if edges[eid].get("to_node") != nid:
                    errors.append(f"Switch {sw_id} stem edge {eid} does not end at {nid}")
                if eid not in stem_list:
                    stem_list.append(eid)

        out_list: List[str] = []
        for label, eid in (
            [("normal_edge_id", normal), ("diverging_edge_id", div)]
            + [("diverging_edge_ids", de) for de in extra_divs]
        ):
            if not isinstance(eid, str) or eid not in edges:
                errors.append(f"Switch {sw_id} {label} references missing edge {eid!r}")
            else:
                if edges[eid].get("from_node") != nid:
                    errors.append(f"Switch {sw_id} branch edge {eid} does not start at {nid}")
                if eid not in out_list:
                    out_list.append(eid)

        for s_eid in stem_list:
            for o_eid in out_list:
                if (
                    edges[s_eid].get("routable", True)
                    and edges[o_eid].get("routable", True)
                    and (nid, s_eid, o_eid) not in transition_triples
                ):
                    errors.append(f"Switch {sw_id} missing transition at {nid}: {s_eid}->{o_eid}")

    for nid in sorted(set(out_by_from.keys()) | set(in_by_to.keys())):
        has_branch = (
            any(len(outs) > 1 for outs in out_by_from[nid].values())
            or any(len(ins) > 1 for ins in in_by_to[nid].values())
        )
        if not has_branch:
            continue
        is_switch_node = nodes[nid].get("type") == "switch" or nid in switch_typed_nodes
        if is_switch_node and nid not in registered_switch_nodes:
            errors.append(
                f"Branching switch node {nid} (type={nodes[nid].get('type')}) is not registered in switches"
            )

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
        design_mps = e.get("design_speed_mps")
        curve_mps = e.get("curve_speed_mps")
        if design_mps is not None and e["max_speed_mps"] > design_mps + 1e-2:
            errors.append(
                f"Edge {eid} max_speed_mps={e['max_speed_mps']:.2f} exceeds design_speed_mps={design_mps:.2f}"
            )
        if curve_mps is not None and e["max_speed_mps"] > curve_mps + 1e-2:
            errors.append(
                f"Edge {eid} max_speed_mps={e['max_speed_mps']:.2f} exceeds curve_speed_mps={curve_mps:.2f}"
            )
        if e["track_class"] in ("high_speed", "high_speed_25kv") and e["role"] in ("fast", "mainline", "thru"):
            # Validate static alignment speed separately (allow intentional TSR below 120 km/h when tsr_restricted)
            static_cands = [v for v in (design_mps, curve_mps) if v is not None]
            if e.get("operational_status", "open") == "open":
                check_mps = e["max_speed_mps"]
            elif static_cands:
                check_mps = min(static_cands)
            else:
                check_mps = None
            if check_mps is not None:
                kmh = check_mps * 3.6
                if kmh < 120.0:
                    errors.append(f"HS edge {eid} clamped severely to {kmh:.1f} km/h (R={e['min_radius_m']}m)")
                elif kmh < 220.0:
                    slow_hs.append((eid, round(kmh, 1), e["min_radius_m"]))

    if bad_station_grades:
        errors.append(f"{len(bad_station_grades)} station/yard edges not flat: {bad_station_grades[:5]}")
    if slow_hs:
        warnings.append(f"{len(slow_hs)} HS edges have curvature speed 120-220 km/h (e.g. {slow_hs[:5]})")

    # 5. Reachability across all stations (full diesel/hybrid + electrified-only), with optional component policy
    stn_by_id = {s["id"]: s for s in stations}
    stn_ids = set(stn_by_id.keys())
    elec_stns = {s["id"] for s in stations if s["electrification"] != "none"}

    def _pick_seed_edge(cand_stn_ids: Set[str], require_electrified: bool = False) -> Optional[str]:
        fallback_eid = None
        for sid in sorted(cand_stn_ids):
            s = stn_by_id.get(sid)
            if not s:
                continue
            cand = list(s.get("platform_edge_ids") or ()) + list(s.get("yard_edge_ids") or ())
            for eid in cand:
                if eid in edges and edges[eid].get("routable", True):
                    is_elec = edges[eid]["electrification"] != "none"
                    if require_electrified:
                        if is_elec:
                            return eid
                    else:
                        if is_elec:
                            return eid
                        if fallback_eid is None:
                            fallback_eid = eid
        if fallback_eid:
            return fallback_eid
        if not require_electrified and edges and cand_stn_ids == stn_ids:
            return next((eid for eid, e in edges.items() if e.get("routable", True)), next(iter(edges.keys())))
        return None

    def _bfs_edge_set(graph: Dict[str, List[str]], start: Optional[str]) -> Set[str]:
        if not start:
            return set()
        seen_edges = {start}
        q = deque([start])
        while q:
            u = q.popleft()
            for v in graph.get(u, []):
                if v not in seen_edges:
                    seen_edges.add(v)
                    q.append(v)
        return seen_edges

    component_groups: List[Set[str]]
    if expected_components is not None:
        component_groups = [set(g) for g in expected_components if g]
        covered = set().union(*component_groups) if component_groups else set()
        if covered != stn_ids:
            missing_comp_stns = sorted(stn_ids - covered)
            extra_comp_stns = sorted(covered - stn_ids)
            if missing_comp_stns:
                errors.append(f"Expected components omit stations: {missing_comp_stns[:10]}")
            if extra_comp_stns:
                errors.append(f"Expected components reference unknown stations: {extra_comp_stns[:10]}")
    else:
        component_groups = [stn_ids] if stn_ids else []

    reached_stns: Set[str] = set()
    reached_elec: Set[str] = set()
    for comp_idx, comp_stns in enumerate(component_groups):
        seed_edge = _pick_seed_edge(comp_stns, require_electrified=False)
        fwd_edges = _bfs_edge_set(adj, seed_edge)
        rev_edges = _bfs_edge_set(rev_adj, seed_edge)
        common_edges = fwd_edges & rev_edges
        comp_mutual = {edges[e]["station_id"] for e in common_edges if edges[e].get("station_id") in comp_stns}
        comp_fwd = {edges[e]["station_id"] for e in fwd_edges if edges[e].get("station_id") in comp_stns}
        comp_rev = {edges[e]["station_id"] for e in rev_edges if edges[e].get("station_id") in comp_stns}
        reached_stns |= comp_mutual

        comp_prefix = f"[component {comp_idx}] " if expected_components is not None else ""
        unreached = sorted(comp_stns - comp_fwd)
        if unreached:
            errors.append(f"{comp_prefix}{len(unreached)} unreachable stations from {seed_edge}: {unreached[:10]}")
        no_return = sorted(comp_stns - comp_rev)
        if no_return:
            errors.append(f"{comp_prefix}{len(no_return)} stations cannot return to {seed_edge}: {no_return[:10]}")
        asym_mutual = sorted((comp_stns & comp_fwd & comp_rev) - comp_mutual)
        if asym_mutual:
            errors.append(f"{comp_prefix}{len(asym_mutual)} stations lack a mutually reachable edge from {seed_edge}: {asym_mutual[:10]}")

        comp_elec = comp_stns & elec_stns
        if comp_elec:
            elec_seed = seed_edge if (seed_edge and edges[seed_edge]["electrification"] != "none") else _pick_seed_edge(comp_elec, require_electrified=True)
            elec_fwd_edges = _bfs_edge_set(adj_elec, elec_seed)
            elec_rev_edges = _bfs_edge_set(rev_elec, elec_seed)
            common_elec = elec_fwd_edges & elec_rev_edges
            comp_elec_mutual = {edges[e]["station_id"] for e in common_elec if edges[e].get("station_id") in comp_elec}
            comp_elec_fwd = {edges[e]["station_id"] for e in elec_fwd_edges if edges[e].get("station_id") in comp_elec}
            comp_elec_rev = {edges[e]["station_id"] for e in elec_rev_edges if edges[e].get("station_id") in comp_elec}
            reached_elec |= comp_elec_mutual

            unreached_elec = sorted(comp_elec - comp_elec_fwd)
            if unreached_elec:
                errors.append(f"{comp_prefix}{len(unreached_elec)} electrified stations unreachable on electrified rails: {unreached_elec[:10]}")
            no_return_elec = sorted(comp_elec - comp_elec_rev)
            if no_return_elec:
                errors.append(f"{comp_prefix}{len(no_return_elec)} electrified stations cannot return on electrified rails: {no_return_elec[:10]}")
            asym_elec = sorted((comp_elec & comp_elec_fwd & comp_elec_rev) - comp_elec_mutual)
            if asym_elec:
                errors.append(f"{comp_prefix}{len(asym_elec)} electrified stations lack a mutually reachable electrified edge: {asym_elec[:10]}")

    # 6. Planar 2D intersection check (verify vertical clearance >= 6.0m wherever two non-adjacent tracks cross!)
    flat_crossings = []
    grade_separated_crossings = 0
    if check_crossings:
        # Check physical edges (skip _bw duplicates and skip edges sharing a node)
        fw_edges = []
        for eid, e in edges.items():
            if eid.endswith("_bw"):
                continue
            pts = e.get("geometry")
            if (
                not isinstance(pts, (list, tuple))
                or len(pts) < 2
                or any(
                    not isinstance(p, (list, tuple))
                    or len(p) < 2
                    or not math.isfinite(p[0])
                    or not math.isfinite(p[1])
                    for p in pts
                )
            ):
                errors.append(f"Edge {eid} missing valid geometry (>= 2 coordinate points)")
                continue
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
            slice_val = validate_graph(
                sub,
                check_crossings=False,
                expected_components=sub["station_components"] if slice_key in _EXPECTED_MULTI_COMPONENT_SPLITS else None,
            )
            if not slice_val["valid"]:
                sp_errors.append(f"Slice {slice_key} failed validation: {slice_val['errors'][:3]}")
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
        # Note: closed maintenance edges still appear in `edges` with active=False; verify active mutual reachability!
        active_adj = defaultdict(list)
        active_rev_adj = defaultdict(list)
        for tr in p_net["transitions"]:
            if p_net["edges"][tr["from_edge"]]["active"] and p_net["edges"][tr["to_edge"]]["active"]:
                active_adj[tr["from_edge"]].append(tr["to_edge"])
                active_rev_adj[tr["to_edge"]].append(tr["from_edge"])
        start_e = next(
            (
                eid for eid, e in p_net["edges"].items()
                if e["active"] and e.get("routable", True) and e.get("station_id") == "Capital_Central_EW"
            ),
            None,
        )
        if not start_e:
            start_e = next(
                (eid for eid, e in p_net["edges"].items() if e["active"] and e.get("routable", True) and e.get("station_id")),
                None,
            )

        def _active_bfs_edges(graph):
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
            return seen

        active_fwd_edges = _active_bfs_edges(active_adj)
        active_rev_edges = _active_bfs_edges(active_rev_adj)
        active_common_edges = active_fwd_edges & active_rev_edges
        active_stns = {p_net["edges"][e]["station_id"] for e in active_fwd_edges if p_net["edges"][e].get("station_id")}
        active_return_stns = {p_net["edges"][e]["station_id"] for e in active_rev_edges if p_net["edges"][e].get("station_id")}
        active_mutual_stns = {p_net["edges"][e]["station_id"] for e in active_common_edges if p_net["edges"][e].get("station_id")}
        if not res["valid"]:
            sp_errors.append(f"Perturbation seed={seed} failed base_valid: {res['errors'][:3]}")
        if len(active_stns) < len(p_net["stations"]):
            sp_errors.append(f"Perturbation seed={seed} lost active reachability: {len(active_stns)}/{len(p_net['stations'])}")
        if len(active_return_stns) < len(p_net["stations"]):
            sp_errors.append(f"Perturbation seed={seed} lost active return reachability: {len(active_return_stns)}/{len(p_net['stations'])}")
        if len(active_mutual_stns) < len(p_net["stations"]):
            sp_errors.append(f"Perturbation seed={seed} lost mutually reachable active edge: {len(active_mutual_stns)}/{len(p_net['stations'])}")

        # Also verify active electrified mutual reachability
        elec_stns = {s["id"] for s in p_net["stations"] if s.get("electrification", "none") != "none"}
        if elec_stns:
            active_elec_adj = defaultdict(list)
            active_elec_rev_adj = defaultdict(list)
            for tr in p_net["transitions"]:
                fe, te = p_net["edges"][tr["from_edge"]], p_net["edges"][tr["to_edge"]]
                if fe["active"] and te["active"] and fe["electrification"] != "none" and te["electrification"] != "none":
                    active_elec_adj[tr["from_edge"]].append(tr["to_edge"])
                    active_elec_rev_adj[tr["to_edge"]].append(tr["from_edge"])
            elec_start = start_e if (start_e and p_net["edges"][start_e]["electrification"] != "none") else next(
                (eid for eid, e in p_net["edges"].items() if e["active"] and e.get("routable", True) and e["electrification"] != "none" and e.get("station_id")),
                None,
            )
            if elec_start:
                def _active_elec_bfs(g):
                    seen = {elec_start}
                    q = deque([elec_start])
                    while q:
                        u = q.popleft()
                        for v in g[u]:
                            if v not in seen:
                                seen.add(v)
                                q.append(v)
                    return seen
                efwd = _active_elec_bfs(active_elec_adj)
                erev = _active_elec_bfs(active_elec_rev_adj)
                active_elec_mutual = {p_net["edges"][e]["station_id"] for e in (efwd & erev) if p_net["edges"][e].get("station_id") in elec_stns}
                if len(active_elec_mutual) < len(elec_stns):
                    sp_errors.append(f"Perturbation seed={seed} lost electrified active reachability: {len(active_elec_mutual)}/{len(elec_stns)}")
        pert_reports.append({
            "seed": seed,
            "closed_edges": len(rep.closed_edges),
            "tsr_edges": len(rep.tsr_edges),
            "forced_single_track_spans": len(rep.forced_single_track_spans),
            "degraded_quad_spans": len(rep.degraded_quad_spans),
            "closed_platforms": len(rep.closed_platforms),
            "active_reachable_stations": f"{len(active_mutual_stns)}/{len(p_net['stations'])}",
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
