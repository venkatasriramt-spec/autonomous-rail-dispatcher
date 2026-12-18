"""
backend/core/dispatcher_bridge.py
Polymorphic dispatcher factory & action-stream instrumenter for all 6 v2 policies:
  hybrid_ai, ai_entity_ppo, smart_lookahead, priority_greedy, fifo, static.
Caches the PyTorch model checkpoint once across all isolated user sessions.
"""

import threading
from typing import Any, Callable, Dict, Optional

from dispatcher.baselines import (
    BaseDispatcherPolicy,
    FIFOBaseline,
    PriorityGreedyBaseline,
    SmartLookaheadBaseline,
    StaticBaseline,
)
from dispatcher.policy import HybridAIDispatcher, NeuralDispatcherPolicy
from dispatcher.sim_adapter import (
    ROUTE_ALT_PLATFORM,
    ROUTE_DETOUR,
    ROUTE_PASSING_LOOP,
    CandidateOption,
    CandidateRouteGenerator,
    DispatchableRailSimulator,
)
from backend.config import DEFAULT_MODEL, DEFAULT_MODEL_PATH, MODEL_ALIASES, MODEL_METADATA, VALID_MODELS


_MODEL_LOCK = threading.Lock()
_SHARED_POLICIES: Dict[str, BaseDispatcherPolicy] = {}


def resolve_model_name(name: Optional[str]) -> str:
    if not name or not name.strip():
        raise ValueError(f"Dispatcher model must be specified. Valid models: {', '.join(VALID_MODELS)}")
    key = name.strip().lower()
    if key in MODEL_ALIASES:
        return MODEL_ALIASES[key]
    if key in VALID_MODELS:
        return key
    raise ValueError(f"Unknown dispatcher model '{name}'. Valid models: {', '.join(VALID_MODELS)}")


def get_policy_instance(model_name: str) -> BaseDispatcherPolicy:
    canonical = resolve_model_name(model_name)
    with _MODEL_LOCK:
        if canonical in _SHARED_POLICIES:
            return _SHARED_POLICIES[canonical]

        ckpt = str(DEFAULT_MODEL_PATH) if DEFAULT_MODEL_PATH.exists() else None
        if canonical == "static":
            pol: BaseDispatcherPolicy = StaticBaseline()
        elif canonical == "fifo":
            pol = FIFOBaseline()
        elif canonical == "priority_greedy":
            pol = PriorityGreedyBaseline()
        elif canonical == "smart_lookahead":
            pol = SmartLookaheadBaseline()
        elif canonical == "ai_entity_ppo":
            pol = NeuralDispatcherPolicy(checkpoint_path=ckpt, max_trains_per_step=128, deterministic=True)
        else:
            pol = HybridAIDispatcher(checkpoint_path=ckpt, max_trains_per_step=128, deterministic=True)

        _SHARED_POLICIES[canonical] = pol
        return pol


class DispatcherBridge:
    """Per-session dispatcher controller supporting hot-swapping & action logging."""

    def __init__(self, initial_model: Optional[str] = DEFAULT_MODEL) -> None:
        if initial_model and initial_model.strip():
            self.active_model_name: str = resolve_model_name(initial_model)
            self.policy: Optional[BaseDispatcherPolicy] = get_policy_instance(self.active_model_name)
        else:
            self.active_model_name = ""
            self.policy = None
        self._dispatch_lock = threading.Lock()

    def switch_model(self, model_name: str) -> str:
        canonical = resolve_model_name(model_name)
        pol = get_policy_instance(canonical)
        with self._dispatch_lock:
            self.active_model_name = canonical
            self.policy = pol
        return canonical

    @staticmethod
    def instrument_simulator(
        sim: DispatchableRailSimulator,
        on_action: Callable[[str, str, str], None],
    ) -> None:
        """
        Wraps DispatchableRailSimulator mutation hooks on `sim` so every AI or baseline
        reroute, hold, or speed pacing adjustment emits a live action telemetry event.
        """
        if getattr(sim, "_telemetry_instrumented", False):
            return

        orig_apply_opt = sim.apply_candidate_option
        orig_apply_hold = sim.apply_hold
        orig_set_ratio = sim.set_speed_ratio

        def tracked_apply_opt(train_id: str, opt: CandidateOption) -> bool:
            ok = orig_apply_opt(train_id, opt)
            if ok:
                kind = {
                    ROUTE_ALT_PLATFORM: "ALT_PLATFORM",
                    ROUTE_PASSING_LOOP: "PASSING_LOOP",
                    ROUTE_DETOUR: "DETOUR",
                }.get(opt.option_type, "REROUTE")
                detail = opt.description or f"Applied {kind}"
                on_action(train_id, kind, detail)
            return ok

        def tracked_apply_hold(train_id: str, hold_sec: float) -> bool:
            ok = orig_apply_hold(train_id, hold_sec)
            if ok:
                on_action(train_id, "HOLD", f"Held for {int(round(hold_sec))}s to resolve conflict")
            return ok

        def tracked_set_ratio(train_id: str, ratio: float) -> None:
            prev = sim.train_speed_ratio.get(train_id, 1.0)
            orig_set_ratio(train_id, ratio)
            curr = sim.train_speed_ratio.get(train_id, 1.0)
            if abs(curr - prev) > 1e-3:
                pct = int(round(curr * 100))
                on_action(train_id, "SPEED_PACING", f"Eco-pacing target adjusted to {pct}%")

        sim.apply_candidate_option = tracked_apply_opt  # type: ignore[method-assign]
        sim.apply_hold = tracked_apply_hold  # type: ignore[method-assign]
        sim.set_speed_ratio = tracked_set_ratio  # type: ignore[method-assign]
        sim._telemetry_instrumented = True  # type: ignore[attr-defined]

    def step_dispatch(self, sim: DispatchableRailSimulator, route_gen: CandidateRouteGenerator) -> None:
        with self._dispatch_lock:
            pol = self.policy
        if pol is not None:
            pol.act(sim, route_gen)

    @staticmethod
    def list_models() -> Dict[str, Dict[str, str]]:
        return MODEL_METADATA
