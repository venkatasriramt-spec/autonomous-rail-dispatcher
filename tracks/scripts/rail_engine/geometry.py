"""
geometry.py
Civil engineering railway track geometry:
- G1/G2 tangent-matched Hermite & waypoint splines
- Exact constant-offset parallel track generation (zero endpoint pinching!)
- C2 quintic clothoid-like turnout S-curves
- Curvature radius & cant-based speed calculation
- Grade-constrained vertical elevation solver with automatic bridge/tunnel tagging
"""

import bisect
import math
from typing import List, Tuple, Optional, Set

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


def _interp_segment_point(p0: Point3D, p1: Point3D, d0: float, d1: float, target_d: float) -> Point3D:
    seg = d1 - d0
    frac = (target_d - d0) / seg if seg > 1e-9 else 0.0
    x = p0[0] + frac * (p1[0] - p0[0])
    y = p0[1] + frac * (p1[1] - p0[1])
    z = p0[2] + frac * (p1[2] - p0[2])
    return (round(x, 3), round(y, 3), round(z, 3))


def sample_along_polyline(pts: List[Point3D], dists: List[float], target_d: float) -> Tuple[Point3D, Vec2D]:
    """Interpolates a 3D point and forward unit tangent vector at arc distance target_d."""
    n = len(pts)
    if n < 2:
        return pts[0], (1.0, 0.0)
    if target_d <= 0.0:
        return pts[0], normalize_vec(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
    if target_d >= dists[-1]:
        return pts[-1], normalize_vec(pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1])

    i = max(0, min(n - 2, bisect.bisect_left(dists, target_d) - 1))
    p0, p1 = pts[i], pts[i + 1]
    return _interp_segment_point(p0, p1, dists[i], dists[i + 1], target_d), normalize_vec(p1[0] - p0[0], p1[1] - p0[1])


def _point_to_seg_deviation(q: Point3D, a: Point3D, b: Point3D) -> float:
    abx = b[0] - a[0]
    aby = b[1] - a[1]
    abz = b[2] - a[2]
    ab2 = abx * abx + aby * aby
    if ab2 <= 1e-12:
        return max(math.hypot(q[0] - a[0], q[1] - a[1]), abs(q[2] - a[2]))
    t = ((q[0] - a[0]) * abx + (q[1] - a[1]) * aby) / ab2
    if t < -1e-6 or t > 1.0 + 1e-6:
        return float("inf")
    tc = max(0.0, min(1.0, t))
    px = a[0] + tc * abx
    py = a[1] + tc * aby
    pz = a[2] + tc * abz
    return max(math.hypot(q[0] - px, q[1] - py), abs(q[2] - pz))


def _is_nearly_collinear(a: Point3D, p: Point3D, b: Point3D, min_cos: float = 0.99985) -> bool:
    v1x, v1y = p[0] - a[0], p[1] - a[1]
    v2x, v2y = b[0] - p[0], b[1] - p[1]
    m1 = math.hypot(v1x, v1y)
    m2 = math.hypot(v2x, v2y)
    if m1 <= 0.25 or m2 <= 0.25:
        return True
    return ((v1x * v2x + v1y * v2y) / (m1 * m2)) >= min_cos


