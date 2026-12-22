"""
dispatcher/features.py
Topology-agnostic, permutation-equivariant feature extraction for multi-train
dispatching, routing, platform selection, and speed pacing.
Works identically across any regional slice (slices/*.json) or the full 149-station network.
"""

from typing import Dict, List, Optional, Sequence, Set, Tuple
import numpy as np

from trains.sim.simulator import TrainState
from .sim_adapter import (
    HOLD_OPTIONS_SEC,
    NUM_ROUTE_OPTIONS,
    ROUTE_ALT_PLATFORM,
    ROUTE_DETOUR,
    ROUTE_KEEP,
    ROUTE_PASSING_LOOP,
    SPEED_RATIOS,
    CandidateOption,
    CandidateRouteGenerator,
    DispatchableRailSimulator,
)

EGO_DIM = 34
MAX_NEIGHBORS = 10
NEIGHBOR_DIM = 14
OPT_DIM = 13

SERVICE_CLASS_INDEX = {
    "HighSpeed": 0,
    "NightExpress": 1,
    "Regional": 2,
    "SBahn": 3,
    "Freight": 4,
}


def estimate_train_lateness_sec(sim: DispatchableRailSimulator, tr: TrainState) -> float:
    """Estimates current schedule deviation (seconds late, >=0 if delayed, <0 if early)."""
    if tr.status in ("scheduled", "stabled", "turnaround", "held") and tr.actual_departure_sec is None:
        return max(0.0, sim.time_sec - tr.scheduled_departure_sec)
    if tr.total_length_m <= 1.0:
        return 0.0
    frac = min(1.0, max(0.0, tr.dist_along_route_m / tr.total_length_m))
    planned_dur = max(60.0, tr.scheduled_arrival_sec - tr.scheduled_departure_sec)
    expected_time = tr.scheduled_departure_sec + frac * planned_dur
    return sim.time_sec - expected_time


def _upcoming_block_set(sim: DispatchableRailSimulator, tr: TrainState, horizon_edges: int = 16) -> List[str]:
    out: List[str] = []
    seen: Set[str] = set()
    for eid in tr.route_edges[tr.edge_idx : tr.edge_idx + horizon_edges]:
        bid = sim.graph.block_of_edge.get(eid)
        if bid and bid not in seen:
            seen.add(bid)
            out.append(bid)
    return out


def _upcoming_single_track_tokens(sim: DispatchableRailSimulator, tr: TrainState, horizon_edges: int = 20) -> Dict[str, str]:
    """Maps single-track token -> direction suffix ('_fw' or '_bw') for upcoming route."""
    tokens: Dict[str, str] = {}
    for eid in tr.route_edges[tr.edge_idx : tr.edge_idx + horizon_edges]:
        tok = sim.graph.single_track_edge_span.get(eid)
        if tok and tok not in tokens:
            tokens[tok] = eid[-3:] if eid.endswith(("_fw", "_bw")) else ""
    return tokens


def _next_stop_info(sim: DispatchableRailSimulator, tr: TrainState) -> Tuple[float, Optional[str], Optional[str]]:
    """Returns (dist_to_stop_m, station_id, stop_edge_id)."""
    for s_idx in sorted(tr.stop_edge_dwells.keys()):
        if s_idx >= tr.edge_idx and s_idx not in tr.completed_stops:
            d = max(0.0, tr.cum_edge_end_m[s_idx] - tr.dist_along_route_m)
            eid = tr.route_edges[s_idx]
            st_id = tr.stop_edge_stations.get(s_idx) or sim.graph.edges[eid].get("station_id")
            return d, st_id, eid
    d = max(0.0, tr.total_length_m - tr.dist_along_route_m)
    eid = tr.route_edges[-1]
    st_id = sim.graph.edges[eid].get("station_id") or tr.dest_station
    return d, st_id, eid


def select_controllable_trains(
    sim: DispatchableRailSimulator,
    max_trains: int = 24,
    lookahead_dep_sec: float = 300.0,
) -> List[TrainState]:
    """
    Selects active or soon-to-depart trains for dispatching decisions.
    Includes broken_down trains (masked to no-op) so active trains remain continuously
    tracked until completion for exact multi-step credit assignment.
    """
    cands: List[Tuple[int, int, str, TrainState]] = []
    for tr in sim.trains.values():
        if tr.status in ("completed", "cancelled", "waiting_inbound"):
            continue
        if tr.status in ("scheduled", "stabled", "turnaround"):
            due_in = max(tr.scheduled_departure_sec, tr.hold_until_sec) - sim.time_sec
            if due_in > lookahead_dep_sec:
                continue
        urgency = 0 if tr.status in ("running", "held", "broken_down") else 1
        cands.append((urgency, tr.priority, tr.train_id, tr))

    cands.sort(key=lambda x: (x[0], x[1], x[2]))
    return [x[3] for x in cands[:max_trains]]


