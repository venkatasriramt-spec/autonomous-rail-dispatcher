"""
backend/schemas/models.py
Pydantic schemas for request bodies, API responses, and live telemetry frames.
"""

from enum import Enum
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class SimulationState(str, Enum):
    STOPPED = "STOPPED"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"


class TrainTelemetry(BaseModel):
    id: str
    rake_id: str = ""
    train_number: str
    commercial_number: str = ""
    train_name: str = ""
    service_class: str
    service_type: str = "revenue"
    corridor: str = ""
    origin_station: str = ""
    dest_station: str = ""
    x: float
    y: float
    angle: float
    speed_kmh: float
    speed_ms: float
    max_speed_kmh: float
    speed_ratio: float = 1.0
    speed_cap_kmh: Optional[float] = None
    delay_sec: float = 0.0
    priority: int = 3
    length_m: float = 0.0
    edge_id: str
    edge_idx: int = 0
    dist_along_route_m: float = 0.0
    progress_pct: float = 0.0
    status: str
    upcoming_station: Optional[str] = None
    next_stop_eta_sec: Optional[float] = None
    is_at_stop: bool = False
    is_held: bool = False
    hold_remaining_sec: float = 0.0
    is_broken_down: bool = False
    breakdown_remaining_sec: float = 0.0
    reserved_blocks_count: int = 0


class PlatformTelemetry(BaseModel):
    platform_id: str
    station_id: str
    station_name: str
    role: str = "platform"
    is_occupied: bool = False
    is_closed: bool = False
    occupying_train_id: Optional[str] = None
    dwell_rem_sec: float = 0.0


class ActiveDisruption(BaseModel):
    id: str
    kind: Literal["track_closure", "tsr", "platform_closure", "train_breakdown", "train_hold"]
    target_id: str
    affected_edge_ids: List[str] = Field(default_factory=list)
    label: str
    severity: Literal["critical", "warning", "info"] = "warning"
    speed_cap_kmh: Optional[float] = None
    started_at_sec: float
    expires_at_sec: Optional[float] = None
    remaining_sec: Optional[float] = None
    include_reverse: bool = False


class DispatcherActionEvent(BaseModel):
    timestamp_sec: float
    time_formatted: str
    vehicle_id: str
    action_type: str
    details: str
    dispatcher_model: str


class FleetKPIs(BaseModel):
    sim_time_sec: float
    time_formatted: str
    current_day_name: str = ""
    sim_day_offset: int = 0
    window_progress_pct: float = 0.0
    active_trains_count: int = 0
    running_count: int = 0
    dwelling_count: int = 0
    held_count: int = 0
    broken_down_count: int = 0
    completed_trains_count: int = 0
    cancelled_trains_count: int = 0
    total_trains_count: int = 0
    mean_delay_sec: float = 0.0
    max_delay_sec: float = 0.0
    punctuality_pct: float = 0.0
    signal_stops: int = 0
    total_wait_sec: float = 0.0
    total_actions_taken: int = 0
    reroutes_applied: int = 0
    holds_applied: int = 0
    speed_advisories_applied: int = 0
    overtakes_facilitated: int = 0
    skip_stops_applied: int = 0
    short_turns_applied: int = 0
    rake_substitutions: int = 0
    collisions: int = 0
    deadlocks: int = 0
    active_disruptions_count: int = 0
    day_completed: bool = False
    daily_summary: Optional[Dict[str, Any]] = None
    auto_paused: bool = False


class TelemetryFrame(BaseModel):
    kpis: FleetKPIs
    trains: List[TrainTelemetry]
    platforms: List[PlatformTelemetry]
    active_disruptions: List[ActiveDisruption] = Field(default_factory=list)
    recent_actions: List[DispatcherActionEvent] = Field(default_factory=list)
    sim_status: SimulationState
    dispatcher_model: str
    calendar_day: str = ""
    start_day: str = ""
    end_day: str = ""
    end_time_sec: float = 0.0
    window_end_sec: float = 0.0
    current_day_name: str = ""
    pure_timetable: bool = True
    speed_multiplier: float
    start_time_sec: float
    day_completed: bool = False
    log_available: bool = False
    daily_summary: Optional[Dict[str, Any]] = None
    auto_paused: bool = False


class SimulationControlRequest(BaseModel):
    action: Literal["play", "pause", "step", "reset", "set_speed", "speed"]
    speed: Optional[float] = Field(None, ge=0.5, le=100.0)
    start_time_sec: Optional[float] = Field(None, ge=0.0, lt=86400.0)
    calendar_day: Optional[str] = None
    start_day: Optional[str] = None
    end_day: Optional[str] = None
    end_time_sec: Optional[float] = Field(None, ge=0.0, lt=86400.0)
    model: Optional[str] = None
    pure_timetable: Optional[bool] = None


class ModelSwitchRequest(BaseModel):
    model: str


class DaySwitchRequest(BaseModel):
    day: Optional[str] = None
    start_day: Optional[str] = None
    start_time_sec: Optional[float] = Field(None, ge=0.0, lt=86400.0)
    end_day: Optional[str] = None
    end_time_sec: Optional[float] = Field(None, ge=0.0, lt=86400.0)
    pure_timetable: Optional[bool] = None


class TrackDisruptionRequest(BaseModel):
    edge_id: str = Field(..., min_length=1)
    disruption_type: Literal["closure", "tsr", "platform_closure"] = "closure"
    duration_sec: Optional[float] = Field(
        None,
        gt=0.0,
        le=604800.0,
        description="Duration in simulation seconds; null means indefinite until manually cleared.",
    )
    speed_cap_kmh: Optional[float] = Field(
        40.0,
        ge=5.0,
        le=300.0,
        description="Speed restriction in km/h (used when disruption_type == 'tsr').",
    )
    include_reverse: bool = Field(
        True,
        description="Whether to also apply the disruption to the reverse directed edge if present.",
    )
    force: bool = Field(
        False,
        description="Force closure even if a train is currently occupying the edge (holds the train).",
    )


class StationDisruptionRequest(BaseModel):
    station_id: str = Field(..., min_length=1)
    platform_id: Optional[str] = Field(
        None,
        description="Optional platform_id (e.g. 'plat_1'); null closes all platforms at the station.",
    )
    duration_sec: Optional[float] = Field(
        None,
        gt=0.0,
        le=604800.0,
        description="Duration in simulation seconds; null means indefinite until manually cleared.",
    )
    force: bool = Field(
        True,
        description="Force closure even if an occupying train is present (holds occupying train).",
    )


class CorridorDisruptionRequest(BaseModel):
    corridor_id: str = Field(..., min_length=1)
    disruption_type: Literal["closure", "tsr"] = "tsr"
    direction: Literal["both", "fw", "bw"] = "fw"
    duration_sec: Optional[float] = Field(
        None,
        gt=0.0,
        le=604800.0,
        description="Duration in simulation seconds; null means indefinite until manually cleared.",
    )
    speed_cap_kmh: Optional[float] = Field(40.0, ge=5.0, le=300.0)
    force: bool = Field(True)


class TrainInterventionRequest(BaseModel):
    train_id: str = Field(..., min_length=1)
    action: Literal[
        "hold",
        "release_hold",
        "delay",
        "breakdown",
        "repair",
        "speed_cap",
        "clear_speed_cap",
        "reroute",
        "alt_platform",
        "passing_loop",
    ]
    duration_sec: Optional[float] = Field(None, gt=0.0, le=86400.0)
    delay_sec: Optional[float] = Field(None, gt=0.0, le=86400.0)
    speed_cap_kmh: Optional[float] = Field(None, ge=5.0, le=320.0)
