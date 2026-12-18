"""
trains/sim/simulator.py
Multi-day 1D longitudinal physics and interlocking block-reservation simulator.
Consumes rail_network.json / slices/*.json and timetable services; exposes clean hooks
for future RL dispatchers and FastAPI telemetry streaming.
"""

from bisect import bisect_left
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .interlocking import InterlockingController
from .network_graph import RailGraph
from .physics import GRAVITY_MPS2, compute_braking_distance_m, compute_net_accel_mps2


@dataclass
class TrainState:
    train_id: str
    service_class: str
    consist: Dict[str, Any]
    route_edges: List[str]
    cum_edge_end_m: List[float]
    total_length_m: float
    stop_edge_dwells: Dict[int, float]
    scheduled_departure_sec: float
    scheduled_arrival_sec: float
    origin_station: str
    dest_station: str
    priority: int = 3
    stop_edge_sched_dep: Dict[int, float] = field(default_factory=dict)
    stop_edge_stations: Dict[int, str] = field(default_factory=dict)
    service_type: str = "revenue"  # revenue | ecs_pullout | shunt_to_pocket | shunt_to_platform | ecs_return
    assigned_rake: str = ""
    prev_train_id: Optional[str] = None
    next_train_id: Optional[str] = None
    reversal_edge_indices: Set[int] = field(default_factory=set)

    # Dynamic simulation state
    status: str = "scheduled"  # scheduled | stabled | turnaround | held | running | dwelling | reversing | broken_down | completed | cancelled
    edge_idx: int = 0
    dist_along_route_m: float = 0.0
    speed_mps: float = 0.0
    dwell_remaining_sec: float = 0.0
    hold_until_sec: float = 0.0
    breakdown_until_sec: float = 0.0
    actual_departure_sec: Optional[float] = None
    actual_arrival_sec: Optional[float] = None
    delay_sec: float = 0.0
    reserved_blocks: List[str] = field(default_factory=list)
    completed_stops: Set[int] = field(default_factory=set)
    completed_reversals: Set[int] = field(default_factory=set)
    cancel_reason: str = ""
    short_turned_at: Optional[str] = None
    skipped_stops: List[str] = field(default_factory=list)

    @property
    def consist_length_m(self) -> float:
        return float(self.consist.get("total_length_m", 0.0))

    @property
    def route_length_m(self) -> float:
        return self.total_length_m


def _service_abs_times(svc: Dict[str, Any]) -> Tuple[float, float]:
    dep_day = int(svc.get("departure_day_offset", 0))
    arr_day = int(svc.get("arrival_day_offset", dep_day))
    dep_sec = dep_day * 86400.0 + float(svc["departure_sec"])
    arr_sec = arr_day * 86400.0 + float(svc["arrival_sec"])
    if arr_sec < dep_sec:
        arr_sec += 86400.0
    return dep_sec, arr_sec


