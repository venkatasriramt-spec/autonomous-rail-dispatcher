"""
dispatcher/evaluate_full_timetable.py
All-days (Mon-Sun) full 60-hour whole-timetable evaluation across all policies,
parallelized across CPU cores via spawn multiprocessing (1 thread per worker).
"""

import argparse
import json
import multiprocessing as mp
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import torch

from .baselines import BaseDispatcherPolicy
from .evaluate import DEFAULT_MODEL_PATH, DEFAULT_OUT_DIR, _build_policy, run_policy_on_spec
from .scenarios import EpisodeSpec, ScenarioBank

DAYS_ORDER: Tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_LABELS: Dict[str, str] = {
    "mon": "Mon (Nominal)",
    "tue": "Tue (Light)",
    "wed": "Wed (Medium)",
    "thu": "Thu (Med-2)",
    "fri": "Fri (Heavy)",
    "sat": "Sat (Weekend)",
    "sun": "Sun (EngWorks)",
}

_FT_BANK: Optional[ScenarioBank] = None
_FT_SPECS: Dict[str, EpisodeSpec] = {}
_FT_POLICIES: Dict[Tuple[str, str], BaseDispatcherPolicy] = {}


def _ft_worker_init() -> None:
    global _FT_BANK, _FT_SPECS, _FT_POLICIES
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    torch.set_num_threads(1)
    _FT_BANK = ScenarioBank(preload_full=True)
    _FT_SPECS = {}
    _FT_POLICIES = {}


def _ft_worker_run(task: Tuple[int, int, str, str, str, float]) -> Tuple[int, int, str, Dict[str, Any]]:
    day_idx, pol_idx, day_name, pol_name, model_path, dt_sec = task
    assert _FT_BANK is not None
    if day_name not in _FT_SPECS:
        _FT_SPECS[day_name] = _FT_BANK.build_full_timetable_day(day_name=day_name, dt_sec=dt_sec)
    pkey = (pol_name, model_path)
    if pkey not in _FT_POLICIES:
        _FT_POLICIES[pkey] = _build_policy(pol_name, model_path)

    res = run_policy_on_spec(_FT_POLICIES[pkey], _FT_SPECS[day_name], decision_interval_sec=30.0)
    res["day"] = day_name
    res["day_label"] = DAY_LABELS[day_name]
    return day_idx, pol_idx, day_name, res


