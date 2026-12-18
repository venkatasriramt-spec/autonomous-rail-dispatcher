"""
backend/core/sim_manager.py
Thread-safe per-session simulation engine wrapping v2 DispatchableRailSimulator,
Entity-Attention PPO / heuristic dispatchers, timed track disruptions, and
real-time 4 Hz WebSocket telemetry broadcasting.
"""

import asyncio
import logging
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional, Set, Tuple

from dispatcher.features import _next_stop_info, estimate_train_lateness_sec
from dispatcher.sim_adapter import (
    ROUTE_ALT_PLATFORM,
    ROUTE_DETOUR,
    ROUTE_PASSING_LOOP,
    CandidateRouteGenerator,
    DispatchableRailSimulator,
)
from backend.config import (
    DEFAULT_DAY,
    DEFAULT_END_DAY,
    DEFAULT_END_SEC,
    DEFAULT_MODEL,
    DEFAULT_PURE_TIMETABLE,
    DEFAULT_START_SEC,
    DISPATCH_INTERVAL_SEC,
    SIM_DT_SEC,
    TELEMETRY_HZ,
    VALID_DAYS,
    WARMUP_DT_SEC,
)
from backend.core.dispatcher_bridge import DispatcherBridge
from backend.core.network_geometry import network_repo
from backend.core.telemetry_streamer import TelemetryStreamer
from backend.schemas.models import (
    ActiveDisruption,
    DispatcherActionEvent,
    FleetKPIs,
    PlatformTelemetry,
    SimulationState,
    TelemetryFrame,
    TrainTelemetry,
)

logger = logging.getLogger("sim_manager")


class DisruptionConflictError(Exception):
    """Raised when a track closure conflicts with an occupying train and force=False."""


def _format_sim_time(sec: float) -> str:
    total = max(0, int(sec))
    rem = total % 86400
    h = rem // 3600
    m = (rem % 3600) // 60
    s = rem % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


@dataclass
class _DisruptionRecord:
    id: str
    kind: str  # track_closure | tsr | platform_closure | train_breakdown | train_hold
    target_id: str
    affected_edge_ids: List[str]
    label: str
    severity: str
    speed_cap_kmh: Optional[float]
    started_at_sec: float
    expires_at_sec: Optional[float]
    include_reverse: bool
    is_system: bool = False


