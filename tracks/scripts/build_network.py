#!/usr/bin/env python3
"""
build_network.py
Main CLI to compile, validate, and export the Curated Dense National Railway Network
and its lightweight 2D/3D UI geometry cache.

Usage:
    python tracks/scripts/build_network.py
    python tracks/scripts/build_network.py --export-slices
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from typing import Any, Dict, List, Set, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from rail_engine import (
    build_full_micro_network,
    audit_macro_plan,
    build_national_macro_plan,
    generate_preset_splits,
    TRAIN_VAL_TEST_PRESETS,
)
from validate_network import validate_graph, validate_slicing_and_perturbations


def _write_json_pair_atomic(pairs: List[Tuple[str, Any]]) -> None:
    """Stages payloads and creates recoverable target backups before atomic replacement."""
    staged: List[Tuple[str, str]] = []
    backups: Dict[str, str] = {}
    replaced: List[Tuple[str, bool]] = []
    protected_backups: Set[str] = set()
    try:
        for target_path, payload in pairs:
            target_dir = os.path.dirname(os.path.abspath(target_path))
            os.makedirs(target_dir, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=target_dir)
            staged.append((tmp_path, target_path))
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f)
            if os.path.exists(target_path) and target_path not in backups:
                fd_b, bak_path = tempfile.mkstemp(prefix=".bak_", suffix=".json", dir=target_dir)
                os.close(fd_b)
                backups[target_path] = bak_path
                shutil.copy2(target_path, bak_path)

        for tmp_path, target_path in staged:
            existed = target_path in backups
            os.replace(tmp_path, target_path)
            replaced.append((target_path, existed))
    except BaseException:
        # Also catch any target whose os.replace consumed tmp_path right as an interrupt fired.
        rollback_list = list(replaced)
        seen_targets = {t for t, _ in rollback_list}
        for tmp_path, target_path in staged:
            if target_path not in seen_targets and not os.path.exists(tmp_path):
                rollback_list.append((target_path, target_path in backups))
                seen_targets.add(target_path)
        for target_path, existed in rollback_list:
            if existed:
                bak_path = backups.get(target_path)
                if bak_path:
                    protected_backups.add(bak_path)
        for target_path, existed in reversed(rollback_list):
            bak_path = backups.get(target_path)
            try:
                if existed and bak_path and os.path.exists(bak_path):
                    os.replace(bak_path, target_path)
                elif not existed and os.path.exists(target_path):
                    os.remove(target_path)
                if bak_path:
                    protected_backups.discard(bak_path)
            except Exception as restore_err:
                print(
                    f"[!] Failed to restore {target_path} (backup retained at {bak_path}): {restore_err}",
                    file=sys.stderr,
                )
        raise
    finally:
        for tmp_path, _ in staged:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
        for bak_path in backups.values():
            if bak_path not in protected_backups and os.path.exists(bak_path):
                try:
                    os.remove(bak_path)
                except OSError:
                    pass


def build_geometry_cache(net: Dict[str, Any]) -> Dict[str, Any]:
    """Builds a lightweight rendering & metadata cache directly from canonical edge fields."""
    lanes = []
    for eid, e in net["edges"].items():
        # Include forward tracks + unique station/passing_loop/crossover tracks without rendering double overlays
        if eid.endswith("_bw") and e["role"] not in ("platform", "yard", "thru", "pocket"):
            continue
        lanes.append({
            "edge_id": eid,
            "from_node": e["from_node"],
            "to_node": e["to_node"],
            "track_class": e["track_class"],
            "role": e["role"],
            "region_id": e["region_id"],
            "structure": e["structure"],
            "electrification": e["electrification"],
            "speed_kmh": round(e["max_speed_mps"] * 3.6, 1),
            "grade_pct": e["grade_pct"],
            "length_m": e["length_m"],
            "nominal_direction": e["nominal_direction"],
            "coordinates": e["geometry"],
        })

    buffer_stops = [
        {
            "id": n["id"],
            "x": round(n["x"], 1),
            "y": round(n["y"], 1),
            "z": round(n["z"], 1),
            "station_id": n.get("station_id"),
            "region_id": n["region_id"],
        }
        for n in net["nodes"].values()
        if n["type"] == "buffer_stop"
    ]
    signals = [
        {
            "id": sg["id"],
            "x": round(net["nodes"][sg["node_id"]]["x"], 1),
            "y": round(net["nodes"][sg["node_id"]]["y"], 1),
            "system": sg["system"],
            "direction_role": sg["direction_role"],
            "region_id": sg["region_id"],
        }
        for sg in net["signals"]
    ]

    return {
        "schema_version": net["schema_version"],
        "bounds": net["bounds"],
        "regions": net["regions"],
        "rivers": net["rivers"],
        "num_stations": len(net["stations"]),
        "num_junctions": len(net["junctions"]),
        "num_corridors": len(net["corridors"]),
        "num_edges": len(net["edges"]),
        "num_lanes": len(lanes),
        "num_buffer_stops": len(buffer_stops),
        "num_signals": len(signals),
        "stations": net["stations"],
        "junctions": net["junctions"],
        "corridors": [
            {
                "id": c["id"],
                "name": c["name"],
                "region_id": c["region_id"],
                "profile": c["profile"],
                "num_tracks": c["num_tracks"],
                "line_group": c["line_group"],
                "length_m": c["length_m"],
            }
            for c in net["corridors"]
        ],
        "lanes": lanes,
        "buffer_stops": buffer_stops,
        "signals": signals,
        "turmbahnhof_transfers": net["turmbahnhof_transfers"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build & Validate Curated Dense National Rail Network")
    parser.add_argument("--output-dir", type=str, default=None, help="Output directory (defaults to tracks/network_data)")
    parser.add_argument("--export-slices", action="store_true", help="Export preset region train/val/test slices")
    parser.add_argument("--skip-crossing-check", action="store_true", help="Skip 2D segment crossing check")
    args = parser.parse_args()

    out_dir = os.path.abspath(args.output_dir or os.path.join(SCRIPT_DIR, "..", "network_data"))
    os.makedirs(out_dir, exist_ok=True)

    t0 = time.time()
    print("=" * 80)
    print("  Autonomous Rail World - Custom Physics & Infrastructure Compiler (v2.0)")
    print("=" * 80)

    plan = build_national_macro_plan()
    macro_issues = audit_macro_plan(plan)
    fatal_macro_issues = {
        k: v for k, v in macro_issues.items() if k != "crossings" and v
    }
    if fatal_macro_issues:
        print("[!] Macro Plan Audit Issues:", json.dumps(macro_issues, indent=2))
        sys.exit(1)
    if macro_issues.get("crossings"):
        print(
            "[!] Macro Plan Crossing Advisory (deferring 3D clearance verdict to compiled-geometry validation):",
            json.dumps(macro_issues["crossings"], indent=2),
        )
    else:
        print("[+] Macro Plan Audit Passed (0 collisions, 0 alignment warnings, 0 crossings)")

    net = build_full_micro_network()
    print(f"[+] Built microscopic graph in {time.time() - t0:.2f}s:")
    print(f"    - Stations : {len(net['stations'])}")
    print(f"    - Junctions: {len(net['junctions'])}")
    print(f"    - Corridors: {len(net['corridors'])}")
    print(f"    - Nodes    : {len(net['nodes']):,}")
    print(f"    - Edges    : {len(net['edges']):,}")
    print(f"    - Switches : {len(net['switches']):,}")
    print(f"    - Signals  : {len(net['signals']):,}")
    print(f"    - Blocks   : {len(net['blocks']):,}")

    print("[*] Running full physics, geometry, crossing, and reachability validation...")
    val = validate_graph(net, check_crossings=not args.skip_crossing_check)
    print(f"    - Validation status: {'PASSED' if val['valid'] else 'FAILED'}")
    print(f"    - Stats: {json.dumps(val['stats'])}")
    if val["warnings"]:
        for w in val["warnings"]:
            print(f"    [!] Warning: {w}")
    if not val["valid"]:
        for err in val["errors"]:
            print(f"    [X] ERROR: {err}")
        sys.exit(1)

    print("[*] Validating zero-shot region slicing & procedural track perturbations...")
    sp_res = validate_slicing_and_perturbations(net)
    for k, srep in sp_res["slices"].items():
        print(f"    - Slice {k}: {srep['stations']} stns, {srep['edges']} edges, portals={srep['boundary_portals']}, comps={srep['components']}, dead=({srep['dead_out']},{srep['dead_in']})")
    for prep in sp_res["perturbations"]:
        print(f"    - Perturb seed={prep['seed']}: closed={prep['closed_edges']}, TSR={prep['tsr_edges']}, 1-trk={prep['forced_single_track_spans']}, quad->dual={prep['degraded_quad_spans']}, reachable={prep['active_reachable_stations']}, valid={prep['base_valid']}")
    if not sp_res["valid"]:
        for err in sp_res["errors"]:
            print(f"    [X] SLICE/PERTURB ERROR: {err}")
        sys.exit(1)

    # Generate geometry cache and stage both files atomically before replacing existing outputs
    net_path = os.path.join(out_dir, "rail_network.json")
    geom_path = os.path.join(out_dir, "network_geometry.json")
    geom_cache = build_geometry_cache(net)
    _write_json_pair_atomic([(net_path, net), (geom_path, geom_cache)])

    print(f"[+] Wrote {net_path} ({os.path.getsize(net_path):,} bytes)")
    print(f"[+] Wrote {geom_path} ({os.path.getsize(geom_path):,} bytes)")

    if args.export_slices:
        slices_dir = os.path.join(out_dir, "slices")
        os.makedirs(slices_dir, exist_ok=True)
        for preset_name in TRAIN_VAL_TEST_PRESETS:
            splits = generate_preset_splits(net, preset_name)
            slice_pairs = [
                (os.path.join(slices_dir, f"{preset_name}_{split_name}.json"), sub_net)
                for split_name, sub_net in splits.items()
            ]
            _write_json_pair_atomic(slice_pairs)
            for sp_path, _ in slice_pairs:
                print(f"[+] Exported slice {sp_path} ({os.path.getsize(sp_path):,} bytes)")

    print(f"[+] Total build & validation time: {time.time() - t0:.2f}s")
    print("=" * 80)


if __name__ == "__main__":
    main()
