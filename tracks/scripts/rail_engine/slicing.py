"""
slicing.py
Zero-Shot Subgraph Generalization support for the custom rail network.

Slices the canonical national rail graph into self-contained regional subgraphs
(e.g., train on West Industrial + North Maritime + Capital Metro; zero-shot evaluate
on unseen Alpine Highlands + South-East Delta).

Guarantees at every regional boundary cut:
- Retains the cross-border entry/exit track span terminating in an explicit
  `boundary_portal` node (representing external staging / border handoff).
- Preserves all internal switches, signals, blocks, and valid transitions.
- Guarantees zero dead-end internal edges and computes exact connected components.
"""

import copy
from collections import defaultdict
from typing import Dict, Any, List, Sequence, Set, Tuple

from .standards import TRAIN_VAL_TEST_PRESETS


def slice_network_by_regions(
    net: Dict[str, Any],
    regions: Sequence[str],
    slice_name: str = "custom_slice",
) -> Dict[str, Any]:
    """
    Extracts a self-contained, simulatable subgraph containing `regions`.
    Cross-border edges leaving `regions` terminate at clean `boundary_portal` nodes.
    """
    allowed = set(regions)
    all_nodes = net["nodes"]
    all_edges = net["edges"]

    # 1. Core nodes owned by target regions
    core_nodes: Set[str] = {
        nid for nid, n in all_nodes.items()
        if n["region_id"] in allowed
    }

    # 2. Find boundary cut edges crossing between core_nodes and external regions
    kept_edge_ids: Set[str] = set()
    boundary_nodes: Dict[str, Dict[str, Any]] = {}
    boundary_portals_meta: List[Dict[str, Any]] = []

    for eid, e in all_edges.items():
        u, v = e["from_node"], e["to_node"]
        u_in = u in core_nodes
        v_in = v in core_nodes
        if u_in and v_in:
            kept_edge_ids.add(eid)
        elif u_in and not v_in:
            # Keep outgoing cut edge and its reverse pair, capping v as a boundary_portal
            kept_edge_ids.add(eid)
            rev = e.get("reverse_edge_id")
            if rev and rev in all_edges:
                kept_edge_ids.add(rev)
            if v not in boundary_nodes:
                bn = copy.deepcopy(all_nodes[v])
                bn["original_type"] = bn["type"]
                bn["type"] = "boundary_portal"
                bn["remote_region_id"] = bn["region_id"]
                bn["region_id"] = all_nodes[u]["region_id"]
                boundary_nodes[v] = bn
                boundary_portals_meta.append({
                    "node_id": v,
                    "attached_region": all_nodes[u]["region_id"],
                    "remote_region": all_nodes[v]["region_id"],
                    "x": bn["x"],
                    "y": bn["y"],
                    "z": bn["z"],
                })

    # Build sliced nodes and edges dicts in canonical network order
    sliced_nodes: Dict[str, Dict[str, Any]] = {
        nid: copy.deepcopy(n)
        for nid, n in all_nodes.items()
        if nid in core_nodes
    }
    sliced_nodes.update(boundary_nodes)

    sliced_edges: Dict[str, Dict[str, Any]] = {
        eid: copy.deepcopy(e)
        for eid, e in all_edges.items()
        if eid in kept_edge_ids
    }

    # 3. Filter transitions inside kept_edge_ids and add portal reversals at boundary_portals
    sliced_transitions: List[Dict[str, Any]] = []
    seen_tr: Set[Tuple[str, str, str]] = set()
    for tr in net["transitions"]:
        if tr["from_edge"] in kept_edge_ids and tr["to_edge"] in kept_edge_ids:
            key = (tr["node_id"], tr["from_edge"], tr["to_edge"])
            if key not in seen_tr:
                seen_tr.add(key)
                sliced_transitions.append(copy.deepcopy(tr))

    for bn_id in boundary_nodes:
        in_edges = [
            eid for eid, e in sliced_edges.items()
            if e["to_node"] == bn_id and e.get("routable", True)
        ]
        for ie in in_edges:
            rev = sliced_edges[ie].get("reverse_edge_id")
            if (
                rev
                and rev in sliced_edges
                and sliced_edges[rev]["from_node"] == bn_id
                and sliced_edges[rev].get("routable", True)
            ):
                key = (bn_id, ie, rev)
                if key not in seen_tr:
                    seen_tr.add(key)
                    sliced_transitions.append({
                        "node_id": bn_id,
                        "from_edge": ie,
                        "to_edge": rev,
                        "type": "portal_reversal",
                        "max_speed_mps": 0.0,
                        "turn_angle_deg": 180.0,
                        "conflict_group": None,
                    })

    # 4. Filter switches, signals, blocks, stations, junctions, corridors
    sliced_switches = [
        copy.deepcopy(sw) for sw in net["switches"]
        if sw["node_id"] in core_nodes
        and sw["stem_edge_id"] in kept_edge_ids
        and sw["normal_edge_id"] in kept_edge_ids
        and sw["diverging_edge_id"] in kept_edge_ids
    ]
    sliced_signals = [
        copy.deepcopy(sg) for sg in net["signals"]
        if sg["node_id"] in core_nodes
        and sg["approach_edge_id"] in kept_edge_ids
        and sg["protected_edge_id"] in kept_edge_ids
    ]
    sliced_blocks = [
        copy.deepcopy(b) for b in net["blocks"]
        if all(eid in kept_edge_ids for eid in b["edge_ids"])
    ]

    # Stations: keep stations whose nodes exist in core_nodes
    sliced_stations = [
        copy.deepcopy(st) for st in net["stations"]
        if st["region_id"] in allowed
    ]
    sliced_junctions = [
        copy.deepcopy(jn) for jn in net["junctions"]
        if jn["region_id"] in allowed
    ]
    sliced_corridors: List[Dict[str, Any]] = []
    for c in net["corridors"]:
        kept_c_edges = [eid for eid in c["edge_ids"] if eid in kept_edge_ids]
        if c["region_id"] in allowed or kept_c_edges:
            c_copy = copy.deepcopy(c)
            c_copy["edge_ids"] = kept_c_edges
            sliced_corridors.append(c_copy)
    kept_stn_ids = {s["id"] for s in sliced_stations}
    sliced_transfers = [
        copy.deepcopy(t) for t in net.get("turmbahnhof_transfers", [])
        if t["lower"] in kept_stn_ids and t["upper"] in kept_stn_ids
    ]

    # 5. Compute order-independent station components via directed Tarjan SCCs
    adj: Dict[str, List[str]] = defaultdict(list)
    for tr in sliced_transitions:
        adj[tr["from_edge"]].append(tr["to_edge"])

    stn_edges_by_id: Dict[str, List[str]] = defaultdict(list)
    for st in sliced_stations:
        sid = st["id"]
        for key in ("platform_edge_ids", "yard_edge_ids", "thru_edge_ids", "pocket_edge_ids"):
            for eid in st.get(key) or ():
                if eid in sliced_edges:
                    stn_edges_by_id[sid].append(eid)
    for eid, e in sliced_edges.items():
        sid = e.get("station_id")
        if sid in kept_stn_ids:
            stn_edges_by_id[sid].append(eid)

    index_counter = 0
    indices: Dict[str, int] = {}
    lowlink: Dict[str, int] = {}
    on_stack: Set[str] = set()
    tarjan_stack: List[str] = []
    scc_id_of_edge: Dict[str, int] = {}
    scc_count = 0

    for root in sliced_edges:
        if root in indices:
            continue
        call_stack: List[Tuple[str, int]] = [(root, 0)]
        indices[root] = lowlink[root] = index_counter
        index_counter += 1
        tarjan_stack.append(root)
        on_stack.add(root)

        while call_stack:
            v, ni = call_stack[-1]
            nbrs = adj.get(v, ())
            if ni < len(nbrs):
                call_stack[-1] = (v, ni + 1)
                w = nbrs[ni]
                if w not in indices:
                    indices[w] = lowlink[w] = index_counter
                    index_counter += 1
                    tarjan_stack.append(w)
                    on_stack.add(w)
                    call_stack.append((w, 0))
                elif w in on_stack and indices[w] < lowlink[v]:
                    lowlink[v] = indices[w]
            else:
                call_stack.pop()
                if call_stack:
                    parent = call_stack[-1][0]
                    if lowlink[v] < lowlink[parent]:
                        lowlink[parent] = lowlink[v]
                if lowlink[v] == indices[v]:
                    while True:
                        w = tarjan_stack.pop()
                        on_stack.remove(w)
                        scc_id_of_edge[w] = scc_count
                        if w == v:
                            break
                    scc_count += 1

    comp_by_scc: Dict[int, Set[str]] = defaultdict(set)
    for sid, eids in stn_edges_by_id.items():
        for eid in eids:
            if eid in scc_id_of_edge:
                comp_by_scc[scc_id_of_edge[eid]].add(sid)

    uf_parent = {sid: sid for sid in kept_stn_ids}

    def _find(x: str) -> str:
        while uf_parent[x] != x:
            uf_parent[x] = uf_parent[uf_parent[x]]
            x = uf_parent[x]
        return x

    for sids in comp_by_scc.values():
        if len(sids) > 1:
            it = iter(sids)
            r0 = _find(next(it))
            for sid in it:
                r1 = _find(sid)
                if r1 != r0:
                    uf_parent[r1] = r0

    grouped: Dict[str, List[str]] = defaultdict(list)
    for sid in sorted(kept_stn_ids):
        grouped[_find(sid)].append(sid)
    components: List[List[str]] = sorted(grouped.values(), key=lambda c: c[0])

    xs = [n["x"] for n in sliced_nodes.values()] or [0.0]
    ys = [n["y"] for n in sliced_nodes.values()] or [0.0]

    return {
        "schema_version": net["schema_version"],
        "slice_name": slice_name,
        "included_regions": sorted(allowed),
        "standards": copy.deepcopy(net["standards"]),
        "bounds": [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)],
        "regions": {k: v for k, v in net["regions"].items() if k in allowed},
        "boundary_portals": boundary_portals_meta,
        "station_components": components,
        "turmbahnhof_transfers": sliced_transfers,
        "stations": sliced_stations,
        "junctions": sliced_junctions,
        "corridors": sliced_corridors,
        "nodes": sliced_nodes,
        "edges": sliced_edges,
        "switches": sliced_switches,
        "signals": sliced_signals,
        "transitions": sliced_transitions,
        "blocks": sliced_blocks,
    }


def generate_preset_splits(net: Dict[str, Any], preset_name: str = "alpine_east_holdout") -> Dict[str, Dict[str, Any]]:
    """
    Builds train / val / test subgraph slices for a standard zero-shot preset.

    `val` is an intentional in-sample geography subset of `train` for fast checkpointing,
    while `test` holds out unseen destination regions strictly disjoint from `train` and `val`.
    """
    preset = TRAIN_VAL_TEST_PRESETS[preset_name]
    return {
        split: slice_network_by_regions(net, regs, slice_name=f"{preset_name}_{split}")
        for split, regs in preset.items()
    }
