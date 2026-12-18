"""
dispatcher/sim_adapter.py
Real-life train control adapter on top of trains.sim.simulator.RailSimulator:
- Per-train speed pacing / eco-cruise ceiling (advisory_speed_ratio / speed_cap_mps)
- Unspawned origin platform reassignment when nominal origin edge is closed/blocked
- Fast local candidate route generator:
    0: KEEP nominal route
    1: ALT_PLATFORM (re-assign next stop or destination platform)
    2: PASSING_LOOP (divert onto passing loop / slow track for overtake)
    3: DETOUR (wrong-line Gleiswechselbetrieb or bypass around closed/congested track)
- Operational telemetry & KPI tracking (signal stops, wait seconds, braking energy proxy).
"""

from bisect import bisect_left
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from trains.sim.physics import GRAVITY_MPS2, compute_braking_distance_m, compute_net_accel_mps2
from trains.sim.simulator import RailSimulator, TrainState


ROUTE_KEEP = 0
ROUTE_ALT_PLATFORM = 1
ROUTE_PASSING_LOOP = 2
ROUTE_DETOUR = 3
NUM_ROUTE_OPTIONS = 4

HOLD_OPTIONS_SEC: Tuple[float, ...] = (0.0, 45.0, 90.0)
SPEED_RATIOS: Tuple[float, ...] = (1.0, 0.85, 0.70, 0.55)


@dataclass
class SimMetrics:
    signal_stops: int = 0
    total_wait_sec: float = 0.0
    braking_energy_proxy: float = 0.0
    reroutes_applied: int = 0
    origin_reassignments: int = 0
    holds_applied: int = 0
    speed_advisories_applied: int = 0
    overtakes_facilitated: int = 0
    cancellations_applied: int = 0
    skip_stops_applied: int = 0
    short_turns_applied: int = 0
    rake_substitutions: int = 0


@dataclass
class CandidateOption:
    option_type: int
    valid: bool
    new_edges: Optional[List[str]] = None
    is_origin_reassignment: bool = False
    extra_time_sec: float = 0.0
    conflicts_count: int = 0
    blocked_edges_avoided: int = 0
    target_platform_free: bool = True
    uses_passing_loop: bool = False
    uses_opposite_track: bool = False
    description: str = ""


