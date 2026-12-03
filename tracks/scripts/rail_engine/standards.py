"""
standards.py
Authoritative railway civil engineering, signalling, electrification, and rolling-stock
infrastructure standards for the custom rail simulation graph.

Standard chosen: Central European / DACH-inspired Standard Gauge (1435 mm)
- Right-hand running on double/quad tracks, equipped with bidirectional signalling (Gleiswechselbetrieb).
- Unified 15 kV 16.7 Hz AC national mainline electrification, 25 kV 50 Hz AC international eastern
  border / cross-border HSL corridor, and unelectrified (diesel/battery) rural/industrial spurs.
- Fixed-block 4-aspect / 3-aspect signalling on conventional lines; ETCS Level 2 on high-speed trunks.
"""

from dataclasses import dataclass
from typing import Dict, Tuple
import math


RIGHT_HAND_RUNNING: bool = True
STANDARD_GAUGE_MM: int = 1435
LATERAL_ACCEL_PASSENGER_MPS2: float = 1.65  # Effective cant + cant deficiency limit
LATERAL_ACCEL_FREIGHT_MPS2: float = 1.15    # Stricter lateral limit for heavy freight
MAX_STATION_GRADE_PCT: float = 0.0          # Strictly flat platforms & classification bowls
DEFAULT_CLEARANCE_M: float = 120.0          # Signal fouling-point + overlap (Durchrutschweg)


@dataclass(frozen=True)
class TrackProfile:
    """Civil engineering & operational design parameters for a track class."""
    name: str
    max_speed_mps: float
    min_radius_m: float
    max_grade_pct: float
    track_spacing_m: float
    electrification: str        # "15kV_AC" | "25kV_AC" | "none"
    axle_load_class: str        # "C2" | "C4" | "D4" | "E4"
    capacity_tons: int
    material: str               # "slab_track" | "concrete_ballast" | "heavy_ballast" | "ballast"
    signal_system: str          # "ETCS_L2" | "KS_4ASPECT" | "HL_3ASPECT" | "SHUNT"
    block_min_m: float
    block_max_m: float
    is_freight_heavy: bool = False


@dataclass(frozen=True)
class TurnoutSpec:
    """Physical geometry & diverging speed specification for railway turnouts/switches."""
    name: str
    length_m: float
    diverging_speed_mps: float
    straight_max_speed_mps: float
    frog_ratio: str


def compute_curve_speed_mps(radius_m: float, is_freight: bool = False) -> float:
    """Computes physical safe curving speed v = sqrt(R * a_eff) rounded to 0.01 m/s."""
    if math.isinf(radius_m) and radius_m > 0:
        return 100.0
    if not math.isfinite(radius_m) or radius_m <= 0:
        raise ValueError(f"Invalid curve radius {radius_m!r}: must be positive finite or +inf")
    a_eff = LATERAL_ACCEL_FREIGHT_MPS2 if is_freight else LATERAL_ACCEL_PASSENGER_MPS2
    return round(math.sqrt(radius_m * a_eff), 2)


def min_radius_for_speed(speed_mps: float, is_freight: bool = False) -> float:
    """Returns minimum horizontal curve radius required to sustain speed_mps."""
    a_eff = LATERAL_ACCEL_FREIGHT_MPS2 if is_freight else LATERAL_ACCEL_PASSENGER_MPS2
    return (speed_mps * speed_mps) / a_eff


