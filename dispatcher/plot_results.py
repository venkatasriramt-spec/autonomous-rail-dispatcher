"""
dispatcher/plot_results.py
Generates clean Matplotlib charts for:
  1. Training curriculum progression (`dispatcher/logs/training_metrics.jsonl`)
  2. Comparative benchmark across Static, FIFO, PriorityGreedy, SmartLookahead, and AI PPO
     (`dispatcher/logs/evaluations/benchmark_report.json`)
"""

import json
import os
from typing import Any, Dict, List

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_DIR = os.path.join(ROOT_DIR, "dispatcher", "logs")


def plot_training_curves(
    jsonl_path: str = os.path.join(LOG_DIR, "training_metrics.jsonl"),
    out_path: str = os.path.join(LOG_DIR, "training_curves.png"),
) -> None:
    if not os.path.exists(jsonl_path):
        print(f"[!] Missing training metrics at {jsonl_path}")
        return
    rows: List[Dict[str, Any]] = []
    with open(jsonl_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    if not rows:
        return

    ups = [r["update"] for r in rows]
    rews = [r["mean_train_rew"] for r in rows]
    vf = [r["vf_loss"] for r in rows]
    ent = [r["entropy"] for r in rows]
    val_rows = [r for r in rows if "val_completion_pct" in r]

    fig, axes = plt.subplots(2, 2, figsize=(12, 8), dpi=140)
    fig.suptitle("Entity-Attention PPO Training Progression", fontsize=14, fontweight="bold")

    axes[0, 0].plot(ups, rews, marker="o", markersize=3, color="#2563eb")
    axes[0, 0].set_title("Mean Per-Train Step Reward")
    axes[0, 0].set_xlabel("Update")
    axes[0, 0].grid(alpha=0.3)

    axes[0, 1].plot(ups, vf, marker="o", markersize=3, color="#dc2626", label="VF Loss")
    ax_ent = axes[0, 1].twinx()
    ax_ent.plot(ups, ent, marker="s", markersize=3, color="#059669", linestyle="--", label="Entropy")
    axes[0, 1].set_title("Value Loss & Policy Entropy")
    axes[0, 1].set_xlabel("Update")
    axes[0, 1].grid(alpha=0.3)

    if val_rows:
        vu = [r["update"] for r in val_rows]
        axes[1, 0].plot(vu, [r["val_completion_pct"] for r in val_rows], marker="o", label="Completion %", color="#0284c7")
        axes[1, 0].plot(vu, [r["val_on_time_pct"] for r in val_rows], marker="s", label="On-Time %", color="#16a34a")
        axes[1, 0].set_title("Held-Out Validation Completion & Punctuality")
        axes[1, 0].set_xlabel("Update")
        axes[1, 0].set_ylim(0, 105)
        axes[1, 0].legend()
        axes[1, 0].grid(alpha=0.3)

        axes[1, 1].plot(vu, [r["val_mean_delay_sec"] for r in val_rows], marker="o", color="#d97706")
        axes[1, 1].set_title("Held-Out Validation Mean Delay (s)")
        axes[1, 1].set_xlabel("Update")
        axes[1, 1].grid(alpha=0.3)

    plt.tight_layout()
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    plt.savefig(out_path)
    plt.close(fig)
    print(f"[+] Saved {out_path}")


def plot_benchmark_comparison(
    report_path: str = os.path.join(LOG_DIR, "evaluations", "benchmark_report.json"),
    out_path: str = os.path.join(LOG_DIR, "evaluations", "benchmark_comparison.png"),
) -> None:
    if not os.path.exists(report_path):
        print(f"[!] Missing benchmark report at {report_path}")
        return
    with open(report_path, "r", encoding="utf-8") as f:
        report = json.load(f)

    agg = report.get("aggregate", {})
    if not agg:
        return

    policies = list(agg.keys())
    comp = [agg[p]["mean_completion_pct"] for p in policies]
    ot = [agg[p]["mean_on_time_pct"] for p in policies]
    delay = [agg[p]["mean_delay_sec"] for p in policies]
    dls = [agg[p]["total_deadlocks"] for p in policies]

    colors = ["#64748b", "#0ea5e9", "#f59e0b", "#10b981", "#7c3aed", "#ec4899"][: len(policies)]
    fig, axes = plt.subplots(2, 2, figsize=(12, 8), dpi=140)
    fig.suptitle("Autonomous Rail Dispatcher Benchmark Comparison", fontsize=14, fontweight="bold")

    axes[0, 0].bar(policies, comp, color=colors)
    axes[0, 0].set_title("Mean Service Completion (%)")
    axes[0, 0].set_ylim(0, 105)
    axes[0, 0].tick_params(axis="x", rotation=15)
    axes[0, 0].grid(axis="y", alpha=0.3)

    axes[0, 1].bar(policies, dls, color=colors)
    axes[0, 1].set_title("Total Deadlocks Across Suite (Lower is Better)")
    axes[0, 1].tick_params(axis="x", rotation=15)
    axes[0, 1].grid(axis="y", alpha=0.3)

    axes[1, 0].bar(policies, delay, color=colors)
    axes[1, 0].set_title("Mean Arrival Delay (s, Lower is Better)")
    axes[1, 0].tick_params(axis="x", rotation=15)
    axes[1, 0].grid(axis="y", alpha=0.3)

    axes[1, 1].bar(policies, ot, color=colors)
    axes[1, 1].set_title("Mean On-Time Punctuality (<=180s, %)")
    axes[1, 1].set_ylim(0, 105)
    axes[1, 1].tick_params(axis="x", rotation=15)
    axes[1, 1].grid(axis="y", alpha=0.3)

    plt.tight_layout()
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    plt.savefig(out_path)
    plt.close(fig)
    print(f"[+] Saved {out_path}")


if __name__ == "__main__":
    plot_training_curves()
    plot_benchmark_comparison()