def build_pool_context(
    sim: DispatchableRailSimulator,
    active_pool: Sequence[TrainState],
) -> Dict[str, Tuple[Set[str], Dict[str, int], Dict[str, str], Optional[str], float, float]]:
    """Precomputes per-train blocks, block order, single-track tokens, next stop, and XY once per step."""
    graph = sim.graph
    ctx: Dict[str, Tuple[Set[str], Dict[str, int], Dict[str, str], Optional[str], float, float]] = {}
    for nb in active_pool:
        if nb.status in ("completed", "waiting_inbound"):
            continue
        nb_blocks_seq = _upcoming_block_set(sim, nb, horizon_edges=12)
        nb_blocks = set(nb_blocks_seq)
        nb_block_pos = {bid: idx for idx, bid in enumerate(nb_blocks_seq)}
        nb_tokens = _upcoming_single_track_tokens(sim, nb, horizon_edges=20)
        _, nb_next_st, _ = _next_stop_info(sim, nb)
        nb_e = graph.edges.get(nb.route_edges[nb.edge_idx], {})
        nb_node = graph.nodes.get(nb_e.get("from_node", ""), {})
        nb_x = float(nb_node.get("x", 0.0))
        nb_y = float(nb_node.get("y", 0.0))
        ctx[nb.train_id] = (nb_blocks, nb_block_pos, nb_tokens, nb_next_st, nb_x, nb_y)
    return ctx


def _station_platform_saturation(sim: DispatchableRailSimulator, station_id: Optional[str]) -> float:
    if not station_id:
        return 0.0
    cache = getattr(sim, "_feat_stn_sat_cache", None)
    cache_t = getattr(sim, "_feat_stn_sat_time", -1.0)
    if cache is None or abs(cache_t - sim.time_sec) > 1e-6:
        cache = {}
        sim._feat_stn_sat_cache = cache
        sim._feat_stn_sat_time = sim.time_sec
    if station_id in cache:
        return cache[station_id]
    st = sim.graph.stations_by_id.get(station_id)
    if not st:
        cache[station_id] = 0.0
        return 0.0
    plat_ids = st.get("platform_edge_ids", ())
    if not plat_ids:
        cache[station_id] = 0.0
        return 0.0
    il = sim.interlocking
    occ = 0
    for eid in plat_ids:
        bid = sim.graph.block_of_edge.get(eid)
        if bid and (il.block_owner.get(bid) or il.current_owner_of_resource(bid)) is not None:
            occ += 1
    sat = float(occ / len(plat_ids))
    cache[station_id] = sat
    return sat


def _option_conflict_signals(
    sim: DispatchableRailSimulator,
    tr: TrainState,
    opt_edges: Sequence[str],
    start_idx: int,
    pool: Sequence[TrainState],
    ctx: Dict[str, Tuple[Set[str], Dict[str, int], Dict[str, str], Optional[str], float, float]],
) -> Tuple[float, float]:
    """Returns (highest_conflicting_priority_norm, has_opposing_single_track) for a candidate option."""
    graph = sim.graph
    il = sim.interlocking
    max_threat = 0.0
    opt_tokens: Dict[str, str] = {}
    for eid in opt_edges[start_idx : start_idx + 24]:
        bid = graph.block_of_edge.get(eid)
        if bid:
            owner = il.block_owner.get(bid) or il.current_owner_of_resource(bid)
            if owner is not None and owner != tr.train_id:
                o_tr = sim.trains.get(owner)
                o_prio = o_tr.priority if o_tr is not None else 3
                threat = float(np.clip((6 - o_prio) / 5.0, 0.2, 1.0))
                if threat > max_threat:
                    max_threat = threat
        tok = graph.single_track_edge_span.get(eid)
        if tok and tok not in opt_tokens:
            opt_tokens[tok] = eid[-3:] if eid.endswith(("_fw", "_bw")) else ""

    has_opp_st = 0.0
    if opt_tokens:
        for nb in pool:
            if nb.train_id == tr.train_id or nb.status in ("completed", "cancelled", "waiting_inbound"):
                continue
            nb_tokens = ctx[nb.train_id][2]
            for tok, my_d in opt_tokens.items():
                nb_d = nb_tokens.get(tok)
                if nb_d is not None and my_d and nb_d and nb_d != my_d:
                    has_opp_st = 1.0
                    break
            if has_opp_st > 0.5:
                break
    return max_threat, has_opp_st


