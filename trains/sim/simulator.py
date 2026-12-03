"""
trains/sim/simulator.py
Multi-day 1D longitudinal physics and interlocking block-reservation simulator.
Consumes rail_network.json / slices/*.json and timetable services; exposes clean hooks
for future RL dispatchers and FastAPI telemetry streaming.
"""

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .interlocking import InterlockingController
from .network_graph import RailGraph
from .physics import compute_braking_distance_m, compute_net_accel_mps2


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
    completed_stops: set[int] = field(default_factory=set)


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
        self._last_progress_sec: float = float(start_sec)
        self._deadlock_flagged: bool = False

        for svc in services:
            tid = str(svc["train_number"])
            consist = rolling_stock[svc["rolling_stock_type"]]
            route_edges = list(svc["route_edges"])
            if not route_edges:
                continue
            cum: List[float] = []
            acc = 0.0
            for eid in route_edges:
                acc += float(self.graph.edges[eid]["length_m"])
                cum.append(acc)

            dwells: Dict[int, float] = {}
            for st in svc.get("stops", []):
                eidx = st.get("route_edge_idx")
                dwell = float(st.get("dwell_sec", 0.0))
                if eidx is not None and dwell > 0.0 and 0 < int(eidx) < len(route_edges) - 1:
                    dwells[int(eidx)] = dwell

            dep_abs, arr_abs = _service_abs_times(svc)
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
        """Replaces upcoming route edges from the current edge onward if consistent."""
        tr = self.trains.get(train_id)
        if tr is None or tr.status == "completed" or not new_route_edges:
            return False
        cur_edge = tr.route_edges[tr.edge_idx]
        if new_route_edges[0] != cur_edge:
            return False
        prefix = tr.route_edges[:tr.edge_idx]
        tr.route_edges = prefix + list(new_route_edges)
        cum: List[float] = []
        acc = 0.0
        for eid in tr.route_edges:
            acc += float(self.graph.edges[eid]["length_m"])
            cum.append(acc)
        tr.cum_edge_end_m = cum
        tr.total_length_m = acc
        return True

    def _edge_index_for_dist(self, tr: TrainState, dist_m: float) -> int:
        for idx in range(tr.edge_idx, len(tr.cum_edge_end_m)):
            if dist_m <= tr.cum_edge_end_m[idx] + 1e-6:
                return idx
        return len(tr.route_edges) - 1

    def _block_end_route_m(self, tr: TrainState, start_edge_idx: int, block_id: str) -> float:
        end_m = tr.cum_edge_end_m[start_edge_idx]
        for idx in range(start_edge_idx + 1, len(tr.route_edges)):
            if self.graph.block_of_edge.get(tr.route_edges[idx]) == block_id:
                end_m = tr.cum_edge_end_m[idx]
            else:
                break
        return end_m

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
        tail_m = max(0.0, tr.dist_along_route_m - float(tr.consist["total_length_m"]))
        still_kept: List[str] = []
        for bid in tr.reserved_blocks:
            # Find furthest route_m of this block along tr's edges up to current edge_idx
            max_m = -1.0
            for idx in range(0, min(len(tr.route_edges), tr.edge_idx + 1)):
                if self.graph.block_of_edge.get(tr.route_edges[idx]) == bid:
                    max_m = max(max_m, tr.cum_edge_end_m[idx])
            if max_m >= 0.0 and tail_m > max_m + 5.0 and bid != self.graph.block_of_edge.get(tr.route_edges[tr.edge_idx]):
                self.interlocking.release_block(tr.train_id, bid)
            else:
                still_kept.append(bid)
        tr.reserved_blocks = still_kept

    def step(self, dt: Optional[float] = None) -> None:
        step_dt = self.dt_sec if dt is None else float(dt)
        self.time_sec += step_dt

        active_trains = 0
        any_progress = False

        # Process highest-priority / earliest trains first for deterministic block contention
        ordered = sorted(
            self.trains.values(),
            key=lambda x: (x.priority, x.scheduled_departure_sec, x.train_id),
        )
        for tr in ordered:
            if tr.status == "completed":
                continue

            if tr.status == "scheduled":
                if self.time_sec < max(tr.scheduled_departure_sec, tr.hold_until_sec):
                    continue
                first_bid = self.graph.block_of_edge.get(tr.route_edges[0])
                if first_bid and not self.interlocking.reserve_block(tr.train_id, first_bid):
                    tr.status = "held"
                    active_trains += 1
                    continue
                if first_bid:
                    tr.reserved_blocks.append(first_bid)
                tr.status = "running"
                tr.actual_departure_sec = self.time_sec
                any_progress = True

            active_trains += 1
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
            if self.time_sec < tr.hold_until_sec:
                cleared_until_m = tr.dist_along_route_m
            else:
                cleared_until_m = self._try_reserve_ahead(tr)

            cur_edge = self.graph.edges[tr.route_edges[tr.edge_idx]]
            edge_vmax = min(float(tr.consist["max_speed_mps"]), float(cur_edge["max_speed_mps"]))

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

            if rem_dist <= 0.01:
                v_new = 0.0
            elif rem_dist <= max(4.0, req_brake_m) or tr.speed_mps > edge_vmax + 0.2:
                v_new = max(0.0, tr.speed_mps - base_decel * step_dt)
                if v_new < 0.8 and rem_dist > 0.01:
                    v_new = min(1.5, rem_dist / step_dt)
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

            # Check scheduled intermediate station stop
            if tr.edge_idx in tr.stop_edge_dwells and tr.edge_idx not in tr.completed_stops:
                if tr.dist_along_route_m >= tr.cum_edge_end_m[tr.edge_idx] - 2.0:
                    tr.completed_stops.add(tr.edge_idx)
                    tr.speed_mps = 0.0
                    tr.status = "dwelling"
                    tr.dwell_remaining_sec = tr.stop_edge_dwells[tr.edge_idx]
                    continue

            # Check arrival at final destination
            if tr.dist_along_route_m >= tr.total_length_m - 1.0:
                tr.status = "completed"
                tr.speed_mps = 0.0
                tr.actual_arrival_sec = self.time_sec
                tr.delay_sec = max(0.0, self.time_sec - tr.scheduled_arrival_sec)
                self.interlocking.release_all_for_train(tr.train_id)
                tr.reserved_blocks.clear()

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
