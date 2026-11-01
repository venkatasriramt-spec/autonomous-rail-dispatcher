"""
junctions.py
Paired high-speed universal crossovers (Überleitstellen), freight passing loops,
and dead-end buffer stop pocket reversal infrastructure.
"""

import math
import xml.etree.ElementTree as ET
from typing import List, Tuple, Dict, Any, Optional

from .config import TRACK_PROFILES
from .track_geometry import (
    Point3D,
    Vector2D,
    sample_point_at_distance,
    slice_points_by_distance,
    generate_natural_rail_spline,
    smooth_offset_shape,
    compute_graduated_block_splits,
    compute_min_radius
)

def build_universal_crossover(
    edges_root: ET.Element,
    nodes_root: ET.Element,
    conns_root: ET.Element,
    track_id: str,
    n_from_id: str,
    n_to_id: str,
    fw_pts: List[Point3D],
    bw_pts: List[Point3D],
    dists: List[float],
    total_len: float,
    prof: Dict[str, str],
    profile_name: str
) -> Tuple[List[str], List[str], str, str]:
    """
    Builds a 4-switch paired high-speed universal crossover (Überleitstelle).
    Avoids diamond crossing frogs; uses two sequential 150m diagonal turnouts separated by 80m tangent.
    """
    s_mid = total_len / 2.0
    L_xov = 150.0
    L_gap = 80.0
    W_xov = 2 * L_xov + L_gap
    s_A = s_mid - W_xov / 2.0
    s_B = s_A + L_xov
    s_C = s_B + L_gap
    s_D = s_C + L_xov

    pos_1A, vec_1A = sample_point_at_distance(fw_pts, dists, s_A)
    pos_2B, vec_2B = sample_point_at_distance(bw_pts, dists, s_B)
    pos_2C, vec_2C = sample_point_at_distance(bw_pts, dists, s_C)
    pos_1D, vec_1D = sample_point_at_distance(fw_pts, dists, s_D)

    tol = 5.0
    reuse_1A = math.hypot(pos_1A[0] - fw_pts[0][0], pos_1A[1] - fw_pts[0][1]) <= tol
    reuse_1D = math.hypot(pos_1D[0] - fw_pts[-1][0], pos_1D[1] - fw_pts[-1][1]) <= tol

    xov_id = f"{track_id}_xov"
    n1A = n_from_id if reuse_1A else f"{xov_id}_1A"
    n2B = f"{xov_id}_2B"
    n2C = f"{xov_id}_2C"
    n1D = n_to_id if reuse_1D else f"{xov_id}_1D"

    if not reuse_1A:
        ET.SubElement(nodes_root, 'node', id=n1A, x=f"{pos_1A[0]:.2f}", y=f"{pos_1A[1]:.2f}", z=f"{pos_1A[2]:.2f}", type='rail_signal')
    ET.SubElement(nodes_root, 'node', id=n2B, x=f"{pos_2B[0]:.2f}", y=f"{pos_2B[1]:.2f}", z=f"{pos_2B[2]:.2f}", type='rail_signal')
    ET.SubElement(nodes_root, 'node', id=n2C, x=f"{pos_2C[0]:.2f}", y=f"{pos_2C[1]:.2f}", z=f"{pos_2C[2]:.2f}", type='rail_signal')
    if not reuse_1D:
        ET.SubElement(nodes_root, 'node', id=n1D, x=f"{pos_1D[0]:.2f}", y=f"{pos_1D[1]:.2f}", z=f"{pos_1D[2]:.2f}", type='rail_signal')

    fw_pre_pts = slice_points_by_distance(fw_pts, dists, 0.0, s_A)
    fw_mid_pts = slice_points_by_distance(fw_pts, dists, s_A, s_D)
    fw_post_pts = slice_points_by_distance(fw_pts, dists, s_D, total_len)

    bw_post_pts = slice_points_by_distance(bw_pts, dists, 0.0, s_B)
    bw_mid_pts = slice_points_by_distance(bw_pts, dists, s_B, s_C)
    bw_pre_pts = slice_points_by_distance(bw_pts, dists, s_C, total_len)

    def to_shape_str(pts): return " ".join([f"{p[0]:.2f},{p[1]:.2f},{p[2]:.2f}" for p in pts])
    def to_rev_shape_str(pts): return " ".join([f"{p[0]:.2f},{p[1]:.2f},{p[2]:.2f}" for p in reversed(pts)])

    # Helper for creating bidirectional block pairs
    def make_bidi_blocks(base_id, frm, to, chunk_pts):
        d_sub = [0.0] * len(chunk_pts)
        for i in range(1, len(chunk_pts)):
            d_sub[i] = d_sub[i-1] + math.hypot(chunk_pts[i][0]-chunk_pts[i-1][0], chunk_pts[i][1]-chunk_pts[i-1][1])
        splits = compute_graduated_block_splits(d_sub[-1], float(prof['speed']))
        num_b = len(splits) - 1
        
        if num_b == 1:
            efw_id = f"{base_id}_fw"
            ebw_id = f"{base_id}_bw"
            efw = ET.SubElement(edges_root, 'edge', id=efw_id, **{"from": frm, "to": to, "speed": prof['speed'], "numLanes": "1", "allow": prof['allow'], "shape": to_shape_str(chunk_pts), "bidi": ebw_id})
            ebw = ET.SubElement(edges_root, 'edge', id=ebw_id, **{"from": to, "to": frm, "speed": prof['speed'], "numLanes": "1", "allow": prof['allow'], "shape": to_rev_shape_str(chunk_pts), "bidi": efw_id})
            for k in ["capacity_tons", "voltage", "gauge", "material", "wear_rate"]:
                ET.SubElement(efw, 'param', key=k, value=prof[k]); ET.SubElement(ebw, 'param', key=k, value=prof[k])
            return [efw_id], [ebw_id]
        
        nodes = [frm]
        sub_chunks = []
        for b in range(num_b):
            c_pts = slice_points_by_distance(chunk_pts, d_sub, splits[b], splits[b+1])
            sub_chunks.append(c_pts)
            is_last = (b == num_b - 1)
            sig_node = to if is_last else f"{base_id}_sig_{b}"
            nodes.append(sig_node)
            if not is_last:
                lp = c_pts[-1]
                ET.SubElement(nodes_root, 'node', id=sig_node, x=f"{lp[0]:.2f}", y=f"{lp[1]:.2f}", z=f"{lp[2]:.2f}", type="rail_signal")
        
        fws, bws = [], []
        for b in range(num_b):
            efw_id = f"{base_id}_fw_b{b}"
            ebw_id = f"{base_id}_bw_b{b}"
            efw = ET.SubElement(edges_root, 'edge', id=efw_id, **{"from": nodes[b], "to": nodes[b+1], "speed": prof['speed'], "numLanes": "1", "allow": prof['allow'], "shape": to_shape_str(sub_chunks[b]), "bidi": ebw_id})
            ebw = ET.SubElement(edges_root, 'edge', id=ebw_id, **{"from": nodes[b+1], "to": nodes[b], "speed": prof['speed'], "numLanes": "1", "allow": prof['allow'], "shape": to_rev_shape_str(sub_chunks[b]), "bidi": efw_id})
            for k in ["capacity_tons", "voltage", "gauge", "material", "wear_rate"]:
                ET.SubElement(efw, 'param', key=k, value=prof[k]); ET.SubElement(ebw, 'param', key=k, value=prof[k])
            fws.append(efw_id); bws.append(ebw_id)

        if num_b > 1:
            for b in range(num_b - 1):
                ET.SubElement(conns_root, 'connection', **{"from": fws[b], "to": fws[b+1], "fromLane": "0", "toLane": "0"})
                ET.SubElement(conns_root, 'connection', **{"from": bws[b+1], "to": bws[b], "fromLane": "0", "toLane": "0"})
        return fws, bws

    t1_pre_fw, t1_pre_bw = make_bidi_blocks(f"{xov_id}_T1_pre", n_from_id, n1A, fw_pre_pts) if not reuse_1A else ([], [])
    t1_post_fw, t1_post_bw = make_bidi_blocks(f"{xov_id}_T1_post", n1D, n_to_id, fw_post_pts) if not reuse_1D else ([], [])
    t2_post_fw, t2_post_bw = make_bidi_blocks(f"{xov_id}_T2_post", n_from_id, n2B, bw_post_pts)
    t2_pre_fw, t2_pre_bw = make_bidi_blocks(f"{xov_id}_T2_pre", n2C, n_to_id, bw_pre_pts)

    # Crossover mainline through sections
    e_T1_mid_fw = f"{xov_id}_T1_mid_fw"
    e_T1_mid_bw = f"{xov_id}_T1_mid_bw"
    efw = ET.SubElement(edges_root, 'edge', id=e_T1_mid_fw, **{"from": n1A, "to": n1D, "speed": prof['speed'], "numLanes": "1", "allow": prof['allow'], "shape": to_shape_str(fw_mid_pts), "bidi": e_T1_mid_bw})
    ebw = ET.SubElement(edges_root, 'edge', id=e_T1_mid_bw, **{"from": n1D, "to": n1A, "speed": prof['speed'], "numLanes": "1", "allow": prof['allow'], "shape": to_rev_shape_str(fw_mid_pts), "bidi": e_T1_mid_fw})
    for k in ["capacity_tons", "voltage", "gauge", "material", "wear_rate"]:
        ET.SubElement(efw, 'param', key=k, value=prof[k]); ET.SubElement(ebw, 'param', key=k, value=prof[k])

    e_T2_mid_fw = f"{xov_id}_T2_mid_fw"
    e_T2_mid_bw = f"{xov_id}_T2_mid_bw"
    efw = ET.SubElement(edges_root, 'edge', id=e_T2_mid_fw, **{"from": n2B, "to": n2C, "speed": prof['speed'], "numLanes": "1", "allow": prof['allow'], "shape": to_shape_str(bw_mid_pts), "bidi": e_T2_mid_bw})
    ebw = ET.SubElement(edges_root, 'edge', id=e_T2_mid_bw, **{"from": n2C, "to": n2B, "speed": prof['speed'], "numLanes": "1", "allow": prof['allow'], "shape": to_rev_shape_str(bw_mid_pts), "bidi": e_T2_mid_fw})
    for k in ["capacity_tons", "voltage", "gauge", "material", "wear_rate"]:
        ET.SubElement(efw, 'param', key=k, value=prof[k]); ET.SubElement(ebw, 'param', key=k, value=prof[k])

    # Turnouts (160 km/h on high_speed, 80 km/h on regional)
    xov_speed = "44.44" if profile_name == "high_speed" else "22.22"
    xov1_pts = generate_natural_rail_spline((pos_1A[0], pos_1A[1]), vec_1A, (pos_2B[0], pos_2B[1]), (-vec_2B[0], -vec_2B[1]), pos_1A[2], pos_2B[2], scale_factor=0.35)
    xov2_pts = generate_natural_rail_spline((pos_2C[0], pos_2C[1]), vec_2C, (pos_1D[0], pos_1D[1]), (-vec_1D[0], -vec_1D[1]), pos_2C[2], pos_1D[2], scale_factor=0.35)

    e_xov1_fw = f"{xov_id}_xov1_fw"
    e_xov1_bw = f"{xov_id}_xov1_bw"
    efw = ET.SubElement(edges_root, 'edge', id=e_xov1_fw, **{"from": n1A, "to": n2B, "speed": xov_speed, "numLanes": "1", "allow": prof['allow'], "shape": to_shape_str(xov1_pts), "bidi": e_xov1_bw})
    ebw = ET.SubElement(edges_root, 'edge', id=e_xov1_bw, **{"from": n2B, "to": n1A, "speed": xov_speed, "numLanes": "1", "allow": prof['allow'], "shape": to_rev_shape_str(xov1_pts), "bidi": e_xov1_fw})
    for k in ["capacity_tons", "voltage", "gauge", "material", "wear_rate"]:
        ET.SubElement(efw, 'param', key=k, value=prof[k]); ET.SubElement(ebw, 'param', key=k, value=prof[k])
    ET.SubElement(efw, 'param', key="is_crossover", value="true")
    ET.SubElement(ebw, 'param', key="is_crossover", value="true")

    e_xov2_fw = f"{xov_id}_xov2_fw"
    e_xov2_bw = f"{xov_id}_xov2_bw"
    efw = ET.SubElement(edges_root, 'edge', id=e_xov2_fw, **{"from": n2C, "to": n1D, "speed": xov_speed, "numLanes": "1", "allow": prof['allow'], "shape": to_shape_str(xov2_pts), "bidi": e_xov2_bw})
    ebw = ET.SubElement(edges_root, 'edge', id=e_xov2_bw, **{"from": n1D, "to": n2C, "speed": xov_speed, "numLanes": "1", "allow": prof['allow'], "shape": to_rev_shape_str(xov2_pts), "bidi": e_xov2_fw})
    for k in ["capacity_tons", "voltage", "gauge", "material", "wear_rate"]:
        ET.SubElement(efw, 'param', key=k, value=prof[k]); ET.SubElement(ebw, 'param', key=k, value=prof[k])
    ET.SubElement(efw, 'param', key="is_crossover", value="true")
    ET.SubElement(ebw, 'param', key="is_crossover", value="true")

    # Explicit throat interlocking connections at 4 switch points
    if not reuse_1A:
        ET.SubElement(conns_root, 'connection', **{"from": t1_pre_fw[-1], "to": e_T1_mid_fw, "fromLane": "0", "toLane": "0"})
        ET.SubElement(conns_root, 'connection', **{"from": t1_pre_fw[-1], "to": e_xov1_fw, "fromLane": "0", "toLane": "0"})
        ET.SubElement(conns_root, 'connection', **{"from": e_T1_mid_bw, "to": t1_pre_bw[-1], "fromLane": "0", "toLane": "0"})
        ET.SubElement(conns_root, 'connection', **{"from": e_xov1_bw, "to": t1_pre_bw[-1], "fromLane": "0", "toLane": "0"})

    ET.SubElement(conns_root, 'connection', **{"from": e_xov1_fw, "to": e_T2_mid_fw, "fromLane": "0", "toLane": "0"})
    ET.SubElement(conns_root, 'connection', **{"from": t2_post_fw[-1], "to": e_T2_mid_fw, "fromLane": "0", "toLane": "0"})
    ET.SubElement(conns_root, 'connection', **{"from": e_T2_mid_bw, "to": t2_post_bw[-1], "fromLane": "0", "toLane": "0"})
    ET.SubElement(conns_root, 'connection', **{"from": e_T2_mid_bw, "to": e_xov1_bw, "fromLane": "0", "toLane": "0"})

    ET.SubElement(conns_root, 'connection', **{"from": e_T2_mid_fw, "to": t2_pre_fw[0], "fromLane": "0", "toLane": "0"})
    ET.SubElement(conns_root, 'connection', **{"from": e_T2_mid_fw, "to": e_xov2_fw, "fromLane": "0", "toLane": "0"})
    ET.SubElement(conns_root, 'connection', **{"from": t2_pre_bw[0], "to": e_T2_mid_bw, "fromLane": "0", "toLane": "0"})
    ET.SubElement(conns_root, 'connection', **{"from": e_xov2_bw, "to": e_T2_mid_bw, "fromLane": "0", "toLane": "0"})

    if not reuse_1D:
        ET.SubElement(conns_root, 'connection', **{"from": e_T1_mid_fw, "to": t1_post_fw[0], "fromLane": "0", "toLane": "0"})
        ET.SubElement(conns_root, 'connection', **{"from": e_xov2_fw, "to": t1_post_fw[0], "fromLane": "0", "toLane": "0"})
        ET.SubElement(conns_root, 'connection', **{"from": t1_post_bw[0], "to": e_T1_mid_bw, "fromLane": "0", "toLane": "0"})
        ET.SubElement(conns_root, 'connection', **{"from": t1_post_bw[0], "to": e_xov2_bw, "fromLane": "0", "toLane": "0"})

    fw_edges = t1_pre_fw + [e_T1_mid_fw] + t1_post_fw
    bw_edges = list(reversed(t2_pre_bw)) + [e_T2_mid_bw] + list(reversed(t2_post_bw))
    a_from = t2_post_fw[0]
    a_to = t1_post_bw[-1] if t1_post_bw else (e_T1_mid_bw if not reuse_1D else None)
    return fw_edges, bw_edges, a_from, a_to

