"""
perturbations.py
Procedural Episode Track Perturbations for AI Generalization & Dispatch Resilience.

Mutates a deep copy (or produces an overlay) of the canonical rail graph per training
episode without breaking graph integrity:
  1. Single-track closures on double-track corridors (forces Gleiswechselbetrieb via crossovers)
  2. Quad-to-dual degradation (closes fast or slow pair on 4-track segments)
  3. Temporary Speed Restrictions (Langsamfahrstellen / TSRs) over maintenance zones
  4. Platform / siding outages at stations (forcing dynamic platform re-assignment)

Includes an invariant check verifying that all active stations remain reachable
(or automatically backing off a cut-edge closure if it would isolate a terminal/single-track).
"""

import copy
import random
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Dict, Any, List, Optional, Set, Tuple


@dataclass
class PerturbationConfig:
    seed: int = 42
    single_track_outage_prob: float = 0.12     # Prob a 2-track block span loses 1 track (both fw/bw on that rail!)
    quad_downgrade_prob: float = 0.15          # Prob a 4-track corridor span loses its fast or slow pair
    tsr_prob: float = 0.18                     # Prob of Temporary Speed Restriction (La-Stelle) on a corridor block
    tsr_speed_range_mps: Tuple[float, float] = (11.11, 22.22)  # 40-80 km/h work zones
    platform_outage_prob: float = 0.08         # Prob a non-sole platform track is closed for maintenance
    ensure_station_connectivity: bool = True   # Guarantees no station becomes isolated by random closures


@dataclass
class PerturbationReport:
    seed: int
    closed_edges: List[str] = field(default_factory=list)
    tsr_edges: Dict[str, float] = field(default_factory=dict)  # edge_id -> capped speed m/s
    closed_platforms: List[str] = field(default_factory=list)
    degraded_quad_spans: List[str] = field(default_factory=list)
    forced_single_track_spans: List[str] = field(default_factory=list)
    reverted_for_connectivity: int = 0


def _bfs_stations_count(
    edges: Dict[str, Any],
    adj: Dict[str, List[str]],
    start_edge: str,
    disabled_edges: Optional[Set[str]] = None,
) -> Tuple[int, Set[str]]:
    disabled = disabled_edges or set()
    if start_edge in disabled or start_edge not in edges:
        return 0, set()
    seen = {start_edge}
    q = deque([start_edge])
    while q:
        u = q.popleft()
        for v in adj.get(u, []):
            if v not in disabled and v not in seen:
                seen.add(v)
                q.append(v)
    reached = {edges[e]["station_id"] for e in seen if edges[e].get("station_id")}
    return len(reached), reached


def _pick_start_edge(
    net: Dict[str, Any],
    disabled_edges: Set[str],
    station_id: Optional[str] = None,
) -> Optional[str]:
    edges = net["edges"]
    for st in net["stations"]:
        if station_id is not None and st["id"] != station_id:
            continue
        for eid in st.get("platform_edge_ids", []) + st.get("yard_edge_ids", []):
            if eid in edges and eid not in disabled_edges and edges[eid].get("routable", True):
                return eid
    return None


def _reachable_station_sets_both(
    net: Dict[str, Any],
    fwd_adj: Dict[str, List[str]],
    rev_adj: Dict[str, List[str]],
    disabled_edges: Set[str],
    anchor_station_id: Optional[str] = None,
) -> Tuple[Set[str], Set[str]]:
    start_edge = _pick_start_edge(net, disabled_edges, station_id=anchor_station_id)
    if not start_edge:
        return set(), set()
    edges = net["edges"]
    _, fwd_stns = _bfs_stations_count(edges, fwd_adj, start_edge, disabled_edges)
    _, rev_stns = _bfs_stations_count(edges, rev_adj, start_edge, disabled_edges)
    return fwd_stns, rev_stns


def _reachable_station_counts_both(net: Dict[str, Any], disabled_edges: Set[str]) -> Tuple[int, int]:
    fwd_adj: Dict[str, List[str]] = defaultdict(list)
    rev_adj: Dict[str, List[str]] = defaultdict(list)
    for tr in net["transitions"]:
        f, t = tr["from_edge"], tr["to_edge"]
        if f not in disabled_edges and t not in disabled_edges:
            fwd_adj[f].append(t)
            rev_adj[t].append(f)
    fwd_stns, rev_stns = _reachable_station_sets_both(net, fwd_adj, rev_adj, disabled_edges)
    return len(fwd_stns), len(rev_stns)


