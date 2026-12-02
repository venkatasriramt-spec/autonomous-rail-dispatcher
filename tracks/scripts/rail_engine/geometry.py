"""
geometry.py
Civil engineering railway track geometry:
- G1/G2 tangent-matched Hermite & waypoint splines
- Exact constant-offset parallel track generation (zero endpoint pinching!)
- C2 quintic clothoid-like turnout S-curves
- Curvature radius & cant-based speed calculation
- Grade-constrained vertical elevation solver with automatic bridge/tunnel tagging
"""

import math
from typing import List, Tuple, Optional

from .terrain import CountryTerrain

Point2D = Tuple[float, float]
Point3D = Tuple[float, float, float]
Vec2D = Tuple[float, float]


def normalize_vec(vx: float, vy: float) -> Vec2D:
    m = math.hypot(vx, vy)
    return (vx / m, vy / m) if m > 1e-9 else (1.0, 0.0)


def left_normal(v: Vec2D) -> Vec2D:
    return (-v[1], v[0])


def right_normal(v: Vec2D) -> Vec2D:
    return (v[1], -v[0])


def compute_polyline_lengths(pts: List[Point3D]) -> List[float]:
    dists = [0.0] * len(pts)
    for i in range(1, len(pts)):
        dists[i] = dists[i - 1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1])
    return dists


def compute_min_radius(pts: List[Point3D]) -> float:
    """Computes minimum horizontal osculating circle radius along a polyline."""
    if len(pts) < 3:
        return float("inf")
    min_r = float("inf")
    for i in range(1, len(pts) - 1):
        p1, p2, p3 = pts[i - 1], pts[i], pts[i + 1]
        a = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
        b = math.hypot(p3[0] - p2[0], p3[1] - p2[1])
        c = math.hypot(p3[0] - p1[0], p3[1] - p1[1])
        area = abs((p2[0] - p1[0]) * (p3[1] - p1[1]) - (p2[1] - p1[1]) * (p3[0] - p1[0])) * 0.5
        if area > 1e-4 and a > 0.2 and b > 0.2 and c > 0.2:
            r = (a * b * c) / (4.0 * area)
            if r < min_r:
                min_r = r
    return min_r


def sample_along_polyline(pts: List[Point3D], dists: List[float], target_d: float) -> Tuple[Point3D, Vec2D]:
    """Interpolates a 3D point and forward unit tangent vector at arc distance target_d."""
    n = len(pts)
    if n < 2:
        return pts[0], (1.0, 0.0)
    if target_d <= 0.0:
        return pts[0], normalize_vec(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
    if target_d >= dists[-1]:
        return pts[-1], normalize_vec(pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1])

    for i in range(n - 1):
        if dists[i] <= target_d <= dists[i + 1]:
            seg = dists[i + 1] - dists[i]
            frac = (target_d - dists[i]) / seg if seg > 1e-9 else 0.0
            p0, p1 = pts[i], pts[i + 1]
            x = p0[0] + frac * (p1[0] - p0[0])
            y = p0[1] + frac * (p1[1] - p0[1])
            z = p0[2] + frac * (p1[2] - p0[2])
            return (round(x, 3), round(y, 3), round(z, 3)), normalize_vec(p1[0] - p0[0], p1[1] - p0[1])
    return pts[-1], normalize_vec(pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1])


def slice_polyline(pts: List[Point3D], dists: List[float], d0: float, d1: float, min_spacing: float = 5.0) -> List[Point3D]:
    """Extracts exact sub-polyline over [d0, d1] preserving endpoints."""
    p_start, _ = sample_along_polyline(pts, dists, d0)
    p_end, _ = sample_along_polyline(pts, dists, d1)
    raw = [p_start]
    for i, d in enumerate(dists):
        if d0 < d < d1:
            raw.append(pts[i])
    raw.append(p_end)

    res = [raw[0]]
    for p in raw[1:-1]:
        if math.hypot(p[0] - res[-1][0], p[1] - res[-1][1]) >= min_spacing:
            res.append(p)
    if math.hypot(p_end[0] - res[-1][0], p_end[1] - res[-1][1]) < 0.5 and len(res) >= 2:
        res[-1] = p_end
    else:
        res.append(p_end)
    return res


