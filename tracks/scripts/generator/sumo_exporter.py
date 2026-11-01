"""
sumo_exporter.py
Master orchestrator that compiles the procedural railway model into schema-compliant
SUMO XML definitions (nod, edg, con, add) and invokes netconvert.
"""

import os
import subprocess
import json
import xml.etree.ElementTree as ET
from xml.dom import minidom
from typing import List, Dict, Any, Tuple, Set

from .config import GeneratorConfig
from .geography import generate_procedural_geography, Settlement
from .topology import generate_railway_topology, RailwayCorridor
from .stations import Station, build_procedural_station
from .corridors import build_corridor_track
from .junctions import build_terminal_pockets

def prettify(elem: ET.Element) -> str:
    """Returns a pretty-printed XML string."""
    rough_string = ET.tostring(elem, 'utf-8')
    reparsed = minidom.parseString(rough_string)
    return reparsed.toprettyxml(indent="    ")

def export_sumo_network(cfg: GeneratorConfig, output_dir: str) -> Dict[str, Any]:
    """
    Executes end-to-end procedural generation, writing XML deliverables into output_dir.
    Returns network summary metadata dictionary.
    """
    os.makedirs(output_dir, exist_ok=True)
    cfg.calculate_bounds()

    nodes_root = ET.Element('nodes')
    edges_root = ET.Element('edges')
    stops_root = ET.Element('additionals')
    conns_root = ET.Element('connections')
    node_dict: Dict[str, Dict[str, Any]] = {}

    # 1. Procedural Geography & Settlements
    settlements = generate_procedural_geography(cfg, preserve_historic_core=cfg.preserve_historic_core)

    # 2. Build Stations & Platforms
    stations_map: Dict[str, Station] = {}
    for s_meta in settlements:
        stn = build_procedural_station(s_meta, node_dict, nodes_root, edges_root, stops_root, conns_root)
        stations_map[stn.id] = stn

    # 3. Procedural Topology & Corridors
    corridors = generate_railway_topology(settlements, cfg, preserve_historic_core=cfg.preserve_historic_core)

    # 4. Build Multi-Track Running Rails Along Corridors
    mainline_edges_info: List[Tuple[str, str, List[str], List[str], Any, Any]] = []
    for c in corridors:
        s_from = stations_map[c.from_id]
        s_to = stations_map[c.to_id]
        t_from_id = s_from.t1_id if (c.from_throat_idx == 1 or s_from.is_terminal) else s_from.t2_id
        t_to_id = s_to.t1_id if (c.to_throat_idx == 1 or s_to.is_terminal) else s_to.t2_id
        node_from = node_dict[t_from_id]
        node_to = node_dict[t_to_id]

        fw_edges, bw_edges, a_from, a_to = build_corridor_track(
            c, node_from, node_to, nodes_root, edges_root, conns_root
        )
        if fw_edges and bw_edges:
            mainline_edges_info.append((node_from['id'], node_to['id'], fw_edges, bw_edges, a_from, a_to))

    # 5. Build Terminal Turnaround Pocket Tracks with Dead-End Buffer Stops
    used_throats: Dict[str, Set[int]] = {}
    for c in corridors:
        used_throats.setdefault(c.from_id, set()).add(c.from_throat_idx)
        used_throats.setdefault(c.to_id, set()).add(c.to_throat_idx)

    for s_meta in settlements:
        if s_meta.has_pockets and s_meta.num_pockets > 0 and not s_meta.is_terminal:
            stn = stations_map[s_meta.id]
            occupied = used_throats.get(s_meta.id, set())
            if 1 not in occupied and 2 in occupied:
                t_idx = 1
            elif 2 not in occupied and 1 in occupied:
                t_idx = 2
            elif 1 not in occupied and 2 not in occupied:
                t_idx = 2  # use throat 2 only when both throats are free
            else:
                t_idx = 2

            t_id = stn.t1_id if t_idx == 1 else stn.t2_id
            dir_sign = -1.0 if t_idx == 1 else 1.0
            p_speed = 13.89 if s_meta.tier == "megacity" else 5.55
            prof_key = "high_speed" if s_meta.tier == "megacity" else "freight"

            build_terminal_pockets(
                edges_root, nodes_root, conns_root,
                stn.id, t_id,
                node_dict[t_id]['x'], node_dict[t_id]['y'], node_dict[t_id]['z'],
                stn.angle, dir_sign, s_meta.num_pockets,
                s_meta.pocket_length, p_speed, prof_key,
                stn.fw_edges, stn.bw_edges, t_idx
            )

    # 6. Throat Interlocking Connection Matrices
    for stn in stations_map.values():
        # Throat 1
        in_m1 = [bw_e[-1] for t_start, t_end, fw_e, bw_e, a_from, a_to in mainline_edges_info if t_start == stn.t1_id] + \
                [fw_e[-1] for t_start, t_end, fw_e, bw_e, a_from, a_to in mainline_edges_info if t_end == stn.t1_id]
        out_m1 = [fw_e[0] for t_start, t_end, fw_e, bw_e, a_from, a_to in mainline_edges_info if t_start == stn.t1_id] + \
                 [bw_e[0] for t_start, t_end, fw_e, bw_e, a_from, a_to in mainline_edges_info if t_end == stn.t1_id]
        for t_start, t_end, fw_e, bw_e, a_from, a_to in mainline_edges_info:
            if t_start == stn.t1_id and a_from: out_m1.append(a_from)
            if t_end == stn.t1_id and a_to: out_m1.append(a_to)

        for in_e in in_m1:
            for plat_fw in stn.fw_edges:
                ET.SubElement(conns_root, 'connection', **{"from": in_e, "to": plat_fw, "fromLane": "0", "toLane": "0"})
        for plat_bw in stn.bw_edges:
            for out_e in out_m1:
                ET.SubElement(conns_root, 'connection', **{"from": plat_bw, "to": out_e, "fromLane": "0", "toLane": "0"})
        # Same-platform reversal (cab swap for through stations)
        if not stn.is_terminal:
            for fw_e, bw_e in zip(stn.fw_edges, stn.bw_edges):
                if 'thru' not in fw_e:
                    ET.SubElement(conns_root, 'connection', **{"from": bw_e, "to": fw_e, "fromLane": "0", "toLane": "0"})

        # Throat 2 (Only present on Through stations; omitted on True Kopfbahnhöfe)
        if not stn.is_terminal:
            in_m2 = [bw_e[-1] for t_start, t_end, fw_e, bw_e, a_from, a_to in mainline_edges_info if t_start == stn.t2_id] + \
                    [fw_e[-1] for t_start, t_end, fw_e, bw_e, a_from, a_to in mainline_edges_info if t_end == stn.t2_id]
            out_m2 = [fw_e[0] for t_start, t_end, fw_e, bw_e, a_from, a_to in mainline_edges_info if t_start == stn.t2_id] + \
                     [bw_e[0] for t_start, t_end, fw_e, bw_e, a_from, a_to in mainline_edges_info if t_end == stn.t2_id]
            for t_start, t_end, fw_e, bw_e, a_from, a_to in mainline_edges_info:
                if t_start == stn.t2_id and a_from: out_m2.append(a_from)
                if t_end == stn.t2_id and a_to: out_m2.append(a_to)

            for in_e in in_m2:
                for plat_bw in stn.bw_edges:
                    ET.SubElement(conns_root, 'connection', **{"from": in_e, "to": plat_bw, "fromLane": "0", "toLane": "0"})
            for plat_fw in stn.fw_edges:
                for out_e in out_m2:
                    ET.SubElement(conns_root, 'connection', **{"from": plat_fw, "to": out_e, "fromLane": "0", "toLane": "0"})
            # Same-platform reversal (cab swap)
            for fw_e, bw_e in zip(stn.fw_edges, stn.bw_edges):
                if 'thru' not in fw_e:
                    ET.SubElement(conns_root, 'connection', **{"from": fw_e, "to": bw_e, "fromLane": "0", "toLane": "0"})

    # 7. Write XML Deliverables
    for n in node_dict.values():
        ET.SubElement(nodes_root, 'node', **{k: str(v) for k, v in n.items() if k != 'out_vec'})

    nod_path = os.path.join(output_dir, "dense_network.nod.xml")
    edg_path = os.path.join(output_dir, "dense_network.edg.xml")
    con_path = os.path.join(output_dir, "dense_network.con.xml")
    add_path = os.path.join(output_dir, "dense_network.add.xml")
    net_path = os.path.join(output_dir, "dense_network.net.xml")
    json_path = os.path.join(output_dir, "railway_graph.json")

    with open(nod_path, "w", encoding="utf-8") as f: f.write(prettify(nodes_root))
    with open(edg_path, "w", encoding="utf-8") as f: f.write(prettify(edges_root))
    with open(con_path, "w", encoding="utf-8") as f: f.write(prettify(conns_root))
    with open(add_path, "w", encoding="utf-8") as f: f.write(prettify(stops_root))

    # Export structured graph metadata
    graph_meta = {
        "num_stations": len(settlements),
        "num_corridors": len(corridors),
        "stations": [
            {
                "id": s.id, "name": s.name, "tier": s.tier,
                "x": s.x, "y": s.y, "z": s.z,
                "platforms": s.platforms, "yards": s.yards, "thru_tracks": s.thru_tracks,
                "is_terminal": getattr(s, "is_terminal", False)
            }
            for s in settlements
        ],
        "corridors": [
            {"id": c.id, "from": c.from_id, "to": c.to_id, "tracks": c.num_tracks, "profile": c.profile}
            for c in corridors
        ],
        "stammstrecken": [
            {
                "id": "Stammstrecke_S1_NorthSouth",
                "name": "S1 North-South Diameter Stammstrecke (Nord-Süd-Tunnel)",
                "description": "Continuous cross-capital trunk linking North Airport and South Valley via Nordkreuz, Capital Central NS Viaduct, and Südkreuz",
                "axis": "North-South",
                "hubs": ["Capital_Ringbahn_5", "Capital_Central_NS", "Capital_Ringbahn_13"],
                "outer_spokes": ["CapSBahn_NorthAirport", "CapSBahn_SouthValley"]
            },
            {
                "id": "Stammstrecke_S2_EastWest",
                "name": "S2 East-West Stadtbahn Diameter Stammstrecke",
                "description": "Continuous cross-capital trunk linking West Forest and East Suburbs via Westkreuz, Capital Central EW Stadtbahn, and Ostkreuz",
                "axis": "East-West",
                "hubs": ["Capital_Ringbahn_9", "Capital_Central_EW", "Capital_Ringbahn_1"],
                "outer_spokes": ["CapSBahn_WestForest", "CapSBahn_EastSuburbs"]
            },
            {
                "id": "Ringbahn_S41_S42",
                "name": "S41/S42 Capital Orbital Ringbahn Vollring",
                "description": "Complete 360-degree orbital passenger belt line interconnecting all four cardinal Kreuz hubs and outer districts",
                "axis": "Orbital",
                "hubs": ["Capital_Ringbahn_1", "Capital_Ringbahn_5", "Capital_Ringbahn_9", "Capital_Ringbahn_13"],
                "outer_spokes": []
            }
        ],
        "regional_loops": [
            {"id": loop_id, "terminus_a": u, "terminus_b": v, "profile": prof}
            for loop_id, u, v, prof in [
                ("Loop_Alpine_Peaks", "Branch_Glacier_Peak_Terminus", "Branch_Matterhorn_View_Terminus", "regional"),
                ("Loop_Northport_Harbor", "Branch_DeepSea_Container_Dock_Terminus", "Branch_Naval_Shipyard_Terminus", "freight"),
                ("Loop_Rivermouth_Industrial", "Branch_Estuary_Oil_Refinery_Terminus", "Branch_Petrochemical_Dock_Terminus", "freight"),
                ("Loop_Suncoast_Riviera", "Branch_Riviera_Promenade_Terminus", "Branch_Cape_Lighthouse_Terminus", "regional"),
                ("Loop_Highlands_Vineyards", "Branch_Southern_Highlands_Terminus", "Branch_Vineyard_Hills_Terminus", "regional"),
                ("Loop_Southern_Border_Forest", "Branch_Eastern_Pine_Forest_Terminus", "Branch_Continental_Border_Post_Terminus", "regional"),
                ("Loop_Northern_Lakes_Customs", "Branch_Crystal_Lake_Resort_Terminus", "Branch_Customs_Logistics_Park_Terminus", "regional"),
                ("Loop_Delta_Wetlands", "Branch_Rhone_Delta_Wetlands_Terminus", "Branch_SaltMarsh_Terminal_Terminus", "regional"),
            ]
        ],
        "freight_outer_bypass": {
            "id": "GAR_Gueter_Aussenring",
            "name": "Güteraußenring (GAR) National Freight Orbital Bypass",
            "description": "Complete 360-degree outer orbital heavy freight ring interconnecting all national freight depots, routing bulk freight around the Capital metropolitan core",
            "corridors": [
                "Midland_West", "Midland_Central", "Midland_East",
                "Eastern_Meridian_North", "Eastern_Meridian_South",
                "Suncoast_Line", "Southern_Plains_East", "Southern_Plains_Mid",
                "Southern_Plains_West", "Southwest_Coast_North"
            ],
            "connected_depots": [
                "Depot_1", "Depot_2", "Depot_3", "Depot_4",
                "Depot_5", "Depot_6", "Depot_7", "Depot_8"
            ]
        },
        "interchange_wye_junctions": [
            {
                "id": "Junction_Alpine_Midland",
                "name": "Alpine-Midland Northwest Freight Triangle Wye Hub",
                "connected_corridors": ["Midland_West", "Midland_Central", "Alpine_Descent_North", "Alpine_Descent_South"]
            },
            {
                "id": "Junction_North_Crossroads",
                "name": "North Crossroads Maritime-Transversal Freight Triangle Wye Hub",
                "connected_corridors": ["NS_North_Outer", "NS_North_Mid", "Midland_Central", "Midland_East"]
            },
            {
                "id": "Junction_East_Crossroads",
                "name": "East Crossroads Continental-Meridian Freight Triangle Wye Hub",
                "connected_corridors": ["EW_East_Outer", "EW_East_Border", "Eastern_Meridian_North", "Eastern_Meridian_South"]
            },
            {
                "id": "Junction_South_Crossroads",
                "name": "South Crossroads Mediterranean-Plains Freight Triangle Wye Hub",
                "connected_corridors": ["NS_South_Mid", "NS_South_Outer", "Southern_Plains_Mid", "Southern_Plains_East"]
            },
            {
                "id": "Junction_Southwest_Coast",
                "name": "Southwest Coast Industrial Estuary Freight Triangle Wye Hub",
                "connected_corridors": ["Southern_Plains_West", "Southern_Plains_Mid", "Southwest_Coast_North", "Southwest_Coast_South"]
            }
        ]
    }
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(graph_meta, f, indent=2)

    # 8. Attempt netconvert compilation
    compiled = False
    netconvert_status = "netconvert executable not found on host PATH (compilation ready for Linux/Docker environment)"
    try:
        cmd = [
            "netconvert",
            "--node-files", "dense_network.nod.xml",
            "--edge-files", "dense_network.edg.xml",
            "--connection-files", "dense_network.con.xml",
            "--output-file", "dense_network.net.xml",
            "--junctions.join", "true",
            "--no-turnarounds", "true",
            "--railway.topology.output", "railway_topology.xml"
        ]
        res = subprocess.run(cmd, cwd=output_dir, capture_output=True, text=True, check=True)
        compiled = True
        netconvert_status = "Compilation successful (exit code 0)"
    except FileNotFoundError as e:
        netconvert_status = str(e)
    except subprocess.CalledProcessError as e:
        err_tail = e.stderr.strip()[-500:] if e.stderr else ""
        netconvert_status = f"netconvert failed with exit code {e.returncode}: {err_tail}"
    except Exception as e:
        netconvert_status = str(e)

    summary = {
        "num_stations": len(settlements),
        "num_corridors": len(corridors),
        "output_files": [nod_path, edg_path, con_path, add_path, json_path],
        "netconvert_compiled": compiled,
        "netconvert_status": netconvert_status
    }
    return summary

