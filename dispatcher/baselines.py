"""
dispatcher/baselines.py
Reference dispatching policies for rigorous empirical benchmarking:
  1. StaticBaseline: No-op (pure RailSimulator defaults).
  2. FIFOBaseline: Mandatory outage detour/platform reassignment only; no holding or pacing.
  3. PriorityGreedyBaseline: Outage detours + platform conflict avoidance + priority holding.
  4. SmartLookaheadBaseline: Full domain-engineered dispatcher (outage detours, platform
     reassignment, passing-loop overtake diversions, single-track meet priority, green-wave pacing).
"""

from typing import Dict, List, Optional, Tuple

from trains.sim.simulator import TrainState
from .features import (
    _next_stop_info,
    _upcoming_block_set,
    _upcoming_single_track_tokens,
    estimate_train_lateness_sec,
)
from .sim_adapter import (
    ROUTE_ALT_PLATFORM,
    ROUTE_DETOUR,
    ROUTE_KEEP,
    ROUTE_PASSING_LOOP,
    CandidateOption,
    CandidateRouteGenerator,
    DispatchableRailSimulator,
)


class BaseDispatcherPolicy:
    name: str = "base"

    def act(
        self,
        sim: DispatchableRailSimulator,
        route_gen: CandidateRouteGenerator,
    ) -> None:
        raise NotImplementedError


class StaticBaseline(BaseDispatcherPolicy):
    name = "static"

    def act(self, sim: DispatchableRailSimulator, route_gen: CandidateRouteGenerator) -> None:
        return


class FIFOBaseline(BaseDispatcherPolicy):
    """Handles mandatory track/platform outages so trains don't deadlock on closed edges."""

    name = "fifo"

    def act(self, sim: DispatchableRailSimulator, route_gen: CandidateRouteGenerator) -> None:
        for tr in sim.trains.values():
            if tr.status in ("completed", "cancelled", "waiting_inbound", "broken_down"):
                continue
            opts = route_gen.get_candidates(tr)
            if not opts[ROUTE_KEEP].valid:
                # Prefer detour, then alt_platform
                for choice in (ROUTE_DETOUR, ROUTE_ALT_PLATFORM):
                    if opts[choice].valid:
                        if sim.apply_candidate_option(tr.train_id, opts[choice]):
                            route_gen.invalidate(tr.train_id)
                        break


class PriorityGreedyBaseline(BaseDispatcherPolicy):
    """
    Re-routes around outages, reassigns occupied platforms, and holds lower-priority
    trains at single-track or congested bottlenecks.
    """

    name = "priority_greedy"

    def act(self, sim: DispatchableRailSimulator, route_gen: CandidateRouteGenerator) -> None:
        active = [
            tr for tr in sim.trains.values()
            if tr.status not in ("completed", "cancelled", "waiting_inbound", "broken_down")
        ]
        # Build quick map of single-track tokens currently claimed by higher-priority trains
        token_prio: Dict[str, Tuple[int, str]] = {}
        for tr in active:
            if tr.status in ("running", "held") or (
                tr.status in ("scheduled", "stabled", "turnaround")
                and tr.scheduled_departure_sec - sim.time_sec <= 120.0
            ):
                for tok in _upcoming_single_track_tokens(sim, tr, horizon_edges=18):
                    cur = token_prio.get(tok)
                    cand = (tr.priority, tr.train_id)
                    if cur is None or cand < cur:
                        token_prio[tok] = cand

        for tr in active:
            if tr.status in ("scheduled", "stabled", "turnaround") and tr.scheduled_departure_sec - sim.time_sec > 240.0:
                continue
            opts = route_gen.get_candidates(tr)

            # 1. Mandatory outage reroute
            if not opts[ROUTE_KEEP].valid:
                for choice in (ROUTE_DETOUR, ROUTE_ALT_PLATFORM):
                    if opts[choice].valid:
                        if sim.apply_candidate_option(tr.train_id, opts[choice]):
                            route_gen.invalidate(tr.train_id)
                        break
                continue

            # 2. Platform conflict reassignment
            _, _, stop_eid = _next_stop_info(sim, tr)
            if stop_eid:
                sbid = sim.graph.block_of_edge.get(stop_eid)
                sowner = (sim.interlocking.block_owner.get(sbid) or sim.interlocking.current_owner_of_resource(sbid)) if sbid else None
                if sowner is not None and sowner != tr.train_id and opts[ROUTE_ALT_PLATFORM].valid and opts[ROUTE_ALT_PLATFORM].target_platform_free:
                    if sim.apply_candidate_option(tr.train_id, opts[ROUTE_ALT_PLATFORM]):
                        route_gen.invalidate(tr.train_id)
                        continue

            # 3. Single-track priority hold before entering token section
            my_tokens = _upcoming_single_track_tokens(sim, tr, horizon_edges=12)
            for tok in my_tokens:
                best = token_prio.get(tok)
                if best is not None and best[1] != tr.train_id and best[0] < tr.priority:
                    cur_tok = sim.graph.single_track_edge_span.get(tr.route_edges[tr.edge_idx])
                    if cur_tok != tok:
                        sim.apply_hold(tr.train_id, 60.0)
                        break


