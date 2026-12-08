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

    # Dynamic simulation state
    status: str = "scheduled"  # scheduled | held | running | dwelling | completed | broken_down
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
    ) -> None:
        self.graph = RailGraph(net_dict)
        self.rolling_stock = rolling_stock
        self.interlocking = InterlockingController(self.graph)
        self.time_sec: float = float(start_sec)
        self.end_sec: float = float(start_sec) + float(horizon_sec)
        self.dt_sec: float = float(dt_sec)
        self.deadlock_timeout_sec: float = float(deadlock_timeout_sec)

        self.trains: Dict[str, TrainState] = {}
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
            cum: List[float] = []
            acc = 0.0
            for eid in route_edges:
                acc += float(self.graph.edges[eid]["length_m"])
                cum.append(acc)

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
                priority=int(consist.get("priority", 3)),
                stop_edge_sched_dep=sched_deps,
                stop_edge_stations=stop_stations,
            )

    def hold_train(self, train_id: str, hold_until_sec: float) -> None:
        tr = self.trains.get(train_id)
        if tr is not None and tr.status != "completed":
            tr.hold_until_sec = max(tr.hold_until_sec, float(hold_until_sec))

    def inject_delay(self, train_id: str, delay_sec: float) -> None:
        tr = self.trains.get(train_id)
        if tr is not None and tr.status == "scheduled":
            tr.hold_until_sec = max(tr.hold_until_sec, tr.scheduled_departure_sec + float(delay_sec))

    def trigger_breakdown(self, train_id: str, duration_sec: float) -> None:
        tr = self.trains.get(train_id)
        if tr is not None and tr.status in ("running", "dwelling", "held"):
            tr.breakdown_until_sec = self.time_sec + float(duration_sec)
            tr.status = "broken_down"
            tr.speed_mps = 0.0

    def reroute_train(self, train_id: str, new_route_edges: List[str]) -> bool:
        """
        Replaces upcoming route edges from the current edge onward after validating
        graph connectivity, consist compatibility, remaining station dwells, and block locks.
        """
        tr = self.trains.get(train_id)
        if tr is None or tr.status == "completed" or not new_route_edges:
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
        cum: List[float] = []
        acc = 0.0
        for eid in updated_edges:
            acc += float(self.graph.edges[eid]["length_m"])
            cum.append(acc)

        # Remap uncompleted future intermediate stops by station_id onto the new suffix
        new_dwells: Dict[int, float] = {}
        new_sched_deps: Dict[int, float] = {}
        new_stop_stations: Dict[int, str] = {}
        suffix_start = tr.edge_idx
        search_cursor = suffix_start + 1
        for old_idx in sorted(tr.stop_edge_dwells.keys()):
            if old_idx in tr.completed_stops or old_idx < suffix_start:
                continue
            if old_idx == suffix_start:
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
            for k in range(search_cursor, len(updated_edges) - 1):
                ed = self.graph.edges[updated_edges[k]]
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
        tr.reserved_blocks = kept_blocks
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
            if not self.interlocking.reserve_block(tr.train_id, cur_bid):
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
                    if not self.interlocking.reserve_block(tr.train_id, bid):
                        return cleared_until_m
                    tr.reserved_blocks.append(bid)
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

        for bid in tr.reserved_blocks:
            if bid == cur_bid or bid in active_tail_blocks:
                still_kept.append(bid)
            else:
                # Double-check whether bid lies completely behind tail_m within recent span
                max_m = -1.0
                for idx in range(tr.edge_idx, -1, -1):
                    if self.graph.block_of_edge.get(tr.route_edges[idx]) == bid:
                        max_m = max(max_m, tr.cum_edge_end_m[idx])
                        break
                # Keep if it also appears strictly ahead of edge_idx in remaining reserved zone
                if max_m < 0.0:
                    # Ahead-only reserved block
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
        """Detects physical spatial overlaps on shared track segments across active trains."""
        canon_spans: Dict[Tuple[str, str], List[Tuple[str, float, float]]] = {}
        current_pairs: Set[Tuple[str, str]] = set()

        for tr in active_list:
            # Skip trains waiting off-track to enter their origin block
            if tr.actual_departure_sec is None and not tr.reserved_blocks:
                continue
            head_m = tr.dist_along_route_m
            tail_m = max(0.0, head_m - float(tr.consist["total_length_m"]))
            start_idx = bisect_left(tr.cum_edge_end_m, tail_m + 1e-6)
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
                if head_m == 0.0 and idx == 0:
                    local_lo, local_hi = 0.0, min(e_len, 1.0)
                elif local_hi <= local_lo + 0.1:
                    continue

                rev_eid = e.get("reverse_edge_id") or eid
                canon = (eid, rev_eid) if eid <= rev_eid else (rev_eid, eid)
                if eid != canon[0]:
                    # Map reversed-edge interval into canonical edge coordinates
                    canon_lo = e_len - local_hi
                    canon_hi = e_len - local_lo
                else:
                    canon_lo, canon_hi = local_lo, local_hi

                bucket = canon_spans.setdefault(canon, [])
                for other_id, o_lo, o_hi in bucket:
                    if other_id != tr.train_id and min(canon_hi, o_hi) - max(canon_lo, o_lo) > 0.5:
                        pair = (tr.train_id, other_id) if tr.train_id < other_id else (other_id, tr.train_id)
                        current_pairs.add(pair)
                bucket.append((tr.train_id, canon_lo, canon_hi))

        new_collisions = current_pairs - self._active_collision_pairs
        if new_collisions:
            self.collisions += len(new_collisions)
        self._active_collision_pairs = current_pairs

    def step(self, dt: Optional[float] = None) -> None:
        step_dt = self.dt_sec if dt is None else float(dt)
        self.time_sec += step_dt

        # Collect only non-completed trains that are already active or ready to depart
        due_trains = [
            tr for tr in self.trains.values()
            if tr.status != "completed"
            and (tr.status != "scheduled" or self.time_sec >= max(tr.scheduled_departure_sec, tr.hold_until_sec))
        ]
        due_trains.sort(key=lambda x: (x.priority, x.scheduled_departure_sec, x.train_id))

        active_trains = len(due_trains)
        any_progress = False
        post_active: List[TrainState] = []

        for tr in due_trains:
            if tr.status == "scheduled":
                first_bid = self.graph.block_of_edge.get(tr.route_edges[0])
                if first_bid and not self.interlocking.reserve_block(tr.train_id, first_bid):
                    tr.status = "held"
                    post_active.append(tr)
                    continue
                if first_bid:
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
                    if not self.interlocking.reserve_block(tr.train_id, first_bid):
                        continue
                    tr.reserved_blocks.append(first_bid)
                tr.status = "running"
                if tr.actual_departure_sec is None:
                    tr.actual_departure_sec = self.time_sec
                any_progress = True

            if tr.status == "dwelling":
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
            edge_vmax = min(c_vmax, float(cur_edge["max_speed_mps"]))

            # Look for upcoming stop edge or end of movement authority
            next_stop_m = tr.total_length_m
            for s_idx in sorted(tr.stop_edge_dwells.keys()):
                if s_idx >= tr.edge_idx and s_idx not in tr.completed_stops:
                    next_stop_m = min(next_stop_m, tr.cum_edge_end_m[s_idx])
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
            elif rem_dist <= max(4.0, req_brake_m) or tr.speed_mps > edge_vmax + 0.2:
                v_new = max(0.0, tr.speed_mps - eff_decel * step_dt)
                if v_new < 0.8 and rem_dist > 0.01:
                    v_new = min(1.5, rem_dist / step_dt)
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

            # Check scheduled intermediate station stop (hold at least min dwell or until scheduled departure)
            if tr.edge_idx in tr.stop_edge_dwells and tr.edge_idx not in tr.completed_stops:
                if tr.dist_along_route_m >= tr.cum_edge_end_m[tr.edge_idx] - 2.0:
                    tr.completed_stops.add(tr.edge_idx)
                    tr.speed_mps = 0.0
                    tr.status = "dwelling"
                    min_dwell = tr.stop_edge_dwells[tr.edge_idx]
                    sched_dep = tr.stop_edge_sched_dep.get(tr.edge_idx, self.time_sec + min_dwell)
                    tr.dwell_remaining_sec = max(min_dwell, sched_dep - self.time_sec)
                    continue

            # Check arrival at final destination
            if tr.dist_along_route_m >= tr.total_length_m - 1.0:
                tr.status = "completed"
                tr.speed_mps = 0.0
                tr.actual_arrival_sec = self.time_sec
                tr.delay_sec = max(0.0, self.time_sec - tr.scheduled_arrival_sec)
                self.interlocking.release_all_for_train(tr.train_id)
                tr.reserved_blocks.clear()

        if len(post_active) > 1:
            self._detect_collisions(post_active)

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
            if all(t.status == "completed" for t in self.trains.values()):
                break
            self.step()
            steps += 1
        return self.summary()

    def summary(self) -> Dict[str, Any]:
        done = [t for t in self.trains.values() if t.status == "completed"]
        delays = [t.delay_sec for t in done]
        on_time = sum(1 for d in delays if d <= 180.0)
        return {
            "time_sec": round(self.time_sec, 1),
            "total_trains": len(self.trains),
            "completed_trains": len(done),
            "active_trains": sum(1 for t in self.trains.values() if t.status not in ("scheduled", "completed")),
            "scheduled_remaining": sum(1 for t in self.trains.values() if t.status == "scheduled"),
            "collisions": self.collisions,
            "deadlocks": self.deadlocks,
            "mean_delay_sec": round(sum(delays) / len(delays), 2) if delays else 0.0,
            "on_time_pct": round((on_time / len(done)) * 100.0, 2) if done else 100.0,
        }

    def telemetry_snapshot(self) -> List[Dict[str, Any]]:
        out = []
        for tr in self.trains.values():
            if tr.status in ("scheduled", "completed"):
                continue
            out.append({
                "train_id": tr.train_id,
                "service_class": tr.service_class,
                "status": tr.status,
                "edge_id": tr.route_edges[tr.edge_idx],
                "speed_mps": round(tr.speed_mps, 2),
                "dist_m": round(tr.dist_along_route_m, 1),
                "origin": tr.origin_station,
                "destination": tr.dest_station,
            })
        return out