def plot_full_timetable_comparison(report: Dict[str, Any], out_path: str) -> None:
    results = report.get("results", [])
    agg = report.get("aggregate", {})
    if not results:
        return

    days = [d for d in DAYS_ORDER if any(r.get("day") == d for r in results)]
    policies = list(agg.keys())
    colors = {
        "static": "#6b7280",
        "fifo": "#f59e0b",
        "priority_greedy": "#3b82f6",
        "smart_lookahead": "#8b5cf6",
        "ai_entity_ppo": "#06b6d4",
        "hybrid_ai": "#10b981",
    }

    fig, axes = plt.subplots(2, 2, figsize=(16, 10))
    x = np.arange(len(days))
    width = 0.8 / max(1, len(policies))

    def _lookup(d: str, p: str, key: str) -> float:
        for r in results:
            if r.get("day") == d and r.get("policy") == p:
                return float(r.get(key, 0.0))
        return 0.0

    # 1. Service Completion % across Mon-Sun
    ax = axes[0, 0]
    for i, p in enumerate(policies):
        vals = [_lookup(d, p, "completion_pct") for d in days]
        ax.bar(x + (i - (len(policies) - 1) / 2.0) * width, vals, width, label=p, color=colors.get(p))
    ax.set_xticks(x)
    ax.set_xticklabels([DAY_LABELS[d] for d in days], rotation=18, ha="right", fontsize=9)
    ax.set_ylim(0, 108)
    ax.set_ylabel("Completed Services (%)")
    ax.set_title("Whole Timetable Completion Across All 7 Days (60h Each)")
    ax.grid(axis="y", alpha=0.3)
    ax.legend(fontsize=8, ncol=2)

    # 2. Revenue Mean Delay (s) across Mon-Sun
    ax = axes[0, 1]
    for i, p in enumerate(policies):
        vals = [_lookup(d, p, "mean_delay_sec") for d in days]
        ax.bar(x + (i - (len(policies) - 1) / 2.0) * width, vals, width, label=p, color=colors.get(p))
    ax.set_xticks(x)
    ax.set_xticklabels([DAY_LABELS[d] for d in days], rotation=18, ha="right", fontsize=9)
    ax.set_ylabel("Mean Revenue Delay (s)")
    ax.set_title("Mean Revenue Delay Across Mon-Sun (Lower is Better)")
    ax.grid(axis="y", alpha=0.3)

    # 3. Stabled Rakes Recovered (%) across Mon-Sun
    ax = axes[1, 0]
    for i, p in enumerate(policies):
        vals = [
            100.0 * _lookup(d, p, "stabled_rakes") / max(1.0, _lookup(d, p, "total_rakes"))
            for d in days
        ]
        ax.bar(x + (i - (len(policies) - 1) / 2.0) * width, vals, width, label=p, color=colors.get(p))
    ax.set_xticks(x)
    ax.set_xticklabels([DAY_LABELS[d] for d in days], rotation=18, ha="right", fontsize=9)
    ax.set_ylim(0, 108)
    ax.set_ylabel("Rakes Returned to Stabling (%)")
    ax.set_title("Physical Rake Fleet Lifecycle Completion (Mon-Sun)")
    ax.grid(axis="y", alpha=0.3)

    # 4. Aggregate Weekly Totals: Deadlocks vs Mean Signal Stops
    ax = axes[1, 1]
    px = np.arange(len(policies))
    stops = [agg[p]["mean_signal_stops"] for p in policies]
    deadlocks = [agg[p]["total_deadlocks"] for p in policies]
    bars = ax.bar(px, stops, color=[colors.get(p) for p in policies], alpha=0.9)
    for bar, dl in zip(bars, deadlocks):
        ax.text(
            bar.get_x() + bar.get_width() / 2.0,
            bar.get_height() + max(1.0, max(stops) * 0.02),
            f"dl={dl}",
            ha="center",
            va="bottom",
            fontsize=9,
            fontweight="bold",
        )
    ax.set_xticks(px)
    ax.set_xticklabels(policies, rotation=15, ha="right", fontsize=9)
    ax.set_ylabel("Mean Signal Stops / 60h Run")
    ax.set_title("Weekly Signal Stops & Total Deadlocks (Mon-Sun)")
    ax.grid(axis="y", alpha=0.3)

    fig.suptitle("Autonomous Rail Dispatcher — Full National Timetable Weekly Benchmark (Mon-Sun, 1,060/1,032 Services)", fontsize=13, fontweight="bold")
    fig.tight_layout()
    fig.savefig(out_path, dpi=150)
    plt.close(fig)
    print(f"[+] Saved weekly chart to {out_path}")