def extract_train_observation(
    sim: DispatchableRailSimulator,
    tr: TrainState,
    route_gen: CandidateRouteGenerator,
    active_pool: Optional[Sequence[TrainState]] = None,
    pool_ctx: Optional[Dict[str, Tuple[Set[str], Dict[str, int], Dict[str, str], Optional[str], float, float]]] = None,
) -> Dict[str, np.ndarray]:
    """
    Extracts structured observation tensors + action masks for a single train `tr`:
      - ego: (EGO_DIM,) float32
      - neighbors: (MAX_NEIGHBORS, NEIGHBOR_DIM) float32
      - neighbor_mask: (MAX_NEIGHBORS,) bool
      - route_opts: (NUM_ROUTE_OPTIONS, OPT_DIM) float32
      - route_mask: (NUM_ROUTE_OPTIONS,) bool
      - hold_mask: (len(HOLD_OPTIONS_SEC),) bool
      - speed_mask: (len(SPEED_RATIOS),) bool
    """
    graph = sim.graph
    il = sim.interlocking
    cur_edge_id = tr.route_edges[tr.edge_idx]
    cur_edge = graph.edges.get(cur_edge_id, {})
    c_vmax = max(1.0, float(tr.consist["max_speed_mps"]))
    edge_vmax = min(c_vmax, float(cur_edge.get("max_speed_mps", c_vmax)))

    # 1. Ego vector (28 dims)
    ego = np.zeros(EGO_DIM, dtype=np.float32)
    cls_idx = SERVICE_CLASS_INDEX.get(tr.service_class, 2)
    ego[cls_idx] = 1.0
    ego[5] = 1.0 if tr.service_type != "revenue" else 0.0
    ego[6] = float(tr.priority) / 5.0

    # Status one-hot (indices 7..11)
    if tr.status == "running":
        ego[7] = 1.0
    elif tr.status in ("scheduled", "stabled", "turnaround"):
        ego[8] = 1.0
    elif tr.status == "held":
        ego[9] = 1.0
    elif tr.status in ("dwelling", "reversing"):
        ego[10] = 1.0
    else:
        ego[11] = 1.0

    rem_m = max(0.0, tr.total_length_m - tr.dist_along_route_m)
    lateness_sec = estimate_train_lateness_sec(sim, tr)
    est_rem_sec = rem_m / max(5.0, edge_vmax * 0.75)
    slack_sec = (tr.scheduled_arrival_sec - sim.time_sec) - est_rem_sec
    due_in_sec = max(0.0, max(tr.scheduled_departure_sec, tr.hold_until_sec) - sim.time_sec)

    ego[12] = float(tr.speed_mps / c_vmax)
    ego[13] = float(edge_vmax / c_vmax)
    ego[14] = float(sim.train_speed_ratio.get(tr.train_id, 1.0))
    ego[15] = float(tr.dist_along_route_m / max(1.0, tr.total_length_m))
    ego[16] = float(np.clip(rem_m / 50000.0, 0.0, 2.0))
    ego[17] = float(np.clip(lateness_sec / 900.0, -1.0, 4.0))
    ego[18] = float(np.clip(slack_sec / 900.0, -4.0, 4.0))
    ego[19] = float(np.clip(due_in_sec / 600.0, 0.0, 3.0))
    ego[20] = float(tr.consist_length_m / 400.0)
    ego[21] = 1.0 if tr.consist.get("is_electric", True) else 0.0

    # Infrastructure lookahead: find actual distance to first occupied/blocked block ahead
    up_blocks = _upcoming_block_set(sim, tr, horizon_edges=16)
    occ_cnt = 0
    dist_to_conflict_m = 5000.0
    for eid in tr.route_edges[tr.edge_idx : tr.edge_idx + 24]:
        bid = graph.block_of_edge.get(eid)
        if bid:
            owner = il.block_owner.get(bid) or il.current_owner_of_resource(bid)
            if owner is not None and owner != tr.train_id:
                e_idx_local = tr.route_edges.index(eid, tr.edge_idx)
                e_len = float(graph.edges[eid]["length_m"])
                d_to = max(0.0, (tr.cum_edge_end_m[e_idx_local] - e_len) - tr.dist_along_route_m)
                dist_to_conflict_m = min(dist_to_conflict_m, d_to)
                break
    for bid in up_blocks:
        owner = il.block_owner.get(bid) or il.current_owner_of_resource(bid)
        if owner is not None and owner != tr.train_id:
            occ_cnt += 1

    has_closed = any(not graph.is_edge_compatible(eid, tr.consist) for eid in tr.route_edges[tr.edge_idx :])
    st_tokens = _upcoming_single_track_tokens(sim, tr, horizon_edges=20)
    dist_stop_m, next_st_id, next_stop_eid = _next_stop_info(sim, tr)
    stop_plat_busy = 0.0
    if next_stop_eid:
        sbid = graph.block_of_edge.get(next_stop_eid)
        if sbid:
            sowner = il.block_owner.get(sbid) or il.current_owner_of_resource(sbid)
            if sowner is not None and sowner != tr.train_id:
                stop_plat_busy = 1.0

    ego[22] = float(np.clip(dist_to_conflict_m / 5000.0, 0.0, 1.0))
    ego[23] = 1.0 if has_closed else 0.0
    ego[24] = float(occ_cnt / max(1, len(up_blocks)))
    ego[25] = 1.0 if st_tokens else 0.0
    ego[26] = float(np.clip(dist_stop_m / 10000.0, 0.0, 3.0))
    ego[27] = stop_plat_busy

    # 2. Neighbor context entities (up to MAX_NEIGHBORS)
    up_block_set = set(up_blocks)
    my_block_pos = {bid: idx for idx, bid in enumerate(up_blocks)}
    my_x = float(graph.nodes.get(cur_edge.get("from_node", ""), {}).get("x", 0.0))
    my_y = float(graph.nodes.get(cur_edge.get("from_node", ""), {}).get("y", 0.0))

    pool = active_pool if active_pool is not None else [
        o for o in sim.trains.values() if o.status not in ("completed", "cancelled", "waiting_inbound")
    ]
    ctx = pool_ctx if pool_ctx is not None else build_pool_context(sim, pool)
    scored_nbs: List[Tuple[float, TrainState, bool, bool, bool, float, float, bool]] = []
    for nb in pool:
        if nb.train_id == tr.train_id or nb.status in ("completed", "cancelled", "waiting_inbound"):
            continue
        nb_blocks, nb_block_pos, nb_tokens, nb_next_st, nb_x, nb_y = ctx[nb.train_id]
        shared_bids = up_block_set & nb_blocks
        shared_blk = bool(shared_bids)
        shared_st = False
        opp_dir = 0.0
        for tok, my_d in st_tokens.items():
            if tok in nb_tokens:
                shared_st = True
                nb_d = nb_tokens[tok]
                if my_d and nb_d:
                    opp_dir = 1.0 if my_d == nb_d else -1.0
                break
        nb_trailing_same_dir = False
        if shared_blk and opp_dir >= 0.0:
            ordered_shared = sorted(shared_bids, key=lambda b: my_block_pos[b])
            first_shared = ordered_shared[0]
            same_order = all(
                nb_block_pos[ordered_shared[i]] < nb_block_pos[ordered_shared[i + 1]]
                for i in range(len(ordered_shared) - 1)
            )
            if (
                same_order
                and nb_block_pos[first_shared] > my_block_pos[first_shared]
                and (len(ordered_shared) >= 2 or (up_blocks and first_shared == up_blocks[0]))
            ):
                nb_trailing_same_dir = True
        same_stn = bool(next_st_id and nb_next_st == next_st_id)
        euclid_km = ((my_x - nb_x) ** 2 + (my_y - nb_y) ** 2) ** 0.5 / 1000.0

        if not (shared_blk or shared_st or same_stn or euclid_km <= 18.0):
            continue

        # Lower score = higher relevance
        rel_score = euclid_km - (30.0 if shared_st else 0.0) - (20.0 if shared_blk else 0.0) - (10.0 if same_stn else 0.0)
        scored_nbs.append((rel_score, nb, shared_blk, shared_st, same_stn, opp_dir, euclid_km, nb_trailing_same_dir))

    scored_nbs.sort(key=lambda x: x[0])
    neighbors = np.zeros((MAX_NEIGHBORS, NEIGHBOR_DIM), dtype=np.float32)
    neighbor_mask = np.zeros(MAX_NEIGHBORS, dtype=bool)
    opposing_st_conflict = False
    yield_st_conflict = False
    faster_behind_conflict = False
    cur_tok = graph.single_track_edge_span.get(tr.route_edges[tr.edge_idx]) if tr.edge_idx < len(tr.route_edges) else None

    for k, (_, nb, shared_blk, shared_st, same_stn, opp_dir, euclid_km, nb_trailing_same_dir) in enumerate(scored_nbs[:MAX_NEIGHBORS]):
        if shared_st and opp_dir < 0.0:
            opposing_st_conflict = True
            # Only the yielding train may hold (and never inside the single-track span or if nb is already held)
            nb_tokens_k = ctx[nb.train_id][2]
            nb_already_held = (nb.status in ("held", "broken_down")) or (sim.time_sec < nb.hold_until_sec - 1.0)
            if not nb_already_held:
                for tok, my_d in st_tokens.items():
                    if tok == cur_tok:
                        continue
                    nb_d = nb_tokens_k.get(tok)
                    if my_d and nb_d and my_d != nb_d:
                        higher_prio_nb = nb.priority < tr.priority
                        same_prio_yield = (nb.priority == tr.priority) and (
                            nb.speed_mps > tr.speed_mps + 1.0
                            or (abs(nb.speed_mps - tr.speed_mps) <= 1.0 and tr.train_id > nb.train_id)
                        )
                        if higher_prio_nb or same_prio_yield:
                            yield_st_conflict = True
                            break
        if (
            nb_trailing_same_dir
            and nb.priority < tr.priority
            and float(nb.consist["max_speed_mps"]) > float(tr.consist["max_speed_mps"]) + 5.0
        ):
            faster_behind_conflict = True
        neighbor_mask[k] = True
        nb_late = estimate_train_lateness_sec(sim, nb)
        nb_rem = max(0.0, nb.total_length_m - nb.dist_along_route_m)
        nb_eta = nb_rem / max(5.0, float(nb.consist["max_speed_mps"]) * 0.7)
        my_eta = rem_m / max(5.0, edge_vmax * 0.7)

        neighbors[k, 0] = 1.0
        neighbors[k, 1] = float(nb.priority) / 5.0
        neighbors[k, 2] = float(tr.priority - nb.priority) / 4.0
        neighbors[k, 3] = float(nb.speed_mps / 83.33)
        neighbors[k, 4] = float((tr.speed_mps - nb.speed_mps) / 83.33)
        neighbors[k, 5] = float(np.clip(nb_late / 900.0, -1.0, 4.0))
        neighbors[k, 6] = 1.0 if shared_blk else 0.0
        neighbors[k, 7] = 1.0 if shared_st else 0.0
        neighbors[k, 8] = opp_dir
        neighbors[k, 9] = 1.0 if same_stn else 0.0
        neighbors[k, 10] = float(np.clip((my_eta - nb_eta) / 600.0, -1.0, 1.0))
        neighbors[k, 11] = float(np.clip(euclid_km / 20.0, 0.0, 1.0))
        neighbors[k, 12] = 1.0 if nb.status in ("held", "broken_down", "dwelling", "reversing") else 0.0
        neighbors[k, 13] = 1.0 if nb.status == "running" else 0.0

    ego[28] = 1.0 if faster_behind_conflict else 0.0
    ego[29] = 1.0 if opposing_st_conflict else 0.0
    if opposing_st_conflict:
        ego[25] = 2.0  # Strong signal of opposing single-track conflict

    # Turnaround urgency, destination/stop platform saturation, hold cooldown, and red-signal stall flag
    turn_urgency = 0.0
    if tr.next_train_id and tr.next_train_id in sim.trains:
        nxt_tr = sim.trains[tr.next_train_id]
        est_arr_sec = sim.time_sec + est_rem_sec
        turn_slack = nxt_tr.scheduled_departure_sec - est_arr_sec
        turn_urgency = float(np.clip(1.0 - max(0.0, turn_slack) / 900.0, 0.0, 1.0))
    ego[30] = turn_urgency
    ego[31] = _station_platform_saturation(sim, next_st_id)
    last_hold_age = sim.time_sec - sim._last_hold_sec.get(tr.train_id, -1e9)
    ego[32] = float(np.clip(1.0 - last_hold_age / 240.0, 0.0, 1.0))
    ego[33] = 1.0 if (tr.status == "running" and tr.speed_mps < 0.2 and sim.time_sec >= tr.hold_until_sec) else 0.0

    # 3. Candidate Route Options (4 x OPT_DIM) + route_mask
    opts = route_gen.get_candidates(tr)
    route_feats = np.zeros((NUM_ROUTE_OPTIONS, OPT_DIM), dtype=np.float32)
    route_mask = np.zeros(NUM_ROUTE_OPTIONS, dtype=bool)
    keep_confs = opts[ROUTE_KEEP].conflicts_count
    for idx, opt in enumerate(opts):
        route_mask[idx] = bool(opt.valid)
        route_feats[idx, 0] = 1.0 if opt.valid else 0.0
        route_feats[idx, 1 + idx] = 1.0
        route_feats[idx, 5] = float(np.clip(opt.extra_time_sec / 600.0, -1.0, 3.0))
        route_feats[idx, 6] = float(min(1.0, opt.conflicts_count / 5.0))
        route_feats[idx, 7] = 1.0 if opt.blocked_edges_avoided > 0 else 0.0
        route_feats[idx, 8] = 1.0 if opt.target_platform_free else 0.0
        route_feats[idx, 9] = 1.0 if (opt.uses_passing_loop or opt.uses_opposite_track) else 0.0
        if opt.valid:
            opt_edges = tr.route_edges if opt.new_edges is None else opt.new_edges
            opt_start = tr.edge_idx if opt.new_edges is None else 0
            max_threat, has_opp_st = _option_conflict_signals(sim, tr, opt_edges, opt_start, pool, ctx)
            route_feats[idx, 10] = max_threat
            route_feats[idx, 11] = has_opp_st
            route_feats[idx, 12] = float(np.clip((keep_confs - opt.conflicts_count) / 5.0, -1.0, 1.0))

    if not route_mask.any():
        route_mask[ROUTE_KEEP] = True
    else:
        # Respect voluntary reroute cooldown & avoid unprompted route swaps on completely clear track
        in_reroute_cd = (sim.time_sec - sim._last_voluntary_reroute_sec.get(tr.train_id, -1e9)) < 120.0
        keep_is_valid = bool(route_mask[ROUTE_KEEP])
        if keep_is_valid:
            if in_reroute_cd or stop_plat_busy < 0.5 or not opts[ROUTE_ALT_PLATFORM].target_platform_free or (dist_stop_m > 10000.0 and tr.speed_mps >= 0.5):
                if opts[ROUTE_ALT_PLATFORM].blocked_edges_avoided == 0:
                    route_mask[ROUTE_ALT_PLATFORM] = False
            if in_reroute_cd or (opts[ROUTE_PASSING_LOOP].extra_time_sec > 240.0) or (not faster_behind_conflict and not (occ_cnt > 0 and tr.speed_mps < 0.5)):
                if opts[ROUTE_PASSING_LOOP].blocked_edges_avoided == 0:
                    route_mask[ROUTE_PASSING_LOOP] = False
            if in_reroute_cd or occ_cnt < 4 or tr.speed_mps >= 0.2:
                if opts[ROUTE_DETOUR].blocked_edges_avoided == 0:
                    route_mask[ROUTE_DETOUR] = False

    # 4. Hold & Speed masks
    hold_mask = np.ones(len(HOLD_OPTIONS_SEC), dtype=bool)
    speed_mask = np.ones(len(SPEED_RATIOS), dtype=bool)
    if tr.status == "broken_down":
        route_mask[:] = False
        route_mask[ROUTE_KEEP] = True
        hold_mask[1:] = False
        speed_mask[1:] = False
    else:
        # Only permit voluntary holds on genuine yield/conflict situations (never while starting up on clear track,
        # never inside a single-track span, and never mutually holding both opposing trains)
        allow_hold_for_occ = (occ_cnt > 0) and (tr.priority >= 3) and (tr.speed_mps < 0.5) and (cur_tok is None)
        if (
            (sim.time_sec < tr.hold_until_sec - 1.0)
            or ((sim.time_sec - sim._last_hold_sec.get(tr.train_id, -1e9)) < 180.0)
            or (tr.status in ("dwelling", "reversing") and tr.dwell_remaining_sec > 30.0)
            or (not yield_st_conflict and not faster_behind_conflict and not allow_hold_for_occ)
        ):
            hold_mask[1:] = False
        if tr.status in ("dwelling", "reversing"):
            speed_mask[1:] = False

    return {
        "ego": ego,
        "neighbors": neighbors,
        "neighbor_mask": neighbor_mask,
        "route_opts": route_feats,
        "route_mask": route_mask,
        "hold_mask": hold_mask,
        "speed_mask": speed_mask,
    }
