"""
dispatcher/evaluate.py
Authoritative parallel benchmark comparing Static, FIFO, PriorityGreedy, SmartLookahead,
Neural Entity-Attention PPO, and Hybrid AI across:
  - Held-out zero-shot test slices (unseen geography + perturbations + breakdowns)
  - Persistent-rake master timetable windows (morning_peak, evening_peak)
Outputs console summary, JSON report, and supports multi-process CPU parallelization.
"""

import argparse
import json
import multiprocessing as mp
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import torch

from .baselines import (
    BaseDispatcherPolicy,
    FIFOBaseline,
    PriorityGreedyBaseline,
    SmartLookaheadBaseline,
    StaticBaseline,
)
from .policy import HybridAIDispatcher, NeuralDispatcherPolicy
from .scenarios import EpisodeSpec, ScenarioBank
from .sim_adapter import CandidateRouteGenerator, DispatchableRailSimulator


DEFAULT_MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "best_model.pt")
DEFAULT_OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "evaluations")

_WORKER_BANK: Optional[ScenarioBank] = None
_WORKER_SPECS: Dict[int, EpisodeSpec] = {}
_WORKER_POLICIES: Dict[Tuple[str, str], BaseDispatcherPolicy] = {}


def _build_policy(policy_name: str, model_path: str) -> BaseDispatcherPolicy:
    if policy_name == "static":
        return StaticBaseline()
    if policy_name == "fifo":
        return FIFOBaseline()
    if policy_name == "priority_greedy":
        return PriorityGreedyBaseline()
    if policy_name == "smart_lookahead":
        return SmartLookaheadBaseline()
    if policy_name == "ai_entity_ppo":
        return NeuralDispatcherPolicy(checkpoint_path=model_path, max_trains_per_step=128, deterministic=True)
    if policy_name == "hybrid_ai":
        return HybridAIDispatcher(checkpoint_path=model_path, max_trains_per_step=128, deterministic=True)
    raise ValueError(f"Unknown policy name: {policy_name}")


def _build_spec(bank: ScenarioBank, cfg: Tuple[Any, ...]) -> EpisodeSpec:
    kind = cfg[0]
    if kind == "slice":
        _, slice_name, seed, severity, num_passenger, num_freight = cfg
        return bank.build_slice_episode(
            slice_name,
            seed=seed,
            severity=severity,
            num_passenger=num_passenger,
            num_freight=num_freight,
        )
    if kind == "master":
        _, window_name, seed, severity = cfg
        return bank.build_master_window_episode(window_name, seed=seed, severity=severity)
    raise ValueError(f"Unknown scenario config kind: {kind}")


def _worker_init(include_master: bool) -> None:
    global _WORKER_BANK, _WORKER_SPECS, _WORKER_POLICIES
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    torch.set_num_threads(1)
    _WORKER_BANK = ScenarioBank(preload_full=include_master)
    _WORKER_SPECS = {}
    _WORKER_POLICIES = {}


def _worker_run_task(task: Tuple[int, int, Tuple[Any, ...], str, str]) -> Tuple[int, int, Dict[str, Any]]:
    spec_idx, pol_idx, cfg, pol_name, model_path = task
    assert _WORKER_BANK is not None
    if spec_idx not in _WORKER_SPECS:
        _WORKER_SPECS[spec_idx] = _build_spec(_WORKER_BANK, cfg)
    pol_key = (pol_name, model_path)
    if pol_key not in _WORKER_POLICIES:
        _WORKER_POLICIES[pol_key] = _build_policy(pol_name, model_path)

    res = run_policy_on_spec(_WORKER_POLICIES[pol_key], _WORKER_SPECS[spec_idx])
    return spec_idx, pol_idx, res