TRACK_PROFILES: Dict[str, TrackProfile] = {
    "high_speed": TrackProfile(
        name="high_speed",
        max_speed_mps=83.33,      # 300 km/h
        min_radius_m=4210.0,
        max_grade_pct=2.0,
        track_spacing_m=4.7,      # UIC high-speed aerodynamic spacing
        electrification="15kV_AC",
        axle_load_class="D4",
        capacity_tons=2500,
        material="slab_track",
        signal_system="ETCS_L2",
        block_min_m=800.0,
        block_max_m=1600.0,
    ),
    "high_speed_25kv": TrackProfile(
        name="high_speed_25kv",
        max_speed_mps=83.33,      # 300 km/h cross-border system
        min_radius_m=4210.0,
        max_grade_pct=2.0,
        track_spacing_m=4.7,
        electrification="25kV_AC",
        axle_load_class="D4",
        capacity_tons=2500,
        material="slab_track",
        signal_system="ETCS_L2",
        block_min_m=800.0,
        block_max_m=1600.0,
    ),
    "regional_fast": TrackProfile(
        name="regional_fast",
        max_speed_mps=44.44,      # 160 km/h
        min_radius_m=1200.0,
        max_grade_pct=2.0,
        track_spacing_m=4.0,
        electrification="15kV_AC",
        axle_load_class="D4",
        capacity_tons=4500,
        material="concrete_ballast",
        signal_system="KS_4ASPECT",
        block_min_m=550.0,
        block_max_m=1100.0,
    ),
    "regional": TrackProfile(
        name="regional",
        max_speed_mps=33.33,      # 120 km/h
        min_radius_m=675.0,
        max_grade_pct=2.2,
        track_spacing_m=4.0,
        electrification="15kV_AC",
        axle_load_class="D4",
        capacity_tons=5000,
        material="ballast",
        signal_system="KS_4ASPECT",
        block_min_m=450.0,
        block_max_m=950.0,
    ),
    "branch": TrackProfile(
        name="branch",
        max_speed_mps=25.00,      # 90 km/h non-electrified rural/scenic branch
        min_radius_m=380.0,
        max_grade_pct=2.5,
        track_spacing_m=4.0,
        electrification="none",
        axle_load_class="C2",
        capacity_tons=3200,
        material="ballast",
        signal_system="HL_3ASPECT",
        block_min_m=500.0,
        block_max_m=1200.0,
    ),
    "commuter": TrackProfile(
        name="commuter",
        max_speed_mps=27.78,      # 100 km/h S-Bahn / Ringbahn
        min_radius_m=470.0,
        max_grade_pct=2.5,
        track_spacing_m=4.0,
        electrification="15kV_AC",
        axle_load_class="C4",
        capacity_tons=3000,
        material="concrete_ballast",
        signal_system="KS_4ASPECT",
        block_min_m=350.0,
        block_max_m=650.0,
    ),
    "freight": TrackProfile(
        name="freight",
        max_speed_mps=27.78,      # 100 km/h modern intermodal / GAR trunk
        min_radius_m=670.0,
        max_grade_pct=1.25,       # Heavy freight ruling grade
        track_spacing_m=4.2,
        electrification="15kV_AC",
        axle_load_class="E4",
        capacity_tons=12000,
        material="heavy_ballast",
        signal_system="KS_4ASPECT",
        block_min_m=600.0,
        block_max_m=1150.0,
        is_freight_heavy=True,
    ),
    "freight_diesel": TrackProfile(
        name="freight_diesel",
        max_speed_mps=22.22,      # 80 km/h unelectrified port/mine/refinery spur
        min_radius_m=430.0,
        max_grade_pct=1.5,
        track_spacing_m=4.2,
        electrification="none",
        axle_load_class="E4",
        capacity_tons=12000,
        material="heavy_ballast",
        signal_system="HL_3ASPECT",
        block_min_m=500.0,
        block_max_m=950.0,
        is_freight_heavy=True,
    ),
    "platform": TrackProfile(
        name="platform",
        max_speed_mps=16.67,      # 60 km/h platform entry
        min_radius_m=400.0,
        max_grade_pct=0.0,
        track_spacing_m=5.5,      # Island/side platform clearance
        electrification="15kV_AC",
        axle_load_class="D4",
        capacity_tons=5000,
        material="concrete_ballast",
        signal_system="KS_4ASPECT",
        block_min_m=300.0,
        block_max_m=600.0,
    ),
    "siding": TrackProfile(
        name="siding",
        max_speed_mps=16.67,      # 60 km/h passing loop / overtake siding
        min_radius_m=300.0,
        max_grade_pct=0.5,
        track_spacing_m=4.5,
        electrification="15kV_AC",
        axle_load_class="E4",
        capacity_tons=12000,
        material="heavy_ballast",
        signal_system="KS_4ASPECT",
        block_min_m=500.0,
        block_max_m=1200.0,
        is_freight_heavy=True,
    ),
    "yard": TrackProfile(
        name="yard",
        max_speed_mps=6.94,       # 25 km/h shunting & classification bowl
        min_radius_m=150.0,
        max_grade_pct=0.0,
        track_spacing_m=4.8,
        electrification="15kV_AC",
        axle_load_class="E4",
        capacity_tons=12000,
        material="ballast",
        signal_system="SHUNT",
        block_min_m=200.0,
        block_max_m=600.0,
        is_freight_heavy=True,
    ),
}


