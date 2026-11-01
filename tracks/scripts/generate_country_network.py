#!/usr/bin/env python3
"""
generate_country_network.py
CLI entry point for the Procedural Railway World Generation Engine.

Usage:
    python tracks/scripts/generate_country_network.py --stations 50
    python tracks/scripts/generate_country_network.py --stations 500 --seed 123
"""

import os
import sys
import argparse

# Dynamic path resolution to ensure generator package is importable
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from generator import GeneratorConfig, export_sumo_network

def main():
    parser = argparse.ArgumentParser(description="Procedural Country-Scale Railway Network Generator")
    parser.add_argument("--stations", type=int, default=50, help="Target station count (e.g. 50, 200, 500, 600)")
    parser.add_argument("--seed", type=int, default=42, help="Random generation seed for reproducible geography")
    parser.add_argument("--output-dir", type=str, default=None, help="Output directory for generated SUMO XML files")
    parser.add_argument("--quad-ratio", type=float, default=0.30, help="Ratio of trunk corridors upgraded to continuous 4-track")
    parser.add_argument("--no-preserve-core", action="store_true", help="Generate 100%% procedural stations without historic core")

    args = parser.parse_args()

    output_dir = args.output_dir
    if not output_dir:
        output_dir = os.path.join(SCRIPT_DIR, "..", "network_data")
    output_dir = os.path.abspath(output_dir)

    print(f"================================================================================")
    print(f"  Procedural Railway World Generation Engine (RailWorld Generator)")
    print(f"================================================================================")
    print(f"  Target Stations       : {args.stations}")
    print(f"  Random Seed           : {args.seed}")
    print(f"  Quad-Track Ratio      : {args.quad_ratio * 100:.0f}%")
    print(f"  Preserve Historic Core: {not args.no_preserve_core}")
    print(f"  Output Directory      : {output_dir}")
    print(f"================================================================================")

    cfg = GeneratorConfig(
        num_stations=args.stations,
        seed=args.seed,
        quad_track_hs_ratio=args.quad_ratio,
        preserve_historic_core=not args.no_preserve_core
    )

    summary = export_sumo_network(cfg, output_dir)

    print(f"\n[+] Generation Complete!")
    print(f"    - Total Settlements Synthesized : {summary['num_stations']}")
    print(f"    - Inter-Station Corridors       : {summary['num_corridors']}")
    print(f"    - Output Deliverables Generated :")
    for f in summary["output_files"]:
        print(f"      * {os.path.basename(f)} ({os.path.getsize(f):,} bytes)")
    print(f"    - Netconvert Status             : {summary['netconvert_status']}")
    print(f"================================================================================\n")

if __name__ == "__main__":
    main()