class RailSimulator:
    """Headless multi-day 1D railway simulator with interlocking block control."""

    def __init__(
        self,
        net_dict: Dict[str, Any],
        rolling_stock: Dict[str, Dict[str, Any]],
        services: Sequence[Dict[str, Any]],
        start_sec: float = 0.0,
        horizon_sec: float = 86400.0,
        dt_sec: float = 1.0,
        deadlock_timeout_sec: float = 900.0,
        rakes: Optional[Sequence[Dict[str, Any]]] = None,
        chain_rakes: Optional[bool] = None,
    ) -> None:
        self.graph = RailGraph(net_dict)
        self.rolling_stock = rolling_stock
        self.interlocking = InterlockingController(self.graph)
        self.time_sec: float = float(start_sec)
        self.end_sec: float = float(start_sec) + float(horizon_sec)
        self.dt_sec: float = float(dt_sec)
        self.deadlock_timeout_sec: float = float(deadlock_timeout_sec)
        self.chain_rakes: bool = bool(rakes is not None if chain_rakes is None else chain_rakes)

        self.trains: Dict[str, TrainState] = {}
        self.rakes: Dict[str, List[str]] = {}
        self.stabled_rakes_at_end: Dict[str, Dict[str, Any]] = {}
        self.collisions: int = 0
        self.deadlocks: int = 0
        self._active_collision_pairs: Set[Tuple[str, str]] = set()
        self._last_progress_sec: float = float(start_sec)
        self._deadlock_flagged: bool = False

        for svc in services:
            tid = str(svc["train_number"])
            consist = rolling_stock[svc["rolling_stock_type"]]
            route_edges = list(svc["route_edges"])
            if not route_edges:
                raise ValueError(f"Service {tid} has empty route_edges.")
            cum, acc = self._compute_cum_lengths(route_edges)
            rev_indices = self._compute_reversal_indices(route_edges)

            dep_abs, arr_abs = _service_abs_times(svc)
            dep_day_base = int(svc.get("departure_day_offset", 0))
            dwells: Dict[int, float] = {}
            sched_deps: Dict[int, float] = {}
            stop_stations: Dict[int, str] = {}
            for st in svc.get("stops", []):
                eidx = st.get("route_edge_idx")
                dwell = float(st.get("dwell_sec", 0.0))
                if eidx is not None and dwell > 0.0 and 0 < int(eidx) < len(route_edges) - 1:
                    i_idx = int(eidx)
                    dwells[i_idx] = dwell
                    if "departure_sec" in st:
                        st_day = int(st.get("departure_day_offset", dep_day_base))
                        sched_deps[i_idx] = st_day * 86400.0 + float(st["departure_sec"])
                    if "station_id" in st:
                        stop_stations[i_idx] = str(st["station_id"])

            svc_type = str(svc.get("service_type", "revenue"))
            base_prio = int(consist.get("priority", 3))
            if svc_type in ("ecs_pullout", "ecs_return", "shunt_to_pocket", "shunt_to_platform"):
                base_prio = max(base_prio, 4)

            self.trains[tid] = TrainState(
                train_id=tid,
                service_class=str(svc.get("service_class", consist.get("service_class", "Regional"))),
                consist=consist,
                route_edges=route_edges,
                cum_edge_end_m=cum,
                total_length_m=acc,
                stop_edge_dwells=dwells,
                scheduled_departure_sec=dep_abs,
                scheduled_arrival_sec=arr_abs,
                origin_station=str(svc.get("origin_station", "")),
                dest_station=str(svc.get("dest_station", "")),
                priority=base_prio,
                stop_edge_sched_dep=sched_deps,
                stop_edge_stations=stop_stations,
                service_type=svc_type,
                assigned_rake=str(svc.get("assigned_rake", "")),
                reversal_edge_indices=rev_indices,
            )

        if self.chain_rakes:
            self._init_rake_chains(rakes)

    def _init_rake_chains(self, rakes: Optional[Sequence[Dict[str, Any]]]) -> None:
        """Links services belonging to the same physical rake and stages initial rakes in depots/yards."""
        if rakes is not None:
            for rk in rakes:
                rk_id = str(rk["rake_id"])
                chain = [str(tn) for tn in rk.get("service_numbers", []) if str(tn) in self.trains]
                chain.sort(key=lambda tn: self.trains[tn].scheduled_departure_sec)
                if chain:
                    self.rakes[rk_id] = chain
        else:
            grouped: Dict[str, List[str]] = {}
            for tid, tr in self.trains.items():
                rk_id = tr.assigned_rake or tid
                grouped.setdefault(rk_id, []).append(tid)
            for rk_id, chain in grouped.items():
                chain.sort(key=lambda tn: self.trains[tn].scheduled_departure_sec)
                self.rakes[rk_id] = chain

        for rk_id, chain in self.rakes.items():
            for idx, tid in enumerate(chain):
                tr = self.trains[tid]
                tr.assigned_rake = rk_id
                tr.prev_train_id = chain[idx - 1] if idx > 0 else None
                tr.next_train_id = chain[idx + 1] if idx + 1 < len(chain) else None
                if idx > 0:
                    # Subsequent legs wait until the previous leg physically arrives & transfers occupancy
                    tr.status = "waiting_inbound"

            first_tr = self.trains[chain[0]]
            first_bid = self.graph.block_of_edge.get(first_tr.route_edges[0])
            if first_bid and self.interlocking.reserve_block(first_tr.train_id, first_bid):
                first_tr.reserved_blocks.append(first_bid)
                first_tr.status = "stabled"
            else:
                first_tr.status = "scheduled"

    def hold_train(self, train_id: str, hold_until_sec: float) -> None:
        tr = self.trains.get(train_id)
        if tr is not None and tr.status not in ("completed", "cancelled"):
            tr.hold_until_sec = max(tr.hold_until_sec, float(hold_until_sec))

    def inject_delay(self, train_id: str, delay_sec: float) -> None:
        tr = self.trains.get(train_id)
        if tr is not None and tr.status in ("scheduled", "stabled", "turnaround"):
            tr.hold_until_sec = max(tr.hold_until_sec, tr.scheduled_departure_sec + float(delay_sec))

    def trigger_breakdown(self, train_id: str, duration_sec: float) -> None:
        tr = self.trains.get(train_id)
        if tr is not None and tr.status in ("running", "dwelling", "reversing", "held", "turnaround"):
            tr.breakdown_until_sec = self.time_sec + float(duration_sec)
            tr.status = "broken_down"
            tr.speed_mps = 0.0

    def _compute_cum_lengths(self, route_edges: Sequence[str]) -> Tuple[List[float], float]:
        """Returns cumulative route distances (m) per edge and total route length."""
        cum: List[float] = []
        acc = 0.0
        for eid in route_edges:
            acc += float(self.graph.edges[eid]["length_m"])
            cum.append(acc)
        return cum, acc

    def _compute_reversal_indices(self, route_edges: Sequence[str]) -> Set[int]:
        """Returns route edge indices whose outgoing transition involves a direction reversal."""
        rev_indices: Set[int] = set()
        for idx in range(len(route_edges) - 1):
            tr_rec = self.graph.transition_map.get((route_edges[idx], route_edges[idx + 1]))
            if tr_rec and "reversal" in tr_rec.get("type", ""):
                rev_indices.add(idx)
        return rev_indices

    def _plan_chained_chain(
        self, tr: TrainState, old_dest: str, new_dest: str
    ) -> Optional[List[Tuple[TrainState, List[str], Dict[int, float], Dict[int, float], Dict[int, str]]]]:
        """
        Re-plans unspawned `waiting_inbound` chained legs forward when a reroute changes
        `tr`'s arrival track or when a downstream leg's nominal destination track is closed.
        """
        updates: List[Tuple[TrainState, List[str], Dict[int, float], Dict[int, float], Dict[int, str]]] = []
        cur_tr = tr
        cur_old_dest = old_dest
        cur_new_dest = new_dest

        while cur_tr.next_train_id and cur_tr.next_train_id in self.trains and cur_new_dest != cur_old_dest:
            nxt = self.trains[cur_tr.next_train_id]
            if nxt.status != "waiting_inbound" or nxt.edge_idx != 0 or nxt.reserved_blocks:
                return None

            new_dest_edge = self.graph.edges[cur_new_dest]
            old_nxt_start = nxt.route_edges[0]
            old_nxt_edge = self.graph.edges[old_nxt_start]
            if new_dest_edge.get("station_id") != old_nxt_edge.get("station_id"):
                return None

            new_rev = new_dest_edge.get("reverse_edge_id")
            if old_nxt_start in (cur_new_dest, new_rev):
                break

            old_rev = self.graph.edges[cur_old_dest].get("reverse_edge_id")
            if old_nxt_start == old_rev:
                start_cands = [e for e in (new_rev, cur_new_dest) if e]
            else:
                start_cands = [e for e in (cur_new_dest, new_rev) if e]

            mid_items: List[Tuple[int, str]] = []
            for idx in sorted(nxt.stop_edge_dwells.keys()):
                if 0 < idx < len(nxt.route_edges) - 1:
                    st_id = nxt.stop_edge_stations.get(idx) or self.graph.edges[nxt.route_edges[idx]].get("station_id")
                    if not st_id:
                        return None
                    mid_items.append((idx, str(st_id)))

            orig_st = str(new_dest_edge.get("station_id") or nxt.origin_station)
            end_eid = nxt.route_edges[-1]
            end_edge = self.graph.edges[end_eid]
            end_st = str(end_edge.get("station_id") or nxt.dest_station)
            if not orig_st or not end_st:
                return None

            stop_station_ids = [orig_st] + [st for _, st in mid_items] + [end_st]
            extra_revs = {
                str(self.graph.edges[nxt.route_edges[r]]["station_id"])
                for r in nxt.reversal_edge_indices
                if self.graph.edges[nxt.route_edges[r]].get("station_id")
            }
            allow_yard = (
                nxt.service_type in ("ecs_pullout", "ecs_return")
                or nxt.service_class == "Freight"
                or new_dest_edge.get("role") == "yard"
                or end_edge.get("role") == "yard"
            )
            allow_shunt_rev = (
                nxt.service_type in ("shunt_to_pocket", "shunt_to_platform")
                or (nxt.service_type in ("ecs_pullout", "ecs_return") and orig_st == end_st)
            )
            end_role = end_edge.get("role", "platform")
            end_ok = self.graph.is_edge_compatible(end_eid, nxt.consist)

            start_set = set(start_cands)
            fallback_goals: List[str] = []
            if end_role == "yard":
                fallback_goals = self.graph.station_candidate_edges(
                    end_st, nxt.consist, allow_platform=False, allow_yard=True
                )
            elif end_role == "pocket":
                fallback_goals = self.graph.station_candidate_edges(
                    end_st, nxt.consist, allow_platform=False, allow_yard=True, allow_pocket=True
                )
            if not fallback_goals:
                fallback_goals = self.graph.station_candidate_edges(
                    end_st, nxt.consist, allow_platform=True, allow_yard=allow_yard, allow_pocket=True
                )
            fallback_goals = [e for e in fallback_goals if e not in start_set]

            goal_attempts: List[List[str]] = []
            if end_ok:
                goal_attempts.append([end_eid])
            if fallback_goals:
                goal_attempts.append(fallback_goals)
            if not goal_attempts:
                return None

            plan = None
            for g_ovr in goal_attempts:
                for se in start_cands:
                    cand_plan = self.graph.find_route(
                        stop_station_ids,
                        nxt.consist,
                        allow_yard_endpoints=allow_yard,
                        prefer_thru=nxt.service_class not in ("SBahn", "Regional"),
                        start_edge_override=[se],
                        goal_edge_override=g_ovr,
                        allow_pocket_endpoints=True,
                        extra_reversal_stations=extra_revs or None,
                        allow_shunt_reversals=allow_shunt_rev,
                    )
                    if cand_plan is not None and len(cand_plan.edge_ids) >= 2 and len(cand_plan.stop_edge_indices) == len(stop_station_ids):
                        plan = cand_plan
                        break
                if plan is not None:
                    break

            if plan is None:
                return None

            nxt_dwells: Dict[int, float] = {}
            nxt_sched_deps: Dict[int, float] = {}
            nxt_stop_stations: Dict[int, str] = {}
            for (old_idx, st_id), new_idx in zip(mid_items, plan.stop_edge_indices[1:-1]):
                nxt_dwells[new_idx] = nxt.stop_edge_dwells[old_idx]
                if old_idx in nxt.stop_edge_sched_dep:
                    nxt_sched_deps[new_idx] = nxt.stop_edge_sched_dep[old_idx]
                nxt_stop_stations[new_idx] = st_id

            updates.append((nxt, plan.edge_ids, nxt_dwells, nxt_sched_deps, nxt_stop_stations))
            cur_tr = nxt
            cur_old_dest = end_eid
            cur_new_dest = plan.edge_ids[-1]

        return updates

    def _plan_chained_next_leg(
        self, tr: TrainState, old_dest: str, new_dest: str
    ) -> Optional[Tuple[TrainState, List[str], Dict[int, float], Dict[int, float], Dict[int, str]]]:
        """Re-plans an unspawned chained next leg when a reroute changes `tr`'s arrival track."""
        chain_updates = self._plan_chained_chain(tr, old_dest, new_dest)
        if chain_updates is None:
            return None
        if not chain_updates:
            nxt = self.trains[tr.next_train_id]  # type: ignore[index]
            return (
                nxt,
                list(nxt.route_edges),
                dict(nxt.stop_edge_dwells),
                dict(nxt.stop_edge_sched_dep),
                dict(nxt.stop_edge_stations),
            )
        return chain_updates[0]

    def _apply_chain_updates(
        self,
        chain_updates: Optional[List[Tuple[TrainState, List[str], Dict[int, float], Dict[int, float], Dict[int, str]]]],
    ) -> None:
        if not chain_updates:
            return
        for nxt, nxt_edges, nxt_dwells, nxt_sched_deps, nxt_stop_stations in chain_updates:
            nxt_cum, nxt_acc = self._compute_cum_lengths(nxt_edges)
            nxt.route_edges = nxt_edges
            nxt.cum_edge_end_m = nxt_cum
            nxt.total_length_m = nxt_acc
            nxt.stop_edge_dwells = nxt_dwells
            nxt.stop_edge_sched_dep = nxt_sched_deps
            nxt.stop_edge_stations = nxt_stop_stations
            nxt.reversal_edge_indices = self._compute_reversal_indices(nxt_edges)

    def _remap_uncompleted_stops(
        self,
        tr: TrainState,
        new_edges: Sequence[str],
        suffix_start: int,
    ) -> Tuple[Dict[int, float], Dict[int, float], Dict[int, str]]:
        new_dwells: Dict[int, float] = {}
        new_sched_deps: Dict[int, float] = {}
        new_stop_stations: Dict[int, str] = {}
        search_cursor = suffix_start + 1
        for old_idx in sorted(tr.stop_edge_dwells.keys()):
            if old_idx in tr.completed_stops or old_idx < suffix_start:
                continue
            if old_idx == suffix_start and suffix_start > 0:
                new_dwells[suffix_start] = tr.stop_edge_dwells[old_idx]
                if old_idx in tr.stop_edge_sched_dep:
                    new_sched_deps[suffix_start] = tr.stop_edge_sched_dep[old_idx]
                if old_idx in tr.stop_edge_stations:
                    new_stop_stations[suffix_start] = tr.stop_edge_stations[old_idx]
                continue
            st_id = tr.stop_edge_stations.get(old_idx)
            if not st_id:
                continue
            matched_idx: Optional[int] = None
            fallback_idx: Optional[int] = None
            for k in range(search_cursor, len(new_edges) - 1):
                ed = self.graph.edges[new_edges[k]]
                if ed.get("station_id") == st_id:
                    if fallback_idx is None:
                        fallback_idx = k
                    if ed.get("role") in ("platform", "yard"):
                        matched_idx = k
                        break
            target_idx = matched_idx if matched_idx is not None else fallback_idx
            if target_idx is not None:
                new_dwells[target_idx] = tr.stop_edge_dwells[old_idx]
                if old_idx in tr.stop_edge_sched_dep:
                    new_sched_deps[target_idx] = tr.stop_edge_sched_dep[old_idx]
                new_stop_stations[target_idx] = st_id
                search_cursor = target_idx + 1
        return new_dwells, new_sched_deps, new_stop_stations

    def reassign_unspawned_route(self, train_id: str, new_route_edges: List[str]) -> bool:
        """
        Replaces the full route of an unspawned train (`scheduled`, `stabled`, or `turnaround`,
        prior to departure), e.g., when its origin platform or initial track was closed.
        Updates any reserved origin block and chained `waiting_inbound` legs atomically.
        """
        tr = self.trains.get(train_id)
        if (
            tr is None
            or tr.status not in ("scheduled", "stabled", "turnaround")
            or tr.actual_departure_sec is not None
            or tr.edge_idx != 0
            or not new_route_edges
        ):
            return False

        for i, eid in enumerate(new_route_edges):
            if not self.graph.is_edge_compatible(eid, tr.consist):
                return False
            if i + 1 < len(new_route_edges):
                if (eid, new_route_edges[i + 1]) not in self.graph.transition_map:
                    return False

        new_first_bid = self.graph.block_of_edge.get(new_route_edges[0])
        need_origin_lock = tr.status in ("stabled", "turnaround") or bool(tr.reserved_blocks)
        if need_origin_lock and new_first_bid:
            if new_first_bid not in tr.reserved_blocks:
                if not self.interlocking.can_reserve_block(tr.train_id, new_first_bid):
                    return False

        chain_updates = None
        old_dest = tr.route_edges[-1]
        new_dest = new_route_edges[-1]
        if self.chain_rakes and tr.next_train_id and tr.next_train_id in self.trains and new_dest != old_dest:
            chain_updates = self._plan_chained_chain(tr, old_dest, new_dest)
            if chain_updates is None:
                return False

        cum, acc = self._compute_cum_lengths(new_route_edges)
        new_dwells, new_sched_deps, new_stop_stations = self._remap_uncompleted_stops(tr, new_route_edges, 0)

        if need_origin_lock:
            for bid in list(tr.reserved_blocks):
                if bid != new_first_bid:
                    self.interlocking.release_block(tr.train_id, bid)
            kept: List[str] = [b for b in tr.reserved_blocks if b == new_first_bid]
            if new_first_bid and new_first_bid not in kept:
                if not self.interlocking.reserve_block(tr.train_id, new_first_bid):
                    return False
                kept.append(new_first_bid)
            tr.reserved_blocks = kept

        tr.route_edges = list(new_route_edges)
        tr.cum_edge_end_m = cum
        tr.total_length_m = acc
        tr.stop_edge_dwells = new_dwells
        tr.stop_edge_sched_dep = new_sched_deps
        tr.stop_edge_stations = new_stop_stations
        tr.reversal_edge_indices = self._compute_reversal_indices(new_route_edges)
        self._apply_chain_updates(chain_updates)
        return True

    def reroute_train(
        self,
        train_id: str,
        new_route_edges: List[str],
        skip_stations: Optional[Set[str]] = None,
        short_turn_station: Optional[str] = None,
    ) -> bool:
        """
        Replaces upcoming route edges from the current edge onward after validating
        graph connectivity, consist compatibility, remaining station dwells, and block locks.
        Optionally removes skipped intermediate stations or truncates to `short_turn_station`.
        """
        tr = self.trains.get(train_id)
        if tr is None or tr.status in ("completed", "cancelled") or not new_route_edges:
            return False
        cur_edge = tr.route_edges[tr.edge_idx]
        if new_route_edges[0] != cur_edge:
            return False

        # Validate consist compatibility & continuous transitions along new_route_edges
        for i, eid in enumerate(new_route_edges):
            if not self.graph.is_edge_compatible(eid, tr.consist):
                return False
            if i + 1 < len(new_route_edges):
                if (eid, new_route_edges[i + 1]) not in self.graph.transition_map:
                    return False

        prefix = tr.route_edges[:tr.edge_idx]
        updated_edges = prefix + list(new_route_edges)

        # Temporarily filter out skipped or post-short-turn stops before remapping
        orig_dwells = dict(tr.stop_edge_dwells)
        orig_sched = dict(tr.stop_edge_sched_dep)
        orig_stns = dict(tr.stop_edge_stations)
        if skip_stations:
            for idx in list(tr.stop_edge_dwells.keys()):
                if idx > tr.edge_idx and tr.stop_edge_stations.get(idx) in skip_stations:
                    tr.stop_edge_dwells.pop(idx, None)
                    tr.stop_edge_sched_dep.pop(idx, None)
                    tr.stop_edge_stations.pop(idx, None)
        if short_turn_station:
            # Drop all remaining stops at/after short_turn_station (train terminates there)
            found_turn = False
            for idx in sorted(tr.stop_edge_dwells.keys()):
                if idx <= tr.edge_idx:
                    continue
                st_here = tr.stop_edge_stations.get(idx)
                if st_here == short_turn_station:
                    found_turn = True
                if found_turn or st_here == short_turn_station:
                    tr.stop_edge_dwells.pop(idx, None)
                    tr.stop_edge_sched_dep.pop(idx, None)
                    tr.stop_edge_stations.pop(idx, None)

        chain_updates = None
        old_dest = tr.route_edges[-1]
        new_dest = updated_edges[-1]
        if (
            not short_turn_station
            and self.chain_rakes
            and tr.next_train_id
            and tr.next_train_id in self.trains
            and new_dest != old_dest
        ):
            chain_updates = self._plan_chained_chain(tr, old_dest, new_dest)
            if chain_updates is None:
                tr.stop_edge_dwells = orig_dwells
                tr.stop_edge_sched_dep = orig_sched
                tr.stop_edge_stations = orig_stns
                return False

        cum, acc = self._compute_cum_lengths(updated_edges)
        suffix_start = tr.edge_idx
        new_dwells, new_sched_deps, new_stop_stations = self._remap_uncompleted_stops(tr, updated_edges, suffix_start)

        # Keep already-visited prefix blocks (until tail clears them) and blocks present ahead;
        # immediately release any ahead-only blocks from the superseded old route.
        tail_m = max(0.0, tr.dist_along_route_m - float(tr.consist["total_length_m"]))
        tail_idx = max(0, bisect_left(cum, tail_m) - 1) if cum else 0
        needed_blocks: Set[str] = set()
        for k in range(tail_idx, len(updated_edges)):
            bid = self.graph.block_of_edge.get(updated_edges[k])
            if bid:
                needed_blocks.add(bid)

        kept_blocks: List[str] = []
        for bid in tr.reserved_blocks:
            if bid in needed_blocks:
                kept_blocks.append(bid)
            else:
                self.interlocking.release_block(tr.train_id, bid)

        tr.route_edges = updated_edges
        tr.cum_edge_end_m = cum
        tr.total_length_m = acc
        tr.stop_edge_dwells = new_dwells
        tr.stop_edge_sched_dep = new_sched_deps
        tr.stop_edge_stations = new_stop_stations
        tr.completed_stops = {idx for idx in tr.completed_stops if idx <= suffix_start}
        tr.completed_reversals = {idx for idx in tr.completed_reversals if idx <= suffix_start}
        tr.reversal_edge_indices = self._compute_reversal_indices(updated_edges)
        tr.reserved_blocks = kept_blocks
        if skip_stations:
            for s in sorted(skip_stations):
                if s not in tr.skipped_stops:
                    tr.skipped_stops.append(s)
        if short_turn_station:
            tr.dest_station = short_turn_station
            tr.short_turned_at = short_turn_station
            tr.next_train_id = None
        else:
            self._apply_chain_updates(chain_updates)
        return True

    def _edge_index_for_dist(self, tr: TrainState, dist_m: float) -> int:
        idx = bisect_left(tr.cum_edge_end_m, dist_m - 1e-6, lo=tr.edge_idx)
        if idx >= len(tr.route_edges):
            return len(tr.route_edges) - 1
        return idx

    def _block_end_route_m(self, tr: TrainState, start_edge_idx: int, block_id: str) -> float:
        end_m = tr.cum_edge_end_m[start_edge_idx]
        for idx in range(start_edge_idx + 1, len(tr.route_edges)):
            if self.graph.block_of_edge.get(tr.route_edges[idx]) == block_id:
                end_m = tr.cum_edge_end_m[idx]
            else:
                break
        return end_m

    def _reserved_cleared_until_m(self, tr: TrainState) -> float:
        """Computes furthest route_m covered by already-reserved blocks starting from edge_idx."""
        cur_bid = self.graph.block_of_edge.get(tr.route_edges[tr.edge_idx])
        if cur_bid and cur_bid not in tr.reserved_blocks:
            return tr.dist_along_route_m
        reserved_set = set(tr.reserved_blocks)
        cleared_until_m = tr.cum_edge_end_m[tr.edge_idx]
        idx = tr.edge_idx
        while idx < len(tr.route_edges):
            bid = self.graph.block_of_edge.get(tr.route_edges[idx])
            if bid and bid not in reserved_set:
                break
            if bid:
                cleared_until_m = max(cleared_until_m, self._block_end_route_m(tr, idx, bid))
            else:
                cleared_until_m = max(cleared_until_m, tr.cum_edge_end_m[idx])
            idx += 1
        return cleared_until_m

    def _conflict_groups_for_block(self, tr: TrainState, start_edge_idx: int, block_id: str) -> Tuple[str, ...]:
        """Collects switch/throat conflict groups on entry to and inside `block_id` along `tr.route_edges`."""
        cgs: List[str] = []
        seen: Set[str] = set()
        if start_edge_idx > 0:
            cg_in = self.graph.transition_conflict_groups.get(
                (tr.route_edges[start_edge_idx - 1], tr.route_edges[start_edge_idx])
            )
            if cg_in and cg_in not in seen:
                seen.add(cg_in)
                cgs.append(cg_in)
        idx = start_edge_idx
        while idx + 1 < len(tr.route_edges):
            if self.graph.block_of_edge.get(tr.route_edges[idx]) != block_id:
                break
            if self.graph.block_of_edge.get(tr.route_edges[idx + 1]) != block_id:
                break
            cg_mid = self.graph.transition_conflict_groups.get((tr.route_edges[idx], tr.route_edges[idx + 1]))
            if cg_mid and cg_mid not in seen:
                seen.add(cg_mid)
                cgs.append(cg_mid)
            idx += 1
        return tuple(cgs)

    def _resource_id_for_edge(self, eid: str) -> Optional[str]:
        bid = self.graph.block_of_edge.get(eid)
        if not bid:
            return None
        kb = self.graph.blocks_by_id.get(bid)
        return str(kb.get("resource_id") or bid) if kb else bid

    def _other_train_edge_on_resource(self, other_tr: TrainState, rid: str) -> Optional[str]:
        """Finds the directed edge on `other_tr.route_edges` closest to `edge_idx` mapping to `rid`."""
        best_eid: Optional[str] = None
        best_dist = 10**9
        lo = max(0, other_tr.edge_idx - 32)
        for idx in range(lo, len(other_tr.route_edges)):
            oe = other_tr.route_edges[idx]
            if self._resource_id_for_edge(oe) == rid:
                d = abs(idx - other_tr.edge_idx)
                if d < best_dist:
                    best_dist = d
                    best_eid = oe
                    if d == 0:
                        break
        return best_eid

    def _single_track_opposing_occupied(self, tr: TrainState, start_idx: int) -> bool:
        """
        Prevents opposing trains from entering the same single-track token section,
        forced single-track outage span, or wrong-line Gleiswechselbetrieb corridor span.
        """
        if start_idx >= len(tr.route_edges):
            return False
        bid0 = self.graph.block_of_edge.get(tr.route_edges[start_idx])
        k0 = start_idx
        span_token: Optional[str] = None
        while k0 < len(tr.route_edges) and self.graph.block_of_edge.get(tr.route_edges[k0]) == bid0:
            span_token = self.graph.corridor_rail_span.get(tr.route_edges[k0])
            if span_token is not None:
                break
            k0 += 1
        else:
            return False

        e0 = tr.route_edges[k0]
        if not span_token:
            return False

        # Only enforce directional span lock when first entering this corridor rail span
        if k0 > 0 and self.graph.corridor_rail_span.get(tr.route_edges[k0 - 1]) == span_token:
            return False

        e0_obj = self.graph.edges[e0]
        is_wrong_line = e0_obj.get("nominal_direction") is False
        is_single_track = e0 in self.graph.single_track_edge_span
        is_forced_st = e0 in self.graph.forced_single_track_edges

        # Map resource_id -> expected same-direction edge along tr.route_edges
        check_rids: Dict[str, str] = {}
        k = k0
        crossed_junction = False
        exited_junc_span: Optional[str] = None
        while k < len(tr.route_edges):
            ke = tr.route_edges[k]
            ke_obj = self.graph.edges[ke]
            ke_span = self.graph.corridor_rail_span.get(ke)

            if ke_span == span_token and not crossed_junction:
                pass
            elif is_wrong_line or is_single_track:
                if ke_obj.get("station_id") or "_lp" in ke:
                    break
                if ke_obj.get("junction_id"):
                    crossed_junction = True
                elif ke_obj.get("nominal_direction") is False or ke in self.graph.single_track_edge_span:
                    pass
                elif crossed_junction and is_forced_st and ke_span is not None:
                    # Also guard the immediately connected post-junction corridor span against opposing wrong-line traffic
                    if exited_junc_span is None:
                        exited_junc_span = ke_span
                    elif ke_span != exited_junc_span:
                        break
                else:
                    break
            else:
                break

            rid = self._resource_id_for_edge(ke)
            if rid and rid not in check_rids:
                check_rids[rid] = ke
            k += 1

        for rid, my_eid in check_rids.items():
            owner_id = self.interlocking.resource_owner.get(rid)
            if not owner_id or owner_id == tr.train_id:
                continue
            other_tr = self.trains.get(owner_id)
            if other_tr is None:
                return True
            other_eid = self._other_train_edge_on_resource(other_tr, rid)
            if other_eid is None or other_eid != my_eid:
                return True
        return False

    def _try_reserve_ahead(self, tr: TrainState) -> float:
        """
        Reserves blocks up to safe braking distance + overlap ahead of train.
        Returns the furthest cleared route distance (m) the train is authorized to reach.
        """
        cur_e = self.graph.edges[tr.route_edges[tr.edge_idx]]
        braking_m = compute_braking_distance_m(tr.consist, tr.speed_mps, float(cur_e.get("grade_pct", 0.0)))
        need_until_m = min(tr.total_length_m, tr.dist_along_route_m + braking_m + 140.0)

        # Ensure current block is reserved
        cur_bid = self.graph.block_of_edge.get(tr.route_edges[tr.edge_idx])
        if cur_bid and cur_bid not in tr.reserved_blocks:
            cgs = self._conflict_groups_for_block(tr, tr.edge_idx, cur_bid)
            if not self.interlocking.reserve_block(tr.train_id, cur_bid, conflict_groups=cgs):
                return tr.dist_along_route_m
            tr.reserved_blocks.append(cur_bid)

        cleared_until_m = tr.cum_edge_end_m[tr.edge_idx]
        idx = tr.edge_idx
        while idx < len(tr.route_edges):
            eid = tr.route_edges[idx]
            bid = self.graph.block_of_edge.get(eid)
            if bid:
                if bid not in tr.reserved_blocks:
                    if tr.cum_edge_end_m[idx - 1] >= need_until_m if idx > 0 else False:
                        break
                    # Before entering any single-track token section, verify no opposing train occupies it.
                    if self._single_track_opposing_occupied(tr, idx):
                        return cleared_until_m
                    b_obj = self.graph.blocks_by_id.get(bid)
                    b_edges = b_obj["edge_ids"] if b_obj else (eid,)
                    last_b_edge = self.graph.edges.get(b_edges[-1])
                    throat_st_id: Optional[str] = None
                    if (
                        last_b_edge
                        and last_b_edge.get("station_id")
                        and last_b_edge.get("role") in ("approach", "turnout_lead", "crossover")
                    ):
                        throat_st_id = last_b_edge["station_id"]
                    if throat_st_id is not None:
                        # Atomic station-throat route reservation (Home->Platform or Starter->Mainline):
                        # reserve all consecutive throat blocks at `throat_st_id` plus the landing block atomically,
                        # so trains never enter a bidirectional throat ladder halfway and deadlock nose-to-nose.
                        chain_blocks: List[Tuple[str, Tuple[str, ...]]] = []
                        seen_chain: Set[str] = set()
                        k = idx
                        entered_throat = False
                        while k < len(tr.route_edges):
                            ke = tr.route_edges[k]
                            ke_obj = self.graph.edges[ke]
                            kbid = self.graph.block_of_edge.get(ke)
                            if kbid and kbid not in tr.reserved_blocks and kbid not in seen_chain:
                                seen_chain.add(kbid)
                                chain_blocks.append((kbid, self._conflict_groups_for_block(tr, k, kbid)))
                            in_this_throat = (
                                ke_obj.get("station_id") == throat_st_id
                                and ke_obj.get("role") in ("approach", "turnout_lead", "crossover")
                            )
                            if in_this_throat:
                                entered_throat = True
                            elif entered_throat:
                                # Landed on target platform/yard/pocket/thru or open mainline block after throat
                                if self._single_track_opposing_occupied(tr, k):
                                    return cleared_until_m
                                break
                            k += 1

                        reserved_now: List[str] = []
                        ok = True
                        for cbid, ccgs in chain_blocks:
                            if not self.interlocking.reserve_block(tr.train_id, cbid, conflict_groups=ccgs):
                                ok = False
                                break
                            reserved_now.append(cbid)
                        if not ok:
                            for rbid in reserved_now:
                                self.interlocking.release_block(tr.train_id, rbid)
                            return cleared_until_m
                        tr.reserved_blocks.extend(reserved_now)
                        idx = min(k, len(tr.route_edges) - 1)
                        last_bid = self.graph.block_of_edge.get(tr.route_edges[idx])
                        if last_bid:
                            cleared_until_m = max(cleared_until_m, self._block_end_route_m(tr, idx, last_bid))
                        else:
                            cleared_until_m = max(cleared_until_m, tr.cum_edge_end_m[idx])
                    else:
                        cgs = self._conflict_groups_for_block(tr, idx, bid)
                        if not self.interlocking.reserve_block(tr.train_id, bid, conflict_groups=cgs):
                            return cleared_until_m
                        tr.reserved_blocks.append(bid)
                        cleared_until_m = max(cleared_until_m, self._block_end_route_m(tr, idx, bid))
                else:
                    cleared_until_m = max(cleared_until_m, self._block_end_route_m(tr, idx, bid))
            else:
                cleared_until_m = max(cleared_until_m, tr.cum_edge_end_m[idx])
            if cleared_until_m >= need_until_m:
                break
            idx += 1
        return cleared_until_m

    def _release_cleared_blocks(self, tr: TrainState) -> None:
        if len(tr.reserved_blocks) <= 1:
            return
        tail_m = max(0.0, tr.dist_along_route_m - float(tr.consist["total_length_m"]))
        cur_bid = self.graph.block_of_edge.get(tr.route_edges[tr.edge_idx])
        tail_idx = bisect_left(tr.cum_edge_end_m, tail_m - 10.0)
        lo_scan = max(0, tail_idx - 6)

        still_kept: List[str] = []
        active_tail_blocks: Set[str] = set()
        for idx in range(lo_scan, min(len(tr.route_edges), tr.edge_idx + 1)):
            bid = self.graph.block_of_edge.get(tr.route_edges[idx])
            if bid and tr.cum_edge_end_m[idx] >= tail_m - 5.0:
                active_tail_blocks.add(bid)

        reserved_set = set(tr.reserved_blocks)
        ahead_blocks: Set[str] = set()
        for k in range(tr.edge_idx + 1, len(tr.route_edges)):
            b = self.graph.block_of_edge.get(tr.route_edges[k])
            if b:
                if b not in reserved_set:
                    break
                ahead_blocks.add(b)

        for bid in tr.reserved_blocks:
            if bid == cur_bid or bid in active_tail_blocks or bid in ahead_blocks:
                still_kept.append(bid)
            else:
                # Double-check whether bid lies completely behind tail_m within recent span
                max_m = -1.0
                for idx in range(tr.edge_idx, -1, -1):
                    if self.graph.block_of_edge.get(tr.route_edges[idx]) == bid:
                        max_m = max(max_m, tr.cum_edge_end_m[idx])
                        break
                if max_m < 0.0:
                    still_kept.append(bid)
                elif tail_m > max_m + 5.0:
                    self.interlocking.release_block(tr.train_id, bid)
                else:
                    still_kept.append(bid)
        tr.reserved_blocks = still_kept

    def _upcoming_speed_restriction_target(
        self,
        tr: TrainState,
        c_vmax: float,
        grade: float,
        base_decel: float,
        step_dt: float,
    ) -> Optional[float]:
        """Checks ahead within braking distance for lower downstream edge or turnout speed limits."""
        if tr.speed_mps <= 0.5:
            return None
        eff_decel = max(0.15, base_decel + GRAVITY_MPS2 * (grade / 100.0))
        max_lookahead_m = ((tr.speed_mps * tr.speed_mps) / (2.0 * eff_decel)) * 1.15 + tr.speed_mps * step_dt + 15.0
        target_v: Optional[float] = None

        n_edges = len(tr.route_edges)
        for j in range(tr.edge_idx, n_edges - 1):
            b_m = tr.cum_edge_end_m[j]
            d_to_b = b_m - tr.dist_along_route_m
            if d_to_b > max_lookahead_m:
                break
            e_curr = tr.route_edges[j]
            e_next = tr.route_edges[j + 1]
            nxt_v = min(c_vmax, float(self.graph.edges[e_next]["max_speed_mps"]))
            tr_rec = self.graph.transition_map.get((e_curr, e_next))
            if tr_rec and "reversal" in tr_rec.get("type", ""):
                v_bound = 0.0
            else:
                tr_v = float(tr_rec["max_speed_mps"]) if (tr_rec and float(tr_rec.get("max_speed_mps", 0.0)) > 0.0) else nxt_v
                v_bound = min(nxt_v, tr_v)

            if v_bound < tr.speed_mps - 0.2:
                d_req = ((tr.speed_mps * tr.speed_mps - v_bound * v_bound) / (2.0 * eff_decel)) * 1.12
                if d_to_b <= max(tr.speed_mps * step_dt + 2.0, d_req):
                    if target_v is None or v_bound < target_v:
                        target_v = v_bound
        return target_v

    def _detect_collisions(self, active_list: Sequence[TrainState]) -> None:
        """Detects physical spatial overlaps on shared track segments across active and stabled trains."""
        canon_spans: Dict[Tuple[str, str], List[Tuple[str, float, float]]] = {}
        current_pairs: Set[Tuple[str, str]] = set()

        def _record_span(owner_key: str, eid: str, local_lo: float, local_hi: float) -> None:
            e = self.graph.edges[eid]
            e_len = float(e["length_m"])
            rev_eid = e.get("reverse_edge_id") or eid
            canon = (eid, rev_eid) if eid <= rev_eid else (rev_eid, eid)
            if eid != canon[0]:
                canon_lo = e_len - local_hi
                canon_hi = e_len - local_lo
            else:
                canon_lo, canon_hi = local_lo, local_hi
            bucket = canon_spans.setdefault(canon, [])
            for other_id, o_lo, o_hi in bucket:
                if other_id != owner_key and min(canon_hi, o_hi) - max(canon_lo, o_lo) > 0.5:
                    pair = (owner_key, other_id) if owner_key < other_id else (other_id, owner_key)
                    current_pairs.add(pair)
            bucket.append((owner_key, canon_lo, canon_hi))

        for tr in active_list:
            # Skip trains waiting off-track to enter their origin block
            if tr.actual_departure_sec is None and not tr.reserved_blocks:
                continue
            consist_len = float(tr.consist["total_length_m"])
            head_m = tr.dist_along_route_m
            tail_m = max(0.0, head_m - consist_len)
            start_idx = bisect_left(tr.cum_edge_end_m, tail_m + 1e-6)
            owner_key = tr.assigned_rake if (self.chain_rakes and tr.assigned_rake) else tr.train_id
            for idx in range(min(start_idx, tr.edge_idx), min(len(tr.route_edges), tr.edge_idx + 1)):
                eid = tr.route_edges[idx]
                e = self.graph.edges[eid]
                e_len = float(e["length_m"])
                e_end = tr.cum_edge_end_m[idx]
                e_start = e_end - e_len
                if e_end <= tail_m - 1e-6 and head_m > 0.0:
                    continue
                if e_start > head_m + 1e-6:
                    break

                local_lo = max(0.0, tail_m - e_start)
                local_hi = min(e_len, head_m - e_start)
                if idx == 0 and head_m < consist_len and tr.reserved_blocks:
                    local_lo, local_hi = 0.0, min(e_len, max(head_m, min(e_len, consist_len)))
                elif local_hi <= local_lo + 0.1:
                    continue
                _record_span(owner_key, eid, local_lo, local_hi)

        for rk_id, st_info in self.stabled_rakes_at_end.items():
            eid = st_info["edge_id"]
            e_len = float(self.graph.edges[eid]["length_m"])
            _record_span(rk_id, eid, 0.0, min(e_len, float(st_info["length_m"])))

        new_collisions = current_pairs - self._active_collision_pairs
        if new_collisions:
            self.collisions += len(new_collisions)
        self._active_collision_pairs = current_pairs

    def _handoff_to_next_leg(self, tr: TrainState) -> None:
        """Transfers physical track occupancy from a completed leg to its next chained leg or final stabling."""
        dest_eid = tr.route_edges[-1]
        dest_bid = self.graph.block_of_edge.get(dest_eid)
        self.interlocking.release_all_for_train(tr.train_id)
        tr.reserved_blocks.clear()

        if tr.next_train_id and tr.next_train_id in self.trains:
            nxt = self.trains[tr.next_train_id]
            nxt_bid = self.graph.block_of_edge.get(nxt.route_edges[0])
            if nxt_bid and self.interlocking.reserve_block(nxt.train_id, nxt_bid):
                nxt.reserved_blocks.append(nxt_bid)
            if tr.service_type in ("ecs_pullout", "shunt_to_platform"):
                turn_wait = float(nxt.consist.get("pre_departure_prep_sec", 120.0))
            elif tr.service_type == "revenue" and nxt.service_type in ("shunt_to_pocket", "ecs_return"):
                turn_wait = float(tr.consist.get("post_arrival_clear_sec", 120.0))
            else:
                turn_wait = float(nxt.consist.get("min_turnaround_sec", 300.0))
            nxt.hold_until_sec = max(nxt.hold_until_sec, self.time_sec + turn_wait)
            nxt.status = "turnaround"
        elif self.chain_rakes and tr.assigned_rake:
            # Keep final stabling track physically occupied in depot/yard after cycle ends
            stabled_owner = f"rake_stabled:{tr.assigned_rake}"
            if dest_bid:
                self.interlocking.reserve_block(stabled_owner, dest_bid)
            self.stabled_rakes_at_end[tr.assigned_rake] = {
                "edge_id": dest_eid,
                "block_id": dest_bid,
                "length_m": tr.consist_length_m,
                "station_id": tr.dest_station,
                "supported_voltages": tuple(tr.consist.get("supported_voltages", ("15kV_AC",))),
                "track_gauge_mm": tr.consist.get("track_gauge_mm", 1435),
                "servicing_until_sec": self.time_sec + float(tr.consist.get("servicing_sec", 1800.0)),
            }

    def step(self, dt: Optional[float] = None) -> None:
        step_dt = self.dt_sec if dt is None else float(dt)
        self.time_sec += step_dt

        on_track_resting: List[TrainState] = []
        due_trains: List[TrainState] = []
        for tr in self.trains.values():
            if tr.status in ("completed", "cancelled", "waiting_inbound"):
                continue
            if tr.status in ("stabled", "turnaround"):
                if self.time_sec >= max(tr.scheduled_departure_sec, tr.hold_until_sec):
                    due_trains.append(tr)
                else:
                    on_track_resting.append(tr)
                continue
            if tr.status == "scheduled":
                if self.time_sec >= max(tr.scheduled_departure_sec, tr.hold_until_sec):
                    due_trains.append(tr)
                continue
            due_trains.append(tr)

        due_trains.sort(key=lambda x: (x.priority, x.scheduled_departure_sec, x.train_id))

        active_trains = len(due_trains)
        any_progress = False
        post_active: List[TrainState] = list(on_track_resting)

        for tr in due_trains:
            if tr.status in ("scheduled", "stabled", "turnaround"):
                first_bid = self.graph.block_of_edge.get(tr.route_edges[0])
                if first_bid and first_bid not in tr.reserved_blocks:
                    cgs0 = self._conflict_groups_for_block(tr, 0, first_bid)
                    if not self.interlocking.reserve_block(tr.train_id, first_bid, conflict_groups=cgs0):
                        if tr.status == "scheduled":
                            tr.status = "held"
                        post_active.append(tr)
                        continue
                    tr.reserved_blocks.append(first_bid)
                tr.status = "running"
                tr.actual_departure_sec = self.time_sec
                any_progress = True

            post_active.append(tr)
            if tr.status == "broken_down":
                if self.time_sec >= tr.breakdown_until_sec:
                    tr.status = "running"
                    any_progress = True
                else:
                    continue

            if tr.status == "held":
                if self.time_sec < tr.hold_until_sec:
                    continue
                first_bid = self.graph.block_of_edge.get(tr.route_edges[tr.edge_idx])
                if first_bid and first_bid not in tr.reserved_blocks:
                    cgs_h = self._conflict_groups_for_block(tr, tr.edge_idx, first_bid)
                    if not self.interlocking.reserve_block(tr.train_id, first_bid, conflict_groups=cgs_h):
                        continue
                    tr.reserved_blocks.append(first_bid)
                tr.status = "running"
                if tr.actual_departure_sec is None:
                    tr.actual_departure_sec = self.time_sec
                any_progress = True

            if tr.status in ("dwelling", "reversing"):
                tr.dwell_remaining_sec -= step_dt
                if tr.dwell_remaining_sec <= 0.0 and self.time_sec >= tr.hold_until_sec:
                    tr.dwell_remaining_sec = 0.0
                    tr.status = "running"
                any_progress = True
                continue

            # Running physics step
            is_held_at_signal = self.time_sec < tr.hold_until_sec
            if is_held_at_signal:
                cleared_until_m = self._reserved_cleared_until_m(tr)
            else:
                cleared_until_m = self._try_reserve_ahead(tr)

            cur_edge = self.graph.edges[tr.route_edges[tr.edge_idx]]
            c_vmax = float(tr.consist["max_speed_mps"])
            if tr.service_type in ("shunt_to_pocket", "shunt_to_platform"):
                c_vmax = min(c_vmax, float(tr.consist.get("shunt_speed_mps", 11.11)))
            edge_vmax = min(c_vmax, float(cur_edge["max_speed_mps"]))

            # Look for upcoming stop edge, reversal boundary, or end of movement authority
            next_stop_m = tr.total_length_m
            for s_idx in sorted(tr.stop_edge_dwells.keys()):
                if s_idx >= tr.edge_idx and s_idx not in tr.completed_stops:
                    next_stop_m = min(next_stop_m, tr.cum_edge_end_m[s_idx])
                    break
            for r_idx in sorted(tr.reversal_edge_indices):
                if r_idx >= tr.edge_idx and r_idx not in tr.completed_reversals:
                    next_stop_m = min(next_stop_m, tr.cum_edge_end_m[r_idx])
                    break
            target_limit_m = min(cleared_until_m, next_stop_m)
            rem_dist = max(0.0, target_limit_m - tr.dist_along_route_m)

            grade = float(cur_edge.get("grade_pct", 0.0))
            neutral = bool(cur_edge.get("neutral_section", False))
            req_brake_m = compute_braking_distance_m(tr.consist, tr.speed_mps, grade, safety_factor=1.12)
            base_decel = float(tr.consist.get("service_decel_mps2", 0.9))
            eff_decel = max(0.15, base_decel + GRAVITY_MPS2 * (grade / 100.0))

            if is_held_at_signal:
                # Smoothly decelerate to rest over already-reserved distance; do not creep when stopped
                if tr.speed_mps <= 0.01 or rem_dist <= 0.01:
                    v_new = 0.0
                else:
                    v_new = max(0.0, tr.speed_mps - eff_decel * step_dt)
            elif rem_dist <= 0.01:
                v_new = 0.0
            elif rem_dist <= max(4.0, req_brake_m):
                v_new = max(0.0, tr.speed_mps - eff_decel * step_dt)
                if v_new < 0.8 and rem_dist > 0.01:
                    v_new = min(1.5, rem_dist / step_dt)
            elif tr.speed_mps > edge_vmax + 0.2:
                v_new = max(edge_vmax, tr.speed_mps - eff_decel * step_dt)
            else:
                turnout_target_v = self._upcoming_speed_restriction_target(tr, c_vmax, grade, base_decel, step_dt)
                if turnout_target_v is not None and tr.speed_mps > turnout_target_v:
                    v_new = max(turnout_target_v, tr.speed_mps - eff_decel * step_dt)
                else:
                    a_net = compute_net_accel_mps2(tr.consist, tr.speed_mps, grade, neutral)
                    v_new = min(edge_vmax, max(0.0, tr.speed_mps + a_net * step_dt))

            # Ensure train never overruns movement authority
            ds = 0.5 * (tr.speed_mps + v_new) * step_dt
            if ds > rem_dist:
                ds = rem_dist
                v_new = 0.0

            tr.speed_mps = v_new
            tr.dist_along_route_m += ds
            if ds > 0.01:
                any_progress = True

            tr.edge_idx = self._edge_index_for_dist(tr, tr.dist_along_route_m)
            self._release_cleared_blocks(tr)

            # Check scheduled intermediate station stop or cab-swap reversal boundary
            hit_stop = tr.edge_idx in tr.stop_edge_dwells and tr.edge_idx not in tr.completed_stops
            hit_rev = tr.edge_idx in tr.reversal_edge_indices and tr.edge_idx not in tr.completed_reversals
            if (hit_stop or hit_rev) and tr.dist_along_route_m >= tr.cum_edge_end_m[tr.edge_idx] - 2.0:
                tr.speed_mps = 0.0
                dwell_req = 0.0
                if hit_stop:
                    tr.completed_stops.add(tr.edge_idx)
                    min_dwell = tr.stop_edge_dwells[tr.edge_idx]
                    sched_dep = tr.stop_edge_sched_dep.get(tr.edge_idx, self.time_sec + min_dwell)
                    dwell_req = max(dwell_req, min_dwell, sched_dep - self.time_sec)
                    tr.status = "dwelling"
                if hit_rev:
                    tr.completed_reversals.add(tr.edge_idx)
                    cab_rev = float(tr.consist.get("cab_reversal_sec", 90.0))
                    dwell_req = max(dwell_req, cab_rev)
                    if not hit_stop:
                        tr.status = "reversing"
                tr.dwell_remaining_sec = dwell_req
                continue

            # Check arrival at final destination
            if tr.dist_along_route_m >= tr.total_length_m - 1.0:
                tr.status = "completed"
                tr.speed_mps = 0.0
                tr.actual_arrival_sec = self.time_sec
                tr.delay_sec = max(0.0, self.time_sec - tr.scheduled_arrival_sec)
                self._handoff_to_next_leg(tr)

        active_for_col = [t for t in post_active if t.status not in ("completed", "cancelled")]
        if len(active_for_col) > 1 or (active_for_col and self.stabled_rakes_at_end):
            self._detect_collisions(active_for_col)

        if any_progress or active_trains == 0:
            self._last_progress_sec = self.time_sec
            self._deadlock_flagged = False
        elif not self._deadlock_flagged and (self.time_sec - self._last_progress_sec) >= self.deadlock_timeout_sec:
            self.deadlocks += 1
            self._deadlock_flagged = True

    def run_until_complete(self, max_steps: Optional[int] = None) -> Dict[str, Any]:
        steps = 0
        while self.time_sec < self.end_sec:
            if max_steps is not None and steps >= max_steps:
                break
            if all(t.status in ("completed", "cancelled") for t in self.trains.values()):
                break
            self.step()
            steps += 1
        return self.summary()

    def summary(self) -> Dict[str, Any]:
        done = [t for t in self.trains.values() if t.status == "completed"]
        cancelled = [t for t in self.trains.values() if t.status == "cancelled"]
        rev_done = [t for t in done if t.service_type == "revenue"]
        delays = [t.delay_sec for t in (rev_done if rev_done else done)]
        on_time = sum(1 for d in delays if d <= 180.0)
        return {
            "time_sec": round(self.time_sec, 1),
            "total_trains": len(self.trains),
            "completed_trains": len(done),
            "cancelled_trains": len(cancelled),
            "revenue_completed": len(rev_done),
            "active_trains": sum(1 for t in self.trains.values() if t.status not in ("scheduled", "waiting_inbound", "completed", "cancelled")),
            "scheduled_remaining": sum(1 for t in self.trains.values() if t.status in ("scheduled", "waiting_inbound")),
            "stabled_rakes": len(self.stabled_rakes_at_end) + sum(1 for t in self.trains.values() if t.status == "stabled"),
            "collisions": self.collisions,
            "deadlocks": self.deadlocks,
            "mean_delay_sec": round(sum(delays) / len(delays), 2) if delays else 0.0,
            "on_time_pct": round((on_time / len(delays)) * 100.0, 2) if delays else 100.0,
        }

    def telemetry_snapshot(self) -> List[Dict[str, Any]]:
        out = []
        for tr in self.trains.values():
            if tr.status in ("scheduled", "waiting_inbound", "completed", "cancelled"):
                continue
            out.append({
                "train_id": tr.train_id,
                "assigned_rake": tr.assigned_rake,
                "service_type": tr.service_type,
                "service_class": tr.service_class,
                "status": tr.status,
                "edge_id": tr.route_edges[tr.edge_idx],
                "speed_mps": round(tr.speed_mps, 2),
                "dist_m": round(tr.dist_along_route_m, 1),
                "origin": tr.origin_station,
                "destination": tr.dest_station,
            })
        for rk_id, st_info in self.stabled_rakes_at_end.items():
            status_lbl = "servicing" if self.time_sec < st_info["servicing_until_sec"] else "stabled"
            out.append({
                "train_id": rk_id,
                "assigned_rake": rk_id,
                "service_type": "stabling",
                "service_class": "Stabled",
                "status": status_lbl,
                "edge_id": st_info["edge_id"],
                "speed_mps": 0.0,
                "dist_m": 0.0,
                "origin": st_info["station_id"],
                "destination": st_info["station_id"],
            })
        return out