TURNOUT_SPECS: Dict[str, TurnoutSpec] = {
    "hs_crossover": TurnoutSpec(
        name="hs_crossover",
        length_m=190.0,
        diverging_speed_mps=36.11,   # 130 km/h
        straight_max_speed_mps=83.33,
        frog_ratio="1:26.5",
    ),
    "mainline_crossover": TurnoutSpec(
        name="mainline_crossover",
        length_m=120.0,
        diverging_speed_mps=22.22,   # 80 km/h
        straight_max_speed_mps=44.44,
        frog_ratio="1:14",
    ),
    "passing_loop": TurnoutSpec(
        name="passing_loop",
        length_m=100.0,
        diverging_speed_mps=16.67,   # 60 km/h
        straight_max_speed_mps=33.33,
        frog_ratio="1:12",
    ),
    "throat_turnout": TurnoutSpec(
        name="throat_turnout",
        length_m=75.0,
        diverging_speed_mps=13.89,   # 50 km/h
        straight_max_speed_mps=44.44,
        frog_ratio="1:9",
    ),
    "yard_turnout": TurnoutSpec(
        name="yard_turnout",
        length_m=60.0,
        diverging_speed_mps=6.94,    # 25 km/h
        straight_max_speed_mps=16.67,
        frog_ratio="1:7.5",
    ),
}


REGIONS: Dict[str, Dict[str, str]] = {
    "capital_metro": {
        "name": "Capital Metropolitan Region",
        "description": "Two-level Capital Central Turmbahnhof, 4 Kreuz interchanges, Ringbahn orbital, and S-Bahn Stammstrecken",
    },
    "west_industrial": {
        "name": "West Industrial & Rhine Estuary",
        "description": "Heavy steel/mining freight heartland, Rhine-Mouth container port, and high-speed western trunk",
    },
    "north_maritime": {
        "name": "North Maritime Coast & Ports",
        "description": "Nordhafen Ocean Terminal, Bayside Maritime City, dockyard loops, and northern flying crossroads",
    },
    "alpine_highlands": {
        "name": "Alpine Massif & Gotthard Pass",
        "description": "High-altitude single-track passing-loop mountain pass, Gotthard Base Tunnel, and diesel glacier branches",
    },
    "south_east_delta": {
        "name": "South Delta, Suncoast & East Lakes (25kV Border)",
        "description": "Eastern lakes, 15kV/25kV continental border Kopfbahnhof, Donau valley, Suncoast, and South Delta",
    },
}


# Preset train/val/test regional partitions:
# - `test` is a strictly held-out unseen-geography evaluation split (disjoint from `train` and `val`).
# - `val` is intentionally an in-sample geography subset of `train` (used to validate unseen episode
#   perturbation seeds, timetables, or hyperparameters on seen regions while keeping contiguous 5-region connectivity).
TRAIN_VAL_TEST_PRESETS: Dict[str, Dict[str, Tuple[str, ...]]] = {
    "alpine_east_holdout": {
        "train": ("west_industrial", "north_maritime", "capital_metro"),
        "val": ("north_maritime", "capital_metro"),
        "test": ("alpine_highlands", "south_east_delta"),
    },
    "alpine_zero_shot": {
        "train": ("west_industrial", "north_maritime", "capital_metro", "south_east_delta"),
        "val": ("west_industrial",),
        "test": ("alpine_highlands",),
    },
    "coastal_industrial_split": {
        "train": ("capital_metro", "alpine_highlands", "south_east_delta"),
        "val": ("capital_metro",),
        "test": ("west_industrial", "north_maritime"),
    },
}