def _reachable_station_count(net: Dict[str, Any], disabled_edges: Set[str]) -> Tuple[int, Set[str]]:
    edges = net["edges"]
    start_edge = _pick_start_edge(net, disabled_edges)
    if not start_edge:
        return 0, set()
    adj: Dict[str, List[str]] = defaultdict(list)
    for tr in net["transitions"]:
        f, t = tr["from_edge"], tr["to_edge"]
        if f not in disabled_edges and t not in disabled_edges:
            adj[f].append(t)
    return _bfs_stations_count(edges, adj, start_edge, disabled_edges)


def apply_procedural_perturbations(
    base_net: Dict[str, Any],
    cfg: Optional[PerturbationConfig] = None,
) -> Tuple[Dict[str, Any], PerturbationReport]:
    """
    Produces a perturbed episode copy of `base_net` with active maintenance outages,
    single-track working zones, quad-to-dual degradations, and TSR speed caps.
    """
    cfg = cfg or PerturbationConfig()
    rng = random.Random(cfg.seed)
    net = copy.deepcopy(base_net)
    report = PerturbationReport(seed=cfg.seed)

    edges = net["edges"]
    disabled: Set[str] = set()
    base_fwd_adj: Dict[str, List[str]] = defaultdict(list)
    base_rev_adj: Dict[str, List[str]] = defaultdict(list)
    for tr in net["transitions"]:
        f, t = tr["from_edge"], tr["to_edge"]
        base_fwd_adj[f].append(t)
        base_rev_adj[t].append(f)

    anchor_edge = _pick_start_edge(net, disabled)
    anchor_station_id = edges[anchor_edge].get("station_id") if anchor_edge else None
    base_fwd_stns, base_rev_stns = _reachable_station_sets_both(
        net, base_fwd_adj, base_rev_adj, disabled, anchor_station_id=anchor_station_id
    )

    # Group corridor mainline edges by (corridor_id, role)
    corr_role_groups: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    for eid, e in edges.items():
        cid = e.get("corridor_id")
        role = e.get("role")
        if cid and role in ("mainline", "fast", "slow") and e.get("nominal_direction"):
            corr_role_groups[(cid, role)].append(eid)

    # 1. Quad-to-Dual Degradation (shut down both physical tracks of fast or slow pair in a quad corridor)
    quad_corrs = {c["id"] for c in net["corridors"] if c.get("num_tracks") == 4}
    for cid in sorted(quad_corrs):
        if rng.random() < cfg.quad_downgrade_prob:
            target_role = rng.choice(["fast", "slow"])
            cand = corr_role_groups.get((cid, target_role), [])
            if not cand:
                continue
            to_disable: Set[str] = set()
            for eid in cand:
                to_disable.add(eid)
                rev = edges[eid].get("reverse_edge_id")
                if rev:
                    to_disable.add(rev)

            if cfg.ensure_station_connectivity:
                fwd_stns, rev_stns = _reachable_station_sets_both(
                    net, base_fwd_adj, base_rev_adj, disabled | to_disable, anchor_station_id=anchor_station_id
                )
                if not base_fwd_stns.issubset(fwd_stns) or not base_rev_stns.issubset(rev_stns):
                    report.reverted_for_connectivity += 1
                    continue
            disabled |= to_disable
            report.degraded_quad_spans.append(f"{cid}:{target_role}")

    # 2. Single-Track Outages on 2-Track Corridors (forces Gleiswechselbetrieb!)
    double_corrs = [c["id"] for c in net["corridors"] if c.get("num_tracks") == 2 and c.get("line_group") != "chord"]
    for cid in sorted(double_corrs):
        if rng.random() < cfg.single_track_outage_prob:
            cand = corr_role_groups.get((cid, "mainline"), [])
            if not cand:
                continue
            # Shut down one track (_TR_ or _TL_ or a single block pair)
            side_tag = rng.choice(["_TR", "_TL", "_Rpre", "_Lpre", "_Rpost", "_Lpost"])
            chosen = [eid for eid in cand if side_tag in eid]
            if not chosen:
                chosen = [rng.choice(cand)]
            to_disable = set()
            for eid in chosen:
                to_disable.add(eid)
                rev = edges[eid].get("reverse_edge_id")
                if rev:
                    to_disable.add(rev)

            if cfg.ensure_station_connectivity:
                fwd_stns, rev_stns = _reachable_station_sets_both(
                    net, base_fwd_adj, base_rev_adj, disabled | to_disable, anchor_station_id=anchor_station_id
                )
                if not base_fwd_stns.issubset(fwd_stns) or not base_rev_stns.issubset(rev_stns):
                    report.reverted_for_connectivity += 1
                    continue
            disabled |= to_disable
            report.forced_single_track_spans.append(cid)

    # 3. Station Platform Maintenance Outages (never close the last open platform!)
    for st in net["stations"]:
        plats = [eid for eid in st.get("platform_edge_ids", []) if edges[eid].get("nominal_direction")]
        # Group by physical platform_id
        by_pid: Dict[str, List[str]] = defaultdict(list)
        for eid in plats:
            pid = edges[eid].get("platform_id") or eid
            by_pid[pid].append(eid)
            rev = edges[eid].get("reverse_edge_id")
            if rev:
                by_pid[pid].append(rev)
        if len(by_pid) < 2:
            continue
        for pid in sorted(by_pid.keys())[:-1]:  # Always guarantee >= 1 platform stays open!
            if rng.random() < cfg.platform_outage_prob:
                to_disable = set(by_pid[pid])
                if cfg.ensure_station_connectivity:
                    fwd_stns, rev_stns = _reachable_station_sets_both(
                        net, base_fwd_adj, base_rev_adj, disabled | to_disable, anchor_station_id=anchor_station_id
                    )
                    if not base_fwd_stns.issubset(fwd_stns) or not base_rev_stns.issubset(rev_stns):
                        report.reverted_for_connectivity += 1
                        continue
                disabled |= to_disable
                report.closed_platforms.append(pid)

    # Mark disabled edges cleanly in episode graph
    for eid in sorted(disabled):
        edges[eid]["operational_status"] = "closed_maintenance"
        edges[eid]["active"] = False
        report.closed_edges.append(eid)

    for eid, e in edges.items():
        if eid not in disabled:
            e["operational_status"] = "open"
            e["active"] = True

    # 4. Temporary Speed Restrictions (TSRs / Langsamfahrstellen) on active open blocks
    for eid, e in edges.items():
        if not e["active"] or e["role"] not in ("mainline", "fast", "slow"):
            continue
        if eid.endswith("_bw"):
            continue  # Apply symmetrically on both directions of track segment
        if rng.random() < cfg.tsr_prob:
            lo, hi = cfg.tsr_speed_range_mps
            tsr_spd = round(rng.uniform(lo, min(hi, e["max_speed_mps"])), 2)
            if tsr_spd < e["max_speed_mps"]:
                e["max_speed_mps"] = tsr_spd
                e["operational_status"] = "tsr_restricted"
                report.tsr_edges[eid] = tsr_spd
                rev = e.get("reverse_edge_id")
                if rev and rev in edges and edges[rev]["active"] and tsr_spd < edges[rev]["max_speed_mps"]:
                    edges[rev]["max_speed_mps"] = tsr_spd
                    edges[rev]["operational_status"] = "tsr_restricted"
                    report.tsr_edges[rev] = tsr_spd

    if report.tsr_edges:
        for tr in net.get("transitions", []):
            te = tr["to_edge"]
            if te in report.tsr_edges and tr.get("max_speed_mps", 0.0) > 0.0:
                tr["max_speed_mps"] = min(tr["max_speed_mps"], edges[te]["max_speed_mps"])
        for blk in net.get("blocks", []):
            if any(eid in report.tsr_edges for eid in blk["edge_ids"]):
                blk["max_speed_mps"] = min(
                    edges[eid]["max_speed_mps"] for eid in blk["edge_ids"] if eid in edges
                )

    net["perturbation_report"] = {
        "seed": report.seed,
        "num_closed_edges": len(report.closed_edges),
        "num_tsr_edges": len(report.tsr_edges),
        "closed_platforms": report.closed_platforms,
        "degraded_quad_spans": report.degraded_quad_spans,
        "forced_single_track_spans": report.forced_single_track_spans,
        "reverted_for_connectivity": report.reverted_for_connectivity,
    }
    return net, report
