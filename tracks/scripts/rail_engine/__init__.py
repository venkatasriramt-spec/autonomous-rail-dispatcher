"""
rail_engine
===========
Modular, physically accurate railway civil engineering, curated national topology,
algorithmic microscopic interlocking builder, subgraph slicer, and episode perturbation engine.
"""

from .standards import (
    TrackProfile,
    TurnoutSpec,
    TRACK_PROFILES,
    TURNOUT_SPECS,
    REGIONS,
    TRAIN_VAL_TEST_PRESETS,
    RIGHT_HAND_RUNNING,
    compute_curve_speed_mps,
    min_radius_for_speed,
)
from .terrain import CountryTerrain, DEFAULT_TERRAIN
from .geometry import (
    Point2D,
    Point3D,
    Vec2D,
    compute_min_radius,
    compute_polyline_lengths,
    sample_along_polyline,
    slice_polyline,
    offset_polyline,
    generate_tangent_spline,
    generate_quintic_turnout_offset,
    solve_vertical_profile,
    seg_intersect_2d,
    segment_intersection_min_dz,
    shared_edge_interior_min_dz,
)
from .national_map import (
    StationSpec,
    WyeLegSpec,
    JunctionSpec,
    IntermediateStopSpec,
    CorridorSpec,
    NationalMacroPlan,
    get_port_pose,
    build_national_macro_plan,
    audit_macro_plan,
)
from .micro_builder import MicroNetworkBuilder, build_full_micro_network
from .slicing import slice_network_by_regions, generate_preset_splits
from .perturbations import (
    PerturbationConfig,
    PerturbationReport,
    apply_procedural_perturbations,
)

__all__ = [
    "TrackProfile",
    "TurnoutSpec",
    "TRACK_PROFILES",
    "TURNOUT_SPECS",
    "REGIONS",
    "TRAIN_VAL_TEST_PRESETS",
    "RIGHT_HAND_RUNNING",
    "compute_curve_speed_mps",
    "min_radius_for_speed",
    "CountryTerrain",
    "DEFAULT_TERRAIN",
    "Point2D",
    "Point3D",
    "Vec2D",
    "compute_min_radius",
    "compute_polyline_lengths",
    "sample_along_polyline",
    "slice_polyline",
    "offset_polyline",
    "generate_tangent_spline",
    "generate_quintic_turnout_offset",
    "solve_vertical_profile",
    "seg_intersect_2d",
    "segment_intersection_min_dz",
    "shared_edge_interior_min_dz",
    "StationSpec",
    "WyeLegSpec",
    "JunctionSpec",
    "IntermediateStopSpec",
    "CorridorSpec",
    "NationalMacroPlan",
    "get_port_pose",
    "build_national_macro_plan",
    "audit_macro_plan",
    "MicroNetworkBuilder",
    "build_full_micro_network",
    "slice_network_by_regions",
    "generate_preset_splits",
    "PerturbationConfig",
    "PerturbationReport",
    "apply_procedural_perturbations",
]