def run_policy_on_spec(
    policy: BaseDispatcherPolicy,
    spec: EpisodeSpec,
    decision_interval_sec: float = 30.0,
) -> Dict[str, Any]:
    sim = DispatchableRailSimulator(
        net_dict=spec.net_dict,
        rolling_stock=spec.rolling_stock,
        services=spec.services,
        start_sec=spec.start_sec,
        horizon_sec=spec.horizon_sec,
        dt_sec=spec.dt_sec,
        deadlock_timeout_sec=spec.deadlock_timeout_sec,
        rakes=spec.rakes,
        chain_rakes=spec.chain_rakes,
    )
    for tid, d in spec.initial_delays.items():
        sim.inject_delay(tid, d)

    rg = CandidateRouteGenerator(sim)
    ctrl_every = max(1, int(round(decision_interval_sec / spec.dt_sec)))
    bd_done = set()
    step_i = 0
    t0 = time.time()

    while sim.time_sec < sim.end_sec and not all(t.status == "completed" for t in sim.trains.values()):
        for bd_t, bd_id, bd_dur in spec.scheduled_breakdowns:
            if bd_id not in bd_done and sim.time_sec >= bd_t:
                sim.trigger_breakdown(bd_id, bd_dur)
                bd_done.add(bd_id)
        if step_i % ctrl_every == 0:
            policy.act(sim, rg)
        sim.step()
        step_i += 1

    wall_sec = time.time() - t0
    summ = sim.summary()
    comp_pct = round(100.0 * summ["completed_trains"] / max(1, summ["total_trains"]), 2)
    total_rev = sum(1 for t in sim.trains.values() if t.service_type == "revenue")
    rev_comp = summ.get("revenue_completed", summ["completed_trains"])
    return {
        "policy": policy.name,
        "scenario": spec.name,
        "wall_sec": round(wall_sec, 2),
        "total_trains": summ["total_trains"],
        "completed_trains": summ["completed_trains"],
        "total_revenue": total_rev,
        "revenue_completed": rev_comp,
        "revenue_completion_pct": round(100.0 * rev_comp / max(1, total_rev), 2),
        "total_rakes": len(spec.rakes) if spec.rakes else 0,
        "stabled_rakes": summ.get("stabled_rakes", 0),
        "completion_pct": comp_pct,
        "collisions": summ["collisions"],
        "deadlocks": summ["deadlocks"],
        "mean_delay_sec": summ["mean_delay_sec"],
        "on_time_pct": summ["on_time_pct"],
        "signal_stops": sim.metrics.signal_stops,
        "total_wait_sec": round(sim.metrics.total_wait_sec, 1),
        "braking_energy_proxy": round(sim.metrics.braking_energy_proxy, 1),
        "reroutes": sim.metrics.reroutes_applied,
        "holds": sim.metrics.holds_applied,
        "speed_advisories": sim.metrics.speed_advisories_applied,
    }