class DispatchableRailSimulator(RailSimulator):
    """
    Extends RailSimulator with real-life full-lifecycle dispatch control:
    - Departure & signal holding (hold_train)
    - Platform & route assignment (reroute_train + unspawned origin reassignment)
    - Section speed / eco-pacing control (set_speed_ratio / set_speed_cap_mps)
    Preserves 100% of RailSimulator interlocking, physics, rake chaining, and collision checks.
    """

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
        super().__init__(
            net_dict=net_dict,
            rolling_stock=rolling_stock,
            services=services,
            start_sec=start_sec,
            horizon_sec=horizon_sec,
            dt_sec=dt_sec,
            deadlock_timeout_sec=deadlock_timeout_sec,
            rakes=rakes,
            chain_rakes=chain_rakes,
        )
        self.train_speed_ratio: Dict[str, float] = {tid: 1.0 for tid in self.trains}
        self.train_speed_cap_mps: Dict[str, Optional[float]] = {tid: None for tid in self.trains}
        self.metrics = SimMetrics()
        self._prev_moving: Dict[str, bool] = {tid: False for tid in self.trains}
        self._last_voluntary_reroute_sec: Dict[str, float] = {}
        self._last_hold_sec: Dict[str, float] = {}
        self.decision_log: List[Dict[str, Any]] = []

    def set_speed_ratio(self, train_id: str, ratio: float) -> None:
        if train_id not in self.trains:
            return
        clamped = max(0.25, min(1.0, float(ratio)))
        if abs(self.train_speed_ratio.get(train_id, 1.0) - clamped) > 1e-3:
            self.metrics.speed_advisories_applied += 1
        self.train_speed_ratio[train_id] = clamped

    def set_speed_cap_mps(self, train_id: str, cap_mps: Optional[float]) -> None:
        if train_id not in self.trains:
            return
        self.train_speed_cap_mps[train_id] = float(cap_mps) if cap_mps is not None else None

    def apply_hold(self, train_id: str, hold_sec: float) -> bool:
        if hold_sec <= 0.0:
            return False
        tr = self.trains.get(train_id)
        if tr is None or tr.status in ("completed", "cancelled", "waiting_inbound"):
            return False
        # Prevent infinite hold re-extension or back-to-back hold spam on same train
        if self.time_sec < tr.hold_until_sec - 1.0:
            return False
        if (self.time_sec - self._last_hold_sec.get(train_id, -1e9)) < 90.0:
            return False
        target = self.time_sec + float(hold_sec)
        if target > tr.hold_until_sec + 1.0:
            self.hold_train(train_id, target)
            self._last_hold_sec[train_id] = self.time_sec
            self.metrics.holds_applied += 1
            return True
        return False

    def reassign_unspawned_route(self, train_id: str, new_route_edges: List[str]) -> bool:
        """
        Replaces the full route of an unspawned train (`scheduled`, `stabled`, or
        `turnaround` before departure with no reserved blocks), updating metrics.
        """
        ok = super().reassign_unspawned_route(train_id, new_route_edges)
        if ok:
            self.metrics.origin_reassignments += 1
        return ok

    def apply_candidate_option(self, train_id: str, opt: CandidateOption) -> bool:
        if not opt.valid or opt.option_type == ROUTE_KEEP or not opt.new_edges:
            return False
        is_mandatory = opt.blocked_edges_avoided > 0
        if not is_mandatory and (self.time_sec - self._last_voluntary_reroute_sec.get(train_id, -1e9)) < 120.0:
            return False
        if opt.is_origin_reassignment:
            ok = self.reassign_unspawned_route(train_id, opt.new_edges)
            if ok:
                self.metrics.reroutes_applied += 1
                if not is_mandatory:
                    self._last_voluntary_reroute_sec[train_id] = self.time_sec
                if opt.uses_passing_loop:
                    self.metrics.overtakes_facilitated += 1
            return ok
        ok = self.reroute_train(train_id, opt.new_edges)
        if ok:
            self.metrics.reroutes_applied += 1
            if not is_mandatory:
                self._last_voluntary_reroute_sec[train_id] = self.time_sec
            if opt.uses_passing_loop:
                self.metrics.overtakes_facilitated += 1
        return ok

    def _try_substitute_spare_rake(self, tr: TrainState) -> Optional[str]:
        """
        Attempts to swap a finished, compatibly-equipped stabled rake sitting at
        `tr.origin_station` when `tr`'s inbound leg was cancelled or short-turned away.
        """
        if not tr.origin_station or not self.stabled_rakes_at_end:
            return None
        tr_volts = set(tr.consist.get("supported_voltages", ("15kV_AC",)))
        tr_gauge = tr.consist.get("track_gauge_mm", 1435)
        for rk_id, info in list(self.stabled_rakes_at_end.items()):
            if info.get("station_id") != tr.origin_station:
                continue
            if self.time_sec < float(info.get("servicing_until_sec", 0.0)):
                continue
            if info.get("track_gauge_mm", 1435) != tr_gauge:
                continue
            if not tr_volts.issuperset(set(info.get("supported_voltages", tr_volts))):
                continue
            start_eid = str(info.get("edge_id", ""))
            if not self.graph.is_edge_compatible(start_eid, tr.consist):
                continue

            rem_stops = [
                str(tr.stop_edge_stations[idx])
                for idx in sorted(tr.stop_edge_dwells.keys())
                if idx > 0 and idx < len(tr.route_edges) - 1 and idx in tr.stop_edge_stations
            ]
            allow_yard = tr.service_class == "Freight" or tr.service_type in ("ecs_pullout", "ecs_return")
            allow_pocket = tr.service_type in ("shunt_to_pocket", "shunt_to_platform")
            plan = self.graph.find_route(
                [tr.origin_station] + rem_stops + [tr.dest_station],
                tr.consist,
                allow_yard_endpoints=allow_yard,
                prefer_thru=(tr.service_class in ("HighSpeed", "NightExpress")),
                start_edge_override=[start_eid],
                allow_pocket_endpoints=allow_pocket,
            )
            if plan is None or len(plan.edge_ids) < 2:
                continue

            self.stabled_rakes_at_end.pop(rk_id, None)
            stabled_owner = f"rake_stabled:{rk_id}"
            self.interlocking.release_all_for_train(stabled_owner)

            bid = self.graph.block_of_edge.get(plan.edge_ids[0])
            if bid:
                self.interlocking.reserve_block(tr.train_id, bid)
                tr.reserved_blocks = [bid]
            cum, acc = self._compute_cum_lengths(plan.edge_ids)
            dwells, deps, stns = self._remap_uncompleted_stops(tr, plan.edge_ids, 0)
            tr.route_edges = list(plan.edge_ids)
            tr.cum_edge_end_m = cum
            tr.total_length_m = acc
            tr.stop_edge_dwells = dwells
            tr.stop_edge_sched_dep = deps
            tr.stop_edge_stations = stns
            tr.reversal_edge_indices = self._compute_reversal_indices(plan.edge_ids)
            tr.assigned_rake = rk_id
            tr.status = "stabled"
            self.metrics.rake_substitutions += 1
            return rk_id
        return None

    def cancel_train(self, train_id: str, reason: str = "") -> List[Tuple[str, str, str]]:
        """
        Cancels a train due to unrecoverable outage, releases its interlocking blocks,
        and preserves physical rake conservation downstream via spare substitution or cascade.
        Returns operational log tuples: [(action_type, affected_train_id, details), ...].
        """
        events: List[Tuple[str, str, str]] = []
        tr = self.trains.get(train_id)
        if tr is None or tr.status in ("completed", "cancelled"):
            return events

        self.interlocking.release_all_for_train(tr.train_id)
        tr.reserved_blocks.clear()
        tr.speed_mps = 0.0
        tr.status = "cancelled"
        tr.cancel_reason = reason or "Cancelled due to track/station outage"
        self.metrics.cancellations_applied += 1
        events.append(("CANCELLED", tr.train_id, tr.cancel_reason))

        cur = tr
        while cur.next_train_id and cur.next_train_id in self.trains:
            nxt = self.trains[cur.next_train_id]
            if nxt.status in ("completed", "cancelled"):
                break
            if nxt.status != "waiting_inbound":
                break
            spare_rk = self._try_substitute_spare_rake(nxt)
            if spare_rk:
                events.append((
                    "RAKE_SUBSTITUTED",
                    nxt.train_id,
                    f"Substituted spare rake {spare_rk} at {nxt.origin_station} (inbound {cur.train_id} cancelled)",
                ))
                break
            self.interlocking.release_all_for_train(nxt.train_id)
            nxt.reserved_blocks.clear()
            nxt.status = "cancelled"
            nxt.cancel_reason = f"No physical rake available at {nxt.origin_station} (inbound {cur.train_id} cancelled)"
            self.metrics.cancellations_applied += 1
            events.append(("CANCELLED_NO_RAKE", nxt.train_id, nxt.cancel_reason))
            cur = nxt
        return events

    def skip_closed_stop_and_bypass(self, train_id: str, skipped_stations: Set[str], new_edges: List[str]) -> bool:
        """Skips closed intermediate stop(s) and routes cleanly around via bypass/thru tracks."""
        tr = self.trains.get(train_id)
        if tr is None or tr.status in ("completed", "cancelled") or not skipped_stations:
            return False
        if tr.edge_idx == 0 and tr.actual_departure_sec is None and tr.status in ("scheduled", "stabled", "turnaround") and not tr.reserved_blocks:
            # Remove skipped stops manually and reassign unspawned full route
            orig_d = dict(tr.stop_edge_dwells)
            orig_s = dict(tr.stop_edge_sched_dep)
            orig_st = dict(tr.stop_edge_stations)
            for idx in list(tr.stop_edge_dwells.keys()):
                if idx > 0 and tr.stop_edge_stations.get(idx) in skipped_stations:
                    tr.stop_edge_dwells.pop(idx, None)
                    tr.stop_edge_sched_dep.pop(idx, None)
                    tr.stop_edge_stations.pop(idx, None)
            ok = super().reassign_unspawned_route(train_id, new_edges)
            if ok:
                for st_id in sorted(skipped_stations):
                    if st_id not in tr.skipped_stops:
                        tr.skipped_stops.append(st_id)
                self.metrics.skip_stops_applied += 1
                self.metrics.reroutes_applied += 1
            else:
                tr.stop_edge_dwells = orig_d
                tr.stop_edge_sched_dep = orig_s
                tr.stop_edge_stations = orig_st
            return ok

        ok = self.reroute_train(train_id, new_edges, skip_stations=skipped_stations)
        if ok:
            self.metrics.skip_stops_applied += 1
            self.metrics.reroutes_applied += 1
        return ok

    def short_turn_train(
        self, train_id: str, short_turn_station: str, new_edges: List[str]
    ) -> Tuple[bool, List[Tuple[str, str, str]]]:
        """
        Short-turns an active train to terminate at an open intermediate hub ahead
        when its terminal is closed indefinitely, preserving downstream rake accounting.
        """
        tr = self.trains.get(train_id)
        events: List[Tuple[str, str, str]] = []
        if tr is None or tr.status in ("completed", "cancelled"):
            return False, events
        old_next = tr.next_train_id
        old_dest = tr.dest_station
        ok = self.reroute_train(train_id, new_edges, short_turn_station=short_turn_station)
        if not ok:
            return False, events
        self.metrics.short_turns_applied += 1
        self.metrics.reroutes_applied += 1
        events.append((
            "SHORT_TURNED",
            tr.train_id,
            f"Terminal {old_dest} closed indefinitely — short-turned to terminate at {short_turn_station}",
        ))
        if old_next and old_next in self.trains:
            nxt = self.trains[old_next]
            if nxt.status == "waiting_inbound":
                spare_rk = self._try_substitute_spare_rake(nxt)
                if spare_rk:
                    events.append((
                        "RAKE_SUBSTITUTED",
                        nxt.train_id,
                        f"Substituted spare rake {spare_rk} at {nxt.origin_station} (inbound {tr.train_id} short-turned at {short_turn_station})",
                    ))
                else:
                    events.extend(self.cancel_train(
                        nxt.train_id,
                        f"No physical rake at {nxt.origin_station} (inbound {tr.train_id} short-turned at {short_turn_station})",
                    ))
        return True, events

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
                    self.metrics.total_wait_sec += step_dt
                    continue
                first_bid = self.graph.block_of_edge.get(tr.route_edges[tr.edge_idx])
                if first_bid and first_bid not in tr.reserved_blocks:
                    cgs_h = self._conflict_groups_for_block(tr, tr.edge_idx, first_bid)
                    if not self.interlocking.reserve_block(tr.train_id, first_bid, conflict_groups=cgs_h):
                        self.metrics.total_wait_sec += step_dt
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

            # Apply dispatcher speed pacing / advisory cap
            ratio = self.train_speed_ratio.get(tr.train_id, 1.0)
            explicit_cap = self.train_speed_cap_mps.get(tr.train_id)
            phys_vmax = min(c_vmax, float(cur_edge["max_speed_mps"]))
            edge_vmax = phys_vmax * ratio
            if explicit_cap is not None:
                edge_vmax = min(edge_vmax, explicit_cap)
            edge_vmax = max(1.0, edge_vmax)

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

            v_prev = tr.speed_mps
            braking_for_signal = False
            if is_held_at_signal:
                if tr.speed_mps <= 0.01 or rem_dist <= 0.01:
                    v_new = 0.0
                else:
                    v_new = max(0.0, tr.speed_mps - eff_decel * step_dt)
            elif rem_dist <= 0.01:
                v_new = 0.0
                braking_for_signal = cleared_until_m < next_stop_m
            elif rem_dist <= max(4.0, req_brake_m):
                v_new = max(0.0, tr.speed_mps - eff_decel * step_dt)
                if v_new < 0.8 and rem_dist > 0.01:
                    v_new = min(1.5, rem_dist / step_dt)
                if cleared_until_m < next_stop_m:
                    braking_for_signal = True
            elif tr.speed_mps > edge_vmax + 0.2:
                v_new = max(edge_vmax, tr.speed_mps - eff_decel * step_dt)
            else:
                turnout_target_v = self._upcoming_speed_restriction_target(tr, c_vmax, grade, base_decel, step_dt)
                if turnout_target_v is not None and tr.speed_mps > turnout_target_v:
                    v_new = max(turnout_target_v, tr.speed_mps - eff_decel * step_dt)
                else:
                    a_net = compute_net_accel_mps2(tr.consist, tr.speed_mps, grade, neutral)
                    v_new = min(edge_vmax, max(0.0, tr.speed_mps + a_net * step_dt))

            ds = 0.5 * (tr.speed_mps + v_new) * step_dt
            if ds > rem_dist:
                ds = rem_dist
                v_new = 0.0

            # Track energy & signal stop metrics
            if v_new < v_prev and braking_for_signal:
                mass_t = float(tr.consist.get("gross_weight_tons", 300.0))
                self.metrics.braking_energy_proxy += 0.5 * mass_t * (v_prev * v_prev - v_new * v_new) * 1e-3
            was_moving = self._prev_moving.get(tr.train_id, False)
            is_moving_now = v_new > 0.3
            if was_moving and not is_moving_now and cleared_until_m < next_stop_m - 5.0:
                self.metrics.signal_stops += 1
            if not is_moving_now and tr.status == "running" and rem_dist < 5.0:
                self.metrics.total_wait_sec += step_dt
            self._prev_moving[tr.train_id] = is_moving_now

            tr.speed_mps = v_new
            tr.dist_along_route_m += ds
            if ds > 0.01:
                any_progress = True

            tr.edge_idx = self._edge_index_for_dist(tr, tr.dist_along_route_m)
            self._release_cleared_blocks(tr)

            hit_stop = tr.edge_idx in tr.stop_edge_dwells and tr.edge_idx not in tr.completed_stops
            hit_rev = tr.edge_idx in tr.reversal_edge_indices and tr.edge_idx not in tr.completed_reversals
            if (hit_stop or hit_rev) and tr.dist_along_route_m >= tr.cum_edge_end_m[tr.edge_idx] - 2.0:
                tr.speed_mps = 0.0
                self._prev_moving[tr.train_id] = False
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

            if tr.dist_along_route_m >= tr.total_length_m - 1.0:
                tr.status = "completed"
                tr.speed_mps = 0.0
                self._prev_moving[tr.train_id] = False
                tr.actual_arrival_sec = self.time_sec
                tr.delay_sec = max(0.0, self.time_sec - tr.scheduled_arrival_sec)
                self._handoff_to_next_leg(tr)

        # Exclude trains that completed/cancelled and released all blocks during this tick
        active_for_col = [t for t in post_active if t.status not in ("completed", "cancelled")]
        if len(active_for_col) > 1 or (active_for_col and self.stabled_rakes_at_end):
            self._detect_collisions(active_for_col)

        if any_progress or active_trains == 0:
            self._last_progress_sec = self.time_sec
            self._deadlock_flagged = False
        elif not self._deadlock_flagged and (self.time_sec - self._last_progress_sec) >= self.deadlock_timeout_sec:
            self.deadlocks += 1
            self._deadlock_flagged = True