def clean_sliced_polyline(raw: List[Point3D], min_spacing: float = 5.0, geom_tol: float = 0.02) -> List[Point3D]:
    """Filters close redundant interior vertices while preserving corners and endpoints."""
    if len(raw) <= 2:
        return list(raw)

    res: List[Point3D] = [raw[0]]
    prev_skipped: List[Point3D] = []
    skipped: List[Point3D] = []
    for idx in range(1, len(raw) - 1):
        p = raw[idx]
        nxt = raw[idx + 1]
        d_prev = math.hypot(p[0] - res[-1][0], p[1] - res[-1][1])
        if d_prev <= 1e-3 and abs(p[2] - res[-1][2]) <= 1e-3:
            skipped.append(p)
            continue
        if (
            d_prev < min_spacing
            and _is_nearly_collinear(res[-1], p, nxt)
            and all(_point_to_seg_deviation(q, res[-1], nxt) <= geom_tol for q in skipped)
            and _point_to_seg_deviation(p, res[-1], nxt) <= geom_tol
        ):
            skipped.append(p)
        else:
            res.append(p)
            prev_skipped = list(skipped)
            skipped.clear()

    p_end = raw[-1]
    d_end = math.hypot(p_end[0] - res[-1][0], p_end[1] - res[-1][1])
    end_omitted_ok = (
        all(_point_to_seg_deviation(q, res[-2], p_end) <= geom_tol for q in prev_skipped + skipped)
        if len(res) >= 2
        else False
    )
    if len(res) >= 2 and d_end <= 1e-3 and abs(p_end[2] - res[-1][2]) <= 1e-3 and end_omitted_ok:
        res[-1] = p_end
    elif (
        len(res) >= 2
        and d_end < min_spacing
        and _is_nearly_collinear(res[-2], res[-1], p_end)
        and end_omitted_ok
        and _point_to_seg_deviation(res[-1], res[-2], p_end) <= geom_tol
    ):
        res[-1] = p_end
    else:
        res.append(p_end)
    return res


def slice_polyline(
    pts: List[Point3D],
    dists: List[float],
    d0: float,
    d1: float,
    min_spacing: float = 5.0,
    geom_tol: float = 0.02,
) -> List[Point3D]:
    """Extracts exact sub-polyline over [d0, d1] preserving endpoints and direction-changing vertices."""
    p_start, _ = sample_along_polyline(pts, dists, d0)
    p_end, _ = sample_along_polyline(pts, dists, d1)
    if d1 <= d0 or len(pts) < 2:
        return [p_start, p_end]

    i0 = bisect.bisect_right(dists, d0)
    i1 = bisect.bisect_left(dists, d1)
    raw = [p_start]
    if i0 < i1:
        raw.extend(pts[i0:i1])
    raw.append(p_end)
    return clean_sliced_polyline(raw, min_spacing=min_spacing, geom_tol=geom_tol)


