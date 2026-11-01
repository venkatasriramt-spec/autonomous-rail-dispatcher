"""
stations.py
Procedural station, terminal yard, platform loop, and throat ladder generation.
"""

import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import List, Dict, Tuple, Any, Optional

from .config import TRACK_PROFILES
from .geography import Settlement

@dataclass
class Station:
    """Represents an instantiated microscopic station with physical tracks, throats, and platforms."""
    id: str
    name: str
    tier: str
    x: float
    y: float
    z: float
    angle: float
    t1_id: str
    t2_id: str
    is_terminal: bool = False
    buffer_nodes: List[str] = field(default_factory=list)
    fw_edges: List[str] = field(default_factory=list)
    bw_edges: List[str] = field(default_factory=list)
    thru_edges: List[str] = field(default_factory=list)
    platform_edges: List[str] = field(default_factory=list)
    yard_edges: List[str] = field(default_factory=list)
    pocket_fw_edges: List[str] = field(default_factory=list)
    pocket_bw_edges: List[str] = field(default_factory=list)

def build_procedural_station(
    s: Settlement,
    node_dict: Dict[str, Dict[str, Any]],
    nodes_root: ET.Element,
    edges_root: ET.Element,
    stops_root: ET.Element,
    conns_root: Optional[ET.Element] = None
) -> Station:
    """
    Builds a complete multi-track station with passenger platform loops,
    center express through-tracks, outer storage yards, and throat signal nodes.
    For True Kopfbahnhöfe, constructs dead-end buffer stops with passenger concourse aprons.
    """
    theta = math.radians(s.angle)
    ux, uy = math.cos(theta), math.sin(theta)
    nx, ny = -uy, ux

    total_tracks_count = s.platforms + s.yards + s.thru_tracks
    lead_extra = max(0, total_tracks_count - 6) * 12.0
    t_dist = s.length / 2.0 + (220.0 if s.thru_tracks > 0 else 180.0) + lead_extra
    
    t1_pos = (s.x - ux * t_dist, s.y - uy * t_dist, s.z)
    t2_pos = (s.x + ux * t_dist, s.y + uy * t_dist, s.z)

    t1_id = f"{s.id}_Throat1"
    t2_id = f"{s.id}_Throat2" if not s.is_terminal else t1_id

    node_dict[t1_id] = {"id": t1_id, "x": t1_pos[0], "y": t1_pos[1], "z": s.z, "type": "rail_signal", "out_vec": (-ux, -uy)}
    if not s.is_terminal:
        node_dict[t2_id] = {"id": t2_id, "x": t2_pos[0], "y": t2_pos[1], "z": s.z, "type": "rail_signal", "out_vec": (ux, uy)}

    half_len = s.length / 2.0
    station_fw_edges: List[str] = []
    station_bw_edges: List[str] = []
    thru_edges: List[str] = []
    platform_edges: List[str] = []
    yard_edges: List[str] = []
    buffer_nodes: List[str] = []

    # Track placement geometry
    track_specs: List[Tuple[str, int, float, float, bool, bool]] = []
    # Format: (ttype, tnum, offset, speed, is_yard, has_plat)

    if s.thru_tracks == 0:
        total_tracks = s.platforms + s.yards
        spread = 6.0
        start_off = -(total_tracks - 1) * spread / 2.0
        for i in range(total_tracks):
            off = start_off + i * spread
            if i < s.platforms:
                track_specs.append(('plat', i + 1, off, 13.89, False, True))
            else:
                track_specs.append(('yard', i - s.platforms + 1, off, 5.55, True, False))
    else:
        # Center express through-tracks (300 km/h or 120 km/h)
        track_specs.append(('thru', 1, -2.5, s.thru_speed, False, False))
        track_specs.append(('thru', 2, 2.5, s.thru_speed, False, False))

        # Flanking platform loops for stopping passenger trains
        if s.platforms >= 1:
            track_specs.append(('plat', 1, -8.5, 13.89, False, True))
        if s.platforms >= 2:
            track_specs.append(('plat', 2, 8.5, 13.89, False, True))
        if s.platforms >= 3:
            track_specs.append(('plat', 3, 14.5, 13.89, False, True))
        for p in range(4, s.platforms + 1):
            track_specs.append(('plat', p, 14.5 + (p - 3) * 6.0, 13.89, False, True))

        # Outer freight and maintenance siding tracks
        right_most = max(spec[2] for spec in track_specs)
        for y_idx in range(s.yards):
            track_specs.append(('yard', y_idx + 1, right_most + 6.0 * (y_idx + 1), 5.55, True, False))

    track_specs.sort(key=lambda item: item[2])

    t_lead = t_dist - half_len
    stop_start = t_lead + 30.0
    stop_end = t_lead + s.length - 30.0

    for ttype, tnum, off, speed, is_yard, has_plat in track_specs:
        track_id = f"{s.id}_{ttype}_{tnum}"
        p1 = (s.x - ux * half_len + nx * off, s.y - uy * half_len + ny * off, s.z)
        p2 = (s.x + ux * half_len + nx * off, s.y + uy * half_len + ny * off, s.z)

        edge_fw_id = f"{track_id}_fw"
        edge_bw_id = f"{track_id}_bw"

        if s.is_terminal:
            buf_id = f"{s.id}_buf_{ttype}_{tnum}"
            node_dict[buf_id] = {"id": buf_id, "x": p2[0], "y": p2[1], "z": s.z, "type": "priority", "out_vec": (ux, uy)}
            buffer_nodes.append(buf_id)

            shape_fw = f"{t1_pos[0]:.2f},{t1_pos[1]:.2f},{t1_pos[2]:.2f} {p1[0]:.2f},{p1[1]:.2f},{p1[2]:.2f} {p2[0]:.2f},{p2[1]:.2f},{p2[2]:.2f}"
            shape_bw = f"{p2[0]:.2f},{p2[1]:.2f},{p2[2]:.2f} {p1[0]:.2f},{p1[1]:.2f},{p1[2]:.2f} {t1_pos[0]:.2f},{t1_pos[1]:.2f},{t1_pos[2]:.2f}"

            edge_fw = ET.SubElement(edges_root, 'edge', id=edge_fw_id, **{"from": t1_id, "to": buf_id, "speed": f"{speed:.2f}", "numLanes": "1", "allow": "rail rail_electric", "shape": shape_fw, "bidi": edge_bw_id})
            edge_bw = ET.SubElement(edges_root, 'edge', id=edge_bw_id, **{"from": buf_id, "to": t1_id, "speed": f"{speed:.2f}", "numLanes": "1", "allow": "rail rail_electric", "shape": shape_bw, "bidi": edge_fw_id})

            if conns_root is not None:
                ET.SubElement(conns_root, 'connection', **{"from": edge_fw_id, "to": edge_bw_id, "fromLane": "0", "toLane": "0"})
        else:
            shape_str = f"{t1_pos[0]:.2f},{t1_pos[1]:.2f},{t1_pos[2]:.2f} {p1[0]:.2f},{p1[1]:.2f},{p1[2]:.2f} {p2[0]:.2f},{p2[1]:.2f},{p2[2]:.2f} {t2_pos[0]:.2f},{t2_pos[1]:.2f},{t2_pos[2]:.2f}"
            edge_fw = ET.SubElement(edges_root, 'edge', id=edge_fw_id, **{"from": t1_id, "to": t2_id, "speed": f"{speed:.2f}", "numLanes": "1", "allow": "rail rail_electric", "shape": shape_str, "bidi": edge_bw_id})
            edge_bw = ET.SubElement(edges_root, 'edge', id=edge_bw_id, **{"from": t2_id, "to": t1_id, "speed": f"{speed:.2f}", "numLanes": "1", "allow": "rail rail_electric", "shape": " ".join(reversed(shape_str.split())), "bidi": edge_fw_id})

        station_fw_edges.append(edge_fw_id)
        station_bw_edges.append(edge_bw_id)

        prof_key = 'high_speed' if speed >= 80.0 else ('freight' if is_yard else 'regional')
        prof = TRACK_PROFILES[prof_key]
        for key in ["capacity_tons", "voltage", "gauge", "material", "wear_rate"]:
            ET.SubElement(edge_fw, 'param', key=key, value=prof[key])
            ET.SubElement(edge_bw, 'param', key=key, value=prof[key])

        if s.is_terminal:
            ET.SubElement(edge_fw, 'param', key="is_terminal_kopfbahnhof", value="true")
            ET.SubElement(edge_bw, 'param', key="is_terminal_kopfbahnhof", value="true")
            ET.SubElement(edge_fw, 'param', key="buffer_stop_apron", value="true")
            ET.SubElement(edge_bw, 'param', key="buffer_stop_apron", value="true")

        if ttype == 'thru':
            ET.SubElement(edge_fw, 'param', key="is_through", value="true")
            ET.SubElement(edge_bw, 'param', key="is_through", value="true")
            thru_edges.extend([edge_fw_id, edge_bw_id])
        elif ttype == 'yard':
            ET.SubElement(edge_fw, 'param', key="is_yard", value="true")
            ET.SubElement(edge_bw, 'param', key="is_yard", value="true")
            yard_edges.extend([edge_fw_id, edge_bw_id])
        elif ttype == 'plat':
            ET.SubElement(edge_fw, 'param', key="is_platform", value="true")
            ET.SubElement(edge_bw, 'param', key="is_platform", value="true")
            platform_edges.extend([edge_fw_id, edge_bw_id])
            s_end = t_lead + s.length - (5.0 if s.is_terminal else 30.0)
            ET.SubElement(stops_root, 'trainStop', id=f"{s.id}_p{tnum}_fw", lane=f"{track_id}_fw_0", startPos=f"{stop_start:.1f}", endPos=f"{s_end:.1f}")
            ET.SubElement(stops_root, 'trainStop', id=f"{s.id}_p{tnum}_bw", lane=f"{track_id}_bw_0", startPos=f"{stop_start:.1f}", endPos=f"{s_end:.1f}")

    return Station(
        id=s.id,
        name=s.name,
        tier=s.tier,
        x=s.x, y=s.y, z=s.z,
        angle=s.angle,
        t1_id=t1_id,
        t2_id=t2_id,
        is_terminal=s.is_terminal,
        buffer_nodes=buffer_nodes,
        fw_edges=station_fw_edges,
        bw_edges=station_bw_edges,
        thru_edges=thru_edges,
        platform_edges=platform_edges,
        yard_edges=yard_edges
    )