class CandidateRouteGenerator:
    """
    Computes up to 4 fast, physically validated candidate routing options per train:
      0: KEEP nominal route
      1: ALT_PLATFORM at next stop / destination station
      2: PASSING_LOOP / slow-track diversion for overtakes
      3: DETOUR around closed edges, broken-down trains, or heavily occupied blocks
    Uses bounded local Dijkstra searches and short-horizon caching for high throughput.
    """

    def __init__(self, sim: DispatchableRailSimulator, lookahead_edges: int = 32) -> None:
        self.sim = sim
        self.lookahead_edges = lookahead_edges
        self._cache: Dict[Tuple[Any, ...], Tuple[float, List[CandidateOption]]] = {}
        self._route_closed_cache: Dict[Tuple[str, int], Optional[int]] = {}
        self._unroutable_keys: Set[Tuple[str, int]] = set()
        self._alt_cache: Dict[Tuple[Any, ...], Optional[CandidateOption]] = {}
        self._loop_cache: Dict[Tuple[str, int, int], CandidateOption] = {}
        self._detour_cache: Dict[Tuple[Any, ...], Tuple[float, CandidateOption]] = {}
        self._loop_corridors: Set[str] = {
            str(e["corridor_id"])
            for e in sim.graph.edges.values()
            if e.get("corridor_id") and e.get("role") in ("passing_loop", "slow") and e.get("active", True)
        }

    def invalidate(self, train_id: Optional[str] = None) -> None:
        if train_id is None:
            self._cache.clear()
            self._route_closed_cache.clear()
            self._unroutable_keys.clear()
            self._alt_cache.clear()
            self._loop_cache.clear()
            self._detour_cache.clear()
        else:
            for d in (self._cache, self._route_closed_cache, self._alt_cache, self._loop_cache, self._detour_cache):
                for k in [k for k in d if k[0] == train_id]:
                    del d[k]
            for k in [k for k in self._unroutable_keys if k[0] == train_id]:
                self._unroutable_keys.discard(k)

    def _route_health(
        self, tr: TrainState, edges: Sequence[str], start_pos: int = 0
    ) -> Tuple[int, int, bool, bool]:
        """Returns (closed_count, other_occupied_count, uses_passing_loop, uses_opposite_track)."""
        closed = 0
        occ = 0
        has_loop = False
        has_opp = False
        il = self.sim.interlocking
        graph = self.sim.graph
        for eid in edges[start_pos : start_pos + self.lookahead_edges]:
            e = graph.edges.get(eid)
            if e is None or not e.get("active", True) or not e.get("routable", True):
                closed += 1
                continue
            role = e.get("role", "")
            if role in ("passing_loop", "slow"):
                has_loop = True
            if e.get("nominal_direction") is False and role in ("mainline", "fast", "slow"):
                has_opp = True
            bid = graph.block_of_edge.get(eid)
            if bid:
                owner = il.block_owner.get(bid) or il.current_owner_of_resource(bid)
                if owner is not None and owner != tr.train_id:
                    occ += 1
        return closed, occ, has_loop, has_opp

    def _estimate_travel_time(self, tr: TrainState, edges: Sequence[str]) -> float:
        c_vmax = float(tr.consist["max_speed_mps"])
        t = 0.0
        for eid in edges:
            e = self.sim.graph.edges[eid]
            v = min(c_vmax, max(1.0, float(e["max_speed_mps"])))
            t += float(e["length_m"]) / v
        return t

    def _next_stop_anchor(self, tr: TrainState) -> Tuple[int, Optional[str]]:
        for s_idx in sorted(tr.stop_edge_dwells.keys()):
            if s_idx > tr.edge_idx and s_idx not in tr.completed_stops:
                st_id = tr.stop_edge_stations.get(s_idx) or self.sim.graph.edges[tr.route_edges[s_idx]].get("station_id")
                return s_idx, st_id
        end_idx = len(tr.route_edges) - 1
        st_id = self.sim.graph.edges[tr.route_edges[end_idx]].get("station_id") or tr.dest_station
        return end_idx, st_id

    def _build_local_detour(
        self,
        tr: TrainState,
        target_idx: int,
        goal_edges: Set[str],
        penalties: Dict[str, float],
        prefer_thru: bool,
        allow_opp_penalty_override: bool = False,
    ) -> Optional[List[str]]:
        graph = self.sim.graph
        cur_edge = tr.route_edges[tr.edge_idx]
        if not graph.is_edge_compatible(cur_edge, tr.consist):
            return None

        rev_stns: Set[str] = {
            str(graph.edges[tr.route_edges[r]].get("station_id"))
            for r in tr.reversal_edge_indices
            if r >= tr.edge_idx and graph.edges[tr.route_edges[r]].get("station_id")
        }
        if tr.origin_station:
            rev_stns.add(tr.origin_station)
        if tr.dest_station:
            rev_stns.add(tr.dest_station)

        allow_yard = tr.service_class == "Freight" or tr.service_type in ("ecs_pullout", "ecs_return")
        allow_pocket = tr.service_type in ("shunt_to_pocket", "shunt_to_platform")
        cur_st = graph.edges[cur_edge].get("station_id") or tr.origin_station
        target_st = graph.edges[tr.route_edges[target_idx]].get("station_id") or tr.dest_station
        same_st_ecs = tr.service_type in ("ecs_pullout", "ecs_return") and cur_st is not None and str(cur_st) == str(target_st)
        allow_shunt_rev = allow_pocket or same_st_ecs

        nom_time = self._estimate_travel_time(tr, tr.route_edges[tr.edge_idx : target_idx + 1])
        max_cost = max(600.0, nom_time * 3.0 + 3500.0 if allow_opp_penalty_override else nom_time * 2.5 + 1800.0)

        leg = graph.find_leg_route(
            [cur_edge],
            goal_edges,
            tr.consist,
            allow_reversal_stations=rev_stns,
            prefer_thru=prefer_thru,
            allow_yard_transit=allow_yard,
            edge_penalties=penalties,
            allow_pocket_transit=allow_pocket,
            max_cost=max_cost,
            allow_shunt_reversals=allow_shunt_rev,
        )
        if leg is None:
            return None
        if target_idx < len(tr.route_edges) - 1:
            # Check suffix after target_idx is still healthy and matches leg[-1]
            if leg[-1] == tr.route_edges[target_idx]:
                return leg + tr.route_edges[target_idx + 1 :]
            # If we changed platform at intermediate stop target_idx, reconnect to downstream anchor
            # without skipping any uncompleted intermediate stop.
            rejoin_idx = min(len(tr.route_edges) - 1, target_idx + 8)
            for s_idx in sorted(tr.stop_edge_dwells.keys()):
                if target_idx < s_idx < rejoin_idx and s_idx not in tr.completed_stops:
                    rejoin_idx = s_idx
                    break
            rejoin_edge = tr.route_edges[rejoin_idx]
            if not graph.is_edge_compatible(rejoin_edge, tr.consist):
                # Do not jump past an uncompleted stop whose track is closed
                if rejoin_idx in tr.stop_edge_dwells and rejoin_idx not in tr.completed_stops:
                    return None
                rejoin_idx = len(tr.route_edges) - 1
                rejoin_edge = tr.route_edges[rejoin_idx]
            tail_leg = graph.find_leg_route(
                [leg[-1]],
                {rejoin_edge},
                tr.consist,
                allow_reversal_stations=rev_stns,
                prefer_thru=prefer_thru,
                allow_yard_transit=allow_yard,
                edge_penalties=penalties,
                allow_pocket_transit=allow_pocket,
                max_cost=1200.0,
                allow_shunt_reversals=allow_shunt_rev,
            )
            if tail_leg is None:
                return None
            return leg + tail_leg[1:] + tr.route_edges[rejoin_idx + 1 :]
        return leg

    @staticmethod
    def _is_reassigned_origin_eligible(tr: TrainState) -> bool:
        return (
            tr.status in ("scheduled", "stabled", "turnaround")
            and tr.actual_departure_sec is None
            and tr.edge_idx == 0
            and not tr.reserved_blocks
        )

    def _plan_full_remaining_route(
        self,
        tr: TrainState,
        penalties: Dict[str, float],
        prefer_thru: bool,
        allow_origin_reassign: bool = False,
    ) -> Optional[Tuple[List[str], bool]]:
        """
        Re-plans the entire remaining journey from cur_edge (or alternate origin track if
        unspawned & closed) through all remaining stops to destination.
        Returns (new_edges, is_origin_reassignment) or None.
        """
        graph = self.sim.graph
        cur_edge = tr.route_edges[tr.edge_idx]
        cur_active = graph.is_edge_compatible(cur_edge, tr.consist)
        if not cur_active and not (
            allow_origin_reassign and self._is_reassigned_origin_eligible(tr)
        ):
            return None

        rem_stops: List[str] = []
        for s_idx in sorted(tr.stop_edge_dwells.keys()):
            if s_idx > tr.edge_idx and s_idx not in tr.completed_stops:
                st_id = tr.stop_edge_stations.get(s_idx) or graph.edges[tr.route_edges[s_idx]].get("station_id")
                if st_id:
                    rem_stops.append(str(st_id))
        cur_st = graph.edges[cur_edge].get("station_id") or tr.origin_station
        dest_st = graph.edges[tr.route_edges[-1]].get("station_id") or tr.dest_station
        if not cur_st or not dest_st:
            return None

        stop_station_ids = [str(cur_st)] + rem_stops + [str(dest_st)]
        allow_yard = tr.service_class == "Freight" or tr.service_type in ("ecs_pullout", "ecs_return")
        allow_pocket = tr.service_type in ("shunt_to_pocket", "shunt_to_platform")
        same_st_ecs = (
            tr.service_type in ("ecs_pullout", "ecs_return")
            and str(cur_st) == str(dest_st)
            and not rem_stops
        )
        allow_shunt_rev = allow_pocket or same_st_ecs
        extra_revs = {
            str(graph.edges[tr.route_edges[r]].get("station_id"))
            for r in tr.reversal_edge_indices
            if r >= tr.edge_idx and graph.edges[tr.route_edges[r]].get("station_id")
        }

        start_override: Optional[List[str]] = [cur_edge] if cur_active else None
        if not cur_active:
            orig_start_role = graph.edges[cur_edge].get("role", "platform")
            if orig_start_role in ("platform", "yard", "pocket"):
                role_starts = graph.station_candidate_edges(
                    str(cur_st),
                    tr.consist,
                    allow_platform=(orig_start_role == "platform"),
                    allow_yard=(orig_start_role == "yard"),
                    allow_pocket=(orig_start_role == "pocket"),
                )
                if role_starts:
                    start_override = role_starts

        goal_override: Optional[List[str]] = None
        if same_st_ecs:
            orig_dest_role = graph.edges[tr.route_edges[-1]].get("role", "platform")
            excl = {cur_edge} if cur_active else set()
            role_goals = [
                eid for eid in graph.station_candidate_edges(
                    str(dest_st),
                    tr.consist,
                    allow_platform=(orig_dest_role == "platform"),
                    allow_yard=(orig_dest_role == "yard"),
                    allow_pocket=(orig_dest_role == "pocket"),
                )
                if eid not in excl
            ]
            if not role_goals:
                return None
            goal_override = role_goals

        plan = graph.find_route(
            stop_station_ids,
            tr.consist,
            allow_yard_endpoints=allow_yard,
            prefer_thru=prefer_thru,
            start_edge_override=start_override,
            goal_edge_override=goal_override,
            allow_pocket_endpoints=allow_pocket,
            edge_penalties=penalties,
            extra_reversal_stations=extra_revs or None,
            allow_shunt_reversals=allow_shunt_rev,
        )
        if plan is None or len(plan.edge_ids) < 2:
            return None
        if self.sim.chain_rakes and tr.next_train_id and plan.edge_ids[-1] != tr.route_edges[-1]:
            if self.sim._plan_chained_chain(tr, tr.route_edges[-1], plan.edge_ids[-1]) is None:
                return None
        return plan.edge_ids, (not cur_active)

    def _refresh_opt_health(self, tr: TrainState, opt: CandidateOption) -> CandidateOption:
        if not opt.valid or not opt.new_edges:
            return opt
        _, o_cnt, _, _ = self._route_health(tr, opt.new_edges, 0)
        t_free = opt.target_platform_free
        if opt.option_type == ROUTE_ALT_PLATFORM and not opt.is_origin_reassignment:
            tgt_eid = opt.new_edges[-1] if opt.new_edges else None
            if tgt_eid:
                bid = self.sim.graph.block_of_edge.get(tgt_eid)
                if bid:
                    owner = self.sim.interlocking.block_owner.get(bid) or self.sim.interlocking.current_owner_of_resource(bid)
                    t_free = (owner is None or owner == tr.train_id)
        return CandidateOption(
            option_type=opt.option_type,
            valid=opt.valid,
            new_edges=opt.new_edges,
            is_origin_reassignment=opt.is_origin_reassignment,
            extra_time_sec=opt.extra_time_sec,
            conflicts_count=o_cnt,
            blocked_edges_avoided=opt.blocked_edges_avoided,
            target_platform_free=t_free,
            uses_passing_loop=opt.uses_passing_loop,
            uses_opposite_track=opt.uses_opposite_track,
            description=opt.description,
        )

    def get_candidates(self, tr: TrainState, force_refresh: bool = False) -> List[CandidateOption]:
        """Returns 4 CandidateOption objects indexed by [KEEP, ALT_PLATFORM, PASSING_LOOP, DETOUR]."""
        graph = self.sim.graph
        il = self.sim.interlocking
        closed_ahead, occ_ahead, _, _ = self._route_health(tr, tr.route_edges, tr.edge_idx)
        stop_idx, st_id = self._next_stop_anchor(tr)
        dist_to_stop = max(0.0, tr.cum_edge_end_m[stop_idx] - tr.dist_along_route_m)
        cur_stop_edge = tr.route_edges[stop_idx]
        cur_stop_bid = graph.block_of_edge.get(cur_stop_edge)
        cur_stop_owner = (
            (il.block_owner.get(cur_stop_bid) or il.current_owner_of_resource(cur_stop_bid))
            if cur_stop_bid else None
        )
        cur_stop_busy = (cur_stop_owner is not None and cur_stop_owner != tr.train_id)
        cache_key = (
            tr.train_id,
            tr.edge_idx,
            len(tr.route_edges),
            1 if closed_ahead > 0 else 0,
            occ_ahead,
            1 if cur_stop_busy else 0,
            1 if dist_to_stop <= 10000.0 else 0,
        )
        now_t = self.sim.time_sec
        if not force_refresh and cache_key in self._cache:
            cached_t, cached_opts = self._cache[cache_key]
            if occ_ahead == 0 or (now_t - cached_t) < 28.0:
                return cached_opts

        cur_edge = tr.route_edges[tr.edge_idx]
        cur_active = graph.is_edge_compatible(cur_edge, tr.consist)

        # Full-route closed check cached per (train_id, len(route_edges)) since perturbations are fixed per episode
        rkey = (tr.train_id, len(tr.route_edges))
        if rkey in self._route_closed_cache:
            cached_first = self._route_closed_cache[rkey]
            if cached_first is None or cached_first < tr.edge_idx:
                first_closed_idx = None
                last_closed_idx = None
                for idx in range(tr.edge_idx, len(tr.route_edges)):
                    if not graph.is_edge_compatible(tr.route_edges[idx], tr.consist):
                        if first_closed_idx is None:
                            first_closed_idx = idx
                        last_closed_idx = idx
            else:
                first_closed_idx = cached_first
                last_closed_idx = cached_first
                for idx in range(cached_first + 1, len(tr.route_edges)):
                    if not graph.is_edge_compatible(tr.route_edges[idx], tr.consist):
                        last_closed_idx = idx
        else:
            first_closed_idx = None
            last_closed_idx = None
            for idx in range(tr.edge_idx, len(tr.route_edges)):
                if not graph.is_edge_compatible(tr.route_edges[idx], tr.consist):
                    if first_closed_idx is None:
                        first_closed_idx = idx
                    last_closed_idx = idx
            self._route_closed_cache[rkey] = first_closed_idx

        keep_valid = first_closed_idx is None
        keep_opt = CandidateOption(
            option_type=ROUTE_KEEP,
            valid=keep_valid,
            new_edges=None,
            extra_time_sec=0.0,
            conflicts_count=occ_ahead,
            blocked_edges_avoided=0,
            target_platform_free=True,
            description="Keep nominal route" if keep_valid else "Nominal route blocked by outage",
        )

        # Fast-path: if train was already proven unroutable on this edge_idx/route, skip heavy Dijkstra
        if not keep_valid and rkey in self._unroutable_keys:
            opts = [
                keep_opt,
                CandidateOption(option_type=ROUTE_ALT_PLATFORM, valid=False, description="Unroutable"),
                CandidateOption(option_type=ROUTE_PASSING_LOOP, valid=False, description="Unroutable"),
                CandidateOption(option_type=ROUTE_DETOUR, valid=False, description="Unroutable"),
            ]
            self._cache[cache_key] = (now_t, opts)
            return opts

        # Option 1: ALT_PLATFORM at next stop or destination (only when blocked, approaching busy stop, or at origin)
        alt_plat_opt = CandidateOption(option_type=ROUTE_ALT_PLATFORM, valid=False, description="No alt platform")
        suffix_after_stop_clean = (
            last_closed_idx is None or last_closed_idx <= stop_idx
        )
        near_stop_or_blocked = (not keep_valid) or (dist_to_stop <= 10000.0 and (cur_stop_busy or occ_ahead > 0)) or (tr.edge_idx == 0 and cur_stop_busy)
        if near_stop_or_blocked and st_id and cur_active and stop_idx > tr.edge_idx and suffix_after_stop_clean:
            alt_key = (tr.train_id, tr.edge_idx, len(tr.route_edges), stop_idx, first_closed_idx)
            cached_alt = self._alt_cache.get(alt_key) if not force_refresh else None
            if cached_alt is not None and (not cur_stop_busy or cached_alt.target_platform_free or not cached_alt.valid):
                alt_plat_opt = self._refresh_opt_health(tr, cached_alt)
                if cur_stop_busy and not alt_plat_opt.target_platform_free and cached_alt.valid:
                    cached_alt = None
            if cached_alt is None:
                cur_role = graph.edges[cur_stop_edge].get("role", "platform")
                if cur_role in ("platform", "yard"):
                    allow_yard_alt = (
                        cur_role == "yard"
                        or tr.service_class == "Freight"
                        or (tr.service_type == "ecs_return" and stop_idx == len(tr.route_edges) - 1)
                    )
                    allow_plat_alt = (cur_role == "platform") or tr.service_class == "Freight"
                    cands = [
                        eid for eid in graph.station_candidate_edges(
                            st_id,
                            tr.consist,
                            allow_platform=allow_plat_alt,
                            allow_yard=allow_yard_alt,
                        )
                        if eid != cur_stop_edge
                    ]
                    if tr.service_class == "Freight" or (tr.service_type == "ecs_return" and stop_idx == len(tr.route_edges) - 1):
                        cands.sort(key=lambda eid: 0 if graph.edges[eid].get("role") == "yard" else 1)
                    free_cands = []
                    busy_cands = []
                    for eid in cands:
                        bid = graph.block_of_edge.get(eid)
                        owner = (il.block_owner.get(bid) or il.current_owner_of_resource(bid)) if bid else None
                        if owner is None or owner == tr.train_id:
                            free_cands.append(eid)
                        else:
                            busy_cands.append(eid)
                    ordered = free_cands[:3] + busy_cands[:1]
                    for target_plat in ordered:
                        new_suffix = self._build_local_detour(
                            tr, stop_idx, {target_plat}, penalties={}, prefer_thru=False
                        )
                        if new_suffix and len(new_suffix) >= 2:
                            if stop_idx == len(tr.route_edges) - 1 and self.sim.chain_rakes and tr.next_train_id:
                                if self.sim._plan_chained_chain(tr, tr.route_edges[-1], new_suffix[-1]) is None:
                                    continue
                            c_new, o_new, _, opp_new = self._route_health(tr, new_suffix, 0)
                            if c_new == 0:
                                nom_t = self._estimate_travel_time(tr, tr.route_edges[tr.edge_idx :])
                                new_t = self._estimate_travel_time(tr, new_suffix)
                                alt_plat_opt = CandidateOption(
                                    option_type=ROUTE_ALT_PLATFORM,
                                    valid=True,
                                    new_edges=new_suffix,
                                    extra_time_sec=new_t - nom_t,
                                    conflicts_count=o_new,
                                    blocked_edges_avoided=max(0, (1 if first_closed_idx is not None else 0)),
                                    target_platform_free=(target_plat in free_cands),
                                    uses_opposite_track=opp_new,
                                    description=f"Reassign platform at {st_id} -> {target_plat}",
                                )
                                break
                self._alt_cache[alt_key] = alt_plat_opt
        elif not cur_active and self._is_reassigned_origin_eligible(tr):
            res = self._plan_full_remaining_route(
                tr, penalties={}, prefer_thru=(tr.service_class in ("HighSpeed", "NightExpress")), allow_origin_reassign=True
            )
            if res is not None:
                full_new, is_orig = res
                alt_plat_opt = CandidateOption(
                    option_type=ROUTE_ALT_PLATFORM,
                    valid=True,
                    new_edges=full_new,
                    is_origin_reassignment=is_orig,
                    extra_time_sec=0.0,
                    conflicts_count=0,
                    blocked_edges_avoided=1,
                    target_platform_free=True,
                    description=f"Reassign closed origin at {tr.origin_station} -> {full_new[0]}",
                )

        # Option 2: PASSING_LOOP / slow-track diversion (topology-cached per edge_idx)
        loop_opt = CandidateOption(option_type=ROUTE_PASSING_LOOP, valid=False, description="No passing loop ahead")
        cur_role_now = graph.edges.get(cur_edge, {}).get("role", "")
        check_loop = ((tr.edge_idx % 6 == 0) or (occ_ahead > 0)) and (cur_role_now not in ("passing_loop", "slow"))
        if cur_active and keep_valid and check_loop and tr.edge_idx + 6 < len(tr.route_edges):
            lkey = (tr.train_id, tr.edge_idx, len(tr.route_edges))
            if not force_refresh and lkey in self._loop_cache:
                loop_opt = self._refresh_opt_health(tr, self._loop_cache[lkey])
            else:
                up_corrs = {
                    str(graph.edges.get(ke, {}).get("corridor_id", ""))
                    for ke in tr.route_edges[tr.edge_idx : tr.edge_idx + 28]
                }
                if up_corrs & self._loop_corridors:
                    max_rejoin = min(len(tr.route_edges) - 1, tr.edge_idx + 28)
                    for s_idx in sorted(tr.stop_edge_dwells.keys()):
                        if tr.edge_idx < s_idx <= max_rejoin and s_idx not in tr.completed_stops:
                            max_rejoin = s_idx
                            break
                    if max_rejoin > tr.edge_idx + 4 and graph.is_edge_compatible(tr.route_edges[max_rejoin], tr.consist):
                        penalties = {}
                        for k in range(tr.edge_idx + 1, max_rejoin):
                            ke = tr.route_edges[k]
                            k_role = graph.edges.get(ke, {}).get("role", "")
                            if k_role in ("mainline", "fast"):
                                penalties[ke] = 45.0
                        if penalties:
                            loop_suffix = self._build_local_detour(
                                tr, max_rejoin, {tr.route_edges[max_rejoin]}, penalties=penalties, prefer_thru=False
                            )
                            if loop_suffix and loop_suffix != tr.route_edges[tr.edge_idx :]:
                                _, o_loop, has_lp, opp_lp = self._route_health(tr, loop_suffix, 0)
                                if has_lp:
                                    nom_t = self._estimate_travel_time(tr, tr.route_edges[tr.edge_idx :])
                                    new_t = self._estimate_travel_time(tr, loop_suffix)
                                    loop_opt = CandidateOption(
                                        option_type=ROUTE_PASSING_LOOP,
                                        valid=True,
                                        new_edges=loop_suffix,
                                        extra_time_sec=new_t - nom_t,
                                        conflicts_count=o_loop,
                                        uses_passing_loop=True,
                                        uses_opposite_track=opp_lp,
                                        description="Divert via passing loop / slow track",
                                    )
                self._loop_cache[lkey] = loop_opt

        # Option 3: DETOUR around closed edges or heavily congested corridor ahead
        detour_opt = CandidateOption(option_type=ROUTE_DETOUR, valid=False, description="No detour needed/found")
        need_detour = (first_closed_idx is not None) or (occ_ahead >= 2 and tr.edge_idx % 6 == 0)
        if need_detour:
            dkey = (tr.train_id, tr.edge_idx, len(tr.route_edges), first_closed_idx)
            cached_d = self._detour_cache.get(dkey) if not force_refresh else None
            if cached_d is not None and (first_closed_idx is not None or (now_t - cached_d[0]) < 90.0):
                detour_opt = self._refresh_opt_health(tr, cached_d[1])
            else:
                penalties = {}
                for k in range(tr.edge_idx + 1, min(len(tr.route_edges), tr.edge_idx + self.lookahead_edges)):
                    ke = tr.route_edges[k]
                    bid = graph.block_of_edge.get(ke)
                    if bid:
                        owner = il.block_owner.get(bid) or il.current_owner_of_resource(bid)
                        if owner is not None and owner != tr.train_id:
                            penalties[ke] = 3200.0

                detour_suffix: Optional[List[str]] = None
                is_orig_detour = False

                # Fast local detour if all closed edges lie within local rejoin window
                if cur_active and (last_closed_idx is None or last_closed_idx <= tr.edge_idx + 24):
                    anchor_start = (last_closed_idx + 1) if last_closed_idx is not None else (tr.edge_idx + 2)
                    rejoin_idx = min(len(tr.route_edges) - 1, max(anchor_start + 2, tr.edge_idx + 12))
                    for s_idx in sorted(tr.stop_edge_dwells.keys()):
                        if tr.edge_idx < s_idx < rejoin_idx and s_idx not in tr.completed_stops:
                            rejoin_idx = s_idx
                            break
                    while rejoin_idx < len(tr.route_edges) - 1 and not graph.is_edge_compatible(tr.route_edges[rejoin_idx], tr.consist):
                        if rejoin_idx == stop_idx:
                            break
                        rejoin_idx += 1
                    goal_set: Set[str] = set()
                    if graph.is_edge_compatible(tr.route_edges[rejoin_idx], tr.consist):
                        goal_set.add(tr.route_edges[rejoin_idx])
                    elif rejoin_idx == stop_idx and st_id and last_closed_idx is not None and last_closed_idx <= stop_idx:
                        orig_role = graph.edges[cur_stop_edge].get("role", "platform")
                        allow_y_det = (
                            orig_role == "yard"
                            or tr.service_class == "Freight"
                            or (tr.service_type == "ecs_return" and stop_idx == len(tr.route_edges) - 1)
                        )
                        allow_p_det = (orig_role == "platform") or tr.service_class == "Freight"
                        goal_set.update(
                            graph.station_candidate_edges(
                                st_id, tr.consist, allow_platform=allow_p_det, allow_yard=allow_y_det
                            )
                        )
                        if rejoin_idx > tr.edge_idx:
                            goal_set.discard(cur_edge)
                    if goal_set:
                        cand_suf = self._build_local_detour(
                            tr,
                            rejoin_idx,
                            goal_set,
                            penalties=penalties,
                            prefer_thru=(tr.service_class in ("HighSpeed", "NightExpress")),
                            allow_opp_penalty_override=True,
                        )
                        if cand_suf and len(cand_suf) >= 2 and all(graph.is_edge_compatible(e, tr.consist) for e in cand_suf):
                            detour_suffix = cand_suf

                # Full multi-stop replan fallback when local rejoin can't clear downstream closures
                if detour_suffix is None and (first_closed_idx is not None):
                    res = self._plan_full_remaining_route(
                        tr,
                        penalties=penalties,
                        prefer_thru=(tr.service_class in ("HighSpeed", "NightExpress")),
                        allow_origin_reassign=True,
                    )
                    if res is not None:
                        detour_suffix, is_orig_detour = res

                if detour_suffix and len(detour_suffix) >= 2 and detour_suffix != tr.route_edges[tr.edge_idx :]:
                    c_det, o_det, lp_det, opp_det = self._route_health(tr, detour_suffix, 0)
                    valid_chain = True
                    if self.sim.chain_rakes and tr.next_train_id and detour_suffix[-1] != tr.route_edges[-1]:
                        if self.sim._plan_chained_chain(tr, tr.route_edges[-1], detour_suffix[-1]) is None:
                            valid_chain = False
                    if valid_chain and c_det == 0:
                        nom_t = self._estimate_travel_time(tr, tr.route_edges[tr.edge_idx :])
                        new_t = self._estimate_travel_time(tr, detour_suffix)
                        detour_opt = CandidateOption(
                            option_type=ROUTE_DETOUR,
                            valid=True,
                            new_edges=detour_suffix,
                            is_origin_reassignment=is_orig_detour,
                            extra_time_sec=new_t - nom_t,
                            conflicts_count=o_det,
                            blocked_edges_avoided=max(closed_ahead, 1 if first_closed_idx is not None else 0),
                            uses_passing_loop=lp_det,
                            uses_opposite_track=opp_det,
                            description="Gleiswechselbetrieb / full bypass detour",
                        )
                self._detour_cache[dkey] = (now_t, detour_opt)

        if not keep_valid and not alt_plat_opt.valid and not loop_opt.valid and not detour_opt.valid:
            self._unroutable_keys.add(rkey)
        opts = [keep_opt, alt_plat_opt, loop_opt, detour_opt]
        self._cache[cache_key] = (now_t, opts)
        return opts

    def build_skip_stop_bypass(self, tr: TrainState, skip_stations: Set[str]) -> Optional[List[str]]:
        """
        Plans a continuous route from `tr`'s current edge to `tr.dest_station`
        preferring `thru` bypass tracks and omitting stopped calls at `skip_stations`.
        """
        graph = self.sim.graph
        cur_edge = tr.route_edges[tr.edge_idx]
        if not graph.is_edge_compatible(cur_edge, tr.consist):
            return None
        cur_st = graph.edges[cur_edge].get("station_id") or tr.origin_station
        dest_st = graph.edges[tr.route_edges[-1]].get("station_id") or tr.dest_station
        if not cur_st or not dest_st or dest_st in skip_stations:
            return None

        rem_stops: List[str] = []
        for s_idx in sorted(tr.stop_edge_dwells.keys()):
            if s_idx > tr.edge_idx and s_idx not in tr.completed_stops:
                st_id = tr.stop_edge_stations.get(s_idx) or graph.edges[tr.route_edges[s_idx]].get("station_id")
                if st_id and str(st_id) not in skip_stations:
                    rem_stops.append(str(st_id))

        allow_yard = tr.service_class == "Freight" or tr.service_type in ("ecs_pullout", "ecs_return")
        allow_pocket = tr.service_type in ("shunt_to_pocket", "shunt_to_platform")
        plan = graph.find_route(
            [str(cur_st)] + rem_stops + [str(dest_st)],
            tr.consist,
            allow_yard_endpoints=allow_yard,
            prefer_thru=True,
            start_edge_override=[cur_edge],
            allow_pocket_endpoints=allow_pocket,
        )
        if plan is None or len(plan.edge_ids) < 2:
            return None
        if not all(graph.is_edge_compatible(e, tr.consist) for e in plan.edge_ids):
            return None
        if self.sim.chain_rakes and tr.next_train_id and plan.edge_ids[-1] != tr.route_edges[-1]:
            if self.sim._plan_chained_chain(tr, tr.route_edges[-1], plan.edge_ids[-1]) is None:
                return None
        return list(plan.edge_ids)

    def build_short_turn_route(
        self, tr: TrainState, candidate_stations_nearest_dest: Sequence[str]
    ) -> Optional[Tuple[str, List[str]]]:
        """
        Finds a clean short-turn route terminating at the closest open intermediate station
        in `candidate_stations_nearest_dest` (which must already exclude the closed terminal).
        """
        graph = self.sim.graph
        cur_edge = tr.route_edges[tr.edge_idx]
        if not graph.is_edge_compatible(cur_edge, tr.consist):
            return None
        cur_st = graph.edges[cur_edge].get("station_id") or tr.origin_station
        if not cur_st:
            return None

        rem_stops_all: List[str] = []
        for s_idx in sorted(tr.stop_edge_dwells.keys()):
            if s_idx > tr.edge_idx and s_idx not in tr.completed_stops:
                st_id = tr.stop_edge_stations.get(s_idx) or graph.edges[tr.route_edges[s_idx]].get("station_id")
                if st_id:
                    rem_stops_all.append(str(st_id))

        allow_yard = tr.service_class == "Freight" or tr.service_type in ("ecs_pullout", "ecs_return")
        for turn_st in candidate_stations_nearest_dest:
            open_targets = graph.station_candidate_edges(
                str(turn_st),
                tr.consist,
                allow_platform=True,
                allow_yard=allow_yard,
            )
            if not open_targets:
                continue
            mid_stops = []
            for rs in rem_stops_all:
                if rs == turn_st:
                    break
                mid_stops.append(rs)
            if str(turn_st) == str(cur_st):
                continue
            plan = graph.find_route(
                [str(cur_st)] + mid_stops + [str(turn_st)],
                tr.consist,
                allow_yard_endpoints=allow_yard,
                prefer_thru=False,
                start_edge_override=[cur_edge],
                goal_edge_override=open_targets,
            )
            if plan is not None and len(plan.edge_ids) >= 2 and all(graph.is_edge_compatible(e, tr.consist) for e in plan.edge_ids):
                return str(turn_st), list(plan.edge_ids)
        return None
