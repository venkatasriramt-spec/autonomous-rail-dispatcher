"""
corridors.py
Microscopic multi-track corridor builder: 2-track lines, continuous 4-track quad mainlines,
spline generation, and graduated signal block slicing.
"""

import math
import xml.etree.ElementTree as ET
from typing import List, Tuple, Dict, Any, Optional

from .config import TRACK_PROFILES
from .track_geometry import (
    Point3D,
    Vector2D,
    generate_natural_rail_spline,
    smooth_offset_shape,
    compute_graduated_block_splits,
    compute_min_radius,
    slice_points_by_distance
)
from .junctions import build_universal_crossover, build_alpine_passing_loop
from .topology import RailwayCorridor

def to_s(pts: List[Point3D]) -> str:
    return " ".join([f"{p[0]:.2f},{p[1]:.2f},{p[2]:.2f}" for p in pts])

def to_rs(pts: List[Point3D]) -> str:
    return " ".join([f"{p[0]:.2f},{p[1]:.2f},{p[2]:.2f}" for p in reversed(pts)])

def generate_bidi_blocks(
    edges_root: ET.Element,
    nodes_root: ET.Element,
    base_id: str,
    frm: str,
    to: str,
    pts: List[Point3D],
    prof: Dict[str, str],
    conns_root: Optional[ET.Element] = None
) -> Tuple[List[str], List[str]]:
    """Splits running track into graduated signal blocks with paired bidirectional edges (fw & bw)."""
    dists = [0.0] * len(pts)
    for i in range(1, len(pts)):
        dists[i] = dists[i-1] + math.hypot(pts[i][0] - pts[i-1][0], pts[i][1] - pts[i-1][1])
    total_len = dists[-1]
    max_profile_speed = float(prof['speed'])

    splits = compute_graduated_block_splits(total_len, max_profile_speed)
    num_blocks = len(splits) - 1

    if num_blocks == 1:
        min_r = compute_min_radius(pts)
        safe_v = math.sqrt(min_r * 1.2) if min_r < float('inf') else max_profile_speed
        edge_speed = max(13.89, min(max_profile_speed, safe_v))

        efw_id = f"{base_id}_fw"
        ebw_id = f"{base_id}_bw"
        efw = ET.SubElement(edges_root, 'edge', id=efw_id, **{"from": frm, "to": to, "speed": f"{edge_speed:.2f}", "numLanes": "1", "allow": prof['allow'], "shape": to_s(pts), "bidi": ebw_id})
        ebw = ET.SubElement(edges_root, 'edge', id=ebw_id, **{"from": to, "to": frm, "speed": f"{edge_speed:.2f}", "numLanes": "1", "allow": prof['allow'], "shape": to_rs(pts), "bidi": efw_id})
        for key in ["capacity_tons", "voltage", "gauge", "material", "wear_rate"]:
            ET.SubElement(efw, 'param', key=key, value=prof[key])
            ET.SubElement(ebw, 'param', key=key, value=prof[key])
        return [efw_id], [ebw_id]

    chunk_list = []
    nodes = [frm]
    for b in range(num_blocks):
        chunk_pts = slice_points_by_distance(pts, dists, splits[b], splits[b+1])
        chunk_list.append(chunk_pts)
        is_last = (b == num_blocks - 1)
        curr_node = to if is_last else f"{base_id}_sig_{b}"
        nodes.append(curr_node)
        if not is_last:
            last_p = chunk_pts[-1]
            ET.SubElement(nodes_root, 'node', id=curr_node, x=f"{last_p[0]:.2f}", y=f"{last_p[1]:.2f}", z=f"{last_p[2]:.2f}", type="rail_signal")

    created_fw: List[str] = []
    created_bw: List[str] = []
    for b in range(num_blocks):
        chunk_pts = chunk_list[b]
        min_r = compute_min_radius(chunk_pts)
        safe_v = math.sqrt(min_r * 1.2) if min_r < float('inf') else max_profile_speed
        edge_speed = max(13.89, min(max_profile_speed, safe_v))

        u = nodes[b]
        v = nodes[b+1]
        efw_id = f"{base_id}_fw_b{b}"
        ebw_id = f"{base_id}_bw_b{b}"
        efw = ET.SubElement(edges_root, 'edge', id=efw_id, **{"from": u, "to": v, "speed": f"{edge_speed:.2f}", "numLanes": "1", "allow": prof['allow'], "shape": to_s(chunk_pts), "bidi": ebw_id})
        ebw = ET.SubElement(edges_root, 'edge', id=ebw_id, **{"from": v, "to": u, "speed": f"{edge_speed:.2f}", "numLanes": "1", "allow": prof['allow'], "shape": to_rs(chunk_pts), "bidi": efw_id})
        for key in ["capacity_tons", "voltage", "gauge", "material", "wear_rate"]:
            ET.SubElement(efw, 'param', key=key, value=prof[key])
            ET.SubElement(ebw, 'param', key=key, value=prof[key])
        created_fw.append(efw_id)
        created_bw.append(ebw_id)

    # In-line block signal pass-through connections
    if conns_root is not None and num_blocks > 1:
        for b in range(num_blocks - 1):
            ET.SubElement(conns_root, 'connection', **{"from": created_fw[b], "to": created_fw[b+1], "fromLane": "0", "toLane": "0"})
            ET.SubElement(conns_root, 'connection', **{"from": created_bw[b+1], "to": created_bw[b], "fromLane": "0", "toLane": "0"})

    return created_fw, created_bw

