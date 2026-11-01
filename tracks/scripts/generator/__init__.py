"""
Procedural Railway World Generation Engine (`generator`)
=========================================================
A modular, domain-driven civil engineering and network generation package
designed for country-scale microscopic railway infrastructure in SUMO.
"""

from .config import GeneratorConfig, TRACK_PROFILES
from .geography import generate_procedural_geography, Settlement
from .topology import generate_railway_topology, RailwayCorridor
from .track_geometry import (
    generate_natural_rail_spline,
    smooth_offset_shape,
    compute_graduated_block_splits,
    compute_min_radius
)
from .stations import Station, build_procedural_station
from .junctions import (
    build_universal_crossover,
    build_alpine_passing_loop,
    build_terminal_pockets
)
from .sumo_exporter import export_sumo_network

__all__ = [
    "GeneratorConfig",
    "TRACK_PROFILES",
    "generate_procedural_geography",
    "Settlement",
    "generate_railway_topology",
    "RailwayCorridor",
    "generate_natural_rail_spline",
    "smooth_offset_shape",
    "compute_graduated_block_splits",
    "compute_min_radius",
    "Station",
    "build_procedural_station",
    "build_universal_crossover",
    "build_alpine_passing_loop",
    "build_terminal_pockets",
    "export_sumo_network"
]