class SimulationManager:
    """Manages an isolated full-network railway simulation lifecycle for a user session."""

    def __init__(self, streamer: Optional[TelemetryStreamer] = None) -> None:
        self.streamer: TelemetryStreamer = streamer or TelemetryStreamer()
        self.bridge: DispatcherBridge = DispatcherBridge(DEFAULT_MODEL)
        self._lock = threading.RLock()
        self.event_loop: Optional[asyncio.AbstractEventLoop] = None

        self.day: str = DEFAULT_DAY
        self.end_day: str = DEFAULT_END_DAY
        self.pure_timetable: bool = DEFAULT_PURE_TIMETABLE
        self.start_time_sec: float = DEFAULT_START_SEC
        self.end_time_sec: float = DEFAULT_END_SEC
        self.window_end_sec: float = DEFAULT_END_SEC
        self.day_span: int = 0
        self.speed_multiplier: float = 5.0
        self.state: SimulationState = SimulationState.STOPPED
        self.auto_paused: bool = False
        self._was_running_before_autopause: bool = False

        self.sim: Optional[DispatchableRailSimulator] = None
        self.route_gen: Optional[CandidateRouteGenerator] = None
        self._scheduled_breakdowns: List[Tuple[float, str, float]] = []
        self._triggered_breakdowns: Set[str] = set()
        self._last_dispatch_sec: float = -1e9
        self._day_completed: bool = False
        self._log_exported: bool = False
        self._daily_summary: Optional[Dict[str, Any]] = None
        self._window_started: bool = False
        self._warmup_completed_ids: Set[str] = set()
        self._warmup_signal_stops: int = 0
        self._warmup_wait_sec: float = 0.0
        self._warmup_reroutes: int = 0
        self._warmup_holds: int = 0
        self._warmup_speed_advisories: int = 0
        self._warmup_overtakes: int = 0
        self._warmup_cancellations: int = 0
        self._warmup_skip_stops: int = 0
        self._warmup_short_turns: int = 0
        self._warmup_rake_substitutions: int = 0
        self._warmup_collisions: int = 0
        self._warmup_deadlocks: int = 0

        # Track original edge physics before disruptions so overlapping disruptions restore cleanly
        self._orig_edge_state: Dict[str, Tuple[bool, float]] = {}
        self._disruptions: Dict[str, _DisruptionRecord] = {}
        self._deferred_outage_logged: Dict[str, Optional[float]] = {}
        self._deferred_outage_records: Dict[str, str] = {}
        self._recent_actions: Deque[DispatcherActionEvent] = deque(maxlen=80)
        self._action_history: List[DispatcherActionEvent] = []

        self._worker_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

    def set_event_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.event_loop = loop

    @property
    def sim_time_sec(self) -> float:
        with self._lock:
            return float(self.sim.time_sec) if self.sim is not None else self.start_time_sec

    def _record_action(self, vehicle_id: str, action_type: str, details: str) -> None:
        t_sec = float(self.sim.time_sec) if self.sim is not None else self.start_time_sec
        evt = DispatcherActionEvent(
            timestamp_sec=round(t_sec, 1),
            time_formatted=_format_sim_time(t_sec),
            vehicle_id=str(vehicle_id),
            action_type=action_type,
            details=details,
            dispatcher_model=self.bridge.active_model_name,
        )
        self._recent_actions.appendleft(evt)
        self._action_history.append(evt)

    def ensure_initialized(self) -> None:
        with self._lock:
            if self.sim is None:
                if not self.day:
                    raise ValueError("Please choose Start Day and End Day before starting the simulation.")
                self._init_simulation_locked(
                    day=self.day,
                    start_time_sec=self.start_time_sec,
                    model=self.bridge.active_model_name or None,
                )

    def _init_simulation_locked(
        self,
        day: str,
        start_time_sec: float,
        model: Optional[str],
        pure_timetable: Optional[bool] = None,
        end_day: Optional[str] = None,
        end_time_sec: Optional[float] = None,
    ) -> None:
        norm_day = (day or "").strip().lower()[:3]
        if norm_day not in VALID_DAYS:
            raise ValueError(f"Invalid start day '{day}'. Expected one of {', '.join(VALID_DAYS)}")
        raw_end = end_day or self.end_day or norm_day
        norm_end_day = raw_end.strip().lower()[:3]
        if norm_end_day not in VALID_DAYS:
            raise ValueError(f"Invalid end day '{norm_end_day}'. Expected one of {', '.join(VALID_DAYS)}")

        self.day = norm_day
        self.end_day = norm_end_day
        if pure_timetable is not None:
            self.pure_timetable = bool(pure_timetable)
        self.start_time_sec = max(0.0, min(86399.0, float(start_time_sec)))
        self.end_time_sec = max(0.0, min(86399.0, float(end_time_sec if end_time_sec is not None else self.end_time_sec)))
        if model and str(model).strip():
            self.bridge.switch_model(str(model))

        bank = network_repo.get_bank()
        spec, win_start, win_end, day_span = bank.build_multi_day_window(
            start_day=self.day,
            start_time_sec=self.start_time_sec,
            end_day=self.end_day,
            end_time_sec=self.end_time_sec,
            pure_timetable=self.pure_timetable,
            dt_sec=SIM_DT_SEC,
        )
        self.start_time_sec = win_start
        self.window_end_sec = win_end
        self.day_span = day_span

        # Always shallow-clone net["edges"] so session disruptions never mutate shared base_net
        net_copy = dict(spec.net_dict)
        net_copy["edges"] = {eid: dict(e) for eid, e in spec.net_dict["edges"].items()}

        sim = DispatchableRailSimulator(
            net_dict=net_copy,
            rolling_stock=spec.rolling_stock,
            services=spec.services,
            start_sec=0.0,
            horizon_sec=spec.horizon_sec,
            dt_sec=SIM_DT_SEC,
            deadlock_timeout_sec=spec.deadlock_timeout_sec,
            rakes=spec.rakes,
            chain_rakes=spec.chain_rakes,
        )
        for tid, delay_s in spec.initial_delays.items():
            sim.inject_delay(tid, delay_s)

        route_gen = CandidateRouteGenerator(sim)
        self.sim = sim
        self.route_gen = route_gen
        self._scheduled_breakdowns = list(spec.scheduled_breakdowns)
        self._triggered_breakdowns.clear()
        self._orig_edge_state.clear()
        self._disruptions.clear()
        self._deferred_outage_logged.clear()
        self._deferred_outage_records.clear()
        self._recent_actions.clear()
        self._action_history.clear()
        self._day_completed = False
        self._log_exported = False
        self._daily_summary = None
        self._last_dispatch_sec = -1e9

        # Register any procedural engineering outages/TSRs on Tue-Sun in active disruptions
        closed_eids = [
            eid for eid, ed in sim.graph.edges.items()
            if ed.get("operational_status") == "closed_maintenance"
        ]
        for eid in closed_eids:
            ed = sim.graph.edges[eid]
            self._orig_edge_state.setdefault(eid, (True, float(ed.get("max_speed_mps", 27.78))))
        if closed_eids:
            did = "sys_closures"
            self._disruptions[did] = _DisruptionRecord(
                id=did,
                kind="track_closure",
                target_id=closed_eids[0],
                affected_edge_ids=closed_eids,
                label=f"Scheduled Maintenance Closures ({len(closed_eids)} edges)",
                severity="warning",
                speed_cap_kmh=None,
                started_at_sec=0.0,
                expires_at_sec=None,
                include_reverse=False,
                is_system=True,
            )

        tsr_eids = [
            eid for eid, ed in sim.graph.edges.items()
            if ed.get("operational_status") == "tsr_restricted"
        ]
        for eid in tsr_eids:
            ed = sim.graph.edges[eid]
            self._orig_edge_state.setdefault(eid, (bool(ed.get("active", True)), float(ed.get("max_speed_mps", 27.78))))
        if tsr_eids:
            did = "sys_tsrs"
            self._disruptions[did] = _DisruptionRecord(
                id=did,
                kind="tsr",
                target_id=tsr_eids[0],
                affected_edge_ids=tsr_eids,
                label=f"Scheduled Speed Restrictions ({len(tsr_eids)} edges)",
                severity="info",
                speed_cap_kmh=None,
                started_at_sec=0.0,
                expires_at_sec=None,
                include_reverse=False,
                is_system=True,
            )

        # Fast-forward silently from 00:00 to start_time_sec using WARMUP_DT_SEC.
        # Use StaticBaseline on pure timetable (zero outages -> fast warm-up) or SmartLookahead
        # when outages are enabled, then run the selected policy live from start_time_sec.
        if self.start_time_sec > 0.0:
            from backend.core.dispatcher_bridge import get_policy_instance
            if self.pure_timetable:
                warmup_policy = get_policy_instance("static")
            elif self.bridge.active_model_name in ("hybrid_ai", "ai_entity_ppo", ""):
                warmup_policy = get_policy_instance("smart_lookahead")
            else:
                warmup_policy = None
            while sim.time_sec < self.start_time_sec - 1e-6:
                dt_step = min(WARMUP_DT_SEC, self.start_time_sec - sim.time_sec)
                self._process_scheduled_breakdowns_locked()
                if (sim.time_sec - self._last_dispatch_sec) >= DISPATCH_INTERVAL_SEC:
                    if warmup_policy is not None:
                        warmup_policy.act(sim, route_gen)
                    else:
                        self.bridge.step_dispatch(sim, route_gen)
                    self._last_dispatch_sec = sim.time_sec
                sim.step(dt_step)

        # Snapshot pre-window warm-up counters so window KPIs start at zero
        self._warmup_completed_ids = {
            tr.train_id for tr in sim.trains.values() if tr.status == "completed"
        }
        self._warmup_signal_stops = int(sim.metrics.signal_stops)
        self._warmup_wait_sec = float(sim.metrics.total_wait_sec)
        self._warmup_reroutes = int(sim.metrics.reroutes_applied)
        self._warmup_holds = int(sim.metrics.holds_applied)
        self._warmup_speed_advisories = int(sim.metrics.speed_advisories_applied)
        self._warmup_overtakes = int(sim.metrics.overtakes_facilitated)
        self._warmup_cancellations = int(sim.metrics.cancellations_applied)
        self._warmup_skip_stops = int(sim.metrics.skip_stops_applied)
        self._warmup_short_turns = int(sim.metrics.short_turns_applied)
        self._warmup_rake_substitutions = int(sim.metrics.rake_substitutions)
        self._warmup_collisions = int(sim.collisions)
        self._warmup_deadlocks = int(sim.deadlocks)
        self._window_started = False

        # Attach live telemetry instrumentation AFTER warm-up so action stream stays clean
        self.bridge.instrument_simulator(sim, self._record_action)
        self.state = SimulationState.STOPPED
        self.auto_paused = False
        self._was_running_before_autopause = False

    def _process_scheduled_breakdowns_locked(self) -> None:
        if self.sim is None:
            return
        for bd_t, bd_id, bd_dur in self._scheduled_breakdowns:
            if bd_id not in self._triggered_breakdowns and self.sim.time_sec >= bd_t:
                self.sim.trigger_breakdown(bd_id, bd_dur)
                self._triggered_breakdowns.add(bd_id)
                did = f"bd_{bd_id}"
                self._disruptions[did] = _DisruptionRecord(
                    id=did,
                    kind="train_breakdown",
                    target_id=bd_id,
                    affected_edge_ids=[],
                    label=f"Scheduled Breakdown: {bd_id}",
                    severity="critical",
                    speed_cap_kmh=None,
                    started_at_sec=self.sim.time_sec,
                    expires_at_sec=self.sim.time_sec + bd_dur,
                    include_reverse=False,
                    is_system=True,
                )

    def _expire_disruptions_locked(self) -> None:
        if self.sim is None or self.route_gen is None:
            return
        now = self.sim.time_sec
        expired_ids = [
            did for did, rec in self._disruptions.items()
            if rec.expires_at_sec is not None and now >= rec.expires_at_sec
        ]
        if not expired_ids:
            return
        for did in expired_ids:
            self._remove_disruption_locked(did, reason="expired")

    def _recompute_edge_states_locked(self, candidate_edges: Set[str]) -> None:
        if self.sim is None or self.route_gen is None:
            return
        net_edges = self.sim.graph.net["edges"]
        topology_changed = False

        for eid in candidate_edges:
            if eid not in self.sim.graph.edges:
                continue
            orig_active, orig_speed = self._orig_edge_state.get(
                eid,
                (bool(self.sim.graph.edges[eid].get("active", True)), float(self.sim.graph.edges[eid].get("max_speed_mps", 27.78))),
            )
            eff_active = orig_active
            eff_speed = orig_speed
            for rec in self._disruptions.values():
                if eid not in rec.affected_edge_ids:
                    continue
                if rec.kind in ("track_closure", "platform_closure"):
                    eff_active = False
                elif rec.kind == "tsr" and rec.speed_cap_kmh is not None:
                    eff_speed = min(eff_speed, float(rec.speed_cap_kmh) / 3.6)

            ed = self.sim.graph.edges[eid]
            if bool(ed.get("active", True)) != eff_active:
                topology_changed = True
            ed["active"] = eff_active
            ed["max_speed_mps"] = eff_speed
            if eid in net_edges:
                net_edges[eid]["active"] = eff_active
                net_edges[eid]["max_speed_mps"] = eff_speed

            if eff_active == orig_active and abs(eff_speed - orig_speed) < 1e-6:
                self._orig_edge_state.pop(eid, None)

        if topology_changed:
            (
                self.sim.graph.single_track_edge_span,
                self.sim.graph.corridor_rail_span,
                self.sim.graph.forced_single_track_edges,
            ) = self.sim.graph._index_corridor_spans(self.sim.graph.net)
            self.route_gen.invalidate()

    def _remove_disruption_locked(self, disruption_id: str, reason: str = "cleared") -> bool:
        rec = self._disruptions.pop(disruption_id, None)
        if rec is None or self.sim is None:
            return False

        if rec.affected_edge_ids:
            self._recompute_edge_states_locked(set(rec.affected_edge_ids))
        if rec.kind == "train_breakdown":
            tr = self.sim.trains.get(rec.target_id)
            if tr is not None and tr.status == "broken_down" and reason == "cleared":
                tr.breakdown_until_sec = self.sim.time_sec
                tr.status = "running"
        elif rec.kind == "train_hold":
            tr = self.sim.trains.get(rec.target_id)
            if tr is not None and reason == "cleared":
                tr.hold_until_sec = min(tr.hold_until_sec, self.sim.time_sec)

        self._record_action(rec.target_id, f"DISRUPTION_{reason.upper()}", f"{rec.label} ({reason})")
        if rec.kind in ("track_closure", "platform_closure") and self.sim is not None:
            for tid, did in list(self._deferred_outage_records.items()):
                if did == disruption_id:
                    self._deferred_outage_records.pop(tid, None)
                    self._deferred_outage_logged.pop(tid, None)
                    tr = self.sim.trains.get(tid)
                    if tr is not None and tr.status in ("scheduled", "stabled", "turnaround", "held"):
                        if reason == "cleared":
                            tr.hold_until_sec = min(tr.hold_until_sec, max(tr.scheduled_departure_sec, self.sim.time_sec))
                            self._record_action(tid, "RESCHEDULED", f"Outage cleared early — departure restored for {tid}")
        return True

    def configure(
        self,
        day: Optional[str] = None,
        model: Optional[str] = None,
        speed: Optional[float] = None,
        start_time_sec: Optional[float] = None,
        pure_timetable: Optional[bool] = None,
        end_day: Optional[str] = None,
        end_time_sec: Optional[float] = None,
    ) -> None:
        with self._lock:
            if speed is not None:
                self.speed_multiplier = max(0.5, min(100.0, float(speed)))
            need_reset = (
                (day is not None and day.strip().lower()[:3] != self.day)
                or (end_day is not None and end_day.strip().lower()[:3] != self.end_day)
                or (start_time_sec is not None and abs(float(start_time_sec) - self.start_time_sec) > 1.0)
                or (end_time_sec is not None and abs(float(end_time_sec) - self.end_time_sec) > 1.0)
                or (pure_timetable is not None and bool(pure_timetable) != self.pure_timetable)
            )
            if model is not None:
                self.bridge.switch_model(model)
            if need_reset or self.sim is None:
                self._stop_worker_locked()
                self._init_simulation_locked(
                    day=day or self.day,
                    start_time_sec=start_time_sec if start_time_sec is not None else self.start_time_sec,
                    model=model or self.bridge.active_model_name,
                    pure_timetable=pure_timetable,
                    end_day=end_day,
                    end_time_sec=end_time_sec,
                )

    def play(self) -> None:
        with self._lock:
            if not self.bridge.active_model_name or self.bridge.policy is None:
                raise ValueError("Please select a Dispatcher Policy before starting the simulation.")
            self.ensure_initialized()
            if self._day_completed:
                return
            self._window_started = True
            self.auto_paused = False
            self._was_running_before_autopause = False
            if self.state == SimulationState.RUNNING and self._worker_thread and self._worker_thread.is_alive():
                return
            self.state = SimulationState.RUNNING
            self._start_worker_locked()
        self._emit_telemetry()

    def pause(self) -> None:
        with self._lock:
            self.auto_paused = False
            self._was_running_before_autopause = False
            self._stop_worker_locked()
            if self.sim is not None and self._window_started:
                self.state = SimulationState.PAUSED
            else:
                self.state = SimulationState.STOPPED
        self._emit_telemetry()

    def auto_pause_simulation(self) -> None:
        with self._lock:
            if self.state == SimulationState.RUNNING:
                self._was_running_before_autopause = True
                self.auto_paused = True
                self._stop_worker_locked()
                self.state = SimulationState.PAUSED
                logger.info("Auto-paused simulation due to zero WebSocket clients.")
        self._emit_telemetry()

    def auto_resume_simulation(self) -> None:
        with self._lock:
            if self.auto_paused and self._was_running_before_autopause and not self._day_completed:
                self.auto_paused = False
                self._was_running_before_autopause = False
                self.state = SimulationState.RUNNING
                self._start_worker_locked()
                logger.info("Auto-resumed simulation on WebSocket reconnect.")
        self._emit_telemetry()

    def set_speed(self, speed: float) -> None:
        with self._lock:
            self.speed_multiplier = max(0.5, min(100.0, float(speed)))
        self._emit_telemetry()

    def step_once(self) -> TelemetryFrame:
        with self._lock:
            if not self.bridge.active_model_name or self.bridge.policy is None:
                raise ValueError("Please select a Dispatcher Policy before starting the simulation.")
            self.ensure_initialized()
            self._window_started = True
            self._step_sim_locked()
            frame = self._build_telemetry_frame_locked()
        self._broadcast_frame(frame)
        return frame

    def reset(
        self,
        day: Optional[str] = None,
        start_time_sec: Optional[float] = None,
        model: Optional[str] = None,
        pure_timetable: Optional[bool] = None,
        end_day: Optional[str] = None,
        end_time_sec: Optional[float] = None,
    ) -> TelemetryFrame:
        with self._lock:
            target_day = day or self.day
            if not target_day and self.sim is None:
                if pure_timetable is not None:
                    self.pure_timetable = bool(pure_timetable)
                if start_time_sec is not None:
                    self.start_time_sec = max(0.0, min(86399.0, float(start_time_sec)))
                if end_time_sec is not None:
                    self.end_time_sec = max(0.0, min(86399.0, float(end_time_sec)))
                frame = self._build_idle_telemetry_frame_locked()
            else:
                self._stop_worker_locked()
                self._init_simulation_locked(
                    day=target_day,
                    start_time_sec=start_time_sec if start_time_sec is not None else self.start_time_sec,
                    model=model or self.bridge.active_model_name or None,
                    pure_timetable=pure_timetable,
                    end_day=end_day,
                    end_time_sec=end_time_sec,
                )
                frame = self._build_telemetry_frame_locked()
        self._broadcast_frame(frame)
        return frame

    def switch_model(self, model_name: str) -> str:
        with self._lock:
            canonical = self.bridge.switch_model(model_name)
            if self._window_started:
                self._record_action("DISPATCHER", "MODEL_SWITCH", f"Switched active dispatcher to {canonical}")
            frame = (
                self._build_telemetry_frame_locked()
                if self.sim is not None
                else self._build_idle_telemetry_frame_locked()
            )
        self._broadcast_frame(frame)
        return canonical

    def _handle_outage_contingencies_locked(self) -> None:
        """
        Applies realistic railway outage contingencies when a train encounters
        closed track/station platforms that normal alt-platform or detour cannot avoid:
          - Origin blocked: Hold/reschedule if timed; cancel (+ spare rake check) if indefinite.
          - Intermediate stop closed: Skip-stop & bypass on thru track; else hold (timed) / short-turn or cancel (indefinite).
          - Terminal closed: Hold (timed/unspawned) or short-turn at closest open hub ahead (mid-journey indefinite) or cancel.
        """
        if self.sim is None or self.route_gen is None:
            return
        sim = self.sim
        graph = sim.graph
        route_gen = self.route_gen

        closed_edge_to_rec: Dict[str, _DisruptionRecord] = {}
        for rec in self._disruptions.values():
            if rec.kind in ("track_closure", "platform_closure"):
                for eid in rec.affected_edge_ids:
                    ed = graph.edges.get(eid)
                    if ed is not None and not ed.get("active", True):
                        closed_edge_to_rec[eid] = rec
        if not closed_edge_to_rec:
            return

        use_bypass_reroutes = self.bridge.active_model_name != "static"

        for tr in list(sim.trains.values()):
            if tr.status in ("completed", "cancelled", "waiting_inbound", "broken_down"):
                continue
            rem_edges = tr.route_edges[tr.edge_idx :]
            first_closed_rel = None
            last_closed_rel = None
            for rel_i, eid in enumerate(rem_edges):
                if eid in closed_edge_to_rec or not graph.is_edge_compatible(eid, tr.consist):
                    if first_closed_rel is None:
                        first_closed_rel = rel_i
                    last_closed_rel = rel_i
            if first_closed_rel is None:
                continue

            opts = route_gen.get_candidates(tr)
            if use_bypass_reroutes:
                recovered = False
                for ch in (ROUTE_DETOUR, ROUTE_ALT_PLATFORM):
                    if opts[ch].valid and sim.apply_candidate_option(tr.train_id, opts[ch]):
                        route_gen.invalidate(tr.train_id)
                        recovered = True
                        break
                if recovered:
                    continue

            first_closed_abs = tr.edge_idx + first_closed_rel
            first_eid = tr.route_edges[first_closed_abs]
            last_eid = tr.route_edges[tr.edge_idx + (last_closed_rel or first_closed_rel)]
            rec = closed_edge_to_rec.get(first_eid) or closed_edge_to_rec.get(last_eid)
            expires = rec.expires_at_sec if rec else None
            rec_id = rec.id if rec else ""
            is_unspawned = (
                tr.status in ("scheduled", "stabled", "turnaround")
                and tr.actual_departure_sec is None
                and tr.edge_idx == 0
            )
            now = sim.time_sec

            # 1. Origin blocked right at start
            if first_closed_abs == 0 and is_unspawned:
                if expires is not None and expires <= self.window_end_sec and (expires - now) <= 7200.0:
                    sim.hold_train(tr.train_id, expires)
                    if self._deferred_outage_logged.get(tr.train_id) != expires:
                        self._deferred_outage_logged[tr.train_id] = expires
                        if rec_id:
                            self._deferred_outage_records[tr.train_id] = rec_id
                        self._record_action(
                            tr.train_id,
                            "RESCHEDULED",
                            f"Origin {tr.origin_station} closed until {_format_sim_time(expires)} — departure rescheduled",
                        )
                else:
                    events = sim.cancel_train(
                        tr.train_id,
                        reason=f"Origin {tr.origin_station} unavailable indefinitely ({first_eid})",
                    )
                    route_gen.invalidate(tr.train_id)
                    for act_t, ev_tid, det in events:
                        self._record_action(ev_tid, act_t, det)
                continue

            # 2. Check closed intermediate stop stations (excluding final destination)
            closed_mid_stops: Set[str] = set()
            for s_idx, st_id in tr.stop_edge_stations.items():
                if s_idx > tr.edge_idx and s_idx not in tr.completed_stops and st_id != tr.dest_station:
                    seid = tr.route_edges[s_idx]
                    if seid in closed_edge_to_rec or not graph.is_edge_compatible(seid, tr.consist):
                        closed_mid_stops.add(st_id)

            if closed_mid_stops and use_bypass_reroutes:
                bypass = route_gen.build_skip_stop_bypass(tr, closed_mid_stops)
                if bypass and sim.skip_closed_stop_and_bypass(tr.train_id, closed_mid_stops, bypass):
                    route_gen.invalidate(tr.train_id)
                    self._record_action(
                        tr.train_id,
                        "SKIP_STOP",
                        f"Skipped closed stop(s) {', '.join(sorted(closed_mid_stops))} via bypass/thru track",
                    )
                    continue

            # 3. Terminal/destination closed OR impassable corridor ahead without bypass
            dest_closed = (
                tr.route_edges[-1] in closed_edge_to_rec
                or not graph.is_edge_compatible(tr.route_edges[-1], tr.consist)
            )
            if is_unspawned:
                if expires is not None and expires <= self.window_end_sec and (expires - now) <= 7200.0:
                    sim.hold_train(tr.train_id, expires)
                    if self._deferred_outage_logged.get(tr.train_id) != expires:
                        self._deferred_outage_logged[tr.train_id] = expires
                        if rec_id:
                            self._deferred_outage_records[tr.train_id] = rec_id
                        self._record_action(
                            tr.train_id,
                            "RESCHEDULED",
                            f"Downstream outage until {_format_sim_time(expires)} — departure deferred",
                        )
                else:
                    events = sim.cancel_train(
                        tr.train_id,
                        reason=f"Route/destination {tr.dest_station} blocked indefinitely",
                    )
                    route_gen.invalidate(tr.train_id)
                    for act_t, ev_tid, det in events:
                        self._record_action(ev_tid, act_t, det)
                continue

            # Active mid-journey train facing closed destination or un-bypassable mid-line closure:
            if expires is not None and (expires - now) <= 2700.0 and expires <= self.window_end_sec:
                # Short timed outage: hold cleanly until closure expires
                if tr.hold_until_sec < expires - 1.0:
                    sim.hold_train(tr.train_id, expires)
                if self._deferred_outage_logged.get(tr.train_id) != expires:
                    self._deferred_outage_logged[tr.train_id] = expires
                    if rec_id:
                        self._deferred_outage_records[tr.train_id] = rec_id
                    self._record_action(
                        tr.train_id,
                        "RESCHEDULED",
                        f"Held mid-route for timed outage recovery at {_format_sim_time(expires)}",
                    )
                continue

            # Indefinite outage on mid-journey train: short-turn at closest open stop before closure
            if use_bypass_reroutes:
                candidate_stops: List[str] = []
                for s_idx in sorted(tr.stop_edge_dwells.keys()):
                    if s_idx <= tr.edge_idx or s_idx >= first_closed_abs:
                        continue
                    st_id = tr.stop_edge_stations.get(s_idx) or graph.edges[tr.route_edges[s_idx]].get("station_id")
                    if st_id and st_id not in closed_mid_stops and st_id != tr.dest_station:
                        candidate_stops.append(str(st_id))
                candidate_stops.reverse()  # Closest to terminal / closure first!
                st_res = route_gen.build_short_turn_route(tr, candidate_stops) if candidate_stops else None
                if st_res is not None:
                    turn_st, st_edges = st_res
                    ok, evs = sim.short_turn_train(tr.train_id, turn_st, st_edges)
                    if ok:
                        route_gen.invalidate(tr.train_id)
                        for act_t, ev_tid, det in evs:
                            self._record_action(ev_tid, act_t, det)
                        continue

            if dest_closed or expires is None:
                events = sim.cancel_train(
                    tr.train_id,
                    reason=f"Blocked indefinitely ahead ({tr.dest_station}) with no open hub for short-turn",
                )
                route_gen.invalidate(tr.train_id)
                for act_t, ev_tid, det in events:
                    self._record_action(ev_tid, act_t, det)

    def _step_sim_locked(self) -> None:
        assert self.sim is not None and self.route_gen is not None
        if self._day_completed:
            return
        self._expire_disruptions_locked()
        self._process_scheduled_breakdowns_locked()

        if (self.sim.time_sec - self._last_dispatch_sec) >= DISPATCH_INTERVAL_SEC - 1e-6:
            self._handle_outage_contingencies_locked()
            self.bridge.step_dispatch(self.sim, self.route_gen)
            self._last_dispatch_sec = self.sim.time_sec

        self.sim.step(SIM_DT_SEC)

        if self.sim.time_sec >= self.window_end_sec:
            self._day_completed = True
            self._daily_summary = self.sim.summary()
            self.state = SimulationState.PAUSED
            self._stop_worker_locked()
            completed_cnt = self._daily_summary.get("completed_trains", 0)
            total_cnt = self._daily_summary.get("total_trains", 0)
            punct = self._daily_summary.get("punctuality_pct", 0.0)
            self._record_action(
                "WINDOW",
                "WINDOW_COMPLETE",
                f"Window finished: {completed_cnt}/{total_cnt} trains completed ({punct}% on-time <=3m)",
            )

    def _apply_edge_group_disruption_locked(
        self,
        target_id: str,
        affected: List[str],
        disruption_type: str,
        label: str,
        duration_sec: Optional[float],
        speed_cap_kmh: Optional[float],
        force: bool,
        include_reverse_flag: bool = False,
    ) -> Tuple[ActiveDisruption, TelemetryFrame]:
        assert self.sim is not None and self.route_gen is not None
        if not affected:
            raise KeyError(f"No matching track edges found for '{target_id}'.")

        if disruption_type in ("closure", "platform_closure"):
            affected_set = set(affected)
            occupying = [
                tr for tr in self.sim.trains.values()
                if tr.status not in ("completed", "cancelled", "waiting_inbound", "scheduled")
                and tr.route_edges[tr.edge_idx] in affected_set
            ]
            if occupying and not force:
                names = ", ".join(t.train_id for t in occupying[:3])
                raise DisruptionConflictError(
                    f"Track section is currently occupied by {names}. Hold/reroute first or enable Force."
                )
            if occupying and force:
                hold_dur = float(duration_sec) if duration_sec else 120.0
                for tr in occupying:
                    self.sim.hold_train(tr.train_id, self.sim.time_sec + hold_dur)

        for eid in affected:
            ed = self.sim.graph.edges[eid]
            self._orig_edge_state.setdefault(
                eid,
                (bool(ed.get("active", True)), float(ed.get("max_speed_mps", 27.78))),
            )

        kind = "platform_closure" if disruption_type == "platform_closure" else (
            "tsr" if disruption_type == "tsr" else "track_closure"
        )
        sev = "warning" if kind == "tsr" else "critical"
        did = f"usr_{uuid.uuid4().hex[:8]}"
        now = self.sim.time_sec
        expires = (now + float(duration_sec)) if duration_sec is not None else None

        rec = _DisruptionRecord(
            id=did,
            kind=kind,
            target_id=target_id,
            affected_edge_ids=affected,
            label=label,
            severity=sev,
            speed_cap_kmh=float(speed_cap_kmh) if kind == "tsr" and speed_cap_kmh is not None else None,
            started_at_sec=now,
            expires_at_sec=expires,
            include_reverse=include_reverse_flag or (len(affected) > 1),
            is_system=False,
        )
        self._disruptions[did] = rec
        self._recompute_edge_states_locked(set(affected))

        dur_txt = f"{int(round(duration_sec))}s" if duration_sec else "indefinite"
        self._record_action(target_id, "TRACK_DISRUPTION", f"{label} for {dur_txt}")

        if kind in ("track_closure", "platform_closure"):
            self._handle_outage_contingencies_locked()
            self.bridge.step_dispatch(self.sim, self.route_gen)
            self._last_dispatch_sec = self.sim.time_sec

        out = self._to_active_disruption(rec, now)
        frame = self._build_telemetry_frame_locked()
        return out, frame

    def apply_track_disruption(
        self,
        edge_id: str,
        disruption_type: str = "closure",
        duration_sec: Optional[float] = None,
        speed_cap_kmh: Optional[float] = 40.0,
        include_reverse: bool = True,
        force: bool = False,
    ) -> ActiveDisruption:
        with self._lock:
            self.ensure_initialized()
            assert self.sim is not None
            if edge_id not in self.sim.graph.edges:
                raise KeyError(f"Track edge '{edge_id}' does not exist in rail network.")

            affected: List[str] = [edge_id]
            rev_id = self.sim.graph.edges[edge_id].get("reverse_edge_id")
            if include_reverse and rev_id and rev_id in self.sim.graph.edges and rev_id != edge_id:
                affected.append(rev_id)

            ed0 = self.sim.graph.edges[edge_id]
            loc = ed0.get("station_id") or ed0.get("corridor_id") or edge_id
            if disruption_type == "tsr":
                label = f"TSR {int(round(speed_cap_kmh or 40))} km/h on {loc} ({edge_id})"
            elif disruption_type == "platform_closure":
                label = f"Platform Closed: {ed0.get('platform_id') or edge_id}"
            else:
                dir_tag = "Both Rails" if len(affected) > 1 else "Single Rail"
                label = f"Track Closure ({dir_tag}): {loc} ({edge_id})"

            out, frame = self._apply_edge_group_disruption_locked(
                target_id=edge_id,
                affected=affected,
                disruption_type=disruption_type,
                label=label,
                duration_sec=duration_sec,
                speed_cap_kmh=speed_cap_kmh,
                force=force,
                include_reverse_flag=(len(affected) > 1),
            )
        self._broadcast_frame(frame)
        return out

    def apply_station_disruption(
        self,
        station_id: str,
        platform_id: Optional[str] = None,
        duration_sec: Optional[float] = None,
        force: bool = True,
    ) -> ActiveDisruption:
        with self._lock:
            self.ensure_initialized()
            assert self.sim is not None
            st_rec = network_repo.get_station(station_id)
            if st_rec is None:
                raise KeyError(f"Station '{station_id}' not found.")
            st_name = st_rec.get("name", station_id)

            affected: List[str] = []
            unique_plats: Set[str] = set()
            for eid, ed in self.sim.graph.edges.items():
                if ed.get("station_id") != station_id or ed.get("role") != "platform":
                    continue
                pid = str(ed.get("platform_id") or eid.replace("_fw", "").replace("_bw", ""))
                if platform_id is None or pid == platform_id:
                    affected.append(eid)
                    unique_plats.add(pid)
            if not affected:
                raise KeyError(f"No matching platforms found at station '{station_id}'.")

            if platform_id is None:
                label = f"Station Outage: {st_name} (All {len(unique_plats)} Platforms)"
                target = station_id
            else:
                short_p = platform_id.replace(f"{station_id}_", "").replace("plat_", "Platform ")
                label = f"Platform Closed: {st_name} — {short_p}"
                target = platform_id

            out, frame = self._apply_edge_group_disruption_locked(
                target_id=target,
                affected=affected,
                disruption_type="platform_closure",
                label=label,
                duration_sec=duration_sec,
                speed_cap_kmh=None,
                force=force,
                include_reverse_flag=True,
            )
        self._broadcast_frame(frame)
        return out

    def apply_corridor_disruption(
        self,
        corridor_id: str,
        disruption_type: str = "tsr",
        direction: str = "fw",
        duration_sec: Optional[float] = None,
        speed_cap_kmh: Optional[float] = 40.0,
        force: bool = True,
    ) -> ActiveDisruption:
        with self._lock:
            self.ensure_initialized()
            assert self.sim is not None
            affected: List[str] = []
            for eid, ed in self.sim.graph.edges.items():
                if ed.get("corridor_id") != corridor_id or ed.get("role") not in ("mainline", "fast", "slow", "passing_loop"):
                    continue
                is_nom = bool(ed.get("nominal_direction", True))
                if direction == "fw" and not is_nom:
                    continue
                if direction == "bw" and is_nom:
                    continue
                affected.append(eid)
            if not affected:
                raise KeyError(f"Corridor '{corridor_id}' has no matching track segments for direction '{direction}'.")

            corr_name = corridor_id.replace("_", " ")
            if disruption_type == "tsr":
                dir_lbl = "Both Rails" if direction == "both" else ("Nominal Rail" if direction == "fw" else "Reverse Rail")
                label = f"Corridor Speed Limit ({int(round(speed_cap_kmh or 40))} km/h, {dir_lbl}): {corr_name}"
            else:
                dir_lbl = "Both Rails" if direction == "both" else ("Single Rail" if direction == "fw" else "Reverse Rail")
                label = f"Corridor Closed ({dir_lbl}): {corr_name}"

            out, frame = self._apply_edge_group_disruption_locked(
                target_id=corridor_id,
                affected=affected,
                disruption_type=disruption_type,
                label=label,
                duration_sec=duration_sec,
                speed_cap_kmh=speed_cap_kmh,
                force=force,
                include_reverse_flag=(direction == "both"),
            )
        self._broadcast_frame(frame)
        return out

    def clear_disruption(self, disruption_id: str) -> bool:
        with self._lock:
            self.ensure_initialized()
            ok = self._remove_disruption_locked(disruption_id, reason="cleared")
            frame = self._build_telemetry_frame_locked() if ok else None
        if frame is not None:
            self._broadcast_frame(frame)
        return ok

    def clear_all_disruptions(self) -> int:
        with self._lock:
            self.ensure_initialized()
            ids = [did for did, rec in self._disruptions.items() if not rec.is_system]
            count = 0
            for did in ids:
                if self._remove_disruption_locked(did, reason="cleared"):
                    count += 1
            frame = self._build_telemetry_frame_locked()
        self._broadcast_frame(frame)
        return count

    def get_train_candidates(self, train_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            self.ensure_initialized()
            assert self.sim is not None and self.route_gen is not None
            tr = self.sim.trains.get(train_id)
            if tr is None:
                raise KeyError(f"Train '{train_id}' not found.")
            opts = self.route_gen.get_candidates(tr, force_refresh=True)
            names = {0: "KEEP", 1: "ALT_PLATFORM", 2: "PASSING_LOOP", 3: "DETOUR"}
            return [
                {
                    "option_type": opt.option_type,
                    "name": names.get(opt.option_type, "OPTION"),
                    "valid": opt.valid,
                    "extra_time_sec": round(opt.extra_time_sec, 1),
                    "conflicts_count": opt.conflicts_count,
                    "blocked_edges_avoided": opt.blocked_edges_avoided,
                    "target_platform_free": opt.target_platform_free,
                    "uses_passing_loop": opt.uses_passing_loop,
                    "uses_opposite_track": opt.uses_opposite_track,
                    "description": opt.description,
                }
                for opt in opts
            ]

    def apply_train_intervention(
        self,
        train_id: str,
        action: str,
        duration_sec: Optional[float] = None,
        delay_sec: Optional[float] = None,
        speed_cap_kmh: Optional[float] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            self.ensure_initialized()
            assert self.sim is not None and self.route_gen is not None
            tr = self.sim.trains.get(train_id)
            if tr is None:
                raise KeyError(f"Train '{train_id}' not found.")

            now = self.sim.time_sec
            msg = ""
            if action == "hold":
                dur = float(duration_sec or 120.0)
                self.sim.hold_train(train_id, now + dur)
                self.sim.metrics.holds_applied += 1
                did = f"hold_{train_id}"
                self._disruptions[did] = _DisruptionRecord(
                    id=did,
                    kind="train_hold",
                    target_id=train_id,
                    affected_edge_ids=[],
                    label=f"Manual Hold: {train_id}",
                    severity="info",
                    speed_cap_kmh=None,
                    started_at_sec=now,
                    expires_at_sec=now + dur,
                    include_reverse=False,
                )
                msg = f"Held {train_id} for {int(round(dur))}s"
                self._record_action(train_id, "MANUAL_HOLD", msg)
            elif action == "release_hold":
                tr.hold_until_sec = now
                self._disruptions.pop(f"hold_{train_id}", None)
                msg = f"Released hold on {train_id}"
                self._record_action(train_id, "RELEASE_HOLD", msg)
            elif action == "delay":
                d_s = float(delay_sec or duration_sec or 180.0)
                if tr.status not in ("scheduled", "stabled", "turnaround"):
                    raise ValueError(f"Train {train_id} is already '{tr.status}'; use 'hold' or 'breakdown' instead.")
                self.sim.inject_delay(train_id, d_s)
                msg = f"Injected {int(round(d_s))}s departure delay on {train_id}"
                self._record_action(train_id, "INJECT_DELAY", msg)
            elif action == "breakdown":
                dur = float(duration_sec or 300.0)
                if tr.status in ("completed", "waiting_inbound", "scheduled"):
                    raise ValueError(f"Cannot trigger mechanical breakdown while train {train_id} is '{tr.status}'.")
                self.sim.trigger_breakdown(train_id, dur)
                did = f"bd_{train_id}"
                self._disruptions[did] = _DisruptionRecord(
                    id=did,
                    kind="train_breakdown",
                    target_id=train_id,
                    affected_edge_ids=[],
                    label=f"Mechanical Breakdown: {train_id}",
                    severity="critical",
                    speed_cap_kmh=None,
                    started_at_sec=now,
                    expires_at_sec=now + dur,
                    include_reverse=False,
                )
                msg = f"Triggered {int(round(dur))}s mechanical breakdown on {train_id}"
                self._record_action(train_id, "MANUAL_BREAKDOWN", msg)
            elif action == "repair":
                if tr.status == "broken_down":
                    tr.breakdown_until_sec = now
                    tr.status = "running"
                self._disruptions.pop(f"bd_{train_id}", None)
                msg = f"Repaired / cleared breakdown for {train_id}"
                self._record_action(train_id, "REPAIR_TRAIN", msg)
            elif action == "speed_cap":
                cap_kmh = float(speed_cap_kmh or 60.0)
                self.sim.set_speed_cap_mps(train_id, cap_kmh / 3.6)
                msg = f"Set manual speed cap to {int(round(cap_kmh))} km/h"
                self._record_action(train_id, "SPEED_CAP", msg)
            elif action == "clear_speed_cap":
                self.sim.set_speed_cap_mps(train_id, None)
                msg = f"Cleared manual speed cap on {train_id}"
                self._record_action(train_id, "CLEAR_SPEED_CAP", msg)
            elif action in ("reroute", "alt_platform", "passing_loop"):
                opt_map = {
                    "alt_platform": ROUTE_ALT_PLATFORM,
                    "passing_loop": ROUTE_PASSING_LOOP,
                    "reroute": ROUTE_DETOUR,
                }
                opts = self.route_gen.get_candidates(tr, force_refresh=True)
                chosen = opts[opt_map[action]]
                if not chosen.valid or not chosen.new_edges:
                    raise ValueError(f"No valid {action} option available right now for {train_id}: {chosen.description}")
                # Bypass cooldown for explicit human operator command
                self.sim._last_voluntary_reroute_sec[train_id] = -1e9
                ok = self.sim.apply_candidate_option(train_id, chosen)
                if not ok:
                    raise ValueError(f"Interlocking rejected {action} for {train_id}.")
                self.route_gen.invalidate(train_id)
                msg = f"Manual {action}: {chosen.description}"
                self._record_action(train_id, f"MANUAL_{action.upper()}", msg)
            else:
                raise ValueError(f"Unknown train intervention '{action}'.")

            frame = self._build_telemetry_frame_locked()

        self._broadcast_frame(frame)
        return {"ok": True, "message": msg, "train_id": train_id, "action": action}

    @staticmethod
    def _to_active_disruption(rec: _DisruptionRecord, now_sec: float) -> ActiveDisruption:
        rem = max(0.0, rec.expires_at_sec - now_sec) if rec.expires_at_sec is not None else None
        return ActiveDisruption(
            id=rec.id,
            kind=rec.kind,  # type: ignore[arg-type]
            target_id=rec.target_id,
            affected_edge_ids=list(rec.affected_edge_ids),
            label=rec.label,
            severity=rec.severity,  # type: ignore[arg-type]
            speed_cap_kmh=rec.speed_cap_kmh,
            started_at_sec=round(rec.started_at_sec, 1),
            expires_at_sec=round(rec.expires_at_sec, 1) if rec.expires_at_sec is not None else None,
            remaining_sec=round(rem, 1) if rem is not None else None,
            include_reverse=rec.include_reverse,
        )

    def get_active_disruptions(self) -> List[ActiveDisruption]:
        with self._lock:
            if self.sim is None:
                return []
            now = self.sim.time_sec
            return [self._to_active_disruption(r, now) for r in self._disruptions.values()]

    def _build_idle_telemetry_frame_locked(self) -> TelemetryFrame:
        now = float(self.start_time_sec)
        kpis = FleetKPIs(
            sim_time_sec=round(now, 1),
            time_formatted=_format_sim_time(now),
            current_day_name=self.day,
            sim_day_offset=0,
            window_progress_pct=0.0,
            active_trains_count=0,
            running_count=0,
            dwelling_count=0,
            held_count=0,
            broken_down_count=0,
            completed_trains_count=0,
            total_trains_count=0,
            mean_delay_sec=0.0,
            max_delay_sec=0.0,
            punctuality_pct=0.0,
            signal_stops=0,
            total_wait_sec=0.0,
            total_actions_taken=0,
            reroutes_applied=0,
            holds_applied=0,
            speed_advisories_applied=0,
            overtakes_facilitated=0,
            collisions=0,
            deadlocks=0,
            active_disruptions_count=0,
            day_completed=False,
            daily_summary=None,
            auto_paused=False,
        )
        return TelemetryFrame(
            kpis=kpis,
            trains=[],
            platforms=[],
            active_disruptions=[],
            recent_actions=list(self._recent_actions)[:5],
            sim_status=SimulationState.STOPPED,
            dispatcher_model=self.bridge.active_model_name,
            calendar_day=self.day,
            start_day=self.day,
            end_day=self.end_day,
            end_time_sec=self.end_time_sec,
            window_end_sec=self.window_end_sec,
            current_day_name=self.day,
            pure_timetable=self.pure_timetable,
            speed_multiplier=self.speed_multiplier,
            start_time_sec=self.start_time_sec,
            day_completed=False,
            log_available=False,
            daily_summary=None,
            auto_paused=False,
        )

    def _build_telemetry_frame_locked(self) -> TelemetryFrame:
        assert self.sim is not None
        sim = self.sim
        now = sim.time_sec

        trains_out: List[TrainTelemetry] = []
        running_cnt = 0
        dwelling_cnt = 0
        held_cnt = 0
        bd_cnt = 0
        completed_cnt = 0
        cancelled_cnt = 0
        live_delays: List[float] = []
        occupied_platforms: List[PlatformTelemetry] = []
        seen_platform_ids: Set[str] = set()

        for tr in sim.trains.values():
            if tr.status == "completed":
                if tr.train_id not in self._warmup_completed_ids:
                    completed_cnt += 1
                    live_delays.append(max(0.0, tr.delay_sec))
                continue
            if tr.status == "cancelled":
                if tr.train_id not in self._warmup_completed_ids:
                    cancelled_cnt += 1
                continue
            if tr.status in ("waiting_inbound", "scheduled"):
                continue

            if tr.status == "running":
                running_cnt += 1
            elif tr.status in ("dwelling", "reversing"):
                dwelling_cnt += 1
            elif tr.status == "held":
                held_cnt += 1
            elif tr.status == "broken_down":
                bd_cnt += 1

            cur_edge_id = tr.route_edges[tr.edge_idx]
            cur_edge = sim.graph.edges[cur_edge_id]
            edge_start_m = tr.cum_edge_end_m[tr.edge_idx - 1] if tr.edge_idx > 0 else 0.0
            pos_on_edge_m = max(0.0, tr.dist_along_route_m - edge_start_m)
            x, y, angle = network_repo.interpolate_edge_pose(
                cur_edge_id,
                pos_on_edge_m,
                float(cur_edge.get("length_m", 1.0)),
            )

            lateness = estimate_train_lateness_sec(sim, tr)
            if tr.status not in ("stabled", "turnaround") or lateness > 0.0:
                live_delays.append(max(0.0, lateness))

            dist_next_stop, next_st_id, _ = _next_stop_info(sim, tr)
            eta_sec = (dist_next_stop / max(5.0, tr.speed_mps)) if (next_st_id and tr.speed_mps > 1.0) else None
            meta = network_repo.get_service_meta(tr.train_id)
            cap_mps = sim.train_speed_cap_mps.get(tr.train_id)
            hold_rem = max(0.0, tr.hold_until_sec - now) if now < tr.hold_until_sec else 0.0
            bd_rem = max(0.0, tr.breakdown_until_sec - now) if tr.status == "broken_down" else 0.0
            prog = (100.0 * tr.dist_along_route_m / max(1.0, tr.total_length_m))

            trains_out.append(
                TrainTelemetry(
                    id=tr.train_id,
                    rake_id=tr.assigned_rake,
                    train_number=tr.train_id,
                    commercial_number=meta["commercial_number"],
                    train_name=meta["train_name"],
                    service_class=tr.service_class,
                    service_type=tr.service_type,
                    corridor=meta["corridor"],
                    origin_station=tr.origin_station,
                    dest_station=tr.dest_station,
                    x=round(x, 2),
                    y=round(y, 2),
                    angle=round(angle, 2),
                    speed_kmh=round(tr.speed_mps * 3.6, 1),
                    speed_ms=round(tr.speed_mps, 2),
                    max_speed_kmh=round(float(tr.consist.get("max_speed_mps", 33.33)) * 3.6, 1),
                    speed_ratio=round(sim.train_speed_ratio.get(tr.train_id, 1.0), 2),
                    speed_cap_kmh=round(cap_mps * 3.6, 1) if cap_mps is not None else None,
                    delay_sec=round(lateness, 1),
                    priority=tr.priority,
                    length_m=round(tr.consist_length_m, 1),
                    edge_id=cur_edge_id,
                    edge_idx=tr.edge_idx,
                    dist_along_route_m=round(tr.dist_along_route_m, 1),
                    progress_pct=round(min(100.0, max(0.0, prog)), 1),
                    status=tr.status,
                    upcoming_station=next_st_id or tr.dest_station,
                    next_stop_eta_sec=round(eta_sec, 1) if eta_sec is not None else None,
                    is_at_stop=(tr.status in ("dwelling", "reversing", "stabled", "turnaround")),
                    is_held=(hold_rem > 0.5 or tr.status == "held"),
                    hold_remaining_sec=round(hold_rem, 1),
                    is_broken_down=(tr.status == "broken_down"),
                    breakdown_remaining_sec=round(bd_rem, 1),
                    reserved_blocks_count=len(tr.reserved_blocks),
                )
            )

            # Report occupied station platforms/yards
            if cur_edge.get("station_id") and cur_edge.get("role") in ("platform", "yard", "pocket"):
                pid = str(cur_edge.get("platform_id") or cur_edge_id)
                if pid not in seen_platform_ids:
                    seen_platform_ids.add(pid)
                    sid = str(cur_edge["station_id"])
                    st_rec = network_repo.get_station(sid)
                    occupied_platforms.append(
                        PlatformTelemetry(
                            platform_id=pid,
                            station_id=sid,
                            station_name=st_rec["name"] if st_rec else sid,
                            role=str(cur_edge.get("role", "platform")),
                            is_occupied=True,
                            is_closed=not bool(cur_edge.get("active", True)),
                            occupying_train_id=tr.train_id,
                            dwell_rem_sec=round(tr.dwell_remaining_sec, 1),
                        )
                    )

        # Also include any closed platforms
        for rec in self._disruptions.values():
            if rec.kind in ("track_closure", "platform_closure"):
                for eid in rec.affected_edge_ids:
                    ed = sim.graph.edges.get(eid)
                    if ed and ed.get("station_id") and ed.get("role") in ("platform", "yard"):
                        pid = str(ed.get("platform_id") or eid)
                        if pid not in seen_platform_ids:
                            seen_platform_ids.add(pid)
                            sid = str(ed["station_id"])
                            st_rec = network_repo.get_station(sid)
                            occupied_platforms.append(
                                PlatformTelemetry(
                                    platform_id=pid,
                                    station_id=sid,
                                    station_name=st_rec["name"] if st_rec else sid,
                                    role=str(ed.get("role", "platform")),
                                    is_occupied=False,
                                    is_closed=True,
                                    occupying_train_id=None,
                                    dwell_rem_sec=0.0,
                                )
                            )

        mean_delay = (sum(live_delays) / len(live_delays)) if live_delays else 0.0
        max_delay = max(live_delays) if live_delays else 0.0
        on_time = sum(1 for d in live_delays if d <= 180.0)
        punctuality = (100.0 * on_time / len(live_delays)) if live_delays else 0.0

        reroutes_cnt = max(0, sim.metrics.reroutes_applied - self._warmup_reroutes)
        holds_cnt = max(0, sim.metrics.holds_applied - self._warmup_holds)
        speed_adv_cnt = max(0, sim.metrics.speed_advisories_applied - self._warmup_speed_advisories)
        overtakes_cnt = max(0, sim.metrics.overtakes_facilitated - self._warmup_overtakes)
        skip_stops_cnt = max(0, sim.metrics.skip_stops_applied - self._warmup_skip_stops)
        short_turns_cnt = max(0, sim.metrics.short_turns_applied - self._warmup_short_turns)
        rake_subs_cnt = max(0, sim.metrics.rake_substitutions - self._warmup_rake_substitutions)
        signal_stops_cnt = max(0, sim.metrics.signal_stops - self._warmup_signal_stops)
        wait_sec = max(0.0, sim.metrics.total_wait_sec - self._warmup_wait_sec)
        collisions_cnt = max(0, sim.collisions - self._warmup_collisions)
        deadlocks_cnt = max(0, sim.deadlocks - self._warmup_deadlocks)
        total_actions = (
            reroutes_cnt + holds_cnt + speed_adv_cnt + cancelled_cnt + skip_stops_cnt + short_turns_cnt
        )
        disruptions_list = [self._to_active_disruption(r, now) for r in self._disruptions.values()]

        day_off = int(now // 86400)
        cur_day_name = VALID_DAYS[(VALID_DAYS.index(self.day) + day_off) % 7]
        win_prog = (
            100.0
            * max(0.0, min(1.0, (now - self.start_time_sec) / max(1.0, self.window_end_sec - self.start_time_sec)))
        )

        if not self._window_started:
            kpis = FleetKPIs(
                sim_time_sec=round(now, 1),
                time_formatted=_format_sim_time(now),
                current_day_name=cur_day_name,
                sim_day_offset=day_off,
                window_progress_pct=round(win_prog, 1),
                active_trains_count=0,
                running_count=0,
                dwelling_count=0,
                held_count=0,
                broken_down_count=0,
                completed_trains_count=0,
                total_trains_count=len(sim.trains),
                mean_delay_sec=0.0,
                max_delay_sec=0.0,
                punctuality_pct=0.0,
                signal_stops=0,
                total_wait_sec=0.0,
                total_actions_taken=0,
                reroutes_applied=0,
                holds_applied=0,
                speed_advisories_applied=0,
                overtakes_facilitated=0,
                collisions=0,
                deadlocks=0,
                active_disruptions_count=len(disruptions_list),
                day_completed=self._day_completed,
                daily_summary=self._daily_summary,
                auto_paused=self.auto_paused,
            )
        else:
            kpis = FleetKPIs(
                sim_time_sec=round(now, 1),
                time_formatted=_format_sim_time(now),
                current_day_name=cur_day_name,
                sim_day_offset=day_off,
                window_progress_pct=round(win_prog, 1),
                active_trains_count=len(trains_out),
                running_count=running_cnt,
                dwelling_count=dwelling_cnt,
                held_count=held_cnt,
                broken_down_count=bd_cnt,
                completed_trains_count=completed_cnt,
                cancelled_trains_count=cancelled_cnt,
                total_trains_count=len(sim.trains),
                mean_delay_sec=round(mean_delay, 1),
                max_delay_sec=round(max_delay, 1),
                punctuality_pct=round(punctuality, 2),
                signal_stops=signal_stops_cnt,
                total_wait_sec=round(wait_sec, 1),
                total_actions_taken=total_actions,
                reroutes_applied=reroutes_cnt,
                holds_applied=holds_cnt,
                speed_advisories_applied=speed_adv_cnt,
                overtakes_facilitated=overtakes_cnt,
                skip_stops_applied=skip_stops_cnt,
                short_turns_applied=short_turns_cnt,
                rake_substitutions=rake_subs_cnt,
                collisions=collisions_cnt,
                deadlocks=deadlocks_cnt,
                active_disruptions_count=len(disruptions_list),
                day_completed=self._day_completed,
                daily_summary=self._daily_summary,
                auto_paused=self.auto_paused,
            )

        return TelemetryFrame(
            kpis=kpis,
            trains=trains_out,
            platforms=occupied_platforms,
            active_disruptions=disruptions_list,
            recent_actions=list(self._recent_actions)[:5],
            sim_status=self.state,
            dispatcher_model=self.bridge.active_model_name,
            calendar_day=self.day,
            start_day=self.day,
            end_day=self.end_day,
            end_time_sec=self.end_time_sec,
            window_end_sec=self.window_end_sec,
            current_day_name=cur_day_name,
            pure_timetable=self.pure_timetable,
            speed_multiplier=self.speed_multiplier,
            start_time_sec=self.start_time_sec,
            day_completed=self._day_completed,
            log_available=bool(self.sim is not None and self._day_completed and not self._log_exported),
            daily_summary=self._daily_summary,
            auto_paused=self.auto_paused,
        )

    def get_telemetry_frame(self) -> TelemetryFrame:
        with self._lock:
            if self.sim is None:
                return self._build_idle_telemetry_frame_locked()
            return self._build_telemetry_frame_locked()

    def get_operations_report(self, consume: bool = False) -> Dict[str, Any]:
        """Returns complete window summary and operations log once after simulation completes."""
        updated_frame: Optional[TelemetryFrame] = None
        with self._lock:
            if self.sim is None or not self._day_completed:
                raise PermissionError(
                    "Operations logs can only be downloaded after the simulation window has ended."
                )
            if self._log_exported:
                raise LookupError(
                    "This simulation log was a one-time download and has already been downloaded and cleared."
                )
            frame = self._build_telemetry_frame_locked()
            report = {
                "window": {
                    "start_day": frame.start_day,
                    "end_day": frame.end_day,
                    "start_time": _format_sim_time(frame.start_time_sec),
                    "end_time": _format_sim_time(frame.end_time_sec),
                    "current_day": frame.current_day_name,
                    "sim_time": frame.kpis.time_formatted,
                    "sim_status": frame.sim_status.value,
                    "day_completed": frame.day_completed,
                    "dispatcher_model": frame.dispatcher_model,
                },
                "kpis": frame.kpis.model_dump(),
                "active_disruptions": [d.model_dump() for d in frame.active_disruptions],
                "operations_log": [ev.model_dump() for ev in self._action_history],
            }
            if consume:
                self._log_exported = True
                self._action_history.clear()
                updated_frame = self._build_telemetry_frame_locked()
        if updated_frame is not None:
            self._broadcast_frame(updated_frame)
        return report

    def _broadcast_frame(self, frame: TelemetryFrame) -> None:
        payload = frame.model_dump()
        self.streamer._latest_frame = payload
        if self.event_loop and not self.event_loop.is_closed():
            asyncio.run_coroutine_threadsafe(self.streamer.broadcast(payload), self.event_loop)

    def _emit_telemetry(self) -> None:
        with self._lock:
            if self.sim is None:
                return
            frame = self._build_telemetry_frame_locked()
        self._broadcast_frame(frame)

    def _start_worker_locked(self) -> None:
        if self._worker_thread and self._worker_thread.is_alive():
            return
        self._stop_event.clear()
        self._worker_thread = threading.Thread(target=self._run_loop, daemon=True)
        self._worker_thread.start()

    def _stop_worker_locked(self) -> None:
        self._stop_event.set()
        t = self._worker_thread
        if t and t.is_alive() and t is not threading.current_thread():
            # Release lock briefly if caller holds it? Better: caller stops or joins outside lock if needed,
            # but RLock allows quick stop signal; join with short timeout to avoid deadlock with _run_loop.
            pass
        self._worker_thread = None

    def stop_and_cleanup(self) -> None:
        self._stop_event.set()
        t = self._worker_thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=2.0)
        with self._lock:
            self._worker_thread = None
            self.state = SimulationState.STOPPED
            self.sim = None
            self.route_gen = None
            self._action_history.clear()
            self._recent_actions.clear()
            self._log_exported = False

    def _run_loop(self) -> None:
        broadcast_interval = 1.0 / TELEMETRY_HZ
        last_broadcast = 0.0
        accum_sim_sec = 0.0
        last_wall = time.perf_counter()

        while not self._stop_event.is_set():
            now_wall = time.perf_counter()
            wall_dt = min(0.25, max(0.0, now_wall - last_wall))
            last_wall = now_wall

            with self._lock:
                if self.state != SimulationState.RUNNING or self.sim is None or self._day_completed:
                    break
                accum_sim_sec += wall_dt * self.speed_multiplier
                steps_run = 0
                max_steps_per_wake = 25
                while accum_sim_sec >= SIM_DT_SEC and steps_run < max_steps_per_wake and not self._day_completed:
                    self._step_sim_locked()
                    accum_sim_sec -= SIM_DT_SEC
                    steps_run += 1

                frame_to_send: Optional[TelemetryFrame] = None
                if (now_wall - last_broadcast) >= broadcast_interval or self._day_completed:
                    frame_to_send = self._build_telemetry_frame_locked()
                    last_broadcast = now_wall

            if frame_to_send is not None:
                self._broadcast_frame(frame_to_send)

            time.sleep(0.04)