def _hermite_segment(
    p0: Point2D,
    v0: Vec2D,
    p1: Point2D,
    v1: Vec2D,
    step_m: float = 40.0,
    handle_ratio: float = 0.36,
    pinned_indices: Optional[Set[int]] = None,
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
                if pinned_indices is not None:
                    pinned_indices.add(len(out) - 1)
            elif lead0 >= 1.0:
                out.append(arc_p0)
                if pinned_indices is not None:
                    pinned_indices.add(len(out) - 1)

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
                if pinned_indices is not None:
                    pinned_indices.add(len(out) - 1)
                n_lead1 = max(2, int(math.ceil(lead1 / step_m)))
                for k in range(1, n_lead1 + 1):
                    f = k / float(n_lead1)
                    out.append((arc_p1[0] + v1[0] * lead1 * f, arc_p1[1] + v1[1] * lead1 * f))
                out[-1] = p1
            elif lead1 >= 1.0:
                if pinned_indices is not None:
                    pinned_indices.add(len(out) - 1)
                out.append(p1)
            else:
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


def _dedupe_segment_interior(
    seg: List[Point2D],
    min_dist: float = 15.0,
    pinned_indices: Optional[Set[int]] = None,
) -> List[Point2D]:
    if len(seg) <= 2:
        return list(seg)
    pinned = pinned_indices or set()
    out: List[Point2D] = [seg[0]]
    for idx in range(1, len(seg) - 1):
        p = seg[idx]
        d = math.hypot(p[0] - out[-1][0], p[1] - out[-1][1])
        if (idx in pinned and d >= 1.0) or d >= min_dist:
            out.append(p)
    while len(out) >= 2 and math.hypot(seg[-1][0] - out[-1][0], seg[-1][1] - out[-1][1]) < 1.0:
        out.pop()
    out.append(seg[-1])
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
        pins: Set[int] = set()
        raw = _hermite_segment(p0, v0, p1, v1, step_m=step_m, pinned_indices=pins)
        return _dedupe_segment_interior(raw, pinned_indices=pins)

    tangents: List[Vec2D] = [v0]
    for i in range(1, len(pts_chain) - 1):
        prev_p = pts_chain[i - 1]
        next_p = pts_chain[i + 1]
        tangents.append(normalize_vec(next_p[0] - prev_p[0], next_p[1] - prev_p[1]))
    tangents.append(v1)

    cleaned: List[Point2D] = []
    for i in range(len(pts_chain) - 1):
        pins_seg: Set[int] = set()
        raw_seg = _hermite_segment(
            pts_chain[i], tangents[i], pts_chain[i + 1], tangents[i + 1], step_m=step_m, pinned_indices=pins_seg
        )
        seg = _dedupe_segment_interior(raw_seg, pinned_indices=pins_seg)
        if i > 0:
            seg = seg[1:]
        cleaned.extend(seg)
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
                dx_off, dy_off = start_normal[0] * offset_m, start_normal[1] * offset_m
            else:
                tx, ty = normalize_vec(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
                dx_off, dy_off = -ty * offset_m, tx * offset_m
        elif i == n - 1:
            if end_normal is not None:
                dx_off, dy_off = end_normal[0] * offset_m, end_normal[1] * offset_m
            else:
                tx, ty = normalize_vec(pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1])
                dx_off, dy_off = -ty * offset_m, tx * offset_m
        else:
            d1x, d1y = pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]
            d2x, d2y = pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]
            m1, m2 = math.hypot(d1x, d1y), math.hypot(d2x, d2y)
            if m1 <= 1e-9 and m2 <= 1e-9:
                dx_off, dy_off = 0.0, 0.0
            elif m1 <= 1e-9:
                t2 = (d2x / m2, d2y / m2)
                dx_off, dy_off = -t2[1] * offset_m, t2[0] * offset_m
            elif m2 <= 1e-9:
                t1 = (d1x / m1, d1y / m1)
                dx_off, dy_off = -t1[1] * offset_m, t1[0] * offset_m
            else:
                t1 = (d1x / m1, d1y / m1)
                t2 = (d2x / m2, d2y / m2)
                n1 = (-t1[1], t1[0])
                n2 = (-t2[1], t2[0])
                bx_raw, by_raw = n1[0] + n2[0], n1[1] + n2[1]
                bm = math.hypot(bx_raw, by_raw)
                if bm <= 1e-6:
                    # 180-deg reversal fallback: keep bounded perpendicular offset along incident normal
                    dx_off, dy_off = n1[0] * offset_m, n1[1] * offset_m
                else:
                    bx, by = bx_raw / bm, by_raw / bm
                    cos_half = n1[0] * bx + n1[1] * by
                    # Intersect the two offset lines via miter scale 1/cos(theta/2); clamp tight bends
                    miter_scale = 1.0 / cos_half if cos_half >= 0.5 else 2.0
                    dx_off = bx * offset_m * miter_scale
                    dy_off = by * offset_m * miter_scale

        p = pts[i]
        out.append((round(p[0] + dx_off, 3), round(p[1] + dy_off, 3), round(p[2], 3)))
    return out


