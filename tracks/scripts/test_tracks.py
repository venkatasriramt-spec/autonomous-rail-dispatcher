#!/usr/bin/env python3
"""
test_tracks.py
Comprehensive unit & integration test suite for the custom rail infrastructure engine.

Run:
    python -m unittest tracks/scripts/test_tracks.py -v
"""

import os
import sys
import unittest

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from rail_engine import (
    DEFAULT_TERRAIN,
    TRAIN_VAL_TEST_PRESETS,
    build_national_macro_plan,
    audit_macro_plan,
    build_full_micro_network,
    slice_network_by_regions,
    PerturbationConfig,
    apply_procedural_perturbations,
)
from validate_network import validate_graph, validate_slicing_and_perturbations


class TestTracksEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.plan = build_national_macro_plan(DEFAULT_TERRAIN)
        cls.net = build_full_micro_network(DEFAULT_TERRAIN)

    def test_macro_plan_audit_clean(self) -> None:
        issues = audit_macro_plan(self.plan)
        self.assertEqual(issues["port_collisions"], [])
        self.assertEqual(issues["alignment_warnings"], [])
        self.assertEqual(issues["crossings"], [])

    def test_full_micro_graph_valid(self) -> None:
        res = validate_graph(self.net, check_crossings=True)
        self.assertTrue(res["valid"], f"Graph validation failed: {res['errors']}")
        self.assertEqual(res["stats"]["flat_crossings"], 0)
        self.assertLessEqual(res["stats"]["max_grade_pct"], 2.55)
        self.assertLessEqual(res["stats"]["max_turn_angle_deg"], 20.0)

    def test_structures_and_electrification_diversity(self) -> None:
        structs = {e["structure"] for e in self.net["edges"].values()}
        elecs = {e["electrification"] for e in self.net["edges"].values()}
        self.assertIn("tunnel", structs)
        self.assertIn("bridge", structs)
        self.assertIn("at_grade", structs)
        self.assertEqual(elecs, {"15kV_AC", "25kV_AC", "dual_15_25kV", "none"})
        neutral_edges = [e for e in self.net["edges"].values() if e.get("neutral_section")]
        self.assertGreater(len(neutral_edges), 0)
        bcp_thru = [e for e in self.net["edges"].values() if e.get("station_id") == "Border_Customs_Pass" and e["role"] == "thru"]
        self.assertGreater(len(bcp_thru), 0)
        for e in bcp_thru:
            self.assertEqual(e["electrification"], "25kV_AC")
            self.assertEqual(e["signal_system"], "ETCS_L2")
            self.assertAlmostEqual(e["max_speed_mps"], 83.33, places=1)

    def test_passing_loops_and_kopfbahnhoefe(self) -> None:
        loops = [e for e in self.net["edges"].values() if e["role"] == "passing_loop"]
        self.assertGreater(len(loops), 0)
        buffers = [n for n in self.net["nodes"].values() if n["type"] == "buffer_stop"]
        self.assertGreater(len(buffers), 10)
        xovs = [e for e in self.net["edges"].values() if e["role"] == "crossover"]
        self.assertGreater(len(xovs), 20)

    def test_zero_shot_region_slicing(self) -> None:
        for preset_name, split_map in TRAIN_VAL_TEST_PRESETS.items():
            for split_name, regs in split_map.items():
                sub = slice_network_by_regions(self.net, regs, slice_name=f"{preset_name}_{split_name}")
                self.assertGreater(len(sub["stations"]), 0)
                self.assertGreater(len(sub["boundary_portals"]), 0)
                # Zero dead ends on sliced graph
                in_set = {tr["to_edge"] for tr in sub["transitions"]}
                out_set = {tr["from_edge"] for tr in sub["transitions"]}
                self.assertEqual(len(set(sub["edges"].keys()) - in_set), 0)
                self.assertEqual(len(set(sub["edges"].keys()) - out_set), 0)

    def test_procedural_perturbations_preserve_connectivity(self) -> None:
        sp = validate_slicing_and_perturbations(self.net)
        for rep in sp["perturbations"]:
            self.assertTrue(rep["base_valid"])
            self.assertGreater(rep["closed_edges"], 0)
            self.assertGreater(rep["tsr_edges"], 0)
            num_ok, num_total = map(int, rep["active_reachable_stations"].split("/"))
            self.assertEqual(num_ok, num_total)


if __name__ == "__main__":
    unittest.main()