def evaluate_suite(
    model_path: str = DEFAULT_MODEL_PATH,
    out_dir: str = DEFAULT_OUT_DIR,
    include_master: bool = True,
    workers: int = 16,
) -> Dict[str, Any]:
    os.makedirs(out_dir, exist_ok=True)

    scenario_cfgs: List[Tuple[Any, ...]] = [
        ("slice", "alpine_zero_shot_test", 201, "medium", 18, 6),
        ("slice", "alpine_zero_shot_test", 202, "heavy", 20, 8),
        ("slice", "alpine_east_holdout_test", 203, "medium", 20, 8),
        ("slice", "coastal_industrial_split_test", 204, "heavy", 20, 8),
    ]
    if include_master:
        scenario_cfgs.append(("master", "morning_peak", 42, "medium"))
        scenario_cfgs.append(("master", "evening_peak", 43, "medium"))

    policy_names: List[str] = ["static", "fifo", "priority_greedy", "smart_lookahead"]
    if os.path.exists(model_path):
        policy_names.extend(["ai_entity_ppo", "hybrid_ai"])
    else:
        print(f"[!] Model checkpoint not found at {model_path}; running baselines only.")

    tasks: List[Tuple[int, int, Tuple[Any, ...], str, str]] = []
    for spec_idx, cfg in enumerate(scenario_cfgs):
        for pol_idx, pol_name in enumerate(policy_names):
            tasks.append((spec_idx, pol_idx, cfg, pol_name, model_path))

    # Schedule heavier master-timetable runs first so all workers finish together cleanly
    tasks_scheduled = sorted(tasks, key=lambda t: (0 if t[2][0] == "master" else 1, t[0], t[1]))
    n_workers = max(1, min(workers, len(tasks)))
    t_suite_start = time.time()

    raw_outputs: List[Tuple[int, int, Dict[str, Any]]] = []
    if n_workers > 1:
        print(f"[+] Evaluating {len(tasks)} runs ({len(scenario_cfgs)} scenarios x {len(policy_names)} policies) across {n_workers} CPU workers...")
        ctx = mp.get_context("spawn")
        with ctx.Pool(processes=n_workers, initializer=_worker_init, initargs=(include_master,)) as pool:
            for item in pool.imap_unordered(_worker_run_task, tasks_scheduled, chunksize=1):
                raw_outputs.append(item)
                _, _, r = item
                print(
                    f"  [done {len(raw_outputs):2d}/{len(tasks)}] {r['scenario']} | {r['policy']:16s} "
                    f"| comp={r['completed_trains']:3d}/{r['total_trains']:3d} ({r['completion_pct']:5.1f}%) "
                    f"| col={r['collisions']} dl={r['deadlocks']} | wall={r['wall_sec']:.1f}s",
                    flush=True,
                )
    else:
        bank = ScenarioBank(preload_full=include_master)
        specs = [_build_spec(bank, cfg) for cfg in scenario_cfgs]
        policies = [_build_policy(pname, model_path) for pname in policy_names]
        for spec_idx, spec in enumerate(specs):
            for pol_idx, pol in enumerate(policies):
                res = run_policy_on_spec(pol, spec)
                raw_outputs.append((spec_idx, pol_idx, res))

    raw_outputs.sort(key=lambda item: (item[0], item[1]))
    results: List[Dict[str, Any]] = [item[2] for item in raw_outputs]

    current_scen = None
    for res in results:
        if res["scenario"] != current_scen:
            current_scen = res["scenario"]
            print(f"\n=== Scenario: {current_scen} (trains={res['total_trains']}) ===")
        print(
            f"  {res['policy']:16s} | comp={res['completed_trains']:3d}/{res['total_trains']:3d} ({res['completion_pct']:5.1f}%) "
            f"| col={res['collisions']} dl={res['deadlocks']} "
            f"| delay={res['mean_delay_sec']:6.1f}s ot={res['on_time_pct']:5.1f}% "
            f"| stops={res['signal_stops']:3d} wait={res['total_wait_sec']:7.0f}s "
            f"| acts(R/H/S)={res['reroutes']}/{res['holds']}/{res['speed_advisories']} ({res['wall_sec']:.1f}s)"
        )

    agg: Dict[str, Dict[str, float]] = {}
    for pname in policy_names:
        rows = [r for r in results if r["policy"] == pname]
        agg[pname] = {
            "mean_completion_pct": round(float(np.mean([r["completion_pct"] for r in rows])), 2),
            "total_collisions": int(sum(r["collisions"] for r in rows)),
            "total_deadlocks": int(sum(r["deadlocks"] for r in rows)),
            "mean_delay_sec": round(float(np.mean([r["mean_delay_sec"] for r in rows])), 2),
            "mean_on_time_pct": round(float(np.mean([r["on_time_pct"] for r in rows])), 2),
            "mean_signal_stops": round(float(np.mean([r["signal_stops"] for r in rows])), 2),
            "mean_wait_sec": round(float(np.mean([r["total_wait_sec"] for r in rows])), 1),
        }

    print(f"\n=== Aggregate Benchmark Summary (total wall {time.time() - t_suite_start:.1f}s) ===")
    for pname, m in agg.items():
        print(f"  {pname:16s} | {m}")

    report = {"results": results, "aggregate": agg}
    report_path = os.path.join(out_dir, "benchmark_report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"[+] Saved benchmark report to {report_path}")
    return report


def main() -> None:
    default_workers = min(16, max(1, (os.cpu_count() or 4) - 2))
    parser = argparse.ArgumentParser(description="Benchmark Autonomous Rail Dispatcher Policies")
    parser.add_argument("--model", type=str, default=DEFAULT_MODEL_PATH)
    parser.add_argument("--out-dir", type=str, default=DEFAULT_OUT_DIR)
    parser.add_argument("--no-master", action="store_true")
    parser.add_argument("--workers", type=int, default=default_workers)
    args = parser.parse_args()
    evaluate_suite(
        model_path=args.model,
        out_dir=args.out_dir,
        include_master=not args.no_master,
        workers=args.workers,
    )


if __name__ == "__main__":
    main()