def evaluate_full_week(
    model_path: str = DEFAULT_MODEL_PATH,
    out_dir: str = DEFAULT_OUT_DIR,
    days: Tuple[str, ...] = DAYS_ORDER,
    workers: int = 22,
    dt_sec: float = 4.0,
) -> Dict[str, Any]:
    os.makedirs(out_dir, exist_ok=True)
    policy_names: List[str] = ["static", "fifo", "priority_greedy", "smart_lookahead"]
    if os.path.exists(model_path):
        policy_names.extend(["ai_entity_ppo", "hybrid_ai"])
    else:
        print(f"[!] Model checkpoint not found at {model_path}; running baselines only.")

    tasks: List[Tuple[int, int, str, str, str, float]] = []
    for day_idx, day_name in enumerate(days):
        for pol_idx, pol_name in enumerate(policy_names):
            tasks.append((day_idx, pol_idx, day_name, pol_name, model_path, dt_sec))

    # Schedule heavier neural/lookahead policies first for balanced 2-wave finish across 22 workers
    prio_weight = {"hybrid_ai": 0, "ai_entity_ppo": 1, "smart_lookahead": 2, "fifo": 3, "priority_greedy": 4, "static": 5}
    tasks_sched = sorted(tasks, key=lambda t: (prio_weight.get(t[3], 9), t[0]))

    n_workers = max(1, min(workers, len(tasks)))
    t_start = time.time()
    raw: List[Tuple[int, int, str, Dict[str, Any]]] = []

    if n_workers > 1:
        print(
            f"[+] Running {len(tasks)} full 60h timetable simulations "
            f"({len(days)} days x {len(policy_names)} policies) across {n_workers} CPU workers..."
        )
        ctx = mp.get_context("spawn")
        with ctx.Pool(processes=n_workers, initializer=_ft_worker_init) as pool:
            for item in pool.imap_unordered(_ft_worker_run, tasks_sched, chunksize=1):
                raw.append(item)
                _, _, _, r = item
                print(
                    f"  [done {len(raw):2d}/{len(tasks)}] {r['day_label']:16s} | {r['policy']:16s} "
                    f"| comp={r['completed_trains']:4d}/{r['total_trains']:4d} ({r['completion_pct']:5.1f}%) "
                    f"| rev={r['revenue_completed']:3d}/{r['total_revenue']:3d} "
                    f"| rakes={r['stabled_rakes']:3d}/{r['total_rakes']:3d} "
                    f"| col={r['collisions']} dl={r['deadlocks']} | ot={r['on_time_pct']:5.1f}% "
                    f"| wall={r['wall_sec']:.1f}s",
                    flush=True,
                )
    else:
        _ft_worker_init()
        for task in tasks_sched:
            item = _ft_worker_run(task)
            raw.append(item)

    raw.sort(key=lambda item: (item[0], item[1]))
    results: List[Dict[str, Any]] = [item[3] for item in raw]

    cur_day = None
    for r in results:
        if r["day"] != cur_day:
            cur_day = r["day"]
            print(f"\n=== {r['day_label']} ({r['scenario']}, trains={r['total_trains']}, rakes={r['total_rakes']}) ===")
        print(
            f"  {r['policy']:16s} | comp={r['completed_trains']:4d}/{r['total_trains']:4d} ({r['completion_pct']:5.1f}%) "
            f"| rev={r['revenue_completed']:3d}/{r['total_revenue']:3d} ({r['revenue_completion_pct']:5.1f}%) "
            f"| rakes={r['stabled_rakes']:3d}/{r['total_rakes']:3d} "
            f"| col={r['collisions']} dl={r['deadlocks']} "
            f"| delay={r['mean_delay_sec']:6.1f}s ot={r['on_time_pct']:5.1f}% "
            f"| stops={r['signal_stops']:4d} wait={r['total_wait_sec']:8.0f}s "
            f"| acts(R/H/S)={r['reroutes']}/{r['holds']}/{r['speed_advisories']} ({r['wall_sec']:.1f}s)"
        )

    agg: Dict[str, Dict[str, Any]] = {}
    for pname in policy_names:
        rows = [r for r in results if r["policy"] == pname]
        agg[pname] = {
            "mean_completion_pct": round(float(np.mean([r["completion_pct"] for r in rows])), 2),
            "mean_revenue_completion_pct": round(float(np.mean([r["revenue_completion_pct"] for r in rows])), 2),
            "mean_rakes_stabled_pct": round(float(np.mean([100.0 * r["stabled_rakes"] / max(1, r["total_rakes"]) for r in rows])), 2),
            "total_collisions": int(sum(r["collisions"] for r in rows)),
            "total_deadlocks": int(sum(r["deadlocks"] for r in rows)),
            "mean_delay_sec": round(float(np.mean([r["mean_delay_sec"] for r in rows])), 2),
            "mean_on_time_pct": round(float(np.mean([r["on_time_pct"] for r in rows])), 2),
            "mean_signal_stops": round(float(np.mean([r["signal_stops"] for r in rows])), 2),
            "mean_wait_sec": round(float(np.mean([r["total_wait_sec"] for r in rows])), 1),
        }

    print(f"\n=== 7-Day Aggregate Whole-Timetable Summary (total wall {time.time() - t_start:.1f}s) ===")
    for pname, m in agg.items():
        print(f"  {pname:16s} | {m}")

    report = {
        "days": list(days),
        "total_wall_sec": round(time.time() - t_start, 2),
        "workers": n_workers,
        "dt_sec": dt_sec,
        "results": results,
        "aggregate": agg,
    }
    report_path = os.path.join(out_dir, "full_timetable_report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"[+] Saved full-timetable report to {report_path}")

    chart_path = os.path.join(out_dir, "full_timetable_weekly_comparison.png")
    plot_full_timetable_comparison(report, chart_path)
    return report


def main() -> None:
    default_workers = min(22, max(1, (os.cpu_count() or 4) - 2))
    parser = argparse.ArgumentParser(description="All-Days Whole-Timetable Parallel Benchmark (Mon-Sun)")
    parser.add_argument("--model", type=str, default=DEFAULT_MODEL_PATH)
    parser.add_argument("--out-dir", type=str, default=DEFAULT_OUT_DIR)
    parser.add_argument("--workers", type=int, default=default_workers)
    parser.add_argument("--dt-sec", type=float, default=4.0)
    parser.add_argument("--days", nargs="+", default=list(DAYS_ORDER))
    args = parser.parse_args()
    evaluate_full_week(
        model_path=args.model,
        out_dir=args.out_dir,
        days=tuple(args.days),
        workers=args.workers,
        dt_sec=args.dt_sec,
    )


if __name__ == "__main__":
    main()
