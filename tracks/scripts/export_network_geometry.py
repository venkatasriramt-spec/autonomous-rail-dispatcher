#!/usr/bin/env python3
"""
export_network_geometry.py
Extracts microscopic 2D railway geometry, platform lanes, switch ladders, buffer stops,
and station metadata from dense_network XML deliverables into optimized network_geometry.json.

Outputs:
  - tracks/network_data/network_geometry.json
  - frontend/public/network_geometry.json
  - backend/network_geometry.json
"""

import os
import sys
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, Any, List

SCRIPT_DIR = Path(__file__).resolve().parent
TRACKS_DIR = SCRIPT_DIR.parent
ROOT_DIR = TRACKS_DIR.parent

NOD_FILE = TRACKS_DIR / "network_data" / "dense_network.nod.xml"
EDG_FILE = TRACKS_DIR / "network_data" / "dense_network.edg.xml"
GRAPH_FILE = TRACKS_DIR / "network_data" / "railway_graph.json"

OUT_TRACKS = TRACKS_DIR / "network_data" / "network_geometry.json"
OUT_FRONTEND = ROOT_DIR / "frontend" / "public" / "network_geometry.json"
OUT_BACKEND = ROOT_DIR / "backend" / "network_geometry.json"

def categorize_edge(eid: str) -> str:
    e = eid.lower()
    if "pocket" in e or "buf" in e:
        return "pocket"
    elif "siding" in e or "lead" in e:
        return "passing_loop"
    elif "xov" in e:
        return "crossover"
    elif "thru" in e:
        return "express_thru"
    elif "plat" in e:
        return "platform"
    elif "yard" in e:
        return "yard"
    elif "commuter" in e or "sbahn" in e or "ringbahn" in e:
        return "commuter"
    elif "spur" in e or "depot" in e:
        return "spur"
    elif "midland" in e or "southern_plains" in e or "meridian" in e:
        return "freight"
    elif "fast" in e or "hs" in e or "stadtbahn" in e or "spine" in e:
        return "high_speed"
    return "regional"

def build_network_geometry() -> Dict[str, Any]:
    print("[*] Extracting microscopic node coordinates...")
    nodes: Dict[str, List[float]] = {}
    for event, elem in ET.iterparse(str(NOD_FILE), events=("end",)):
        if elem.tag == "node":
            nid = elem.get("id", "")
            nx = float(elem.get("x", 0.0))
            ny = float(elem.get("y", 0.0))
            nz = float(elem.get("z", 0.0))
            nodes[nid] = [nx, ny, nz]
            elem.clear()

    print(f"    - Parsed {len(nodes):,} nodes.")

    print("[*] Reading graph and station metadata...")
    graph_meta = {}
    if GRAPH_FILE.exists():
        with open(GRAPH_FILE, "r", encoding="utf-8") as f:
            graph_meta = json.load(f)

    stations = graph_meta.get("stations", [])
    print(f"    - Loaded {len(stations):,} stations.")

    print("[*] Stream parsing track edge shapes and lanes...")
    lanes: List[Dict[str, Any]] = []
    min_x, max_x = float("inf"), float("-inf")
    min_y, max_y = float("inf"), float("-inf")

    for event, elem in ET.iterparse(str(EDG_FILE), events=("end",)):
        if elem.tag == "edge":
            eid = elem.get("id", "")
            speed = float(elem.get("speed", 33.33)) * 3.6
            shape = elem.get("shape", "")

            if shape:
                coords = [[round(float(c), 1) for c in pt.split(",")[:2]] for pt in shape.split()]
            else:
                u, v = elem.get("from", ""), elem.get("to", "")
                if u in nodes and v in nodes:
                    coords = [[round(nodes[u][0], 1), round(nodes[u][1], 1)], [round(nodes[v][0], 1), round(nodes[v][1], 1)]]
                else:
                    coords = []

            if len(coords) >= 2:
                for pt in coords:
                    if pt[0] < min_x: min_x = pt[0]
                    if pt[0] > max_x: max_x = pt[0]
                    if pt[1] < min_y: min_y = pt[1]
                    if pt[1] > max_y: max_y = pt[1]

                cat = categorize_edge(eid)
                lanes.append({
                    "edge_id": eid,
                    "lane_id": f"{eid}_0",
                    "category": cat,
                    "speed_kmh": round(speed, 1),
                    "allow": elem.get("allow", "rail rail_electric"),
                    "is_internal": False,
                    "coordinates": coords
                })
            elem.clear()

    print(f"    - Processed {len(lanes):,} microscopic track lanes.")
    bounds = [round(min_x, 1), round(min_y, 1), round(max_x, 1), round(max_y, 1)]

    # Buffer stop markers
    buffer_stops = []
    for nid, (nx, ny, nz) in nodes.items():
        if "_buf_" in nid:
            buffer_stops.append({
                "id": nid,
                "x": round(nx, 1),
                "y": round(ny, 1),
                "z": round(nz, 1)
            })

    output_data = {
        "bounds": bounds,
        "num_stations": len(stations),
        "num_lanes": len(lanes),
        "num_buffer_stops": len(buffer_stops),
        "lanes": lanes,
        "stations": stations,
        "buffer_stops": buffer_stops,
        "stammstrecken": graph_meta.get("stammstrecken", []),
        "regional_loops": graph_meta.get("regional_loops", []),
        "freight_outer_bypass": graph_meta.get("freight_outer_bypass", {}),
        "interchange_wye_junctions": graph_meta.get("interchange_wye_junctions", [])
    }

    return output_data

def main():
    print("=" * 80)
    print("  Railway Network Geometry Exporter (20,000+ Track Microscopic Geometry)")
    print("=" * 80)

    data = build_network_geometry()

    for out_path in [OUT_TRACKS, OUT_FRONTEND, OUT_BACKEND]:
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            print(f"[+] Successfully exported {out_path} ({os.path.getsize(out_path):,} bytes)")
        except Exception as e:
            print(f"[-] Warning: Failed to write {out_path}: {e}")

    print("=" * 80)

if __name__ == "__main__":
    main()

