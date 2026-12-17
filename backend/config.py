"""
backend/config.py
Central configuration, filesystem paths, and simulation/dispatcher constants.
"""

from pathlib import Path
from typing import Dict, Tuple

BACKEND_DIR = Path(__file__).resolve().parent
ROOT_DIR = BACKEND_DIR.parent

TRACKS_DATA_DIR = ROOT_DIR / "tracks" / "network_data"
RAIL_NETWORK_PATH = TRACKS_DATA_DIR / "rail_network.json"
GEOMETRY_PATH = TRACKS_DATA_DIR / "network_geometry.json"

TRAINS_DATA_DIR = ROOT_DIR / "trains" / "data"
DB_PATH = TRAINS_DATA_DIR / "trains.db"
ROLLING_STOCK_PATH = TRAINS_DATA_DIR / "rolling_stock_types.json"
TIMETABLE_PATH = TRAINS_DATA_DIR / "timetable.json"
RAKES_ROSTER_PATH = TRAINS_DATA_DIR / "rakes_roster.json"

DISPATCHER_DIR = ROOT_DIR / "dispatcher"
DEFAULT_MODEL_PATH = DISPATCHER_DIR / "models" / "best_model.pt"
EVAL_LOGS_DIR = DISPATCHER_DIR / "logs" / "evaluations"
BENCHMARK_REPORT_PATH = EVAL_LOGS_DIR / "benchmark_report.json"
FULL_TIMETABLE_REPORT_PATH = EVAL_LOGS_DIR / "full_timetable_report.json"
TRAINING_METRICS_PATH = DISPATCHER_DIR / "logs" / "training_metrics.jsonl"

FRONTEND_DIST_DIR = ROOT_DIR / "frontend" / "dist"

DEFAULT_DAY = "mon"
DEFAULT_END_DAY = "tue"
DEFAULT_MODEL = "hybrid_ai"
DEFAULT_START_SEC = 21600.0  # 06:00:00
DEFAULT_END_SEC = 21600.0    # 06:00:00 next day (24h window)
DEFAULT_PURE_TIMETABLE = True
WARMUP_DT_SEC = 4.0
SIM_DT_SEC = 2.0
DISPATCH_INTERVAL_SEC = 30.0
TELEMETRY_HZ = 4.0
MAX_SESSIONS = 20
SESSION_IDLE_TIMEOUT_SEC = 1800.0
WS_AUTOPAUSE_DEBOUNCE_SEC = 3.0

VALID_DAYS: Tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

DAY_METADATA: Dict[str, Dict[str, str]] = {
    "mon": {"label": "Monday", "profile": "Nominal Full (1,060 services)"},
    "tue": {"label": "Tuesday", "profile": "Light Ops (1,060 services)"},
    "wed": {"label": "Wednesday", "profile": "Medium Disruption (1,060 services)"},
    "thu": {"label": "Thursday", "profile": "Corridor Stress (1,060 services)"},
    "fri": {"label": "Friday", "profile": "Heavy Rush (1,060 services)"},
    "sat": {"label": "Saturday", "profile": "Weekend Schedule (1,032 services)"},
    "sun": {"label": "Sunday", "profile": "Engineering Works (1,032 services)"},
}

VALID_MODELS: Tuple[str, ...] = (
    "hybrid_ai",
    "ai_entity_ppo",
    "smart_lookahead",
    "priority_greedy",
    "fifo",
    "static",
)

MODEL_ALIASES: Dict[str, str] = {
    "hybrid": "hybrid_ai",
    "hybrid_ai": "hybrid_ai",
    "hierarchical_hybrid": "hybrid_ai",
    "ppo": "ai_entity_ppo",
    "entity_ppo": "ai_entity_ppo",
    "ai_entity_ppo": "ai_entity_ppo",
    "centralized_ppo": "ai_entity_ppo",
    "lookahead": "smart_lookahead",
    "smart_lookahead": "smart_lookahead",
    "priority": "priority_greedy",
    "priority_greedy": "priority_greedy",
    "fifo": "fifo",
    "static": "static",
}

MODEL_METADATA: Dict[str, Dict[str, str]] = {
    "hybrid_ai": {
        "name": "Hybrid AI (Entity-Attention PPO + Guardrails)",
        "category": "Neuro-Symbolic RL",
        "description": "Entity-Attention PPO combined with deterministic interlocking guardrails for platform reassignments, passing-loop overtakes, single-track meets, and green-wave pacing.",
    },
    "ai_entity_ppo": {
        "name": "Entity-Attention PPO",
        "category": "Deep Reinforcement Learning",
        "description": "Permutation-equivariant actor-critic (d_model=256, 8 attention heads) trained via curriculum PPO on held-out regional slices and full-network windows.",
    },
    "smart_lookahead": {
        "name": "Smart Lookahead Heuristic",
        "category": "Domain Heuristic",
        "description": "Multi-horizon lookahead controller handling outage detours, occupied platform swaps, passing-loop overtakes, single-track priority holds, and green-wave pacing.",
    },
    "priority_greedy": {
        "name": "Priority Greedy",
        "category": "Rule-Based Heuristic",
        "description": "Outage detours, destination platform conflict avoidance, and strict single-track priority holding.",
    },
    "fifo": {
        "name": "FIFO Outage Recovery",
        "category": "Baseline Heuristic",
        "description": "Mandatory detour and platform reassignment around closed edges with first-in-first-out interlocking.",
    },
    "static": {
        "name": "Static Nominal (No-Op)",
        "category": "Uncontrolled Baseline",
        "description": "Pure physics & signal interlocking defaults without active dispatcher interventions.",
    },
}
