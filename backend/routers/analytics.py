"""
backend/routers/analytics.py
Serves verified v2 evaluation benchmarks (held-out slices + 7-day full timetable)
and PPO training curve metrics directly from dispatcher/logs/.
"""

import json
from typing import Any, Dict, List

from fastapi import APIRouter

from backend.config import (
    BENCHMARK_REPORT_PATH,
    FULL_TIMETABLE_REPORT_PATH,
    MODEL_METADATA,
    TRAINING_METRICS_PATH,
)

router = APIRouter(prefix="/api/analytics", tags=["Analytics"])


def _load_json(path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _load_training_metrics() -> List[Dict[str, Any]]:
    if not TRAINING_METRICS_PATH.exists():
        return []
    rows: List[Dict[str, Any]] = []
    with open(TRAINING_METRICS_PATH, "r", encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if s:
                rows.append(json.loads(s))
    return rows


@router.get("/benchmarks")
def get_benchmarks() -> Dict[str, Any]:
    return _load_json(BENCHMARK_REPORT_PATH)


@router.get("/full-timetable")
def get_full_timetable_benchmarks() -> Dict[str, Any]:
    return _load_json(FULL_TIMETABLE_REPORT_PATH)


@router.get("/training-curves")
def get_training_curves() -> Dict[str, Any]:
    rows = _load_training_metrics()
    return {"count": len(rows), "updates": rows}


@router.get("/summary")
def get_analytics_summary() -> Dict[str, Any]:
    bm = _load_json(BENCHMARK_REPORT_PATH)
    ft = _load_json(FULL_TIMETABLE_REPORT_PATH)
    curves = _load_training_metrics()
    return {
        "models": MODEL_METADATA,
        "slice_and_peak_benchmark": bm,
        "full_timetable_7day": ft,
        "training_updates_count": len(curves),
        "latest_training_update": curves[-1] if curves else None,
    }