def generate_quintic_turnout_offset(
    center_pts: List[Point3D],
    dists: List[float],
    s_start: float,
    s_end: float,
    offset_start: float,
    offset_end: float,
    num_samples: int = 12,
    start_normal: Optional[Vec2D] = None,
    end_normal: Optional[Vec2D] = None,
) -> List[Point3D]:
    """
    Generates a C2 clothoid-like quintic S-curve connecting offset_start to offset_end
    inside the strip between exact offset polylines between s_start and s_end.
    Interpolating between exact start and end track polylines prevents curved chord
    secant grazing near switches while preserving endpoint tangents.
    """
    p_start, _ = sample_along_polyline(center_pts, dists, s_start)
    p_end, _ = sample_along_polyline(center_pts, dists, s_end)

    i0 = bisect.bisect_right(dists, s_start)
    i1 = bisect.bisect_left(dists, s_end)
    sub_pts: List[Point3D] = [p_start]
    for k in range(i0, i1):
        pk = center_pts[k]
        if math.hypot(pk[0] - sub_pts[-1][0], pk[1] - sub_pts[-1][1]) > 1e-3:
            sub_pts.append(pk)
    if len(sub_pts) >= 2 and math.hypot(p_end[0] - sub_pts[-1][0], p_end[1] - sub_pts[-1][1]) <= 1e-3:
        sub_pts[-1] = p_end
    else:
        sub_pts.append(p_end)

    track_start = offset_polyline(sub_pts, offset_start, start_normal=start_normal, end_normal=end_normal)
    track_end = offset_polyline(sub_pts, offset_end, start_normal=start_normal, end_normal=end_normal)
    d_start = compute_polyline_lengths(track_start)
    d_end = compute_polyline_lengths(track_end)
    tot_start = d_start[-1]
    tot_end = d_end[-1]

    res: List[Point3D] = []
    for i in range(num_samples + 1):
        u = i / float(num_samples)
        if i == 0:
            res.append(track_start[0])
            continue
        if i == num_samples:
            res.append(track_end[-1])
            continue
        pa, _ = sample_along_polyline(track_start, d_start, u * tot_start)
        pb, _ = sample_along_polyline(track_end, d_end, u * tot_end)
        # Quintic S-curve: 10u^3 - 15u^4 + 6u^5 (strictly in (0, 1) for 0 < u < 1)
        blend = 10.0 * u**3 - 15.0 * u**4 + 6.0 * u**5
        px = pa[0] + (pb[0] - pa[0]) * blend
        py = pa[1] + (pb[1] - pa[1]) * blend
        pz = pa[2] + (pb[2] - pa[2]) * blend
        res.append((round(px, 3), round(py, 3), round(pz, 3)))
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
    elevated_offset_m: float = 0.0,
    corridor_id: Optional[str] = None,
    span_id: Optional[str] = None,
) -> Tuple[List[Point3D], List[str]]:
    """
    Computes a strictly grade-constrained 3D vertical alignment Z(s) over pts_2d and
    classifies each segment's civil structure ('at_grade' | 'bridge' | 'tunnel').
    """
    span_label = f"corridor={corridor_id or 'unknown'} span={span_id or 'unknown'}"
    n = len(pts_2d)
    dists = [0.0] * n
    for i in range(1, n):
        dists[i] = dists[i - 1] + math.hypot(pts_2d[i][0] - pts_2d[i - 1][0], pts_2d[i][1] - pts_2d[i - 1][1])
    total_len = dists[-1]

    def _validate_returned_profile(pts_3d: List[Point3D]) -> None:
        if abs(pts_3d[0][2] - round(z0, 3)) > 1e-6 or abs(pts_3d[-1][2] - round(z1, 3)) > 1e-6:
            raise ValueError(f"Portal elevation drift on {span_label}")
        for idx_s in range(len(pts_3d) - 1):
            ds = math.hypot(pts_3d[idx_s + 1][0] - pts_3d[idx_s][0], pts_3d[idx_s + 1][1] - pts_3d[idx_s][1])
            dz_s = abs(pts_3d[idx_s + 1][2] - pts_3d[idx_s][2])
            if ds > 1e-6:
                seg_grade = dz_s / ds * 100.0
                if seg_grade > max_grade_pct + 0.05:
                    raise ValueError(
                        f"Returned geometry grade {seg_grade:.3f}% exceeds {max_grade_pct:.2f}% for {span_label}"
                    )
            elif dz_s > 1e-6:
                raise ValueError(
                    f"Infeasible vertical step {dz_s:.3f}m over zero horizontal distance for {span_label}"
                )

    if total_len < 1.0:
        if elevated_offset_m > 1e-3:
            raise ValueError(
                f"Infeasible vertical profile for {span_label}: span length {total_len:.2f}m "
                f"cannot achieve elevated_offset={elevated_offset_m:.2f}m"
            )
        pts_3d = [
            (
                round(pts_2d[i][0], 3),
                round(pts_2d[i][1], 3),
                round(z0 + (z1 - z0) * (dists[i] / total_len if total_len > 1e-6 else 0.0), 3),
            )
            for i in range(n)
        ]
        _validate_returned_profile(pts_3d)
        return pts_3d, ["at_grade"] * max(0, n - 1)

    max_slope = max_grade_pct / 100.0
    safe_slope = max_slope * 0.96
    apron = min(flat_apron_m, total_len * 0.08)

    i_start = max((i for i in range(n) if dists[i] <= apron), default=0)
    i_end = min((i for i in range(n) if dists[i] >= total_len - apron), default=n - 1)
    avail_len = max(0.0, dists[i_end] - dists[i_start])
    if abs(z1 - z0) > avail_len * safe_slope + 1e-6:
        raise ValueError(
            f"Infeasible portal elevation difference for {span_label}: "
            f"|z1-z0|={abs(z1 - z0):.3f}m exceeds max achievable {avail_len * safe_slope:.3f}m "
            f"over {avail_len:.1f}m ramp span (max_grade={max_grade_pct:.2f}%)"
        )

    # Initial smooth vertical reference
    z_vals = [0.0] * n
    z_refs = [0.0] * n
    z_terrs = [0.0] * n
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
        z_refs[i] = z_ref
        z_terr = terrain.elevation(pts_2d[i][0], pts_2d[i][1])
        z_terrs[i] = z_terr

        if prefer_tunnel:
            z_base = z_ref
        else:
            # Blend modestly toward valley terrain in long non-tunnel corridors while keeping smooth
            mid_weight = math.sin(math.pi * (d / total_len)) * 0.35
            z_base = z_ref * (1.0 - mid_weight) + min(z_ref + 25.0, z_terr) * mid_weight

        if elevated_offset_m > 0.0 and i_start < i < i_end:
            target_z = max(z_ref, z_terr) + elevated_offset_m
            ramp_len = max(1e-6, min(0.5 * avail_len, elevated_offset_m / max(safe_slope * 0.9, 1e-6)))
            d_in = min(d - dists[i_start], dists[i_end] - d)
            w_r = 1.0 if d_in >= ramp_len else (d_in / ramp_len) ** 2 * (3.0 - 2.0 * (d_in / ramp_len))
            z_vals[i] = z_base + (target_z - z_base) * w_r
        else:
            z_vals[i] = z_base

    if elevated_offset_m > 0.0:
        reachable = False
        for i in range(i_start + 1, i_end):
            z_cap = min(
                z0 + max(0.0, dists[i] - dists[i_start]) * safe_slope,
                z1 + max(0.0, dists[i_end] - dists[i]) * safe_slope,
            )
            target_z = max(z_refs[i], z_terrs[i]) + elevated_offset_m
            if z_cap >= target_z - 1e-3:
                reachable = True
                break
        if not reachable:
            raise ValueError(
                f"Infeasible elevated_viaduct_offset_m={elevated_offset_m:.2f}m for {span_label}: "
                f"interior elevation target cannot be reached within {max_grade_pct:.2f}% grade limit"
            )

    def _pin_and_clamp(arr: List[float]) -> None:
        for idx in range(0, i_start + 1):
            arr[idx] = z0
        for idx in range(i_end, n):
            arr[idx] = z1
        for idx in range(i_start + 1, i_end):
            ds = dists[idx] - dists[idx - 1]
            if ds > 1e-6:
                max_dz = ds * safe_slope
                arr[idx] = max(arr[idx - 1] - max_dz, min(arr[idx - 1] + max_dz, arr[idx]))
        for idx in range(i_end - 1, i_start, -1):
            ds = dists[idx + 1] - dists[idx]
            if ds > 1e-6:
                max_dz = ds * safe_slope
                arr[idx] = max(arr[idx + 1] - max_dz, min(arr[idx + 1] + max_dz, arr[idx]))

    # Strict forward-backward slope clamping passes so |dz/ds| <= safe_slope everywhere
    for _ in range(4):
        _pin_and_clamp(z_vals)

    # Smooth interior points slightly while keeping both portals/aprons fixed and preserving slope invariant
    z_pre_smooth = list(z_vals)
    if n >= 5:
        for _ in range(3):
            smoothed = list(z_vals)
            for i in range(i_start + 1, i_end):
                smoothed[i] = 0.25 * z_vals[i - 1] + 0.50 * z_vals[i] + 0.25 * z_vals[i + 1]
            z_vals = smoothed
            _pin_and_clamp(z_vals)

    if elevated_offset_m > 0.0:
        # Ensure smoothing or short-span interpolation did not pull a narrow viaduct crest below its reachable target
        reachable_crests: List[Tuple[float, int, float]] = []
        for idx in range(i_start + 1, i_end):
            t_idx = max(z_refs[idx], z_terrs[idx]) + elevated_offset_m
            cap_idx = min(
                z0 + max(0.0, dists[idx] - dists[i_start]) * safe_slope,
                z1 + max(0.0, dists[i_end] - dists[idx]) * safe_slope,
            )
            if cap_idx >= t_idx - 1e-3:
                reachable_crests.append((t_idx, idx, min(t_idx, cap_idx)))
        if reachable_crests:
            target_best = max(item[0] for item in reachable_crests)
            crest_pts = [(idx, reach) for t_idx, idx, reach in reachable_crests if t_idx >= target_best - 1e-3 and z_vals[idx] < reach - 1e-3]
            if crest_pts:
                for idx, reach in crest_pts:
                    z_vals[idx] = reach
                # Expand smooth max-slope shoulders outward from all lowered crest points so _pin_and_clamp preserves them
                for idx in range(i_start + 1, i_end):
                    ds = dists[idx] - dists[idx - 1]
                    if ds > 1e-6:
                        z_vals[idx] = max(z_vals[idx], z_vals[idx - 1] - ds * safe_slope)
                for idx in range(i_end - 1, i_start, -1):
                    ds = dists[idx + 1] - dists[idx]
                    if ds > 1e-6:
                        z_vals[idx] = max(z_vals[idx], z_vals[idx + 1] - ds * safe_slope)
                _pin_and_clamp(z_vals)
                if all(z_vals[idx] < z_pre_smooth[idx] - 1e-3 for t_idx, idx, _ in reachable_crests if t_idx >= target_best - 1e-3):
                    z_vals = z_pre_smooth

    pts_3d = [(round(pts_2d[i][0], 3), round(pts_2d[i][1], 3), round(z_vals[i], 3)) for i in range(n)]

    # Verify grade & portal elevations on returned geometry
    _validate_returned_profile(pts_3d)
    if elevated_offset_m > 0.0:
        max_achieved = max(
            (pts_3d[i][2] - max(z_refs[i], z_terrs[i]) for i in range(i_start + 1, i_end)),
            default=0.0,
        )
        if max_achieved < elevated_offset_m - 0.1:
            raise ValueError(
                f"Returned alignment failed to reach elevated_viaduct_offset_m={elevated_offset_m:.2f}m "
                f"for {span_label} (achieved {max_achieved:.2f}m)"
            )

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


