"""
track_geometry.py
Microscopic railway civil engineering geometry: cubic splines, parallel track offsets,
curvature radius physics, 3D elevation smoothing, and graduated headway block calculations.
"""

import math
from typing import List, Tuple, Optional

Point2D = Tuple[float, float]
Point3D = Tuple[float, float, float]
Vector2D = Tuple[float, float]

def compute_min_radius(pts: List[Point3D]) -> float:
    """Computes minimum horizontal curve radius along points to determine physics speed limit."""
    if len(pts) < 3:
        return float('inf')
    min_r = float('inf')
    for i in range(1, len(pts) - 1):
        p1, p2, p3 = pts[i-1], pts[i], pts[i+1]
        x1, y1 = p1[0], p1[1]
        x2, y2 = p2[0], p2[1]
        x3, y3 = p3[0], p3[1]
        a = math.hypot(x2 - x1, y2 - y1)
        b = math.hypot(x3 - x2, y3 - y2)
        c = math.hypot(x3 - x1, y3 - y1)
        area = abs((x2 - x1) * (y3 - y1) - (y2 - y1) * (x3 - x1)) / 2.0
        if area > 0.001 and a > 0.1 and b > 0.1 and c > 0.1:
            r = (a * b * c) / (4.0 * area)
            if r < min_r:
                min_r = r
    return min_r

def generate_natural_rail_spline(
    p0: Point2D,
    v0: Vector2D,
    p1: Point2D,
    v1: Vector2D,
    z0: float,
    z1: float,
    scale_factor: float = 0.28,
    custom_d0: Optional[float] = None,
    custom_d1: Optional[float] = None
) -> Optional[List[Point3D]]:
    """
    Generates a natural, realistic railway cubic Bezier curve between (p0, v0) and (p1, v1).
    Ensures zero S-bends or overshoot kinks by tuning control point lengths to chord projection.
    Applies arc-length parameterized 3D elevation smoothing with flat throat leads.
    """
    chord_x = p1[0] - p0[0]
    chord_y = p1[1] - p0[1]
    L = math.hypot(chord_x, chord_y)
    if L < 10.0:
        return None
    
    ux_c, uy_c = chord_x / L, chord_y / L
    dot0 = v0[0] * ux_c + v0[1] * uy_c
    dot1 = -(v1[0] * ux_c + v1[1] * uy_c)
    
    d0 = custom_d0 if custom_d0 is not None else max(L * 0.15, min(L * 0.38, L * scale_factor * max(0.4, (1.0 + dot0) / 2.0)))
    d1 = custom_d1 if custom_d1 is not None else max(L * 0.15, min(L * 0.38, L * scale_factor * max(0.4, (1.0 + dot1) / 2.0)))
    
    c0 = (p0[0] + v0[0] * d0, p0[1] + v0[1] * d0)
    c1 = (p1[0] + v1[0] * d1, p1[1] + v1[1] * d1)
    
    num_points = max(35, int(L / 80.0))
    pts_2d: List[Point2D] = []
    for i in range(num_points + 1):
        t = i / float(num_points)
        bx = (1-t)**3 * p0[0] + 3*(1-t)**2*t * c0[0] + 3*(1-t)*t**2 * c1[0] + t**3 * p1[0]
        by = (1-t)**3 * p0[1] + 3*(1-t)**2*t * c0[1] + 3*(1-t)*t**2 * c1[1] + t**3 * p1[1]
        pts_2d.append((bx, by))
        
    res_2d = [pts_2d[0]]
    for p in pts_2d[1:-1]:
        if math.hypot(p[0] - res_2d[-1][0], p[1] - res_2d[-1][1]) >= 30.0:
            res_2d.append(p)
    if math.hypot(pts_2d[-1][0] - res_2d[-1][0], pts_2d[-1][1] - res_2d[-1][1]) >= 15.0:
        res_2d.append(pts_2d[-1])
    else:
        res_2d[-1] = pts_2d[-1]
        
    n = len(res_2d)
    dists = [0.0] * n
    for i in range(1, n):
        dists[i] = dists[i-1] + math.hypot(res_2d[i][0] - res_2d[i-1][0], res_2d[i][1] - res_2d[i-1][1])
    total_len = dists[-1]
    
    flat_dist = min(100.0, total_len * 0.05)
    pts_3d: List[Point3D] = []
    for i in range(n):
        d = dists[i]
        if d <= flat_dist:
            z = z0
        elif d >= total_len - flat_dist:
            z = z1
        else:
            eff_len = total_len - 2 * flat_dist
            s = (d - flat_dist) / eff_len if eff_len > 0 else 0.0
            s_smooth = s * s * (3.0 - 2.0 * s)
            z = z0 + (z1 - z0) * s_smooth
        pts_3d.append((round(res_2d[i][0], 2), round(res_2d[i][1], 2), round(z, 2)))
        
    return pts_3d