def build_corridor_track(
    corridor: RailwayCorridor,
    node_from: Dict[str, Any],
    node_to: Dict[str, Any],
    nodes_root: ET.Element,
    edges_root: ET.Element,
    conns_root: ET.Element
) -> Tuple[List[str], List[str], Optional[str], Optional[str]]:
    """
    Builds physical running tracks for a corridor (supporting both 2-track and continuous 4-track quad mainlines).
    Returns (forward_edges, backward_edges, alt_from, alt_to).
    """
    prof = TRACK_PROFILES.get(corridor.profile, TRACK_PROFILES["regional"])
    p0 = (float(node_from['x']), float(node_from['y']))
    p1 = (float(node_to['x']), float(node_to['y']))
    v0 = corridor.v0_override if corridor.v0_override else node_from.get('out_vec', (1.0, 0.0))
    v1 = corridor.v1_override if corridor.v1_override else node_to.get('out_vec', (-1.0, 0.0))
    z0 = float(node_from.get('z', 0.0))
    z1 = float(node_to.get('z', 0.0))

    base_pts = generate_natural_rail_spline(p0, v0, p1, v1, z0, z1, custom_d0=corridor.cd0, custom_d1=corridor.cd1)
    if not base_pts:
        return [], [], None, None

    dists = [0.0] * len(base_pts)
    for i in range(1, len(base_pts)):
        dists[i] = dists[i-1] + math.hypot(base_pts[i][0] - base_pts[i-1][0], base_pts[i][1] - base_pts[i-1][1])
    total_len = dists[-1]

    # Standard 2-track line offsets
    fw_pts = smooth_offset_shape(base_pts, 2.0)
    bw_pts = smooth_offset_shape(base_pts, -2.0)

    # CASE A: Alpine Freight Passing Loop
    if corridor.has_passing_loop:
        return build_alpine_passing_loop(
            edges_root, nodes_root, conns_root, corridor.id,
            node_from['id'], node_to['id'], base_pts, fw_pts, bw_pts,
            dists, total_len, prof
        )

    # CASE B: Paired Universal Crossover (Überleitstelle)
    min_xov_len = 380.0 + 200.0  # 380m footprint + minimum 100m approaches on both sides
    if corridor.has_crossover and total_len >= min_xov_len:
        if corridor.num_tracks == 4:
            fast_fw, fast_bw, a_from, a_to = build_universal_crossover(
                edges_root, nodes_root, conns_root, f"{corridor.id}_fast",
                node_from['id'], node_to['id'], fw_pts, bw_pts,
                dists, total_len, prof, corridor.profile
            )
            prof_slow = TRACK_PROFILES["regional"]
            slow_fw_pts = smooth_offset_shape(base_pts, 6.5)
            slow_bw_pts = smooth_offset_shape(base_pts, -6.5)
            slow_fw, _ = generate_bidi_blocks(edges_root, nodes_root, f"{corridor.id}_slow_T3", node_from['id'], node_to['id'], slow_fw_pts, prof_slow, conns_root=conns_root)
            _, slow_bw = generate_bidi_blocks(edges_root, nodes_root, f"{corridor.id}_slow_T4", node_from['id'], node_to['id'], slow_bw_pts, prof_slow, conns_root=conns_root)
            all_fw = fast_fw + slow_fw
            all_bw = fast_bw + list(reversed(slow_bw))
            return all_fw, all_bw, a_from, a_to
        else:
            fw_edges, bw_edges, a_from, a_to = build_universal_crossover(
                edges_root, nodes_root, conns_root, corridor.id,
                node_from['id'], node_to['id'], fw_pts, bw_pts,
                dists, total_len, prof, corridor.profile
            )
            return fw_edges, bw_edges, a_from, a_to

    # CASE C: Standard 2-Track Line (No crossovers or loops)
    if corridor.num_tracks == 2:
        fw_edges, _ = generate_bidi_blocks(edges_root, nodes_root, f"{corridor.id}_T1", node_from['id'], node_to['id'], fw_pts, prof, conns_root=conns_root)
        t2_fw, t2_bw = generate_bidi_blocks(edges_root, nodes_root, f"{corridor.id}_T2", node_from['id'], node_to['id'], bw_pts, prof, conns_root=conns_root)
        bw_edges = list(reversed(t2_bw))
        return fw_edges, bw_edges, None, None

    # CASE D: Continuous 4-Track Quad Mainline (2 Express Fast Tracks + 2 Regional Slow Tracks)
    # Fast tracks at ±2.0m, Slow tracks at ±6.5m
    prof_slow = TRACK_PROFILES["regional"]
    fast_fw_pts = smooth_offset_shape(base_pts, 2.0)
    fast_bw_pts = smooth_offset_shape(base_pts, -2.0)
    slow_fw_pts = smooth_offset_shape(base_pts, 6.5)
    slow_bw_pts = smooth_offset_shape(base_pts, -6.5)

    fast_fw, _ = generate_bidi_blocks(edges_root, nodes_root, f"{corridor.id}_fast_T1", node_from['id'], node_to['id'], fast_fw_pts, prof, conns_root=conns_root)
    _, fast_bw = generate_bidi_blocks(edges_root, nodes_root, f"{corridor.id}_fast_T2", node_from['id'], node_to['id'], fast_bw_pts, prof, conns_root=conns_root)

    slow_fw, _ = generate_bidi_blocks(edges_root, nodes_root, f"{corridor.id}_slow_T3", node_from['id'], node_to['id'], slow_fw_pts, prof_slow, conns_root=conns_root)
    _, slow_bw = generate_bidi_blocks(edges_root, nodes_root, f"{corridor.id}_slow_T4", node_from['id'], node_to['id'], slow_bw_pts, prof_slow, conns_root=conns_root)

    all_fw = fast_fw + slow_fw
    all_bw = list(reversed(fast_bw)) + list(reversed(slow_bw))
    return all_fw, all_bw, None, None