def _cross_2d(p1: Point3D, p2: Point3D, p3: Point3D) -> float:
    return (p2[0] - p1[0]) * (p3[1] - p1[1]) - (p2[1] - p1[1]) * (p3[0] - p1[0])


def _on_segment_2d(p: Point3D, a: Point3D, b: Point3D, eps: float = 1e-9) -> bool:
    return (
        min(a[0], b[0]) - eps <= p[0] <= max(a[0], b[0]) + eps
        and min(a[1], b[1]) - eps <= p[1] <= max(a[1], b[1]) + eps
    )


def seg_intersect_2d(a: Point3D, b: Point3D, c: Point3D, d: Point3D, eps: float = 1e-9) -> bool:
    o1 = _cross_2d(a, b, c)
    o2 = _cross_2d(a, b, d)
    o3 = _cross_2d(c, d, a)
    o4 = _cross_2d(c, d, b)
    if ((o1 > eps and o2 < -eps) or (o1 < -eps and o2 > eps)) and (
        (o3 > eps and o4 < -eps) or (o3 < -eps and o4 > eps)
    ):
        return True
    return (
        (abs(o1) <= eps and _on_segment_2d(c, a, b, eps))
        or (abs(o2) <= eps and _on_segment_2d(d, a, b, eps))
        or (abs(o3) <= eps and _on_segment_2d(a, c, d, eps))
        or (abs(o4) <= eps and _on_segment_2d(b, c, d, eps))
    )