class SmartLookaheadBaseline(BaseDispatcherPolicy):
    """
    Domain-engineered lookahead controller:
      - Mandatory outage detours & origin platform reassignments
      - Dynamic platform reassignment when destination/stop platform is occupied
      - Passing-loop overtake diversion when a faster higher-priority train is closing in behind
      - Single-track bottleneck priority holding
      - Green-wave speed pacing when approaching occupied blocks
    """

    name = "smart_lookahead"

    def act(self, sim: DispatchableRailSimulator, route_gen: CandidateRouteGenerator) -> None:
        active = [
            tr for tr in sim.trains.values()
            if tr.status not in ("completed", "cancelled", "waiting_inbound", "broken_down")
        ]

        # Index trains by upcoming blocks for overtake & conflict detection
        block_claimants: Dict[str, List[TrainState]] = {}
        token_claims: Dict[str, List[Tuple[int, float, TrainState]]] = {}
        for tr in active:
            if tr.status in ("scheduled", "stabled", "turnaround") and tr.scheduled_departure_sec - sim.time_sec > 180.0:
                continue
            for bid in _upcoming_block_set(sim, tr, horizon_edges=14):
                block_claimants.setdefault(bid, []).append(tr)
            for tok, d in _upcoming_single_track_tokens(sim, tr, horizon_edges=16).items():
                late = estimate_train_lateness_sec(sim, tr)
                token_claims.setdefault(tok, []).append((tr.priority, -late, tr))

        for tr in active:
            if tr.status in ("scheduled", "stabled", "turnaround") and tr.scheduled_departure_sec - sim.time_sec > 240.0:
                continue
            opts = route_gen.get_candidates(tr)

            # 1. Mandatory outage reroute
            if not opts[ROUTE_KEEP].valid:
                for choice in (ROUTE_DETOUR, ROUTE_ALT_PLATFORM):
                    if opts[choice].valid:
                        if sim.apply_candidate_option(tr.train_id, opts[choice]):
                            route_gen.invalidate(tr.train_id)
                        break
                continue

            # 2. Platform conflict reassignment (approaching stop or stopped behind busy platform)
            dist_stop, _, stop_eid = _next_stop_info(sim, tr)
            if stop_eid and (dist_stop < 10000.0 or tr.speed_mps < 0.5):
                sbid = sim.graph.block_of_edge.get(stop_eid)
                sowner = (sim.interlocking.block_owner.get(sbid) or sim.interlocking.current_owner_of_resource(sbid)) if sbid else None
                if sowner is not None and sowner != tr.train_id and opts[ROUTE_ALT_PLATFORM].valid and opts[ROUTE_ALT_PLATFORM].target_platform_free:
                    if sim.apply_candidate_option(tr.train_id, opts[ROUTE_ALT_PLATFORM]):
                        route_gen.invalidate(tr.train_id)
                        continue

            # 3. Passing loop overtake / meet resolution:
            #    (a) slow train yields to fast train sharing upcoming blocks, OR
            #    (b) train blocked at red/single-track diverts onto passing loop siding
            cur_role_b = sim.graph.edges.get(tr.route_edges[tr.edge_idx], {}).get("role", "")
            if cur_role_b not in ("passing_loop", "slow") and opts[ROUTE_PASSING_LOOP].valid and opts[ROUTE_PASSING_LOOP].extra_time_sec <= 240.0:
                my_blocks = _upcoming_block_set(sim, tr, horizon_edges=10)
                should_loop = (tr.speed_mps < 0.5 and opts[ROUTE_KEEP].conflicts_count > 0)
                if not should_loop and tr.priority >= 3:
                    for bid in my_blocks:
                        for other in block_claimants.get(bid, ()):
                            if (
                                other.train_id != tr.train_id
                                and other.priority < tr.priority
                                and float(other.consist["max_speed_mps"]) > float(tr.consist["max_speed_mps"]) + 5.0
                            ):
                                should_loop = True
                                break
                        if should_loop:
                            break
                if should_loop:
                    if sim.apply_candidate_option(tr.train_id, opts[ROUTE_PASSING_LOOP]):
                        route_gen.invalidate(tr.train_id)
                        if tr.priority >= 3:
                            sim.apply_hold(tr.train_id, 30.0)
                        continue

            # 4. Single-track bottleneck holding: yield only to strictly higher-priority opposing trains
            cur_tok = sim.graph.single_track_edge_span.get(tr.route_edges[tr.edge_idx])
            my_tokens = _upcoming_single_track_tokens(sim, tr, horizon_edges=12)
            held_for_st = False
            for tok, my_dir in my_tokens.items():
                if tok == cur_tok:
                    continue
                claims = token_claims.get(tok, [])
                for o_prio, _, other in claims:
                    if other.train_id == tr.train_id or other.status not in ("running",):
                        continue
                    o_tokens = _upcoming_single_track_tokens(sim, other, horizon_edges=14)
                    if o_tokens.get(tok) != my_dir and o_prio < tr.priority:
                        sim.apply_hold(tr.train_id, 60.0)
                        held_for_st = True
                        break
                if held_for_st:
                    break

            # 5. Green-wave eco-speed pacing ONLY when an upcoming block is actually occupied by another train
            if tr.status == "running" and not held_for_st:
                dist_conflict_m = 5000.0
                for k in range(tr.edge_idx + 1, min(len(tr.route_edges), tr.edge_idx + 12)):
                    bid = sim.graph.block_of_edge.get(tr.route_edges[k])
                    if bid:
                        owner = sim.interlocking.block_owner.get(bid) or sim.interlocking.current_owner_of_resource(bid)
                        if owner is not None and owner != tr.train_id:
                            e_len = float(sim.graph.edges[tr.route_edges[k]]["length_m"])
                            dist_conflict_m = max(0.0, (tr.cum_edge_end_m[k] - e_len) - tr.dist_along_route_m)
                            break
                if dist_conflict_m < 1200.0 and tr.speed_mps > 12.0:
                    sim.set_speed_ratio(tr.train_id, 0.70)
                elif dist_conflict_m < 2400.0 and tr.speed_mps > 25.0:
                    sim.set_speed_ratio(tr.train_id, 0.85)
                else:
                    sim.set_speed_ratio(tr.train_id, 1.0)