def build_alpine_passing_loop(
    edges_root: ET.Element,
    nodes_root: ET.Element,
    conns_root: ET.Element,
    track_id: str,
    n_from_id: str,
    n_to_id: str,
    base_pts: List[Point3D],
    fw_pts: List[Point3D],
    bw_pts: List[Point3D],
    dists: List[float],
    total_len: float,
    prof: Dict[str, str]
) -> Tuple[List[str], List[str], str, str]:
    """
    Builds a 1,200m double-ended freight passing loop siding (Überholgleis)
    at +8.0m parallel offset, rated for 12,000 t freight at 60 km/h.
    """
    s_mid = total_len / 2.0
    L_loop = 1200.0
    L_lead = 150.0
    s_A = s_mid - L_loop / 2.0
    s_B = s_mid + L_loop / 2.0

    pos_swA, vec_swA = sample_point_at_distance(fw_pts, dists, s_A)
    pos_swB, vec_swB = sample_point_at_distance(fw_pts, dists, s_B)

    loop_id = f"{track_id}_loop"
    n_swA = f"{loop_id}_swA"
    n_swB = f"{loop_id}_swB"
    ET.SubElement(nodes_root, 'node', id=n_swA, x=f"{pos_swA[0]:.2f}", y=f"{pos_swA[1]:.2f}", z=f"{pos_swA[2]:.2f}", type='rail_signal')
    ET.SubElement(nodes_root, 'node', id=n_swB, x=f"{pos_swB[0]:.2f}", y=f"{pos_swB[1]:.2f}", z=f"{pos_swB[2]:.2f}", type='rail_signal')

    def to_shape_str(pts): return " ".join([f"{p[0]:.2f},{p[1]:.2f},{p[2]:.2f}" for p in pts])
    def to_rev_shape_str(pts): return " ".join([f"{p[0]:.2f},{p[1]:.2f},{p[2]:.2f}" for p in reversed(pts)])

    t1_pre_pts = slice_points_by_distance(fw_pts, dists, 0.0, s_A)
    t1_mid_pts = slice_points_by_distance(fw_pts, dists, s_A, s_B)
    t1_post_pts = slice_points_by_distance(fw_pts, dists, s_B, total_len)

    # Mainline straight through track
    e_T1_mid_fw = f"{loop_id}_T1_mid_fw"
    e_T1_mid_bw = f"{loop_id}_T1_mid_bw"
    efw = ET.SubElement(edges_root, 'edge', id=e_T1_mid_fw, **{"from": n_swA, "to": n_swB, "speed": prof['speed'], "numLanes": "1", "allow": prof['allow'], "shape": to_shape_str(t1_mid_pts), "bidi": e_T1_mid_bw})
    ebw = ET.SubElement(edges_root, 'edge', id=e_T1_mid_bw, **{"from": n_swB, "to": n_swA, "speed": prof['speed'], "numLanes": "1", "allow": prof['allow'], "shape": to_rev_shape_str(t1_mid_pts), "bidi": e_T1_mid_fw})
    for k in ["capacity_tons", "voltage", "gauge", "material", "wear_rate"]:
        ET.SubElement(efw, 'param', key=k, value=prof[k]); ET.SubElement(ebw, 'param', key=k, value=prof[k])

    # Siding Track (+8m parallel offset)
    loop_base_pts = smooth_offset_shape(base_pts, 8.0)
    pos_sid_A, vec_sid_A = sample_point_at_distance(loop_base_pts, dists, s_A + L_lead)
    pos_sid_B, vec_sid_B = sample_point_at_distance(loop_base_pts, dists, s_B - L_lead)
    n_sid_A = f"{loop_id}_sid_A"
    n_sid_B = f"{loop_id}_sid_B"
    ET.SubElement(nodes_root, 'node', id=n_sid_A, x=f"{pos_sid_A[0]:.2f}", y=f"{pos_sid_A[1]:.2f}", z=f"{pos_sid_A[2]:.2f}", type='rail_signal')
    ET.SubElement(nodes_root, 'node', id=n_sid_B, x=f"{pos_sid_B[0]:.2f}", y=f"{pos_sid_B[1]:.2f}", z=f"{pos_sid_B[2]:.2f}", type='rail_signal')

    lead_in_pts = generate_natural_rail_spline((pos_swA[0], pos_swA[1]), vec_swA, (pos_sid_A[0], pos_sid_A[1]), (-vec_sid_A[0], -vec_sid_A[1]), pos_swA[2], pos_sid_A[2], scale_factor=0.35)
    sid_mid_pts = slice_points_by_distance(loop_base_pts, dists, s_A + L_lead, s_B - L_lead)
    lead_out_pts = generate_natural_rail_spline((pos_sid_B[0], pos_sid_B[1]), vec_sid_B, (pos_swB[0], pos_swB[1]), (-vec_swB[0], -vec_swB[1]), pos_sid_B[2], pos_swB[2], scale_factor=0.35)

    e_lead_in_fw = f"{loop_id}_lead_in_fw"
    e_lead_in_bw = f"{loop_id}_lead_in_bw"
    efw = ET.SubElement(edges_root, 'edge', id=e_lead_in_fw, **{"from": n_swA, "to": n_sid_A, "speed": "16.67", "numLanes": "1", "allow": prof['allow'], "shape": to_shape_str(lead_in_pts), "bidi": e_lead_in_bw})
    ebw = ET.SubElement(edges_root, 'edge', id=e_lead_in_bw, **{"from": n_sid_A, "to": n_swA, "speed": "16.67", "numLanes": "1", "allow": prof['allow'], "shape": to_rev_shape_str(lead_in_pts), "bidi": e_lead_in_fw})
    for k in ["capacity_tons", "voltage", "gauge", "material", "wear_rate"]:
        ET.SubElement(efw, 'param', key=k, value=prof[k]); ET.SubElement(ebw, 'param', key=k, value=prof[k])

    e_sid_mid_fw = f"{loop_id}_siding_fw"
    e_sid_mid_bw = f"{loop_id}_siding_bw"
    efw = ET.SubElement(edges_root, 'edge', id=e_sid_mid_fw, **{"from": n_sid_A, "to": n_sid_B, "speed": "16.67", "numLanes": "1", "allow": prof['allow'], "shape": to_shape_str(sid_mid_pts), "bidi": e_sid_mid_bw})
    ebw = ET.SubElement(edges_root, 'edge', id=e_sid_mid_bw, **{"from": n_sid_B, "to": n_sid_A, "speed": "16.67", "numLanes": "1", "allow": prof['allow'], "shape": to_rev_shape_str(sid_mid_pts), "bidi": e_sid_mid_fw})
    for k in ["capacity_tons", "voltage", "gauge", "material", "wear_rate"]:
        ET.SubElement(efw, 'param', key=k, value=prof[k]); ET.SubElement(ebw, 'param', key=k, value=prof[k])
    ET.SubElement(efw, 'param', key="is_passing_loop", value="true")
    ET.SubElement(ebw, 'param', key="is_passing_loop", value="true")

    e_lead_out_fw = f"{loop_id}_lead_out_fw"
    e_lead_out_bw = f"{loop_id}_lead_out_bw"
    efw = ET.SubElement(edges_root, 'edge', id=e_lead_out_fw, **{"from": n_sid_B, "to": n_swB, "speed": "16.67", "numLanes": "1", "allow": prof['allow'], "shape": to_shape_str(lead_out_pts), "bidi": e_lead_out_bw})
    ebw = ET.SubElement(edges_root, 'edge', id=e_lead_out_bw, **{"from": n_swB, "to": n_sid_B, "speed": "16.67", "numLanes": "1", "allow": prof['allow'], "shape": to_rev_shape_str(lead_out_pts), "bidi": e_lead_out_fw})
    for k in ["capacity_tons", "voltage", "gauge", "material", "wear_rate"]:
        ET.SubElement(efw, 'param', key=k, value=prof[k]); ET.SubElement(ebw, 'param', key=k, value=prof[k])

    # Interlocking connections
    ET.SubElement(conns_root, 'connection', **{"from": e_lead_in_fw, "to": e_sid_mid_fw, "fromLane": "0", "toLane": "0"})
    ET.SubElement(conns_root, 'connection', **{"from": e_sid_mid_bw, "to": e_lead_in_bw, "fromLane": "0", "toLane": "0"})
    ET.SubElement(conns_root, 'connection', **{"from": e_sid_mid_fw, "to": e_lead_out_fw, "fromLane": "0", "toLane": "0"})
    ET.SubElement(conns_root, 'connection', **{"from": e_lead_out_bw, "to": e_sid_mid_bw, "fromLane": "0", "toLane": "0"})

    # Connecting into switch throats
    e_pre_fw = f"{loop_id}_T1_pre_fw"
    e_pre_bw = f"{loop_id}_T1_pre_bw"
    efw = ET.SubElement(edges_root, 'edge', id=e_pre_fw, **{"from": n_from_id, "to": n_swA, "speed": prof['speed'], "numLanes": "1", "allow": prof['allow'], "shape": to_shape_str(t1_pre_pts), "bidi": e_pre_bw})
    ebw = ET.SubElement(edges_root, 'edge', id=e_pre_bw, **{"from": n_swA, "to": n_from_id, "speed": prof['speed'], "numLanes": "1", "allow": prof['allow'], "shape": to_rev_shape_str(t1_pre_pts), "bidi": e_pre_fw})
    for k in ["capacity_tons", "voltage", "gauge", "material", "wear_rate"]:
        ET.SubElement(efw, 'param', key=k, value=prof[k]); ET.SubElement(ebw, 'param', key=k, value=prof[k])

    e_post_fw = f"{loop_id}_T1_post_fw"
    e_post_bw = f"{loop_id}_T1_post_bw"
    efw = ET.SubElement(edges_root, 'edge', id=e_post_fw, **{"from": n_swB, "to": n_to_id, "speed": prof['speed'], "numLanes": "1", "allow": prof['allow'], "shape": to_shape_str(t1_post_pts), "bidi": e_post_bw})
    ebw = ET.SubElement(edges_root, 'edge', id=e_post_bw, **{"from": n_to_id, "to": n_swB, "speed": prof['speed'], "numLanes": "1", "allow": prof['allow'], "shape": to_rev_shape_str(t1_post_pts), "bidi": e_post_fw})
    for k in ["capacity_tons", "voltage", "gauge", "material", "wear_rate"]:
        ET.SubElement(efw, 'param', key=k, value=prof[k]); ET.SubElement(ebw, 'param', key=k, value=prof[k])

    ET.SubElement(conns_root, 'connection', **{"from": e_pre_fw, "to": e_T1_mid_fw, "fromLane": "0", "toLane": "0"})
    ET.SubElement(conns_root, 'connection', **{"from": e_pre_fw, "to": e_lead_in_fw, "fromLane": "0", "toLane": "0"})
    ET.SubElement(conns_root, 'connection', **{"from": e_T1_mid_bw, "to": e_pre_bw, "fromLane": "0", "toLane": "0"})
    ET.SubElement(conns_root, 'connection', **{"from": e_lead_in_bw, "to": e_pre_bw, "fromLane": "0", "toLane": "0"})

    ET.SubElement(conns_root, 'connection', **{"from": e_T1_mid_fw, "to": e_post_fw, "fromLane": "0", "toLane": "0"})
    ET.SubElement(conns_root, 'connection', **{"from": e_lead_out_fw, "to": e_post_fw, "fromLane": "0", "toLane": "0"})
    ET.SubElement(conns_root, 'connection', **{"from": e_post_bw, "to": e_T1_mid_bw, "fromLane": "0", "toLane": "0"})
    ET.SubElement(conns_root, 'connection', **{"from": e_post_bw, "to": e_lead_out_bw, "fromLane": "0", "toLane": "0"})

    # Track 2 (Downhill continuous)
    e_t2_fw = f"{track_id}_T2_fw"
    e_t2_bw = f"{track_id}_T2_bw"
    efw = ET.SubElement(edges_root, 'edge', id=e_t2_fw, **{"from": n_from_id, "to": n_to_id, "speed": prof['speed'], "numLanes": "1", "allow": prof['allow'], "shape": to_shape_str(bw_pts), "bidi": e_t2_bw})
    ebw = ET.SubElement(edges_root, 'edge', id=e_t2_bw, **{"from": n_to_id, "to": n_from_id, "speed": prof['speed'], "numLanes": "1", "allow": prof['allow'], "shape": to_rev_shape_str(bw_pts), "bidi": e_t2_fw})
    for k in ["capacity_tons", "voltage", "gauge", "material", "wear_rate"]:
        ET.SubElement(efw, 'param', key=k, value=prof[k]); ET.SubElement(ebw, 'param', key=k, value=prof[k])

    fw_edges = [e_pre_fw, e_T1_mid_fw, e_post_fw]
    bw_edges = [e_t2_bw]
    return fw_edges, bw_edges, e_t2_fw, e_pre_bw