def _interval_z_gap(z1_lo: float, z1_hi: float, z2_lo: float, z2_hi: float) -> float:
    if z1_lo > z1_hi:
        z1_lo, z1_hi = z1_hi, z1_lo
    if z2_lo > z2_hi:
        z2_lo, z2_hi = z2_hi, z2_lo
    if z1_hi < z2_lo:
        return z2_lo - z1_hi
    if z2_hi < z1_lo:
        return z1_lo - z2_hi
    return 0.0


def segment_intersection_min_dz(a: Point3D, b: Point3D, c: Point3D, d: Point3D, eps: float = 1e-9) -> Optional[float]:
    """
    Returns exact minimum interpolated |z1 - z2| if 2D segments a-b and c-d cross,
    touch, or collinearly overlap; otherwise returns None.
    """
    if not seg_intersect_2d(a, b, c, d, eps):
        return None
    ax, ay, az = a
    bx, by, bz = b
    cx, cy, cz = c
    dx, dy, dz_c = d
    denom = (bx - ax) * (dy - cy) - (by - ay) * (dx - cx)
    if abs(denom) > eps:
        t = max(0.0, min(1.0, ((cx - ax) * (dy - cy) - (cy - ay) * (dx - cx)) / denom))
        u = max(0.0, min(1.0, ((cx - ax) * (by - ay) - (cy - ay) * (bx - ax)) / denom))
        z1 = az + t * (bz - az)
        z2 = cz + u * (dz_c - cz)
        return abs(z1 - z2)

    len1_sq = (bx - ax) ** 2 + (by - ay) ** 2
    len2_sq = (dx - cx) ** 2 + (dy - cy) ** 2
    seg1_deg = len1_sq <= eps * eps
    seg2_deg = len2_sq <= eps * eps
    if seg1_deg and seg2_deg:
        return _interval_z_gap(az, bz, cz, dz_c)
    if seg1_deg:
        u = max(0.0, min(1.0, ((ax - cx) * (dx - cx) + (ay - cy) * (dy - cy)) / len2_sq))
        z_cd = cz + u * (dz_c - cz)
        return _interval_z_gap(az, bz, z_cd, z_cd)
    if seg2_deg:
        t = max(0.0, min(1.0, ((cx - ax) * (bx - ax) + (cy - ay) * (by - ay)) / len1_sq))
        z_ab = az + t * (bz - az)
        return _interval_z_gap(z_ab, z_ab, cz, dz_c)

    # Collinear overlap: project onto dominant axis of nondegenerate segments
    use_x = max(abs(bx - ax), abs(dx - cx)) >= max(abs(by - ay), abs(dy - cy))
    p0, p1 = (ax, bx) if use_x else (ay, by)
    q0, q1 = (cx, dx) if use_x else (cy, dy)
    span1 = p1 - p0
    span2 = q1 - q0
    if abs(span1) <= eps or abs(span2) <= eps:
        return _interval_z_gap(az, bz, cz, dz_c)
    t_q0 = (q0 - p0) / span1
    t_q1 = (q1 - p0) / span1
    ta = max(0.0, min(t_q0, t_q1))
    tb = min(1.0, max(t_q0, t_q1))
    if tb + eps < ta:
        return None
    dz_vals = []
    for ts in (ta, tb):
        z1 = az + ts * (bz - az)
        ps = p0 + ts * span1
        us = max(0.0, min(1.0, (ps - q0) / span2))
        z2 = cz + us * (dz_c - cz)
        dz_vals.append(z1 - z2)
    if (dz_vals[0] > 0.0 and dz_vals[1] < 0.0) or (dz_vals[0] < 0.0 and dz_vals[1] > 0.0):
        return 0.0
    return min(abs(dz_vals[0]), abs(dz_vals[1]))