def smooth_offset_shape(pts_3d: List[Point3D], track_offset: float, taper_dist: float = 120.0) -> List[Point3D]:
    """Generates parallel running tracks with standard center-to-center spacing, smoothly tapering at switch boundaries."""
    n = len(pts_3d)
    if n < 2:
        return pts_3d
    dists = [0.0] * n
    for i in range(1, n):
        dists[i] = dists[i-1] + math.hypot(pts_3d[i][0] - pts_3d[i-1][0], pts_3d[i][1] - pts_3d[i-1][1])
    total_len = dists[-1]
    
    new_pts: List[Point3D] = []
    for i in range(n):
        p = pts_3d[i]
        d = dists[i]
        taper_start = min(1.0, d / taper_dist) if taper_dist > 0 else 1.0
        taper_end = min(1.0, (total_len - d) / taper_dist) if taper_dist > 0 else 1.0
        w = min(taper_start, taper_end)
        w = w * w * (3.0 - 2.0 * w)
        curr_offset = track_offset * w
        
        if i == 0:
            nx, ny = p[0] - pts_3d[1][0], p[1] - pts_3d[1][1]
        elif i == n - 1:
            nx, ny = pts_3d[-2][0] - p[0], pts_3d[-2][1] - p[1]
        else:
            n1 = (pts_3d[i-1][0] - p[0], pts_3d[i-1][1] - p[1])
            n2 = (p[0] - pts_3d[i+1][0], p[1] - pts_3d[i+1][1])
            nx, ny = n1[0] + n2[0], n1[1] + n2[1]
            
        mag = math.hypot(nx, ny)
        if mag == 0:
            mag = 1.0
        px, py = -ny / mag, nx / mag
        new_pts.append((round(p[0] + px * curr_offset, 2), round(p[1] + py * curr_offset, 2), round(p[2], 2)))
        
    return new_pts

def sample_point_at_distance(pts: List[Point3D], dists: List[float], target_d: float) -> Tuple[Point3D, Vector2D]:
    """Interpolates a 3D coordinate and 2D tangent vector at distance target_d along a polyline."""
    n = len(pts)
    if target_d <= 0.0:
        p0, p1 = pts[0], pts[1]
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        mag = math.hypot(dx, dy)
        return p0, (dx / mag, dy / mag) if mag > 0 else (1.0, 0.0)
    if target_d >= dists[-1]:
        p0, p1 = pts[-2], pts[-1]
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        mag = math.hypot(dx, dy)
        return p1, (dx / mag, dy / mag) if mag > 0 else (1.0, 0.0)
    for i in range(n - 1):
        if dists[i] <= target_d <= dists[i+1]:
            seg_len = dists[i+1] - dists[i]
            frac = (target_d - dists[i]) / seg_len if seg_len > 0 else 0.0
            p0, p1 = pts[i], pts[i+1]
            x = p0[0] + frac * (p1[0] - p0[0])
            y = p0[1] + frac * (p1[1] - p0[1])
            z = p0[2] + frac * (p1[2] - p0[2])
            dx, dy = p1[0] - p0[0], p1[1] - p0[1]
            mag = math.hypot(dx, dy)
            return (round(x, 2), round(y, 2), round(z, 2)), (dx / mag, dy / mag) if mag > 0 else (1.0, 0.0)
    return pts[-1], (1.0, 0.0)

def slice_points_by_distance(pts: List[Point3D], dists: List[float], d_start: float, d_end: float) -> List[Point3D]:
    """Slices a polyline by arc length distance interval [d_start, d_end]."""
    p_start, _ = sample_point_at_distance(pts, dists, d_start)
    p_end, _ = sample_point_at_distance(pts, dists, d_end)
    sliced = [p_start]
    for i in range(len(pts)):
        if d_start < dists[i] < d_end:
            sliced.append(pts[i])
    sliced.append(p_end)
    res = [sliced[0]]
    for p in sliced[1:]:
        if math.hypot(p[0] - res[-1][0], p[1] - res[-1][1]) >= 8.0:
            res.append(p)
    if len(res) == 1:
        res.append(p_end)
    return res

def compute_graduated_block_splits(total_len: float, max_speed: float, taper_dist: float = 1800.0) -> List[float]:
    """
    Computes symmetric graduated block split points along track section.
    Tapers block sizes down to ~350-500m near station throats/crossovers and expands
    to 800-1200m in open running stretches for high-throughput headway.
    """
    if max_speed >= 80.0:
        l_min, l_max = 600.0, 1400.0
    elif max_speed >= 30.0:
        l_min, l_max = 450.0, 950.0
    else:
        l_min, l_max = 350.0, 700.0

    if total_len <= l_min * 1.5:
        return [0.0, total_len]

    def target_len(s: float) -> float:
        d_end = min(s, total_len - s)
        w = min(1.0, max(0.0, d_end / taper_dist))
        w_smooth = 0.5 * (1.0 - math.cos(w * math.pi))
        return l_min + w_smooth * (l_max - l_min)

    num_samples = 200
    ds = total_len / num_samples
    integ = sum(ds / target_len((i + 0.5) * ds) for i in range(num_samples))
    N = max(2, round(integ))
    k = N / integ

    splits = [0.0]
    cum = 0.0
    target_idx = 1
    for i in range(num_samples):
        s_mid = (i + 0.5) * ds
        cum += (ds / target_len(s_mid)) * k
        if cum >= target_idx and target_idx < N:
            overshoot = cum - target_idx
            frac = overshoot / ((ds / target_len(s_mid)) * k)
            s_split = (i + 1 - frac) * ds
            splits.append(round(s_split, 2))
            target_idx += 1
    splits.append(total_len)
    return splits