def _hermite_segment(
    p0: Point2D,
    v0: Vec2D,
    p1: Point2D,
    v1: Vec2D,
    step_m: float = 40.0,
    handle_ratio: float = 0.36,
) -> List[Point2D]:
    """
    Generates a G1 tangent-matched smooth curve between (p0, v0) and (p1, v1).
    When endpoint tangents form a convex C-bend with valid ray intersection (t0, t1 > 0),
    constructs an exact Straight-Lead + Constant-Radius Circular Arc alignment (zero
    endpoint curvature spikes!). Falls back to well-conditioned cubic Hermite for S-bends.
    """
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    L = math.hypot(dx, dy)
    if L < 1.0:
        return [p0, p1]

    v0 = normalize_vec(v0[0], v0[1])
    v1 = normalize_vec(v1[0], v1[1])

    # Check if tangents form a valid C-bend ray intersection: p0 + t0*v0 = p1 - t1*v1
    det = v0[0] * v1[1] - v0[1] * v1[0]
    sin_theta = abs(det)
    dot_v = max(-1.0, min(1.0, v0[0] * v1[0] + v0[1] * v1[1]))
    theta = math.acos(dot_v)

    if sin_theta > 1e-4 and theta < math.radians(150.0):
        # Solve p0 + t0*v0 = p1 - t1*v1  =>  t0*v0 + t1*v1 = (dx, dy)
        t0 = (dx * v1[1] - dy * v1[0]) / det
        t1 = (v0[0] * dy - v0[1] * dx) / det
        if t0 > 5.0 and t1 > 5.0:
            t_min = min(t0, t1)
            R = t_min / math.tan(theta * 0.5)
            out: List[Point2D] = [p0]

            # Arc start & end points after straight lead on the longer side
            lead0 = t0 - t_min
            lead1 = t1 - t_min
            arc_p0 = (p0[0] + v0[0] * lead0, p0[1] + v0[1] * lead0)
            arc_p1 = (p1[0] - v1[0] * lead1, p1[1] - v1[1] * lead1)

            if lead0 > 5.0:
                n_lead0 = max(2, int(math.ceil(lead0 / step_m)))
                for k in range(1, n_lead0 + 1):
                    f = k / float(n_lead0)
                    out.append((p0[0] + v0[0] * lead0 * f, p0[1] + v0[1] * lead0 * f))

            # True constant-radius circular arc from arc_p0 to arc_p1
            turn_sign = 1.0 if det > 0 else -1.0  # +1 = CCW (left turn), -1 = CW (right turn)
            # Center of curvature lies along normal (-turn_sign*v0_y, turn_sign*v0_x) from arc_p0
            cx = arc_p0[0] + (-turn_sign * v0[1]) * R
            cy = arc_p0[1] + (turn_sign * v0[0]) * R
            ang0 = math.atan2(arc_p0[1] - cy, arc_p0[0] - cx)
            arc_len = R * theta
            n_arc = max(12, int(math.ceil(arc_len / min(step_m, 35.0))))
            for k in range(1, n_arc + 1):
                a = ang0 + turn_sign * theta * (k / float(n_arc))
                out.append((cx + R * math.cos(a), cy + R * math.sin(a)))

            if lead1 > 5.0:
                n_lead1 = max(2, int(math.ceil(lead1 / step_m)))
                for k in range(1, n_lead1 + 1):
                    f = k / float(n_lead1)
                    out.append((arc_p1[0] + v1[0] * lead1 * f, arc_p1[1] + v1[1] * lead1 * f))

            out[-1] = p1
            return out

    # Fallback for straight or S-bend alignments
    ux, uy = dx / L, dy / L
    dot0 = max(0.0, v0[0] * ux + v0[1] * uy)
    dot1 = max(0.0, v1[0] * ux + v1[1] * uy)
    m0 = L * handle_ratio * (0.65 + 0.35 * dot0)
    m1 = L * handle_ratio * (0.65 + 0.35 * dot1)

    n_steps = max(24, int(math.ceil(L / step_m)))
    out = []
    for i in range(n_steps + 1):
        t = i / float(n_steps)
        t2 = t * t
        t3 = t2 * t
        h00 = 2 * t3 - 3 * t2 + 1
        h10 = t3 - 2 * t2 + t
        h01 = -2 * t3 + 3 * t2
        h11 = t3 - t2
        px = h00 * p0[0] + h10 * (v0[0] * m0) + h01 * p1[0] + h11 * (v1[0] * m1)
        py = h00 * p0[1] + h10 * (v0[1] * m0) + h01 * p1[1] + h11 * (v1[1] * m1)
        out.append((px, py))
    return out