def shared_edge_interior_min_dz(
    pts1: List[Point3D],
    pts2: List[Point3D],
    shared_pts_2d: List[Point2D],
    endpoint_eps: float = 0.5,
    overlap_eps: float = 0.1,
    eps: float = 1e-9,
) -> Optional[float]:
    """
    Returns minimum |z1 - z2| across crossing or overlapping segments of two polylines.
    When `shared_pts_2d` is provided, legal endpoint touches at those shared vertices
    (non-collinear crossings within `endpoint_eps`, or collinear head-to-tail touches
    with overlap length <= `overlap_eps`) are exempted while interior crossings and
    collinear segment overlaps are still reported.
    """
    min_dz = float("inf")
    n1, n2 = len(pts1), len(pts2)
    for a_i in range(n1 - 1):
        a, b = pts1[a_i], pts1[a_i + 1]
        ep1_cands: List[Tuple[Point3D, Point3D]] = []
        if a_i == 0:
            ep1_cands.append((a, b))
        if a_i == n1 - 2:
            ep1_cands.append((b, a))
        for b_i in range(n2 - 1):
            c, d = pts2[b_i], pts2[b_i + 1]
            dz = segment_intersection_min_dz(a, b, c, d, eps=eps)
            if dz is None:
                continue
            if shared_pts_2d:
                denom = (b[0] - a[0]) * (d[1] - c[1]) - (b[1] - a[1]) * (d[0] - c[0])
                ep2_cands: List[Tuple[Point3D, Point3D]] = []
                if b_i == 0:
                    ep2_cands.append((c, d))
                if b_i == n2 - 2:
                    ep2_cands.append((d, c))
                touch_eps = max(eps, 1e-5)
                if abs(denom) > eps:
                    t = max(0.0, min(1.0, ((c[0] - a[0]) * (d[1] - c[1]) - (c[1] - a[1]) * (d[0] - c[0])) / denom))
                    ix = a[0] + t * (b[0] - a[0])
                    iy = a[1] + t * (b[1] - a[1])
                    exempt = False
                    for p1, o1 in ep1_cands:
                        for p2, o2 in ep2_cands:
                            if math.hypot(p1[0] - p2[0], p1[1] - p2[1]) > touch_eps:
                                continue
                            if not any(math.hypot(p1[0] - sx, p1[1] - sy) <= endpoint_eps for sx, sy in shared_pts_2d):
                                continue
                            v1x, v1y = o1[0] - p1[0], o1[1] - p1[1]
                            v2x, v2y = o2[0] - p2[0], o2[1] - p2[1]
                            dot = v1x * v2x + v1y * v2y
                            if (
                                math.hypot(ix - p1[0], iy - p1[1]) <= touch_eps
                                and math.hypot(ix - p2[0], iy - p2[1]) <= touch_eps
                            ) or dot <= 0.0:
                                exempt = True
                                break
                        if exempt:
                            break
                    if exempt:
                        continue
                else:
                    use_x = max(abs(b[0] - a[0]), abs(d[0] - c[0])) >= max(abs(b[1] - a[1]), abs(d[1] - c[1]))
                    r1 = sorted((a[0], b[0])) if use_x else sorted((a[1], b[1]))
                    r2 = sorted((c[0], d[0])) if use_x else sorted((c[1], d[1]))
                    overlap_len = min(r1[1], r2[1]) - max(r1[0], r2[0])
                    if overlap_len <= overlap_eps and ep1_cands and ep2_cands:
                        p_ov = r1[0] if abs(r1[0] - r2[1]) <= overlap_eps else r1[1]
                        if any(
                            math.hypot(p1[0] - sx, p1[1] - sy) <= endpoint_eps
                            and math.hypot(p2[0] - sx, p2[1] - sy) <= endpoint_eps
                            and math.hypot(p1[0] - p2[0], p1[1] - p2[1]) <= endpoint_eps
                            and abs(p_ov - (sx if use_x else sy)) <= endpoint_eps
                            for p1, _ in ep1_cands
                            for p2, _ in ep2_cands
                            for sx, sy in shared_pts_2d
                        ):
                            continue
            if dz < min_dz:
                min_dz = dz
    return min_dz if math.isfinite(min_dz) else None
