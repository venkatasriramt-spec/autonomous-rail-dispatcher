"""
trains/sim/physics.py
1D longitudinal railway train physics:
- Power- and tractive-effort-limited acceleration
- Davis rolling + aerodynamic resistance
- Grade gravity force (+grade_pct = uphill)
- Neutral-section coasting for electric traction
- Safe braking distance & forward-backward minimum runtime integration
"""

import math
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

GRAVITY_MPS2 = 9.80665


def compute_net_accel_mps2(
    consist: Dict[str, Any],
    speed_mps: float,
    grade_pct: float = 0.0,
    neutral_section: bool = False,
) -> float:
    """Computes net longitudinal acceleration (m/s^2) at full tractive effort."""
    mass_kg = max(1000.0, float(consist["gross_weight_tons"]) * 1000.0)
    is_electric = bool(consist.get("is_electric", True))

    if is_electric and neutral_section:
        # At line speed (>= 3 m/s), pantograph coasts dead across phase breaks.
        # Below 3 m/s, auxiliary/battery recovery creep allows clearing a phase break after a signal stop.
        if speed_mps < 3.0:
            f_trac_n = 0.65 * float(consist.get("max_tractive_effort_kn", 250.0)) * 1000.0
        else:
            f_trac_n = 0.0
    else:
        f_max_n = float(consist.get("max_tractive_effort_kn", 250.0)) * 1000.0
        p_max_w = float(consist.get("max_power_kw", 4000.0)) * 1000.0
        f_power_n = p_max_w / max(1.0, speed_mps)
        f_trac_n = min(f_max_n, f_power_n)

    a_kn = float(consist.get("davis_a_kn", 5.0))
    b_kn = float(consist.get("davis_b_kn_per_mps", 0.15))
    c_kn = float(consist.get("davis_c_kn_per_mps2", 0.006))
    f_davis_n = (a_kn + b_kn * speed_mps + c_kn * speed_mps * speed_mps) * 1000.0

    # Positive grade_pct means climbing uphill, opposing forward motion
    f_grade_n = mass_kg * GRAVITY_MPS2 * (float(grade_pct) / 100.0)
    return (f_trac_n - f_davis_n - f_grade_n) / mass_kg


def compute_braking_distance_m(
    consist: Dict[str, Any],
    speed_mps: float,
    grade_pct: float = 0.0,
    safety_factor: float = 1.15,
) -> float:
    """Computes safe service braking distance (m) accounting for grade."""
    if speed_mps <= 0.0:
        return 0.0
    base_decel = float(consist.get("service_decel_mps2", 0.9))
    # Uphill assists braking; downhill reduces effective deceleration
    grade_assist = GRAVITY_MPS2 * (float(grade_pct) / 100.0)
    eff_decel = max(0.15, base_decel + grade_assist)
    return ((speed_mps * speed_mps) / (2.0 * eff_decel)) * safety_factor


def compute_minimum_runtime_sec(
    edges: Sequence[Dict[str, Any]],
    consist: Dict[str, Any],
    transition_speeds: Optional[Sequence[float]] = None,
    stop_edge_indices: Optional[Set[int]] = None,
    dwell_by_index: Optional[Dict[int, float]] = None,
) -> float:
    """
    Integrates a physically feasible forward-backward speed profile over `edges`
    and returns minimum runtime in seconds (including any scheduled dwells).
    """
    n = len(edges)
    if n == 0:
        return 0.0

    stops = stop_edge_indices or set()
    dwells = dwell_by_index or {}
    c_vmax = float(consist["max_speed_mps"])
    base_decel = float(consist.get("service_decel_mps2", 0.9))

    edge_caps = [min(c_vmax, max(0.5, float(e["max_speed_mps"]))) for e in edges]

    # Node boundary speed limits at transitions i -> i+1
    # v_node[0] = 0 (starts from rest), v_node[n] = 0 (stops at destination)
    v_node = [0.0] * (n + 1)
    for i in range(n - 1):
        if i in stops:
            v_node[i + 1] = 0.0
            continue
        cap = min(edge_caps[i], edge_caps[i + 1])
        if transition_speeds is not None and i < len(transition_speeds):
            tr_v = float(transition_speeds[i])
            cap = min(cap, tr_v)
        v_node[i + 1] = max(0.0, cap)

    # Forward acceleration pass
    for i in range(n):
        e = edges[i]
        L = max(1.0, float(e["length_m"]))
        grade = float(e.get("grade_pct", 0.0))
        neutral = bool(e.get("neutral_section", False))
        v_start = min(v_node[i], edge_caps[i])
        v_mid = min(edge_caps[i], 0.5 * (v_start + edge_caps[i]))
        a = max(0.05, compute_net_accel_mps2(consist, v_mid, grade, neutral))
        v_reach = math.sqrt(max(0.0, v_start * v_start + 2.0 * a * L))
        v_node[i + 1] = min(v_node[i + 1], edge_caps[i], v_reach)

    # Backward braking pass
    for i in range(n - 1, -1, -1):
        e = edges[i]
        L = max(1.0, float(e["length_m"]))
        grade = float(e.get("grade_pct", 0.0))
        eff_decel = max(0.15, base_decel + GRAVITY_MPS2 * (grade / 100.0))
        v_end = min(v_node[i + 1], edge_caps[i])
        v_entry_max = math.sqrt(max(0.0, v_end * v_end + 2.0 * eff_decel * L))
        v_node[i] = min(v_node[i], edge_caps[i], v_entry_max)

    # Integrate segment times + dwells
    total_sec = 0.0
    for i in range(n):
        e = edges[i]
        L = max(1.0, float(e["length_m"]))
        v0 = v_node[i]
        v1 = v_node[i + 1]
        vmax = edge_caps[i]
        grade = float(e.get("grade_pct", 0.0))
        neutral = bool(e.get("neutral_section", False))
        a = max(0.05, compute_net_accel_mps2(consist, 0.5 * (v0 + vmax), grade, neutral))
        d = max(0.15, base_decel + GRAVITY_MPS2 * (grade / 100.0))

        # Check if train hits vmax plateau inside edge i; otherwise compute exact triangular v_peak
        d_acc = max(0.0, (vmax * vmax - v0 * v0) / (2.0 * a))
        d_dec = max(0.0, (vmax * vmax - v1 * v1) / (2.0 * d))
        if d_acc + d_dec <= L and vmax > 0.5:
            t_acc = (vmax - v0) / a if vmax > v0 else 0.0
            t_dec = (vmax - v1) / d if vmax > v1 else 0.0
            t_cruise = (L - d_acc - d_dec) / vmax
            total_sec += t_acc + t_cruise + t_dec
        else:
            v_peak = math.sqrt(max(0.0, (2.0 * a * d * L + d * v0 * v0 + a * v1 * v1) / (a + d)))
            v_peak = min(vmax, max(v0, v1, v_peak))
            t_acc = max(0.0, (v_peak - v0) / a)
            t_dec = max(0.0, (v_peak - v1) / d)
            total_sec += t_acc + t_dec

        if i in dwells:
            total_sec += float(dwells[i])

    return round(total_sec, 2)