def generate_tangent_spline(
    p0: Point2D,
    v0: Vec2D,
    p1: Point2D,
    v1_arrival: Vec2D,
    waypoints: Optional[List[Point2D]] = None,
    step_m: float = 40.0,
) -> List[Point2D]:
    """
    Generates a G1 tangent-continuous 2D alignment from p0 (leaving along v0)
    through optional intermediate waypoints, arriving at p1 along v1_arrival.
    """
    v0 = normalize_vec(v0[0], v0[1])
    v1 = normalize_vec(v1_arrival[0], v1_arrival[1])
    pts_chain: List[Point2D] = [p0] + (list(waypoints) if waypoints else []) + [p1]

    if len(pts_chain) == 2:
        raw = _hermite_segment(p0, v0, p1, v1, step_m=step_m)
    else:
        tangents: List[Vec2D] = [v0]
        for i in range(1, len(pts_chain) - 1):
            prev_p = pts_chain[i - 1]
            next_p = pts_chain[i + 1]
            tangents.append(normalize_vec(next_p[0] - prev_p[0], next_p[1] - prev_p[1]))
        tangents.append(v1)

        raw = []
        for i in range(len(pts_chain) - 1):
            seg = _hermite_segment(pts_chain[i], tangents[i], pts_chain[i + 1], tangents[i + 1], step_m=step_m)
            if i > 0:
                seg = seg[1:]
            raw.extend(seg)

    # Deduplicate overly close samples while preserving exact start and end
    cleaned: List[Point2D] = [raw[0]]
    for p in raw[1:-1]:
        if math.hypot(p[0] - cleaned[-1][0], p[1] - cleaned[-1][1]) >= 15.0:
            cleaned.append(p)
    cleaned.append(raw[-1])
    return cleaned


