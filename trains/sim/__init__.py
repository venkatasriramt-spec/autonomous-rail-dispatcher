"""
trains.sim
Custom-physics railway routing, interlocking, 1D kinematics, and multi-day simulator.
"""

from .interlocking import InterlockingController
from .network_graph import RailGraph, RoutePlan
from .physics import (
    compute_braking_distance_m,
    compute_minimum_runtime_sec,
    compute_net_accel_mps2,
)
from .simulator import RailSimulator, TrainState

__all__ = [
    "RailGraph",
    "RoutePlan",
    "InterlockingController",
    "RailSimulator",
    "TrainState",
    "compute_net_accel_mps2",
    "compute_braking_distance_m",
    "compute_minimum_runtime_sec",
]
