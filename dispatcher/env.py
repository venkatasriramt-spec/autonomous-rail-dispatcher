"""
dispatcher/env.py
Multi-train Gymnasium-compatible RL environment over DispatchableRailSimulator.
Supports variable active train counts (padded up to max_trains), strict invalid-action
masking, per-train dense reward shaping, and curriculum scenario sampling across
regional slices and persistent-rake master timetable windows.
"""

from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
import numpy as np

from .features import (
    EGO_DIM,
    MAX_NEIGHBORS,
    NEIGHBOR_DIM,
    OPT_DIM,
    _next_stop_info,
    estimate_train_lateness_sec,
    extract_train_observation,
    select_controllable_trains,
)
from .scenarios import EpisodeSpec, ScenarioBank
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
from .features import build_pool_context

PRIORITY_WEIGHTS: Dict[int, float] = {
    1: 3.0,   # HighSpeed
    2: 2.0,   # NightExpress / Fast Regional
    3: 1.4,   # Regional / SBahn
    4: 0.8,   # Freight
    5: 0.6,   # ECS / Shunt
}


class RailDispatchEnv:
    """
    Event-driven / fixed-interval multi-train dispatching environment.
    At each step (decision_interval_sec = 20s by default), controls up to `max_trains`
    active/upcoming trains simultaneously with per-train factored actions:
      - route_choice (0: KEEP, 1: ALT_PLATFORM, 2: PASSING_LOOP, 3: DETOUR)
      - hold_choice  (0: 0s, 1: 45s, 2: 90s)
      - speed_choice (0: 1.0, 1: 0.85, 2: 0.70, 3: 0.55)
    """

    def __init__(
        self,
        scenario_fn: Callable[[], EpisodeSpec],
        max_trains: int = 24,
        decision_interval_sec: float = 20.0,
        max_decision_steps: int = 600,
    ) -> None:
        self.scenario_fn = scenario_fn
        self.max_trains = max_trains
        self.decision_interval_sec = float(decision_interval_sec)
        self.max_decision_steps = max_decision_steps

        self.spec: Optional[EpisodeSpec] = None
        self.sim: Optional[DispatchableRailSimulator] = None
        self.route_gen: Optional[CandidateRouteGenerator] = None

        self._step_count: int = 0
        self._triggered_breakdowns: set = set()
        self._controlled_ids: List[str] = []
        self._last_candidates: Dict[str, List[CandidateOption]] = {}
        self._prev_dist: Dict[str, float] = {}
        self._prev_late: Dict[str, float] = {}
        self._prev_completed: set = set()
        self._prev_signal_stops: int = 0
        self._prev_deadlocks: int = 0

    def reset(self, spec: Optional[EpisodeSpec] = None) -> Dict[str, np.ndarray]:
        self.spec = spec if spec is not None else self.scenario_fn()
        self.sim = DispatchableRailSimulator(
            net_dict=self.spec.net_dict,
            rolling_stock=self.spec.rolling_stock,
            services=self.spec.services,
            start_sec=self.spec.start_sec,
            horizon_sec=self.spec.horizon_sec,
            dt_sec=self.spec.dt_sec,
            deadlock_timeout_sec=self.spec.deadlock_timeout_sec,
            rakes=self.spec.rakes,
            chain_rakes=self.spec.chain_rakes,
        )
        for tid, delay_sec in self.spec.initial_delays.items():
            self.sim.inject_delay(tid, delay_sec)

        self.route_gen = CandidateRouteGenerator(self.sim)
        self._step_count = 0
        self._triggered_breakdowns = set()
        self._prev_dist = {tid: tr.dist_along_route_m for tid, tr in self.sim.trains.items()}
        self._prev_late = {tid: 0.0 for tid in self.sim.trains}
        self._prev_completed = set()
        self._prev_signal_stops = 0
        self._prev_deadlocks = 0

        # Advance until first controllable train appears (up to 15 min) to avoid empty steps
        for _ in range(45):
            if select_controllable_trains(self.sim, max_trains=1):
                break
            if self.sim.time_sec >= self.sim.end_sec:
                break
            self._advance_sim(self.decision_interval_sec)

        return self._build_obs()

    def _advance_sim(self, duration_sec: float) -> None:
        assert self.sim is not None and self.spec is not None
        n_sub = max(1, int(round(duration_sec / self.sim.dt_sec)))
        for _ in range(n_sub):
            if self.sim.time_sec >= self.sim.end_sec:
                break
            if all(t.status == "completed" for t in self.sim.trains.values()):
                break
            for bd_t, bd_id, bd_dur in self.spec.scheduled_breakdowns:
                if bd_id not in self._triggered_breakdowns and self.sim.time_sec >= bd_t:
                    self.sim.trigger_breakdown(bd_id, bd_dur)
                    self._triggered_breakdowns.add(bd_id)
            self.sim.step()

    def _build_obs(self) -> Dict[str, np.ndarray]:
        assert self.sim is not None and self.route_gen is not None
        selected = select_controllable_trains(self.sim, max_trains=self.max_trains)
        self._controlled_ids = [tr.train_id for tr in selected]
        self._last_candidates.clear()

        N = self.max_trains
        ego = np.zeros((N, EGO_DIM), dtype=np.float32)
        neighbors = np.zeros((N, MAX_NEIGHBORS, NEIGHBOR_DIM), dtype=np.float32)
        neighbor_mask = np.zeros((N, MAX_NEIGHBORS), dtype=bool)
        route_opts = np.zeros((N, NUM_ROUTE_OPTIONS, OPT_DIM), dtype=np.float32)
        route_mask = np.zeros((N, NUM_ROUTE_OPTIONS), dtype=bool)
        route_mask[:, ROUTE_KEEP] = True
        hold_mask = np.ones((N, len(HOLD_OPTIONS_SEC)), dtype=bool)
        speed_mask = np.ones((N, len(SPEED_RATIOS)), dtype=bool)
        train_mask = np.zeros(N, dtype=bool)

        active_pool = [
            o for o in self.sim.trains.values()
            if o.status not in ("completed", "waiting_inbound")
        ]
        pool_ctx = build_pool_context(self.sim, active_pool)

        for i, tr in enumerate(selected):
            obs_i = extract_train_observation(
                self.sim, tr, self.route_gen, active_pool=active_pool, pool_ctx=pool_ctx
            )
            self._last_candidates[tr.train_id] = self.route_gen.get_candidates(tr)
            train_mask[i] = True
            ego[i] = obs_i["ego"]
            neighbors[i] = obs_i["neighbors"]
            neighbor_mask[i] = obs_i["neighbor_mask"]
            route_opts[i] = obs_i["route_opts"]
            route_mask[i] = obs_i["route_mask"]
            hold_mask[i] = obs_i["hold_mask"]
            speed_mask[i] = obs_i["speed_mask"]

        self._last_obs_ego = ego
        return {
            "ego": ego,
            "neighbors": neighbors,
            "neighbor_mask": neighbor_mask,
            "route_opts": route_opts,
            "route_mask": route_mask,
            "hold_mask": hold_mask,
            "speed_mask": speed_mask,
            "train_mask": train_mask,
        }

    def step(
        self, actions: np.ndarray
    ) -> Tuple[Dict[str, np.ndarray], np.ndarray, bool, Dict[str, Any]]:
        """
        `actions` shape: (max_trains, 3) -> [route_idx, hold_idx, speed_idx].
        Returns (next_obs, per_train_rewards (max_trains,), done, info).
        """
        assert self.sim is not None and self.route_gen is not None
        N = self.max_trains
        per_train_rew = np.zeros(N, dtype=np.float32)

        # 1. Apply actions for controlled trains & record intervention costs
        action_costs = np.zeros(N, dtype=np.float32)
        controlled_idx_map: Dict[str, int] = {}
        for i, tid in enumerate(self._controlled_ids):
            controlled_idx_map[tid] = i
            tr_ctrl = self.sim.trains[tid]
            r_act = int(actions[i, 0])
            h_act = int(actions[i, 1])
            s_act = int(actions[i, 2])

            cands = self._last_candidates.get(tid)
            keep_confs = cands[ROUTE_KEEP].conflicts_count if cands else 0
            has_ego = hasattr(self, "_last_obs_ego")
            faster_behind = bool(self._last_obs_ego[i, 28] > 0.5) if has_ego else False
            opposing_st = bool(self._last_obs_ego[i, 29] > 0.5) if has_ego else False
            occ_ratio = float(self._last_obs_ego[i, 24]) if has_ego else 0.0
            dist_conf_norm = float(self._last_obs_ego[i, 22]) if has_ego else 1.0
            _, _, stop_eid = _next_stop_info(self.sim, tr_ctrl)
            stop_busy = False
            if stop_eid:
                sbid = self.sim.graph.block_of_edge.get(stop_eid)
                if sbid:
                    sowner = self.sim.interlocking.block_owner.get(sbid) or self.sim.interlocking.current_owner_of_resource(sbid)
                    stop_busy = (sowner is not None and sowner != tid)

            if cands and 0 <= r_act < len(cands) and r_act != ROUTE_KEEP:
                opt = cands[r_act]
                if opt.valid:
                    if self.sim.apply_candidate_option(tid, opt):
                        self.route_gen.invalidate(tid)
                        if opt.blocked_edges_avoided > 0:
                            action_costs[i] += 0.45
                        elif r_act == ROUTE_ALT_PLATFORM and stop_busy and opt.target_platform_free:
                            action_costs[i] += 0.02
                        elif r_act == ROUTE_PASSING_LOOP and (faster_behind or (keep_confs > 0 and tr_ctrl.speed_mps < 0.5)):
                            action_costs[i] += 0.02
                        elif keep_confs == 0 and not stop_busy and not faster_behind:
                            action_costs[i] -= 0.12

            hold_sec = HOLD_OPTIONS_SEC[h_act] if 0 <= h_act < len(HOLD_OPTIONS_SEC) else 0.0
            if hold_sec > 0.0:
                if self.sim.apply_hold(tid, hold_sec):
                    if not (opposing_st or faster_behind):
                        action_costs[i] -= 0.12

            ratio = SPEED_RATIOS[s_act] if 0 <= s_act < len(SPEED_RATIOS) else 1.0
            self.sim.set_speed_ratio(tid, ratio)
            if tr_ctrl.status == "running":
                if ratio < 0.99 and dist_conf_norm < 0.48 and tr_ctrl.speed_mps > 12.0:
                    action_costs[i] += 0.015
                elif ratio < 0.99 and (dist_conf_norm >= 0.50 or tr_ctrl.speed_mps <= 12.0):
                    action_costs[i] -= 0.06
            if tr_ctrl.status == "running" and tr_ctrl.speed_mps < 0.2 and self.sim.time_sec >= tr_ctrl.hold_until_sec:
                # Penalize sitting deadlocked/stalled at a red signal
                pw_c = PRIORITY_WEIGHTS.get(tr_ctrl.priority, 1.0)
                action_costs[i] -= 0.10 * pw_c

        # 2. Step physics simulator over decision interval
        wait_before = self.sim.metrics.total_wait_sec
        self._advance_sim(self.decision_interval_sec)
        self._step_count += 1

        # 3. Compute dense per-train rewards + fleet coordination terms
        stops_delta = self.sim.metrics.signal_stops - self._prev_signal_stops
        self._prev_signal_stops = self.sim.metrics.signal_stops
        deadlocks_delta = self.sim.deadlocks - self._prev_deadlocks
        self._prev_deadlocks = self.sim.deadlocks
        wait_delta = self.sim.metrics.total_wait_sec - wait_before

        fleet_completion_rew = 0.0
        for tid, tr in self.sim.trains.items():
            pw = PRIORITY_WEIGHTS.get(tr.priority, 1.0)
            r_local = 0.0

            # Distance progress reward (encourages steady movement without overpowering conflict resolution)
            d_now = tr.dist_along_route_m
            dd = max(0.0, d_now - self._prev_dist.get(tid, 0.0))
            self._prev_dist[tid] = d_now
            r_local += 0.00018 * dd

            # Schedule lateness delta penalty
            late_now = max(0.0, estimate_train_lateness_sec(self.sim, tr))
            dl = late_now - self._prev_late.get(tid, 0.0)
            self._prev_late[tid] = late_now
            if dl > 0.0:
                r_local -= 0.002 * pw * dl

            # Arrival completion bonus (extra credit for freeing chained physical rakes on time)
            if tr.status == "completed" and tid not in self._prev_completed:
                self._prev_completed.add(tid)
                on_time_bonus = 2.0 if tr.delay_sec <= 180.0 else 0.0
                rake_chain_bonus = 1.0 if tr.next_train_id else 0.0
                delay_pen = 0.006 * max(0.0, tr.delay_sec - 30.0)
                comp_r = pw * (3.5 + on_time_bonus + rake_chain_bonus - delay_pen)
                r_local += comp_r
                fleet_completion_rew += 0.18 * comp_r

            if tid in controlled_idx_map:
                idx = controlled_idx_map[tid]
                per_train_rew[idx] += r_local

        # Distribute global coordination / smoothness signals across controlled trains
        n_ctrl = max(1, len(self._controlled_ids))
        shared_term = (
            fleet_completion_rew / n_ctrl
            - 0.12 * stops_delta / n_ctrl
            - 0.0015 * wait_delta / n_ctrl
            - 8.0 * deadlocks_delta
        )

        all_done = all(t.status == "completed" for t in self.sim.trains.values())
        time_up = self.sim.time_sec >= self.sim.end_sec or self._step_count >= self.max_decision_steps
        done = all_done or time_up

        if done and all_done and self.sim.deadlocks == 0:
            shared_term += 2.0

        for i in range(len(self._controlled_ids)):
            per_train_rew[i] += action_costs[i] + shared_term

        next_obs = self._build_obs()
        info: Dict[str, Any] = {
            "controlled_ids": list(controlled_idx_map.keys()),
            "next_controlled_ids": list(self._controlled_ids),
        }
        if done:
            info["summary"] = self.sim.summary()
            info["metrics"] = self.sim.metrics
            info["scenario"] = self.spec.name if self.spec else ""
        return next_obs, per_train_rew, done, info