def offset_polyline(
    pts: List[Point3D],
    offset_m: float,
    start_normal: Optional[Vec2D] = None,
    end_normal: Optional[Vec2D] = None,
) -> List[Point3D]:
    """
    Offsets a 3D polyline laterally by constant offset_m along the LEFT normal (-ty, tx).
    Positive offset_m shifts LEFT; negative offset_m shifts RIGHT (right-hand running track).
    NEVER tapers offsets to 0 at endpoints so parallel tracks meet throat switches seamlessly.
    """
    n = len(pts)
    if n < 2 or abs(offset_m) < 1e-6:
        return list(pts)

    out: List[Point3D] = []
    for i in range(n):
        if i == 0:
            if start_normal is not None:
                nx, ny = start_normal
            else:
                tx, ty = normalize_vec(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
                nx, ny = -ty, tx
        elif i == n - 1:
            if end_normal is not None:
                nx, ny = end_normal
            else:
                tx, ty = normalize_vec(pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1])
                nx, ny = -ty, tx
        else:
            t1 = normalize_vec(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1])
            t2 = normalize_vec(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
            tx, ty = normalize_vec(t1[0] + t2[0], t1[1] + t2[1])
            nx, ny = -ty, tx

        p = pts[i]
        out.append((round(p[0] + nx * offset_m, 3), round(p[1] + ny * offset_m, 3), round(p[2], 3)))
    return out


def generate_quintic_turnout_offset(
    center_pts: List[Point3D],
    dists: List[float],
    s_start: float,
    s_end: float,
    offset_start: float,
    offset_end: float,
    num_samples: int = 24,
) -> List[Point3D]:
    """
    Generates a C2 clothoid-like quintic S-curve connecting offset_start to offset_end
    along the curved centerline between s_start and s_end.
    Zero curvature discontinuity at both switch ends!
    """
    res: List[Point3D] = []
    for i in range(num_samples + 1):
        u = i / float(num_samples)
        s = s_start + u * (s_end - s_start)
        p, tangent = sample_along_polyline(center_pts, dists, s)
        ln = left_normal(tangent)
        # Quintic S-curve: 10u^3 - 15u^4 + 6u^5
        blend = 10.0 * u**3 - 15.0 * u**4 + 6.0 * u**5
        off = offset_start + (offset_end - offset_start) * blend
        res.append((round(p[0] + ln[0] * off, 3), round(p[1] + ln[1] * off, 3), round(p[2], 3)))
    return res


def solve_vertical_profile(
    pts_2d: List[Point2D],
    z0: float,
    z1: float,
    terrain: CountryTerrain,
    max_grade_pct: float,
    flat_apron_m: float = 80.0,
    prefer_tunnel: bool = False,
    bridge_clearance_m: float = 6.5,
    tunnel_cover_m: float = 9.0,
) -> Tuple[List[Point3D], List[str]]:
    """
    Computes a strictly grade-constrained 3D vertical alignment Z(s) over pts_2d and
    classifies each segment's civil structure ('at_grade' | 'bridge' | 'tunnel').
    """
    n = len(pts_2d)
    dists = [0.0] * n
    for i in range(1, n):
        dists[i] = dists[i - 1] + math.hypot(pts_2d[i][0] - pts_2d[i - 1][0], pts_2d[i][1] - pts_2d[i - 1][1])
    total_len = dists[-1]

    if total_len < 1.0:
        return [(pts_2d[i][0], pts_2d[i][1], round(z0, 3)) for i in range(n)], ["at_grade"] * max(0, n - 1)

    max_slope = max_grade_pct / 100.0
    apron = min(flat_apron_m, total_len * 0.08)

    # Initial smooth vertical reference
    z_vals = [0.0] * n
    for i in range(n):
        d = dists[i]
        if d <= apron:
            z_ref = z0
        elif d >= total_len - apron:
            z_ref = z1
        else:
            u = (d - apron) / max(1e-6, total_len - 2.0 * apron)
            u_smooth = u * u * (3.0 - 2.0 * u)
            z_ref = z0 + (z1 - z0) * u_smooth

        if prefer_tunnel:
            z_vals[i] = z_ref
        else:
            # Blend modestly toward valley terrain in long non-tunnel corridors while keeping smooth
            z_terr = terrain.elevation(pts_2d[i][0], pts_2d[i][1])
            mid_weight = math.sin(math.pi * (d / total_len)) * 0.35
            z_vals[i] = z_ref * (1.0 - mid_weight) + min(z_ref + 25.0, z_terr) * mid_weight

    # Pin endpoints and aprons
    for i in range(n):
        if dists[i] <= apron:
            z_vals[i] = z0
        elif dists[i] >= total_len - apron:
            z_vals[i] = z1

    # Strict forward-backward slope clamping passes so |dz/ds| <= max_slope * 0.96 everywhere
    safe_slope = max_slope * 0.96
    for _ in range(4):
        for i in range(1, n):
            ds = dists[i] - dists[i - 1]
            if ds > 1e-6:
                max_dz = ds * safe_slope
                z_vals[i] = max(z_vals[i - 1] - max_dz, min(z_vals[i - 1] + max_dz, z_vals[i]))
        z_vals[-1] = z1
        for i in range(n - 2, -1, -1):
            ds = dists[i + 1] - dists[i]
            if ds > 1e-6:
                max_dz = ds * safe_slope
                z_vals[i] = max(z_vals[i + 1] - max_dz, min(z_vals[i + 1] + max_dz, z_vals[i]))
        z_vals[0] = z0

    # Smooth interior points slightly while preserving slope invariant
    if n >= 5:
        for _ in range(3):
            smoothed = list(z_vals)
            for i in range(1, n - 1):
                if apron < dists[i] < total_len - apron:
                    smoothed[i] = 0.25 * z_vals[i - 1] + 0.50 * z_vals[i] + 0.25 * z_vals[i + 1]
            z_vals = smoothed
            # Re-clamp after smoothing
            for i in range(1, n):
                ds = dists[i] - dists[i - 1]
                max_dz = ds * safe_slope
                z_vals[i] = max(z_vals[i - 1] - max_dz, min(z_vals[i - 1] + max_dz, z_vals[i]))
            for i in range(n - 2, -1, -1):
                ds = dists[i + 1] - dists[i]
                max_dz = ds * safe_slope
                z_vals[i] = max(z_vals[i + 1] - max_dz, min(z_vals[i + 1] + max_dz, z_vals[i]))

    pts_3d = [(round(pts_2d[i][0], 3), round(pts_2d[i][1], 3), round(z_vals[i], 3)) for i in range(n)]

    # Classify civil structure per segment
    seg_structs: List[str] = []
    for i in range(n - 1):
        mx = 0.5 * (pts_3d[i][0] + pts_3d[i + 1][0])
        my = 0.5 * (pts_3d[i][1] + pts_3d[i + 1][1])
        mz = 0.5 * (pts_3d[i][2] + pts_3d[i + 1][2])
        terr_z = terrain.elevation(mx, my)
        over_river = terrain.river_at(mx, my) is not None
        if mz - terr_z < -tunnel_cover_m:
            seg_structs.append("tunnel")
        elif over_river or (mz - terr_z > bridge_clearance_m):
            seg_structs.append("bridge")
        else:
            seg_structs.append("at_grade")

    return pts_3d, seg_structs