def build_terminal_pockets(
    edges_root: ET.Element,
    nodes_root: ET.Element,
    conns_root: ET.Element,
    stn_id: str,
    t_id: str,
    tx: float, ty: float, tz: float,
    angle: float,
    dir_sign: float,
    num_pockets: int,
    length: float,
    p_speed: float,
    prof_key: str,
    fw_platform_edges: List[str],
    bw_platform_edges: List[str],
    throat_idx: int
) -> Tuple[List[str], List[str]]:
    """
    Constructs parallel tail tracks terminating at dead-end buffer stops (Kopfmachen / reversal points).
    Injects explicit turnaround connection: pocket_fw -> pocket_bw.
    """
    theta = math.radians(angle)
    ux, uy = math.cos(theta), math.sin(theta)
    nx, ny = -uy, ux

    spread = 6.0
    start_off = -(num_pockets - 1) * spread / 2.0
    prof = TRACK_PROFILES[prof_key]

    created_fw: List[str] = []
    created_bw: List[str] = []

    for k in range(num_pockets):
        off = start_off + k * spread
        buf_x = tx + dir_sign * ux * length + nx * off
        buf_y = ty + dir_sign * uy * length + ny * off
        buf_id = f"{stn_id}_buf_{k+1}"

        ET.SubElement(nodes_root, 'node', id=buf_id, x=f"{buf_x:.2f}", y=f"{buf_y:.2f}", z=f"{tz:.2f}", type="dead_end")

        mid_x = tx + dir_sign * ux * (length * 0.3) + nx * off
        mid_y = ty + dir_sign * uy * (length * 0.3) + ny * off
        shape_fw = f"{tx:.2f},{ty:.2f},{tz:.2f} {mid_x:.2f},{mid_y:.2f},{tz:.2f} {buf_x:.2f},{buf_y:.2f},{tz:.2f}"
        shape_bw = f"{buf_x:.2f},{buf_y:.2f},{tz:.2f} {mid_x:.2f},{mid_y:.2f},{tz:.2f} {tx:.2f},{ty:.2f},{tz:.2f}"

        efw_id = f"{stn_id}_pocket_{k+1}_fw"
        ebw_id = f"{stn_id}_pocket_{k+1}_bw"

        efw = ET.SubElement(edges_root, 'edge', id=efw_id, **{"from": t_id, "to": buf_id, "speed": f"{p_speed:.2f}", "numLanes": "1", "allow": prof['allow'], "shape": shape_fw, "bidi": ebw_id})
        ebw = ET.SubElement(edges_root, 'edge', id=ebw_id, **{"from": buf_id, "to": t_id, "speed": f"{p_speed:.2f}", "numLanes": "1", "allow": prof['allow'], "shape": shape_bw, "bidi": efw_id})
        for key in ["capacity_tons", "voltage", "gauge", "material", "wear_rate"]:
            ET.SubElement(efw, 'param', key=key, value=prof[key])
            ET.SubElement(ebw, 'param', key=key, value=prof[key])
        ET.SubElement(efw, 'param', key="buffer_stop", value="true")
        ET.SubElement(ebw, 'param', key="buffer_stop", value="true")
        ET.SubElement(efw, 'param', key="is_tail_track", value="true")
        ET.SubElement(ebw, 'param', key="is_tail_track", value="true")

        created_fw.append(efw_id)
        created_bw.append(ebw_id)

        # Buffer stop turnaround connection
        ET.SubElement(conns_root, 'connection', **{"from": efw_id, "to": ebw_id, "fromLane": "0", "toLane": "0"})

        # Connect with station platform edges
        if throat_idx == 2:
            for p_fw in fw_platform_edges:
                ET.SubElement(conns_root, 'connection', **{"from": p_fw, "to": efw_id, "fromLane": "0", "toLane": "0"})
            for p_bw in bw_platform_edges:
                ET.SubElement(conns_root, 'connection', **{"from": ebw_id, "to": p_bw, "fromLane": "0", "toLane": "0"})
        else:
            for p_bw in bw_platform_edges:
                ET.SubElement(conns_root, 'connection', **{"from": p_bw, "to": efw_id, "fromLane": "0", "toLane": "0"})
            for p_fw in fw_platform_edges:
                ET.SubElement(conns_root, 'connection', **{"from": ebw_id, "to": p_fw, "fromLane": "0", "toLane": "0"})

    return created_fw, created_bw

