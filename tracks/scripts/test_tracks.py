#!/usr/bin/env python3
"""
test_tracks.py
Comprehensive unit & integration test suite for the custom rail infrastructure engine.

Run:
    python -m unittest tracks/scripts/test_tracks.py -v
"""

import copy
import math
import os
import sys
import tempfile
import unittest
from collections import defaultdict
from typing import Optional
from unittest import mock

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from build_network import _write_json_pair_atomic
from rail_engine import (
    DEFAULT_TERRAIN,
    TRAIN_VAL_TEST_PRESETS,
    TRACK_PROFILES,
    TURNOUT_SPECS,
    StationSpec,
    WyeLegSpec,
    JunctionSpec,
    IntermediateStopSpec,
    CorridorSpec,
    NationalMacroPlan,
    MicroNetworkBuilder,
    compute_curve_speed_mps,
    get_port_pose,
    build_national_macro_plan,
    audit_macro_plan,
    build_full_micro_network,
    slice_network_by_regions,
    PerturbationConfig,
    PerturbationReport,
    apply_procedural_perturbations,
)
from rail_engine.geometry import (
    clean_sliced_polyline,
    compute_polyline_lengths,
    generate_tangent_spline,
    generate_quintic_turnout_offset,
    offset_polyline,
    slice_polyline,
    solve_vertical_profile,
    segment_intersection_min_dz,
    shared_edge_interior_min_dz,
)
from rail_engine.micro_builder import _graduated_splits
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
        for e in neutral_edges:
            self.assertNotEqual(e["electrification"], "none")
        non_elec_neutral = [
            tr for tr in self.net["transitions"]
            if tr.get("neutral_section")
            and "none" in (
                self.net["edges"][tr["from_edge"]]["electrification"],
                self.net["edges"][tr["to_edge"]]["electrification"],
            )
        ]
        self.assertEqual(non_elec_neutral, [])
        bcp_thru = [e for e in self.net["edges"].values() if e.get("station_id") == "Border_Customs_Pass" and e["role"] == "thru"]
        self.assertGreater(len(bcp_thru), 0)
        for e in bcp_thru:
            self.assertEqual(e["electrification"], "25kV_AC")
            self.assertEqual(e["signal_system"], "ETCS_L2")
            self.assertAlmostEqual(e["max_speed_mps"], 83.33, places=1)

    def test_passing_loops_and_kopfbahnhoefe(self) -> None:
        loops = [e for e in self.net["edges"].values() if e["role"] == "passing_loop"]
        self.assertGreater(len(loops), 0)
        siding_max = TRACK_PROFILES["siding"].max_grade_pct
        for e in loops:
            self.assertLessEqual(e["max_segment_grade_pct"], siding_max + 1e-6, e["id"])
        buffers = [n for n in self.net["nodes"].values() if n["type"] == "buffer_stop"]
        self.assertGreater(len(buffers), 10)
        xovs = [e for e in self.net["edges"].values() if e["role"] == "crossover"]
        self.assertGreater(len(xovs), 20)
        home_r_edges = [e for eid, e in self.net["edges"].items() if "_R_hA_fw" in eid]
        self.assertGreater(len(home_r_edges), 0)
        for e in home_r_edges:
            self.assertGreaterEqual(e["length_m"], 120.0, e["id"])
        throat_sw = [sw for sw in self.net["switches"] if sw["turnout_type"] == "throat_turnout"]
        self.assertGreater(len(throat_sw), 0)
        throat_divs = {tr["max_speed_mps"] for tr in self.net["transitions"] if "_xsf" in tr["to_edge"] or "_xsf" in tr["from_edge"]}
        self.assertEqual(throat_divs, {TURNOUT_SPECS["throat_turnout"].diverging_speed_mps})

    def test_zero_shot_region_slicing(self) -> None:
        for preset_name, split_map in TRAIN_VAL_TEST_PRESETS.items():
            for split_name, regs in split_map.items():
                sub = slice_network_by_regions(self.net, regs, slice_name=f"{preset_name}_{split_name}")
                self.assertGreater(len(sub["stations"]), 0)
                self.assertGreater(len(sub["boundary_portals"]), 0)
                # Zero unexpected dead ends on routable edges in sliced graph
                in_set = {tr["to_edge"] for tr in sub["transitions"]}
                out_set = {tr["from_edge"] for tr in sub["transitions"]}
                routable_in = {
                    eid for eid, e in sub["edges"].items()
                    if e.get("routable", True) and e.get("boundary_portal_role") != "external_source"
                }
                routable_out = {
                    eid for eid, e in sub["edges"].items()
                    if e.get("routable", True) and e.get("boundary_portal_role") != "external_sink"
                }
        self.assertEqual(len(routable_in - in_set), 0)
        self.assertEqual(len(routable_out - out_set), 0)
        sub_coastal = slice_network_by_regions(
            self.net,
            TRAIN_VAL_TEST_PRESETS["coastal_industrial_split"]["test"],
            slice_name="coastal_test_policy",
        )
        res_coastal = validate_graph(sub_coastal, check_crossings=False, expected_components=sub_coastal["station_components"])
        self.assertTrue(res_coastal["valid"], res_coastal["errors"])

    def test_procedural_perturbations_preserve_connectivity(self) -> None:
        sp = validate_slicing_and_perturbations(self.net)
        self.assertTrue(sp["valid"], f"Slicing/perturbation validation failed: {sp['errors']}")
        for rep in sp["perturbations"]:
            self.assertTrue(rep["base_valid"])
            self.assertGreater(rep["closed_edges"], 0)
            self.assertGreater(rep["tsr_edges"], 0)
            num_ok, num_total = map(int, rep["active_reachable_stations"].split("/"))
            self.assertEqual(num_ok, num_total)
            ret_ok, ret_total = map(int, rep["active_return_stations"].split("/"))
            self.assertEqual(ret_ok, ret_total)

    def test_perturbations_deterministic_same_seed(self) -> None:
        net_a = copy.deepcopy(self.net)
        net_b = copy.deepcopy(self.net)
        _, rep_a = apply_procedural_perturbations(net_a, PerturbationConfig(seed=123))
        _, rep_b = apply_procedural_perturbations(net_b, PerturbationConfig(seed=123))
        self.assertEqual(rep_a.closed_edges, rep_b.closed_edges)
        self.assertEqual(rep_a.tsr_edges, rep_b.tsr_edges)
        self.assertEqual(rep_a.closed_platforms, rep_b.closed_platforms)
        self.assertEqual(rep_a.degraded_quad_spans, rep_b.degraded_quad_spans)
        self.assertEqual(rep_a.forced_single_track_spans, rep_b.forced_single_track_spans)

    def test_crossover_switches_and_block_resources(self) -> None:
        sw_ids = {sw["id"] for sw in self.net["switches"]}
        # Expect corridor crossover switch inventory (2-track & 4-track)
        self.assertTrue(any("_x0_1A_sw" in sid for sid in sw_ids))
        self.assertTrue(any("_qx0_T0_A_sw" in sid for sid in sw_ids))

        blk_by_id = {b["id"]: b for b in self.net["blocks"]}
        for b in self.net["blocks"]:
            self.assertIn("resource_id", b)
            self.assertIn("reverse_block_id", b)
            rev_id = b["reverse_block_id"]
            self.assertIn(rev_id, blk_by_id)
            rev_b = blk_by_id[rev_id]
            self.assertEqual(b["resource_id"], rev_b["resource_id"])
            self.assertEqual(b["reverse_block_edges"], rev_b["edge_ids"])

    def test_corridor_passing_loops_and_slice_integrity(self) -> None:
        gpp_loops = [
            e for e in self.net["edges"].values()
            if e.get("corridor_id") == "Gotthard_Panorama_Pass"
            and e["role"] == "passing_loop"
            and "_sid_" in e["id"]
            and e["id"].endswith("_fw")
        ]
        self.assertEqual(len(gpp_loops), 1)
        sub = slice_network_by_regions(self.net, ["alpine_highlands"], slice_name="alpine_only")
        for c in sub["corridors"]:
            for eid in c["edge_ids"]:
                self.assertIn(eid, sub["edges"])

    def test_junction_stem_nominal_direction(self) -> None:
        junc = next(j for j in self.plan.junctions.values() if any(lg.num_tracks >= 2 for lg in j.legs))
        leg = next(lg for lg in junc.legs if lg.num_tracks >= 2)
        rad = math.radians(leg.out_angle_deg)
        ux, uy = math.cos(rad), math.sin(rad)
        nLx, nLy = -uy, ux
        stem_edges = [
            e for e in self.net["edges"].values()
            if e.get("junction_id") == junc.id
            and f"{junc.id}_{leg.leg_name}_st" in e["id"]
        ]
        self.assertGreater(len(stem_edges), 0)
        inward_nominal = []
        for e in stem_edges:
            if not e["nominal_direction"]:
                continue
            p0 = e["geometry"][0]
            p1 = e["geometry"][-1]
            mx = 0.5 * (p0[0] + p1[0]) - junc.x
            my = 0.5 * (p0[1] + p1[1]) - junc.y
            off_along_leg_left = mx * nLx + my * nLy
            d_rad = (p1[0] - p0[0]) * ux + (p1[1] - p0[1]) * uy
            if d_rad < 0:
                inward_nominal.append(e["id"])
                self.assertGreater(off_along_leg_left, 0.0)
        self.assertGreater(len(inward_nominal), 0)

    def test_wye_and_network_non_reversal_transitions_smooth(self) -> None:
        nodes = self.net["nodes"]
        edges = self.net["edges"]
        non_rev = [tr for tr in self.net["transitions"] if "reversal" not in tr["type"]]
        self.assertGreater(len(non_rev), 0)

        wye_chord_trs = [
            tr for tr in non_rev
            if nodes[tr["node_id"]].get("junction_id")
            or edges[tr["from_edge"]].get("junction_id")
            or edges[tr["to_edge"]].get("junction_id")
            or "_ch_" in tr["from_edge"]
            or "_ch_" in tr["to_edge"]
        ]
        self.assertGreater(len(wye_chord_trs), 0)
        for tr in wye_chord_trs:
            self.assertLessEqual(
                tr["turn_angle_deg"],
                5.0,
                f"Wye/chord transition kink {tr['turn_angle_deg']} deg at {tr['node_id']}: "
                f"{tr['from_edge']} -> {tr['to_edge']} ({tr['type']})",
            )

        for tr in non_rev:
            self.assertLessEqual(
                tr["turn_angle_deg"],
                5.0,
                f"Non-reversal transition kink {tr['turn_angle_deg']} deg at {tr['node_id']}: "
                f"{tr['from_edge']} -> {tr['to_edge']} ({tr['type']})",
            )

    def test_wye_junction_switches_registered_and_multi_chord(self) -> None:
        self.assertEqual(len(self.net["junctions"]), 29)
        nodes = self.net["nodes"]
        edges = self.net["edges"]

        by_node = defaultdict(list)
        tr_keys = set()
        for tr in self.net["transitions"]:
            tr_keys.add((tr["node_id"], tr["from_edge"], tr["to_edge"]))
            if "reversal" not in tr["type"]:
                by_node[tr["node_id"]].append(tr)

        branching_wye_nodes = []
        for nid in sorted(nodes):
            n = nodes[nid]
            if not n.get("junction_id") or n["type"] != "switch":
                continue
            out_by_from = defaultdict(list)
            in_by_to = defaultdict(list)
            for tr in by_node[nid]:
                out_by_from[tr["from_edge"]].append(tr)
                in_by_to[tr["to_edge"]].append(tr)
            if any(len(v) > 1 for v in out_by_from.values()) or any(len(v) > 1 for v in in_by_to.values()):
                branching_wye_nodes.append(nid)

        self.assertEqual(len(branching_wye_nodes), 169)

        sw_by_node = {}
        for sw in self.net["switches"]:
            self.assertNotIn(sw["node_id"], sw_by_node, f"Duplicate switch registration for node {sw['node_id']}")
            sw_by_node[sw["node_id"]] = sw

        required_keys = (
            "id", "node_id", "region_id", "stem_edge_id", "normal_edge_id", "diverging_edge_id",
            "turnout_type", "normal_speed_mps", "diverging_speed_mps", "frog_ratio",
            "station_id", "junction_id", "corridor_id",
        )
        for nid in branching_wye_nodes:
            self.assertIn(nid, sw_by_node, f"Branching Wye switch node {nid} missing from net['switches']")
            sw = sw_by_node[nid]
            for key in required_keys:
                self.assertIn(key, sw, f"Switch {sw.get('id')} missing key {key}")
            self.assertEqual(sw["junction_id"], nodes[nid]["junction_id"])
            self.assertEqual(sw["region_id"], nodes[nid]["region_id"])
            self.assertIn(sw["turnout_type"], TURNOUT_SPECS)

            stem = sw["stem_edge_id"]
            norm = sw["normal_edge_id"]
            div = sw["diverging_edge_id"]
            self.assertEqual(edges[stem]["to_node"], nid)
            self.assertEqual(edges[norm]["from_node"], nid)
            self.assertEqual(edges[div]["from_node"], nid)
            self.assertIn((nid, stem, norm), tr_keys)
            self.assertIn((nid, stem, div), tr_keys)

            if "diverging_edge_ids" in sw:
                self.assertGreater(len(sw["diverging_edge_ids"]), 1)
                self.assertEqual(div, sw["diverging_edge_ids"][0])
                for de in sw["diverging_edge_ids"]:
                    self.assertEqual(edges[de]["from_node"], nid)
                    self.assertIn((nid, stem, de), tr_keys)
            if "stem_edge_ids" in sw:
                self.assertGreater(len(sw["stem_edge_ids"]), 1)
                self.assertEqual(stem, sw["stem_edge_ids"][0])
                for se in sw["stem_edge_ids"]:
                    self.assertEqual(edges[se]["to_node"], nid)
                    self.assertIn((nid, se, norm), tr_keys)

        # Explicit multi-chord Wye_Alpine_Midland checks (1-to-3 nw_M switches + 1-to-2 east & sw switches)
        for nw_nid in ("Wye_Alpine_Midland_nw_M_+2_35", "Wye_Alpine_Midland_nw_M_-2_35"):
            self.assertIn(nw_nid, sw_by_node)
            sw_nw = sw_by_node[nw_nid]
            self.assertEqual(sw_nw["junction_id"], "Wye_Alpine_Midland")
            self.assertIn("diverging_edge_ids", sw_nw)
            self.assertEqual(len(sw_nw["diverging_edge_ids"]), 2)
            out_branches = [sw_nw["normal_edge_id"], *sw_nw["diverging_edge_ids"]]
            self.assertEqual(len(set(out_branches)), 3)
            for oe in out_branches:
                self.assertEqual(edges[oe]["from_node"], nw_nid)
                self.assertIn((nw_nid, sw_nw["stem_edge_id"], oe), tr_keys)

        for nid_1to2 in (
            "Wye_Alpine_Midland_east_M_+2_10",
            "Wye_Alpine_Midland_east_M_-2_10",
            "Wye_Alpine_Midland_sw_M_+2_10",
            "Wye_Alpine_Midland_sw_M_-2_10",
        ):
            self.assertIn(nid_1to2, sw_by_node)
            sw_1to2 = sw_by_node[nid_1to2]
            self.assertEqual(sw_1to2["junction_id"], "Wye_Alpine_Midland")
            self.assertNotIn("diverging_edge_ids", sw_1to2)
            self.assertNotEqual(sw_1to2["normal_edge_id"], sw_1to2["diverging_edge_id"])
            self.assertIn((nid_1to2, sw_1to2["stem_edge_id"], sw_1to2["normal_edge_id"]), tr_keys)
            self.assertIn((nid_1to2, sw_1to2["stem_edge_id"], sw_1to2["diverging_edge_id"]), tr_keys)


class TestEngineRegressions(unittest.TestCase):
    def test_slice_polyline_preserves_corners_and_full_slice(self) -> None:
        pts = [(0.0, 0.0, 0.0), (98.5, 0.0, 0.0), (100.0, 0.0, 0.0), (100.0, 2.0, 0.0), (100.0, 100.0, 0.0)]
        dists = compute_polyline_lengths(pts)
        sliced = slice_polyline(pts, dists, 0.0, dists[-1])
        self.assertIn((100.0, 0.0, 0.0), sliced)
        self.assertEqual(sliced[0], (0.0, 0.0, 0.0))
        self.assertEqual(sliced[-1], (100.0, 100.0, 0.0))
        # Collinear close samples drop cleanly
        col = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0), (100.0, 0.0, 0.0)]
        cd = compute_polyline_lengths(col)
        sc = slice_polyline(col, cd, 0.0, cd[-1])
        self.assertEqual(sc, [(0.0, 0.0, 0.0), (100.0, 0.0, 0.0)])

    def test_generate_tangent_spline_preserves_waypoints(self) -> None:
        wps = [(8.0, 0.0), (50.0, 20.0), (92.0, 0.0)]
        pts = generate_tangent_spline((0.0, 0.0), (1.0, 0.0), (100.0, 0.0), (1.0, 0.0), waypoints=wps, step_m=20.0)
        self.assertEqual(pts[0], (0.0, 0.0))
        self.assertEqual(pts[-1], (100.0, 0.0))
        for wp in wps:
            self.assertIn(wp, pts)

    def test_offset_polyline_miter_and_reversal_fallback(self) -> None:
        l_bend = [(0.0, 0.0, 0.0), (100.0, 0.0, 0.0), (100.0, 100.0, 0.0)]
        off = offset_polyline(l_bend, 2.0)
        self.assertEqual(off, [(0.0, 2.0, 0.0), (98.0, 2.0, 0.0), (98.0, 100.0, 0.0)])
        rev = [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 0.0, 0.0)]
        rev_off = offset_polyline(rev, 2.0)
        self.assertTrue(all(math.isfinite(x) and abs(x) <= 20.0 for p in rev_off for x in p))

    def test_generate_quintic_turnout_offset_endpoints_and_smoothness(self) -> None:
        c2d = generate_tangent_spline((0.0, 0.0), (1.0, 0.0), (400.0, 80.0), normalize_vec_pair := (0.98, 0.199))
        c3d = [(x, y, 0.0) for x, y in c2d]
        cd = compute_polyline_lengths(c3d)
        r_off = offset_polyline(slice_polyline(c3d, cd, 50.0, 300.0), -2.0)
        q_pts = generate_quintic_turnout_offset(c3d, cd, 50.0, 200.0, -2.0, 2.0)
        self.assertAlmostEqual(q_pts[0][0], r_off[0][0], places=2)
        self.assertAlmostEqual(q_pts[0][1], r_off[0][1], places=2)
        # Check no sharp angle kinks along turnout curve
        for i in range(1, len(q_pts) - 1):
            v1 = (q_pts[i][0] - q_pts[i - 1][0], q_pts[i][1] - q_pts[i - 1][1])
            v2 = (q_pts[i + 1][0] - q_pts[i][0], q_pts[i + 1][1] - q_pts[i][1])
            dot = (v1[0] * v2[0] + v1[1] * v2[1]) / (math.hypot(*v1) * math.hypot(*v2))
            self.assertGreater(dot, 0.99)

    def test_solve_vertical_profile_infeasibility_and_viaduct(self) -> None:
        pts_short = [(float(x), 0.0) for x in range(0, 301, 30)]
        with self.assertRaises(ValueError) as ctx:
            solve_vertical_profile(
                pts_short, 0.0, 20.0, DEFAULT_TERRAIN, max_grade_pct=2.0,
                corridor_id="Test_Corr", span_id="Test_Span",
            )
        self.assertIn("Test_Corr", str(ctx.exception))
        self.assertIn("Test_Span", str(ctx.exception))

        pts_long = [(float(x), 0.0) for x in range(0, 2001, 50)]
        v3d, _ = solve_vertical_profile(
            pts_long, 0.0, 0.0, DEFAULT_TERRAIN, max_grade_pct=2.0,
            flat_apron_m=60.0, elevated_offset_m=8.0, corridor_id="Via", span_id="Via_s1",
        )
        self.assertAlmostEqual(v3d[0][2], 0.0, places=2)
        self.assertAlmostEqual(v3d[-1][2], 0.0, places=2)
        self.assertGreaterEqual(max(p[2] for p in v3d), 8.0)

        with self.assertRaises(ValueError):
            solve_vertical_profile(
                [(float(x), 0.0) for x in range(0, 401, 40)], 0.0, 0.0, DEFAULT_TERRAIN,
                max_grade_pct=2.0, elevated_offset_m=20.0, corridor_id="TooSteep", span_id="s1",
            )

    def test_terrain_coastal_blend_continuous(self) -> None:
        zs = [DEFAULT_TERRAIN.elevation(float(x), 90000.0) for x in range(-51000, -41000, 100)]
        max_step = max(abs(zs[i + 1] - zs[i]) for i in range(len(zs) - 1))
        self.assertLess(max_step, 1.0)

    def test_graduated_splits_and_transition_speed_cap(self) -> None:
        self.assertEqual(_graduated_splits(1200.0, 800.0, 1600.0), [0.0, 1200.0])
        sp = _graduated_splits(4000.0, 800.0, 1600.0)
        lens = [sp[i + 1] - sp[i] for i in range(len(sp) - 1)]
        self.assertTrue(all(800.0 - 1e-6 <= l <= 1600.0 + 1e-6 for l in lens))

        stA = StationSpec("CapA", "A", "town", "capital_metro", 0.0, 0.0, 0.0, 180.0, 2, is_terminal=True)
        stB = StationSpec("CapB", "B", "town", "capital_metro", 2000.0, 0.0, 0.0, 0.0, 2, is_terminal=True)
        plan = NationalMacroPlan({"CapA": stA, "CapB": stB}, {}, [CorridorSpec("C_cap", "Cap", "capital_metro", "CapA:back", "CapB:back", "regional", 2)], [])
        b = MicroNetworkBuilder(plan, DEFAULT_TERRAIN)
        b.build()
        e1_fw, e1_bw = b._add_edge_pair(
            "cap_test_1",
            b._add_node("cap_n0", (0.0, 0.0, 0.0), "signal", "capital_metro"),
            b._add_node("cap_n1", (200.0, 0.0, 0.0), "signal", "capital_metro"),
            [(0.0, 0.0, 0.0), (200.0, 0.0, 0.0)],
            TRACK_PROFILES["siding"], "mainline", "capital_metro",
        )
        e2_fw, _ = b._add_edge_pair(
            "cap_test_2",
            "cap_n1",
            b._add_node("cap_n2", (400.0, 0.0, 0.0), "signal", "capital_metro"),
            [(200.0, 0.0, 0.0), (400.0, 0.0, 0.0)],
            TRACK_PROFILES["regional"], "mainline", "capital_metro",
        )
        b._add_transition("cap_n1", e1_fw, e2_fw, "through", max_speed_mps=99.0)
        b._add_transition("cap_n1", e1_fw, e1_bw, "buffer_reversal", max_speed_mps=0.0)
        self.assertEqual(b.transitions[-2]["max_speed_mps"], b.edges[e1_fw]["max_speed_mps"])
        self.assertEqual(b.transitions[-1]["max_speed_mps"], 0.0)

    def test_micro_builder_rebuild_independent(self) -> None:
        stA = StationSpec("StA", "A", "town", "capital_metro", 0.0, 0.0, 0.0, 180.0, 2, is_terminal=True)
        stB = StationSpec("StB", "B", "town", "capital_metro", 2000.0, 0.0, 0.0, 0.0, 2, is_terminal=True)
        cAB = CorridorSpec("C_AB", "AB", "capital_metro", "StA:back", "StB:back", "regional", 2)
        plan = NationalMacroPlan({"StA": stA, "StB": stB}, {}, [cAB], [])
        builder = MicroNetworkBuilder(plan, DEFAULT_TERRAIN)
        g1 = builder.build()
        g1_nodes_snap = copy.deepcopy(g1["nodes"])
        g2 = builder.build()
        self.assertEqual(g1["nodes"], g1_nodes_snap)
        for key in ("nodes", "edges", "switches", "signals", "corridors", "transitions", "blocks", "stations", "junctions"):
            self.assertIsNot(g1[key], g2[key])
        self.assertEqual(len(g1["nodes"]), len(g2["nodes"]))
        self.assertEqual(len(g1["edges"]), len(g2["edges"]))
        self.assertEqual(len(g1["switches"]), len(g2["switches"]))
        self.assertEqual(len(g1["signals"]), len(g2["signals"]))
        self.assertEqual(len(g1["corridors"]), len(g2["corridors"]))
        # Revising plan attributes and calling build() must refresh portals & track counts
        cAB.num_tracks = 1
        cAB.profile = "branch"
        g3 = builder.build()
        self.assertEqual(g3["corridors"][0]["num_tracks"], 1)
        self.assertEqual(len(g3["stations"][0]["back_portal_nodes"]), 1)

    def test_unidirectional_corridor_and_two_track_mixed_spacing(self) -> None:
        # Closed cyclic 1-way corridors across mixed 2-track spacings (freight 4.2m -> regional 4.0m)
        stA = StationSpec("SA", "A", "town", "capital_metro", 0.0, 0.0, 0.0, -90.0, 2, is_terminal=False)
        jC = JunctionSpec(
            "JC", "C", "capital_metro", 0.0, 2500.0, 0.0,
            legs=[
                WyeLegSpec("south", -90.0, 2, "freight", 600.0),
                WyeLegSpec("east", 0.0, 2, "regional", 600.0),
            ],
            connected_pairs=[("south", "east")],
        )
        stB = StationSpec("SB", "B", "town", "capital_metro", 2500.0, 2500.0, 0.0, 0.0, 2, is_terminal=False)
        c1 = CorridorSpec("C_AC", "AC", "capital_metro", "SA:back", "JC:south", "regional", 2, bidirectional=False)
        c2 = CorridorSpec("C_CB", "CB", "capital_metro", "JC:east", "SB:back", "regional", 2, bidirectional=False)
        c3 = CorridorSpec(
            "C_BA", "BA", "capital_metro", "SB:front", "SA:front", "regional", 2, bidirectional=False,
            waypoints=[(3200.0, 1500.0), (2000.0, -1600.0)],
        )
        plan = NationalMacroPlan({"SA": stA, "SB": stB}, {"JC": jC}, [c1, c2, c3], [])
        net = MicroNetworkBuilder(plan, DEFAULT_TERRAIN).build()
        c_ac = next(c for c in net["corridors"] if c["id"] == "C_AC")
        self.assertFalse(c_ac["bidirectional"])
        non_routable = [eid for eid in c_ac["edge_ids"] if not net["edges"][eid]["routable"]]
        self.assertGreater(len(non_routable), 0)
        res = validate_graph(net, check_crossings=False)
        self.assertTrue(res["valid"], res["errors"])

        # Open non-cyclic unidirectional corridor must be rejected cleanly
        tA = StationSpec("TA", "TA", "town", "capital_metro", 0.0, 0.0, 0.0, 180.0, 2, is_terminal=True)
        tB = StationSpec("TB", "TB", "town", "capital_metro", 4000.0, 0.0, 0.0, 0.0, 2, is_terminal=True)
        jOpen = JunctionSpec(
            "JO", "JO", "capital_metro", 2000.0, 0.0, 0.0,
            legs=[
                WyeLegSpec("west", 180.0, 2, "freight", 600.0),
                WyeLegSpec("east", 0.0, 2, "regional", 600.0),
                WyeLegSpec("south", -90.0, 1, "branch", 600.0),
            ],
            connected_pairs=[("west", "east")],
        )
        open_plan = NationalMacroPlan(
            {"TA": tA, "TB": tB},
            {"JO": JunctionSpec("JO", "JO", "capital_metro", 2000.0, 0.0, 0.0, jOpen.legs[:2], [("west", "east")])},
            [
                CorridorSpec("O1", "O1", "capital_metro", "TA:back", "JO:west", "regional", 2, bidirectional=False),
                CorridorSpec("O2", "O2", "capital_metro", "JO:east", "TB:back", "regional", 2),
            ],
            [],
        )
        with self.assertRaises(ValueError):
            MicroNetworkBuilder(open_plan, DEFAULT_TERRAIN).build()

        # Reject track-count mismatch (2-track corridor attached to 1-track leg)
        stE = StationSpec("SE", "E", "town", "capital_metro", 2000.0, -2000.0, 0.0, -90.0, 2, is_terminal=True)
        bad_plan = NationalMacroPlan(
            {"TA": tA, "TB": tB, "SE": stE},
            {"JO": jOpen},
            [
                CorridorSpec("O1", "O1", "capital_metro", "TA:back", "JO:west", "regional", 2),
                CorridorSpec("O2", "O2", "capital_metro", "JO:east", "TB:back", "regional", 2),
                CorridorSpec("Bad", "Bad", "capital_metro", "JO:south", "SE:back", "regional", 2),
            ],
            [],
        )
        with self.assertRaises(ValueError):
            MicroNetworkBuilder(bad_plan, DEFAULT_TERRAIN).build()

    def test_single_track_multi_passing_loops(self) -> None:
        stA = StationSpec("ML_A", "A", "town", "capital_metro", 0.0, 0.0, 0.0, 180.0, 2, is_terminal=True, electrification="none")
        stB = StationSpec("ML_B", "B", "town", "capital_metro", 5000.0, 0.0, 0.0, 0.0, 2, is_terminal=True, electrification="none")
        c_ml = CorridorSpec("C_ML", "ML", "capital_metro", "ML_A:back", "ML_B:back", "branch", 1, passing_loops=2)
        net = MicroNetworkBuilder(NationalMacroPlan({"ML_A": stA, "ML_B": stB}, {}, [c_ml], []), DEFAULT_TERRAIN).build()
        sid_edges = [e for e in net["edges"].values() if e["role"] == "passing_loop" and "_sid_fw" in e["id"]]
        self.assertEqual(len(sid_edges), 2)
        res = validate_graph(net, check_crossings=False)
        self.assertTrue(res["valid"], res["errors"])

    def test_get_port_pose_and_audit_macro_plan(self) -> None:
        stA = StationSpec("SA", "A", "town", "capital_metro", 0.0, 0.0, 0.0, 180.0, 2, is_terminal=True, turmbahnhof_group="G1")
        stB = StationSpec("SB", "B", "town", "capital_metro", 2000.0, 0.0, 0.0, 0.0, 2, is_terminal=True)
        stC = StationSpec("SC", "C", "town", "capital_metro", 0.0, 0.0, 0.0, 90.0, 2, is_terminal=True, turmbahnhof_group="G1")
        stD = StationSpec("SD", "D", "town", "capital_metro", 1000.0, 0.0, 0.0, 0.0, 2, is_terminal=True)
        c_ab = CorridorSpec("AB", "AB", "capital_metro", "SA:back", "SB:back", "branch", 1)
        c_cd = CorridorSpec("CD", "CD", "capital_metro", "SC:back", "SD:back", "regional", 2)
        plan = NationalMacroPlan({"SA": stA, "SB": stB, "SC": stC, "SD": stD}, {}, [c_ab, c_cd], [])
        self.assertEqual(get_port_pose(plan, "SA:back")[4], 1)
        issues = audit_macro_plan(plan)
        self.assertGreater(len(issues["crossings"]), 0)

    def test_perturbations_quad_dual_bidirectional_and_tsr(self) -> None:
        # Build minimal graph with unidirectional bypass + sole return bridge between S1 and S2, plus asymmetric TSR
        net = {
            "stations": [
                {"id": "S1", "platform_edge_ids": ["s1_fw", "s1_bw"], "yard_edge_ids": []},
                {"id": "S2", "platform_edge_ids": ["s2_fw", "s2_bw"], "yard_edge_ids": []},
            ],
            "corridors": [{"id": "C_main", "num_tracks": 2, "line_group": "mainline"}],
            "edges": {
                "s1_fw": {"id": "s1_fw", "station_id": "S1", "role": "platform", "nominal_direction": True, "reverse_edge_id": "s1_bw", "max_speed_mps": 20.0},
                "s1_bw": {"id": "s1_bw", "station_id": "S1", "role": "platform", "nominal_direction": False, "reverse_edge_id": "s1_fw", "max_speed_mps": 20.0},
                "s2_fw": {"id": "s2_fw", "station_id": "S2", "role": "platform", "nominal_direction": True, "reverse_edge_id": "s2_bw", "max_speed_mps": 20.0},
                "s2_bw": {"id": "s2_bw", "station_id": "S2", "role": "platform", "nominal_direction": False, "reverse_edge_id": "s2_fw", "max_speed_mps": 20.0},
                # Sole return bridge candidate marked under C_main:
                "b_TR_fw": {"id": "b_TR_fw", "corridor_id": "C_main", "role": "mainline", "nominal_direction": True, "reverse_edge_id": "b_TR_bw", "max_speed_mps": 30.0},
                "b_TR_bw": {"id": "b_TR_bw", "corridor_id": "C_main", "role": "mainline", "nominal_direction": False, "reverse_edge_id": "b_TR_fw", "max_speed_mps": 18.0},
                "bypass_fw": {"id": "bypass_fw", "role": "mainline", "nominal_direction": True, "reverse_edge_id": "bypass_bw", "max_speed_mps": 30.0},
                "bypass_bw": {"id": "bypass_bw", "role": "mainline", "nominal_direction": False, "reverse_edge_id": "bypass_fw", "max_speed_mps": 18.0},
            },
            "transitions": [
                {"from_edge": "s1_fw", "to_edge": "bypass_fw"},
                {"from_edge": "bypass_fw", "to_edge": "s2_fw"},
                {"from_edge": "s2_fw", "to_edge": "b_TR_bw"},
                {"from_edge": "b_TR_bw", "to_edge": "s1_fw"},
                {"from_edge": "s1_fw", "to_edge": "b_TR_fw"},
                {"from_edge": "b_TR_fw", "to_edge": "s2_fw"},
            ],
        }
        p_net, rep = apply_procedural_perturbations(
            net,
            PerturbationConfig(seed=7, single_track_outage_prob=1.0, tsr_prob=1.0, tsr_speed_range_mps=(24.0, 25.0), ensure_station_connectivity=True),
        )
        # Forward reachability survived closure of b_TR via bypass, but return reachability needed b_TR_bw -> reverted!
        self.assertEqual(rep.closed_edges, [])
        self.assertGreater(rep.reverted_for_connectivity, 0)
        # Reverse edge had max_speed=18.0 < TSR(24..25), so only fw gets tsr_restricted!
        self.assertEqual(p_net["edges"]["b_TR_fw"]["operational_status"], "tsr_restricted")
        self.assertEqual(p_net["edges"]["b_TR_bw"]["operational_status"], "open")
        self.assertNotIn("b_TR_bw", rep.tsr_edges)

    def test_slicing_order_independent_scc(self) -> None:
        # One-way connection S_b -> S_a (no return): order must still yield two singleton SCCs [['S_a'], ['S_b']]
        base = {
            "schema_version": "2.0.0",
            "standards": {},
            "regions": {"r1": {}},
            "stations": [
                {"id": "S_b", "region_id": "r1", "platform_edge_ids": [], "thru_edge_ids": ["e_b"]},
                {"id": "S_a", "region_id": "r1", "platform_edge_ids": [], "pocket_edge_ids": ["e_a"]},
            ],
            "junctions": [],
            "corridors": [{"id": "C1", "region_id": "r1", "edge_ids": ["e_b", "e_link", "e_a", "e_missing"]}],
            "nodes": {
                "n0": {"id": "n0", "region_id": "r1", "type": "signal", "x": 0, "y": 0, "z": 0},
                "n1": {"id": "n1", "region_id": "r1", "type": "signal", "x": 100, "y": 0, "z": 0},
                "n2": {"id": "n2", "region_id": "r1", "type": "signal", "x": 200, "y": 0, "z": 0},
                "n3": {"id": "n3", "region_id": "r1", "type": "signal", "x": 300, "y": 0, "z": 0},
            },
            "edges": {
                "e_b": {"id": "e_b", "from_node": "n0", "to_node": "n1", "station_id": "S_b", "routable": True},
                "e_link": {"id": "e_link", "from_node": "n1", "to_node": "n2", "routable": True},
                "e_a": {"id": "e_a", "from_node": "n2", "to_node": "n3", "station_id": "S_a", "routable": True},
            },
            "transitions": [
                {"node_id": "n1", "from_edge": "e_b", "to_edge": "e_link"},
                {"node_id": "n2", "from_edge": "e_link", "to_edge": "e_a"},
            ],
            "switches": [],
            "signals": [],
            "blocks": [],
        }
        sub = slice_network_by_regions(base, ["r1"], slice_name="scc_test")
        self.assertEqual(sub["station_components"], [["S_a"], ["S_b"]])
        self.assertEqual(sub["corridors"][0]["edge_ids"], ["e_b", "e_link", "e_a"])

    def test_validate_graph_edge_cases(self) -> None:
        # 1. Missing reverse_edge_id field on reverse target should not crash validate_graph
        bad_net = {
            "stations": [{"id": "S1", "platform_edge_ids": [], "yard_edge_ids": ["e_fw"], "electrification": "15kV_AC"}],
            "nodes": {"n0": {"id": "n0", "type": "signal"}, "n1": {"id": "n1", "type": "signal"}},
            "edges": {
                "e_fw": {"id": "e_fw", "from_node": "n0", "to_node": "n1", "reverse_edge_id": "e_bw", "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "yard", "grade_pct": 0.0, "track_class": "siding", "max_speed_mps": 10.0, "min_radius_m": None, "electrification": "15kV_AC", "station_id": "S1"},
                "e_bw": {"id": "e_bw", "from_node": "n1", "to_node": "n0", "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "yard", "grade_pct": 0.0, "track_class": "siding", "max_speed_mps": 10.0, "min_radius_m": None, "electrification": "15kV_AC", "station_id": "S1"},
            },
            "transitions": [], "signals": [], "switches": [],
        }
        res = validate_graph(bad_net, check_crossings=False)
        self.assertTrue(any("reverse symmetry broken" in e for e in res["errors"]))
        # 2. Degenerate XY vertical segment dz check
        dz_hit = segment_intersection_min_dz((0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (5.0, 0.0, 2.0), (5.0, 0.0, 8.0))
        self.assertAlmostEqual(dz_hit, 2.0)
        dz_cross = segment_intersection_min_dz((0.0, 0.0, 5.0), (10.0, 0.0, 5.0), (5.0, 0.0, 0.0), (5.0, 0.0, 10.0))
        self.assertAlmostEqual(dz_cross, 0.0)
        # 3. All-diesel seed_edge fallback prefers routable station platform/yard over non-routable/arbitrary edges
        diesel_net = {
            "stations": [
                {"id": "S1", "platform_edge_ids": ["p1_fw"], "yard_edge_ids": [], "electrification": "none"},
                {"id": "S2", "platform_edge_ids": ["p2_fw"], "yard_edge_ids": [], "electrification": "none"},
            ],
            "nodes": {"n0": {"id": "n0", "type": "signal"}, "n1": {"id": "n1", "type": "signal"}, "n2": {"id": "n2", "type": "signal"}, "n3": {"id": "n3", "type": "signal"}},
            "edges": {
                "dead_first": {"id": "dead_first", "from_node": "n2", "to_node": "n3", "reverse_edge_id": "dead_first_r", "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "mainline", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 25.0, "min_radius_m": None, "electrification": "none", "routable": False},
                "dead_first_r": {"id": "dead_first_r", "from_node": "n3", "to_node": "n2", "reverse_edge_id": "dead_first", "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "mainline", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 25.0, "min_radius_m": None, "electrification": "none", "routable": False},
                "p1_fw": {"id": "p1_fw", "from_node": "n0", "to_node": "n1", "reverse_edge_id": "p1_bw", "length_m": 200.0, "max_segment_grade_pct": 0.0, "role": "platform", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none", "station_id": "S1", "routable": True},
                "p1_bw": {"id": "p1_bw", "from_node": "n1", "to_node": "n0", "reverse_edge_id": "p1_fw", "length_m": 200.0, "max_segment_grade_pct": 0.0, "role": "platform", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none", "station_id": "S1", "routable": True},
                "p2_fw": {"id": "p2_fw", "from_node": "n1", "to_node": "n0", "reverse_edge_id": "p2_bw", "length_m": 200.0, "max_segment_grade_pct": 0.0, "role": "platform", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none", "station_id": "S2", "routable": True},
                "p2_bw": {"id": "p2_bw", "from_node": "n0", "to_node": "n1", "reverse_edge_id": "p2_fw", "length_m": 200.0, "max_segment_grade_pct": 0.0, "role": "platform", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none", "station_id": "S2", "routable": True},
            },
            "transitions": [
                {"node_id": "n1", "from_edge": "p1_fw", "to_edge": "p2_fw", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "n0", "from_edge": "p2_fw", "to_edge": "p1_fw", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "n0", "from_edge": "p1_bw", "to_edge": "p2_bw", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "n1", "from_edge": "p2_bw", "to_edge": "p1_bw", "type": "through", "turn_angle_deg": 0.0},
            ],
            "signals": [], "switches": [],
        }
        d_res = validate_graph(diesel_net, check_crossings=False)
        self.assertTrue(d_res["valid"], d_res["errors"])

    def test_build_network_atomic_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            p1 = os.path.join(tmpdir, "rail_network.json")
            p2 = os.path.join(tmpdir, "network_geometry.json")
            with open(p1, "w", encoding="utf-8") as f:
                f.write('{"version": 1}')
            with open(p2, "w", encoding="utf-8") as f:
                f.write('{"geom": 1}')

            real_replace = os.replace

            def fail_second(src, dst):
                if dst == p2:
                    raise OSError("Simulated replace failure")
                return real_replace(src, dst)

            with mock.patch("build_network.os.replace", side_effect=fail_second):
                with self.assertRaises(OSError):
                    _write_json_pair_atomic([(p1, {"version": 2}), (p2, {"geom": 2})])

            with open(p1, "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), '{"version": 1}')
            with open(p2, "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), '{"geom": 1}')
            self.assertEqual(sorted(os.listdir(tmpdir)), ["network_geometry.json", "rail_network.json"])

            # If restoring p1 fails after p2 replace fails, its backup must be retained on disk
            call_n = {"cnt": 0}

            def fail_second_and_restore(src, dst):
                call_n["cnt"] += 1
                if dst == p2:
                    raise OSError("Simulated second replace failure")
                if dst == p1 and call_n["cnt"] >= 2:
                    raise PermissionError("Simulated restore failure")
                return real_replace(src, dst)

            with mock.patch("build_network.os.replace", side_effect=fail_second_and_restore):
                with self.assertRaises(OSError):
                    _write_json_pair_atomic([(p1, {"version": 3}), (p2, {"geom": 3})])
            bak_files = [fn for fn in os.listdir(tmpdir) if fn.startswith(".bak_")]
            self.assertEqual(len(bak_files), 1)
            with open(os.path.join(tmpdir, bak_files[0]), "r", encoding="utf-8") as f:
                self.assertEqual(f.read(), '{"version": 1}')

    def test_micro_builder_duplicate_node_and_edge_rejected(self) -> None:
        stA = StationSpec("DA", "A", "town", "capital_metro", 0.0, 0.0, 0.0, 180.0, 2, is_terminal=True)
        stB = StationSpec("DB", "B", "town", "capital_metro", 2000.0, 0.0, 0.0, 0.0, 2, is_terminal=True)
        plan = NationalMacroPlan({"DA": stA, "DB": stB}, {}, [CorridorSpec("D_AB", "AB", "capital_metro", "DA:back", "DB:back", "regional", 2)], [])
        b = MicroNetworkBuilder(plan, DEFAULT_TERRAIN)
        b.build()
        with self.assertRaises(ValueError):
            b._add_node("dup_n", (0.0, 0.0, 0.0), "signal", "capital_metro")
            b._add_node("dup_n", (10.0, 0.0, 0.0), "signal", "capital_metro")
        b._add_node("dup_u", (0.0, 0.0, 0.0), "signal", "capital_metro")
        b._add_node("dup_v", (100.0, 0.0, 0.0), "signal", "capital_metro")
        b._add_edge_pair("dup_e", "dup_u", "dup_v", [(0.0, 0.0, 0.0), (100.0, 0.0, 0.0)], TRACK_PROFILES["regional"], "mainline", "capital_metro")
        adj_count_before = len(b._edges_from_node["dup_u"])
        with self.assertRaises(ValueError):
            b._add_edge_pair("dup_e", "dup_u", "dup_v", [(0.0, 0.0, 0.0), (100.0, 0.0, 0.0)], TRACK_PROFILES["regional"], "mainline", "capital_metro")
        self.assertEqual(len(b._edges_from_node["dup_u"]), adj_count_before)

    def test_throat_two_track_disjoint_ladders_and_single_core_rejected(self) -> None:
        # Station with 2 core tracks via platforms=1 + yards=1 (core_offs=[-5.5, 0.0], all <= 0) must split disjointly!
        stA = StationSpec("TwoA", "A", "town", "capital_metro", 0.0, 0.0, 0.0, 180.0, platforms=2, is_terminal=True)
        stB = StationSpec("TwoB", "B", "town", "capital_metro", 3000.0, 0.0, 0.0, 0.0, platforms=1, yards=1, is_terminal=True)
        plan = NationalMacroPlan({"TwoA": stA, "TwoB": stB}, {}, [CorridorSpec("C_2", "C2", "capital_metro", "TwoA:back", "TwoB:back", "regional", 2)], [])
        b = MicroNetworkBuilder(plan, DEFAULT_TERRAIN)
        b.build()
        starters_b = [sg for sg in b.signals if sg["id"].startswith("TwoB_") and sg["id"].endswith("_starter")]
        self.assertEqual(len(starters_b), 2)
        self.assertEqual(len(starters_b), len({sg["id"] for sg in starters_b}))

        # Single core track (platforms=1, no pockets/yards/thru) with a 2-track portal must raise ValueError
        stSingle = StationSpec("OneCore", "1C", "town", "capital_metro", 3000.0, 0.0, 0.0, 0.0, platforms=1, is_terminal=True)
        bad_plan = NationalMacroPlan({"TwoA": stA, "OneCore": stSingle}, {}, [CorridorSpec("C_bad", "Bad", "capital_metro", "TwoA:back", "OneCore:back", "regional", 2)], [])
        with self.assertRaises(ValueError):
            MicroNetworkBuilder(bad_plan, DEFAULT_TERRAIN).build()

    def test_junction_chord_clearance_failure_raises(self) -> None:
        # Force a compact junction where two chords intersect cleanly at identical level on all heights -> raises ValueError
        j = JunctionSpec(
            "TightJunc", "Tight", "capital_metro", 0.0, 0.0, 0.0,
            legs=[
                WyeLegSpec("w", 180.0, 1, "high_speed", 300.0),
                WyeLegSpec("e", 0.0, 1, "high_speed", 300.0),
                WyeLegSpec("n", 90.0, 1, "high_speed", 300.0),
                WyeLegSpec("s", -90.0, 1, "high_speed", 300.0),
            ],
            connected_pairs=[("w", "e"), ("n", "s")],
            grade_separated=True,
        )
        b = MicroNetworkBuilder(NationalMacroPlan({}, {"TightJunc": j}, [], []), DEFAULT_TERRAIN)
        with self.assertRaises(ValueError) as ctx:
            b.build_junction(j)
        self.assertIn("TightJunc", str(ctx.exception))

    def test_corridor_overlapping_stops_and_end_overrun_rejected(self) -> None:
        stA = StationSpec("OvA", "A", "town", "capital_metro", 0.0, 0.0, 0.0, 180.0, 2, is_terminal=True)
        stB = StationSpec("OvB", "B", "town", "capital_metro", 4000.0, 0.0, 0.0, 0.0, 2, is_terminal=True)
        c_pair = CorridorSpec(
            "C_ov_pair", "OvPair", "capital_metro", "OvA:back", "OvB:back", "regional", 2,
            stops=[
                IntermediateStopSpec("Stop1", "S1", 0.45, "town", 2, 0, 0, 400.0),
                IntermediateStopSpec("Stop2", "S2", 0.50, "town", 2, 0, 0, 400.0),
            ],
        )
        with self.assertRaises(ValueError) as ctx1:
            MicroNetworkBuilder(NationalMacroPlan({"OvA": stA, "OvB": stB}, {}, [c_pair], []), DEFAULT_TERRAIN).build()
        self.assertIn("Stop1", str(ctx1.exception))
        self.assertIn("Stop2", str(ctx1.exception))

        c_end = CorridorSpec(
            "C_ov_end", "OvEnd", "capital_metro", "OvA:back", "OvB:back", "regional", 2,
            stops=[IntermediateStopSpec("StopEnd", "SE", 0.96, "town", 2, 0, 0, 400.0)],
        )
        with self.assertRaises(ValueError) as ctx2:
            MicroNetworkBuilder(NationalMacroPlan({"OvA": stA, "OvB": stB}, {}, [c_end], []), DEFAULT_TERRAIN).build()
        self.assertIn("StopEnd", str(ctx2.exception))

    def test_slicing_one_way_portal_sources_and_sinks_and_validator(self) -> None:
        # External one-way sink e_out (r1 -> r2) and one-way source e_in (r2 -> r1) across boundary bn
        base = {
            "schema_version": "2.0.0",
            "standards": {},
            "regions": {"r1": {}, "r2": {}},
            "stations": [{"id": "S1", "region_id": "r1", "platform_edge_ids": ["s1_p"], "electrification": "none"}],
            "junctions": [],
            "corridors": [{"id": "C_cut", "region_id": "r1", "edge_ids": ["s1_p", "e_out", "e_out_rev", "e_in", "e_in_rev"]}],
            "nodes": {
                "n_s1a": {"id": "n_s1a", "region_id": "r1", "type": "signal", "x": 0.0, "y": 0.0, "z": 0.0},
                "n_s1b": {"id": "n_s1b", "region_id": "r1", "type": "signal", "x": 100.0, "y": 0.0, "z": 0.0},
                "bn": {"id": "bn", "region_id": "r2", "type": "portal_anchor", "x": 200.0, "y": 0.0, "z": 0.0},
            },
            "edges": {
                # Omit "routable" on s1_p intentionally to verify missing routable defaults to True
                "s1_p": {"id": "s1_p", "from_node": "n_s1a", "to_node": "n_s1b", "reverse_edge_id": "s1_p_rev", "station_id": "S1", "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "platform", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none", "active": True},
                "s1_p_rev": {"id": "s1_p_rev", "from_node": "n_s1b", "to_node": "n_s1a", "reverse_edge_id": "s1_p", "station_id": "S1", "routable": False, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "platform", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none", "active": True},
                "e_out": {"id": "e_out", "from_node": "n_s1b", "to_node": "bn", "reverse_edge_id": "e_out_rev", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "mainline", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none", "active": True},
                "e_out_rev": {"id": "e_out_rev", "from_node": "bn", "to_node": "n_s1b", "reverse_edge_id": "e_out", "routable": False, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "mainline", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none", "active": True},
                "e_in": {"id": "e_in", "from_node": "bn", "to_node": "n_s1a", "reverse_edge_id": "e_in_rev", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "mainline", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none", "active": True},
                "e_in_rev": {"id": "e_in_rev", "from_node": "n_s1a", "to_node": "bn", "reverse_edge_id": "e_in", "routable": False, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "mainline", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none", "active": True},
            },
            "transitions": [
                {"node_id": "n_s1b", "from_edge": "s1_p", "to_edge": "e_out", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "n_s1a", "from_edge": "e_in", "to_edge": "s1_p", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "bn", "from_edge": "e_out", "to_edge": "e_in", "type": "through", "turn_angle_deg": 0.0},
            ],
            "switches": [],
            "signals": [],
            "blocks": [],
        }
        sub = slice_network_by_regions(base, ["r1"], slice_name="oneway_cut")
        self.assertEqual(sub["edges"]["e_out"].get("boundary_portal_role"), "external_sink")
        self.assertEqual(sub["edges"]["e_in"].get("boundary_portal_role"), "external_source")
        self.assertEqual(sub["boundary_portals"][0]["external_sinks"], ["e_out"])
        self.assertEqual(sub["boundary_portals"][0]["external_sources"], ["e_in"])
        # Validate directly via validate_slicing_and_perturbations (exempts matching role only)
        with (
            mock.patch.dict("validate_network.TRAIN_VAL_TEST_PRESETS", {"p": {"s": ["r1"]}}, clear=True),
            mock.patch("validate_network.apply_procedural_perturbations", side_effect=lambda net, cfg: (net, PerturbationReport(seed=cfg.seed))),
        ):
            sp_ok = validate_slicing_and_perturbations(base)
            self.assertTrue(sp_ok["valid"], sp_ok["errors"])
            # Removing incoming transition to external_sink must still fail dead_in check!
            bad_sink = copy.deepcopy(base)
            bad_sink["transitions"] = [tr for tr in bad_sink["transitions"] if tr["to_edge"] != "e_out"]
            sp_bad = validate_slicing_and_perturbations(bad_sink)
            self.assertFalse(sp_bad["valid"])
            self.assertEqual(sp_bad["slices"]["p:s"]["dead_in"], 1)

    def test_geometry_short_lead_pins_and_viaduct_crest_preserved(self) -> None:
        # Short 2.0m straight lead (0 < lead <= 5m) must preserve its arc_p0 vertex through deduping
        pts = generate_tangent_spline((0.0, 0.0), (1.0, 0.0), (102.0, 100.0), (0.0, 1.0), step_m=20.0)
        self.assertGreater(len(pts), 3)
        self.assertAlmostEqual(pts[1][0], 2.0, places=3)
        self.assertAlmostEqual(pts[1][1], 0.0, places=3)

        # Narrow viaduct crest must remain near reachable target after smoothing + clamping
        class RidgeTerrain:
            def elevation(self, x: float, y: float) -> float:
                return 14.0 if abs(x - 600.0) <= 60.0 else 10.0

            def river_at(self, x: float, y: float):
                return None

        pts_2d = [(i * 40.0, 0.0) for i in range(31)]  # 0..1200m, ridge peak at i=15 (x=600)
        pts_3d, _ = solve_vertical_profile(
            pts_2d, 10.0, 10.0, RidgeTerrain(), max_grade_pct=2.5, flat_apron_m=40.0, elevated_offset_m=8.0
        )
        # x=600 terrain=14 + 8 = 22.0m (<= reachable cap 23.72m) -> crest must not collapse toward 18m
        self.assertGreaterEqual(pts_3d[15][2], 21.9)

    def test_national_map_terminal_front_value_error_and_grade_sep_audit(self) -> None:
        stT = StationSpec("TT", "TT", "town", "capital_metro", 0.0, 0.0, 0.0, 0.0, 2, is_terminal=True)
        plan_t = NationalMacroPlan({"TT": stT}, {}, [], [])
        with self.assertRaises(ValueError):
            get_port_pose(plan_t, "TT:front")

        # Non-collinear crossing with >= 6.0m vertical clearance outside Ringbahn must not fail crossings check
        stA = StationSpec("CA", "A", "town", "capital_metro", -1000.0, 0.0, 0.0, 180.0, 2, is_terminal=True)
        stB = StationSpec("CB", "B", "town", "capital_metro", 1000.0, 0.0, 0.0, 0.0, 2, is_terminal=True)
        stC = StationSpec("CC", "C", "town", "capital_metro", 0.0, -1000.0, 10.0, -90.0, 2, is_terminal=True)
        stD = StationSpec("CD", "D", "town", "capital_metro", 0.0, 1000.0, 10.0, 90.0, 2, is_terminal=True)
        c1 = CorridorSpec("C1", "C1", "capital_metro", "CA:back", "CB:back", "regional", 2)
        c2 = CorridorSpec("C2", "C2", "capital_metro", "CC:back", "CD:back", "regional", 2)
        issues = audit_macro_plan(NationalMacroPlan({"CA": stA, "CB": stB, "CC": stC, "CD": stD}, {}, [c1, c2], []))
        self.assertEqual(issues["crossings"], [])

    def test_perturbations_tsr_propagates_to_transitions_and_blocks(self) -> None:
        net = {
            "stations": [{"id": "S1", "platform_edge_ids": ["p_fw", "p_bw"], "yard_edge_ids": []}],
            "corridors": [{"id": "C1", "num_tracks": 2, "line_group": "mainline"}],
            "edges": {
                "p_fw": {"id": "p_fw", "station_id": "S1", "role": "platform", "nominal_direction": True, "reverse_edge_id": "p_bw", "max_speed_mps": 20.0},
                "p_bw": {"id": "p_bw", "station_id": "S1", "role": "platform", "nominal_direction": False, "reverse_edge_id": "p_fw", "max_speed_mps": 20.0},
                "m_fw": {"id": "m_fw", "corridor_id": "C1", "role": "mainline", "nominal_direction": True, "reverse_edge_id": "m_bw", "max_speed_mps": 40.0},
                "m_bw": {"id": "m_bw", "corridor_id": "C1", "role": "mainline", "nominal_direction": False, "reverse_edge_id": "m_fw", "max_speed_mps": 40.0},
            },
            "transitions": [
                {"from_edge": "p_fw", "to_edge": "m_fw", "max_speed_mps": 40.0, "type": "through"},
                {"from_edge": "m_fw", "to_edge": "m_bw", "max_speed_mps": 0.0, "type": "portal_reversal"},
                {"from_edge": "m_bw", "to_edge": "p_fw", "max_speed_mps": 20.0, "type": "through"},
            ],
            "blocks": [
                {"id": "b_m", "edge_ids": ["m_fw"], "max_speed_mps": 40.0},
            ],
        }
        p_net, rep = apply_procedural_perturbations(
            net, PerturbationConfig(seed=3, single_track_outage_prob=0.0, quad_downgrade_prob=0.0, platform_outage_prob=0.0, tsr_prob=1.0, tsr_speed_range_mps=(12.0, 12.0))
        )
        self.assertEqual(rep.tsr_edges.get("m_fw"), 12.0)
        self.assertEqual(p_net["transitions"][0]["max_speed_mps"], 12.0)
        self.assertEqual(p_net["transitions"][1]["max_speed_mps"], 0.0)
        self.assertEqual(p_net["transitions"][2]["max_speed_mps"], 12.0)
        self.assertEqual(p_net["blocks"][0]["max_speed_mps"], 12.0)

    def test_slicing_clipped_compound_blocks_and_separate_scc_bridge(self) -> None:
        base = {
            "schema_version": "2.0.0",
            "standards": {},
            "regions": {"r1": {}, "r2": {}},
            "stations": [
                {"id": "S_bridge", "region_id": "r1", "platform_edge_ids": ["e_low", "e_up"]},
                {"id": "S_lower", "region_id": "r1", "platform_edge_ids": ["e_s1"]},
                {"id": "S_upper", "region_id": "r1", "platform_edge_ids": ["e_s2"]},
            ],
            "junctions": [],
            "corridors": [{"id": "C_x", "region_id": "r1", "edge_ids": ["e_cut_1", "e_out_r2", "e_deep_r2"]}],
            "nodes": {
                "n0": {"id": "n0", "region_id": "r1", "type": "signal", "x": 0, "y": 0, "z": 0},
                "n1": {"id": "n1", "region_id": "r1", "type": "signal", "x": 100, "y": 0, "z": 0},
                "n2": {"id": "n2", "region_id": "r1", "type": "signal", "x": 200, "y": 0, "z": 0},
                "n3": {"id": "n3", "region_id": "r1", "type": "signal", "x": 300, "y": 0, "z": 0},
                "n4": {"id": "n4", "region_id": "r1", "type": "portal_anchor", "x": 400, "y": 0, "z": 0},
                "nr2": {"id": "nr2", "region_id": "r2", "type": "signal", "x": 500, "y": 0, "z": 0},
                "nr2_b": {"id": "nr2_b", "region_id": "r2", "type": "signal", "x": 600, "y": 0, "z": 0},
            },
            "edges": {
                "e_low": {"id": "e_low", "from_node": "n0", "to_node": "n1", "station_id": "S_bridge", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "platform", "reverse_edge_id": "e_s1", "max_speed_mps": 20.0},
                "e_s1": {"id": "e_s1", "from_node": "n1", "to_node": "n0", "station_id": "S_lower", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "platform", "reverse_edge_id": "e_low", "max_speed_mps": 20.0},
                "e_up": {"id": "e_up", "from_node": "n2", "to_node": "n3", "station_id": "S_bridge", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "platform", "reverse_edge_id": "e_s2", "max_speed_mps": 20.0},
                "e_s2": {"id": "e_s2", "from_node": "n3", "to_node": "n2", "station_id": "S_upper", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "platform", "reverse_edge_id": "e_up", "max_speed_mps": 20.0},
                "e_cut_1": {"id": "e_cut_1", "from_node": "n1", "to_node": "n4", "routable": True, "length_m": 300.0, "max_speed_mps": 30.0, "reverse_edge_id": "e_cut_1"},
                "e_out_r2": {"id": "e_out_r2", "from_node": "n4", "to_node": "nr2", "routable": True, "length_m": 100.0, "max_speed_mps": 25.0, "reverse_edge_id": "e_out_r2"},
                "e_deep_r2": {"id": "e_deep_r2", "from_node": "nr2", "to_node": "nr2_b", "routable": True, "length_m": 100.0, "max_speed_mps": 15.0, "reverse_edge_id": "e_deep_r2"},
            },
            "transitions": [
                {"node_id": "n1", "from_edge": "e_low", "to_edge": "e_s1"},
                {"node_id": "n0", "from_edge": "e_s1", "to_edge": "e_low"},
                {"node_id": "n3", "from_edge": "e_up", "to_edge": "e_s2"},
                {"node_id": "n2", "from_edge": "e_s2", "to_edge": "e_up"},
            ],
            "switches": [],
            "signals": [],
            "blocks": [
                {"id": "blk_span", "edge_ids": ["e_cut_1", "e_out_r2", "e_deep_r2"], "from_node": "n1", "to_node": "nr2_b", "reverse_block_edges": ["e_deep_r2", "e_out_r2", "e_cut_1"], "length_m": 500.0, "max_speed_mps": 15.0, "reverse_block_id": None, "resource_id": "res_0"},
            ],
        }
        sub = slice_network_by_regions(base, ["r1"], slice_name="scc_and_block")
        # S_bridge connects separate lower and upper rail SCCs: must stay 2 components, not unioned into 1!
        self.assertEqual(sub["station_components"], [["S_bridge", "S_lower"], ["S_bridge", "S_upper"]])
        # Partially retained compound block blk_span drops e_deep_r2 and clips to [e_cut_1, e_out_r2]!
        self.assertEqual(len(sub["blocks"]), 1)
        self.assertEqual(sub["blocks"][0]["edge_ids"], ["e_cut_1", "e_out_r2"])
        self.assertEqual(sub["blocks"][0]["length_m"], 400.0)
        self.assertEqual(sub["blocks"][0]["max_speed_mps"], 25.0)

    def test_validate_graph_strict_reverse_and_shared_interior_crossings(self) -> None:
        net = {
            "stations": [{"id": "S1", "platform_edge_ids": ["p_fw", "p_bw"], "yard_edge_ids": [], "electrification": "none"}],
            "nodes": {
                "n0": {"id": "n0", "type": "signal", "x": 0.0, "y": 0.0, "z": 0.0},
                "n1": {"id": "n1", "type": "switch", "x": 100.0, "y": 0.0, "z": 0.0},
                "n2": {"id": "n2", "type": "signal", "x": 200.0, "y": 0.0, "z": 0.0},
            },
            "edges": {
                "p_fw": {
                    "id": "p_fw", "from_node": "n0", "to_node": "n1", "reverse_edge_id": "p_bw",
                    "length_m": 100.0, "max_segment_grade_pct": 0.1, "grade_pct": 0.0, "role": "platform",
                    "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none",
                    "station_id": "S1", "boundary_portal_role": "external_source",
                    "geometry": [[0.0, 0.0, 0.0], [100.0, 0.0, 0.0]],
                },
                "p_bw": {
                    "id": "p_bw", "from_node": "n0", "to_node": "n1", "reverse_edge_id": "p_fw",
                    "length_m": 100.0, "max_segment_grade_pct": 0.1, "grade_pct": 0.0, "role": "platform",
                    "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none",
                    "station_id": "S1", "routable": False,
                    "geometry": [[100.0, 0.0, 0.0], [0.0, 0.0, 0.0]],
                },
                "b_fw": {
                    "id": "b_fw", "from_node": "n1", "to_node": "n2", "reverse_edge_id": "b_bw",
                    "length_m": 140.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "role": "mainline",
                    "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none",
                    "boundary_portal_role": "external_sink",
                    # Secondary crossing back across p_fw at (50, 0, 0) even though they share node n1!
                    "geometry": [[100.0, 0.0, 0.0], [50.0, 10.0, 0.0], [50.0, -10.0, 0.0], [200.0, 0.0, 0.0]],
                },
                "b_bw": {
                    "id": "b_bw", "from_node": "n2", "to_node": "n1", "reverse_edge_id": "b_fw",
                    "length_m": 140.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "role": "mainline",
                    "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none",
                    "routable": False,
                    "geometry": [[200.0, 0.0, 0.0], [50.0, -10.0, 0.0], [50.0, 10.0, 0.0], [100.0, 0.0, 0.0]],
                },
            },
            "transitions": [{"node_id": "n1", "from_edge": "p_fw", "to_edge": "b_fw", "type": "through", "turn_angle_deg": 0.0}],
            "signals": [],
            "switches": [],
        }
        res = validate_graph(net, check_crossings=True)
        self.assertTrue(any("endpoints mismatch" in e for e in res["errors"]), res["errors"])
        self.assertTrue(any("not flat" in e for e in res["errors"]), res["errors"])
        self.assertTrue(any("flat track crossings" in e for e in res["errors"]), res["errors"])
        # External portal flags must exempt p_fw (source) from dead_in and b_fw (sink) from dead_out
        self.assertFalse(any("dead-end" in e for e in res["errors"]), res["errors"])

    def test_terrain_smooth_western_coastal_transition(self) -> None:
        z_a = DEFAULT_TERRAIN.elevation(-80000.0, -15001.0)
        z_b = DEFAULT_TERRAIN.elevation(-80000.0, -14999.0)
        self.assertLess(abs(z_a - z_b), 0.1)

    def test_validate_graph_missing_node_skips_crossing_without_crash(self) -> None:
        # Exercise both outer (i) and inner (j) missing-node guards across sweep positions,
        # including two invalid edges sharing the same absent endpoint (`missing_node`).
        for bad_x in (0.0, 30.0):
            with self.subTest(bad_x=bad_x):
                net = {
                    "stations": [],
                    "nodes": {
                        "n0": {"id": "n0", "type": "signal", "x": bad_x, "y": -5.0, "z": 0.0},
                        "n0_b": {"id": "n0_b", "type": "signal", "x": bad_x, "y": 5.0, "z": 0.0},
                        "n1": {"id": "n1", "type": "signal", "x": 50.0, "y": -20.0, "z": 0.0},
                        "n2": {"id": "n2", "type": "signal", "x": 50.0, "y": 20.0, "z": 0.0},
                        "n3": {"id": "n3", "type": "signal", "x": 20.0, "y": 0.0, "z": 0.0},
                        "n4": {"id": "n4", "type": "signal", "x": 80.0, "y": 0.0, "z": 0.0},
                    },
                    "edges": {
                        "bad1_fw": {
                            "id": "bad1_fw", "from_node": "n0", "to_node": "missing_node", "reverse_edge_id": "bad1_bw",
                            "length_m": 60.0, "max_segment_grade_pct": 0.0, "role": "mainline", "grade_pct": 0.0,
                            "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none",
                            "routable": False,
                            "geometry": [[bad_x, -5.0, 0.0], [60.0, 5.0, 0.0]],
                        },
                        "bad1_bw": {
                            "id": "bad1_bw", "from_node": "missing_node", "to_node": "n0", "reverse_edge_id": "bad1_fw",
                            "length_m": 60.0, "max_segment_grade_pct": 0.0, "role": "mainline", "grade_pct": 0.0,
                            "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none",
                            "routable": False,
                            "geometry": [[60.0, 5.0, 0.0], [bad_x, -5.0, 0.0]],
                        },
                        "bad2_fw": {
                            "id": "bad2_fw", "from_node": "n0_b", "to_node": "missing_node", "reverse_edge_id": "bad2_bw",
                            "length_m": 60.0, "max_segment_grade_pct": 0.0, "role": "mainline", "grade_pct": 0.0,
                            "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none",
                            "routable": False,
                            "geometry": [[bad_x, 5.0, 0.0], [60.0, -5.0, 0.0]],
                        },
                        "bad2_bw": {
                            "id": "bad2_bw", "from_node": "missing_node", "to_node": "n0_b", "reverse_edge_id": "bad2_fw",
                            "length_m": 60.0, "max_segment_grade_pct": 0.0, "role": "mainline", "grade_pct": 0.0,
                            "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none",
                            "routable": False,
                            "geometry": [[60.0, -5.0, 0.0], [bad_x, 5.0, 0.0]],
                        },
                        "cross_a_fw": {
                            "id": "cross_a_fw", "from_node": "n1", "to_node": "n2", "reverse_edge_id": "cross_a_bw",
                            "length_m": 40.0, "max_segment_grade_pct": 0.0, "role": "mainline", "grade_pct": 0.0,
                            "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none",
                            "routable": False,
                            "geometry": [[50.0, -20.0, 0.0], [50.0, 20.0, 0.0]],
                        },
                        "cross_a_bw": {
                            "id": "cross_a_bw", "from_node": "n2", "to_node": "n1", "reverse_edge_id": "cross_a_fw",
                            "length_m": 40.0, "max_segment_grade_pct": 0.0, "role": "mainline", "grade_pct": 0.0,
                            "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none",
                            "routable": False,
                            "geometry": [[50.0, 20.0, 0.0], [50.0, -20.0, 0.0]],
                        },
                        "cross_b_fw": {
                            "id": "cross_b_fw", "from_node": "n3", "to_node": "n4", "reverse_edge_id": "cross_b_bw",
                            "length_m": 60.0, "max_segment_grade_pct": 0.0, "role": "mainline", "grade_pct": 0.0,
                            "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none",
                            "routable": False,
                            "geometry": [[20.0, 0.0, 0.0], [80.0, 0.0, 0.0]],
                        },
                        "cross_b_bw": {
                            "id": "cross_b_bw", "from_node": "n4", "to_node": "n3", "reverse_edge_id": "cross_b_fw",
                            "length_m": 60.0, "max_segment_grade_pct": 0.0, "role": "mainline", "grade_pct": 0.0,
                            "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none",
                            "routable": False,
                            "geometry": [[80.0, 0.0, 0.0], [20.0, 0.0, 0.0]],
                        },
                    },
                    "transitions": [],
                    "signals": [],
                    "switches": [],
                }
                res = validate_graph(net, check_crossings=True)
                self.assertFalse(res["valid"])
                self.assertTrue(any("missing node" in e for e in res["errors"]), res["errors"])
                crossing_errs = [e for e in res["errors"] if "flat track crossings" in e]
                self.assertEqual(len(crossing_errs), 1, res["errors"])
                self.assertIn("1 un-separated flat track crossings", crossing_errs[0])
                self.assertEqual(res["stats"]["flat_crossings"], 1)
                self.assertIn("cross_a_fw", crossing_errs[0])
                self.assertIn("cross_b_fw", crossing_errs[0])
                self.assertNotIn("bad1_fw", crossing_errs[0])
                self.assertNotIn("bad2_fw", crossing_errs[0])

    def test_curve_speed_terrain_cutoff_and_slicing_isolation(self) -> None:
        self.assertEqual(compute_curve_speed_mps(float("inf")), 100.0)
        for bad_r in (float("nan"), 0.0, -50.0, float("-inf")):
            with self.assertRaises(ValueError):
                compute_curve_speed_mps(bad_r)

        # Continuous terrain across 4,500m river cutoff
        z_in = DEFAULT_TERRAIN.elevation(-65000.0 + 4499.0, 6000.0)
        z_out = DEFAULT_TERRAIN.elevation(-65000.0 + 4501.0, 6000.0)
        self.assertLess(abs(z_in - z_out), 0.1)

        # Slice isolation: mutating sliced region dict must not affect base; corridor stops filtered
        base = {
            "schema_version": "2.0.0",
            "standards": {},
            "regions": {"r1": {"name": "Region 1"}, "r2": {"name": "Region 2"}},
            "stations": [{"id": "S1", "region_id": "r1", "platform_edge_ids": ["e1"]}],
            "junctions": [],
            "corridors": [{"id": "C1", "region_id": "r1", "edge_ids": ["e1"], "stops": ["S1", "S2_ext"]}],
            "nodes": {"n0": {"id": "n0", "region_id": "r1", "type": "signal", "x": 0, "y": 0, "z": 0}},
            "edges": {"e1": {"id": "e1", "from_node": "n0", "to_node": "n0", "reverse_edge_id": "e1", "routable": False}},
            "transitions": [], "switches": [], "signals": [], "blocks": [],
        }
        sub = slice_network_by_regions(base, ["r1"], slice_name="iso")
        sub["regions"]["r1"]["name"] = "MUTATED"
        self.assertEqual(base["regions"]["r1"]["name"], "Region 1")
        self.assertEqual(sub["corridors"][0]["stops"], ["S1"])

    def test_geometry_short_span_three_sample_crest_prev_skipped_and_endpoint_touch(self) -> None:
        # 1. Retained prev_skipped must block tail replacement when replacement breaks prior-segment tol
        raw = [
            (0.0, 0.0, 0.0),
            (5.0, 0.015, 0.0),
            (10.0, 0.0, 0.0),
            (12.0, -0.02, 0.0),
        ]
        cleaned = clean_sliced_polyline(raw, min_spacing=10.0, geom_tol=0.02)
        self.assertIn((10.0, 0.0, 0.0), cleaned)

        # 2. Short span (< 1m) preserves distinct valid rounded z1 and rejects steep grade
        ok_pts, _ = solve_vertical_profile([(0.0, 0.0), (0.8, 0.0)], 10.0, 10.01, DEFAULT_TERRAIN, max_grade_pct=2.0)
        self.assertEqual(ok_pts[0][2], 10.0)
        self.assertEqual(ok_pts[-1][2], 10.01)
        with self.assertRaises(ValueError):
            solve_vertical_profile([(0.0, 0.0), (0.8, 0.0)], 10.0, 10.05, DEFAULT_TERRAIN, max_grade_pct=2.0)

        # 3. Three-sample polyline with elevated_offset_m restores reachable crest before check
        class _FlatTerrain:
            def elevation(self, x: float, y: float) -> float:
                return 0.0
            def river_at(self, x: float, y: float) -> Optional[str]:
                return None
        pts3, _ = solve_vertical_profile([(0.0, 0.0), (500.0, 0.0), (1000.0, 0.0)], 0.0, 0.0, _FlatTerrain(), max_grade_pct=2.5, flat_apron_m=0.0, elevated_offset_m=4.0)
        self.assertGreaterEqual(pts3[1][2], 4.0)

        # 4. Separate terminal crossing near shared vertex must not be exempted
        dz = shared_edge_interior_min_dz(
            [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)],
            [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.2, -0.2, 0.0), (0.2, 0.2, 0.0)],
            [(0.0, 0.0)],
        )
        self.assertIsNotNone(dz)
        self.assertLess(dz, 1.0)

    def test_scc_one_way_dumbbell_passing_loop_grade_and_macro_zero_xy(self) -> None:
        # 1. One-way bridge connecting two reversible cycles has in_deg,out_deg > 0 yet is non-cyclic -> must fail!
        k1 = StationSpec("K1", "K1", "town", "capital_metro", -3000.0, 0.0, 0.0, 180.0, 2, is_terminal=True)
        k2 = StationSpec("K2", "K2", "town", "capital_metro", 0.0, 3000.0, 0.0, 90.0, 2, is_terminal=True)
        wyeL = JunctionSpec(
            "WL", "WL", "capital_metro", 0.0, 0.0, 0.0,
            legs=[
                WyeLegSpec("west", 180.0, 2, "regional", 500.0),
                WyeLegSpec("north", 90.0, 2, "regional", 500.0),
                WyeLegSpec("east", 0.0, 2, "regional", 500.0),
            ],
            connected_pairs=[("west", "north"), ("west", "east"), ("north", "east")],
        )
        wyeR = JunctionSpec(
            "WR", "WR", "capital_metro", 3000.0, 0.0, 0.0,
            legs=[
                WyeLegSpec("west", 180.0, 2, "regional", 500.0),
                WyeLegSpec("north", 90.0, 2, "regional", 500.0),
                WyeLegSpec("east", 0.0, 2, "regional", 500.0),
            ],
            connected_pairs=[("west", "north"), ("west", "east"), ("north", "east")],
        )
        k3 = StationSpec("K3", "K3", "town", "capital_metro", 3000.0, 3000.0, 0.0, 90.0, 2, is_terminal=True)
        k4 = StationSpec("K4", "K4", "town", "capital_metro", 6000.0, 0.0, 0.0, 0.0, 2, is_terminal=True)
        with self.assertRaises(ValueError):
            MicroNetworkBuilder(
                NationalMacroPlan(
                    {"K1": k1, "K2": k2, "K3": k3, "K4": k4},
                    {"WL": wyeL, "WR": wyeR},
                    [
                        CorridorSpec("L1", "L1", "capital_metro", "K1:back", "WL:west", "regional", 2),
                        CorridorSpec("L2", "L2", "capital_metro", "WL:north", "K2:back", "regional", 2),
                        CorridorSpec("BR", "BR", "capital_metro", "WL:east", "WR:west", "regional", 2, bidirectional=False),
                        CorridorSpec("R1", "R1", "capital_metro", "WR:north", "K3:back", "regional", 2),
                        CorridorSpec("R2", "R2", "capital_metro", "WR:east", "K4:back", "regional", 2),
                    ],
                    [],
                ),
                DEFAULT_TERRAIN,
            ).build()

        # 2. Steep single-track span with passing loop exceeding 0.5% must be rejected
        stS1 = StationSpec("SL1", "S1", "town", "capital_metro", 0.0, 0.0, 0.0, 180.0, 2, is_terminal=True, electrification="none")
        stS2 = StationSpec("SL2", "S2", "town", "capital_metro", 4000.0, 0.0, 80.0, 0.0, 2, is_terminal=True, electrification="none")
        with self.assertRaises(ValueError):
            MicroNetworkBuilder(
                NationalMacroPlan(
                    {"SL1": stS1, "SL2": stS2}, {},
                    [CorridorSpec("C_steep", "Steep", "capital_metro", "SL1:back", "SL2:back", "branch", 1, passing_loops=1)], [],
                ),
                DEFAULT_TERRAIN,
            ).build()

        # 3. Stacked coincident XY ports with different z must report degenerate alignment
        s_low = StationSpec("Z0", "Z0", "town", "capital_metro", 0.0, 0.0, 0.0, 0.0, 2, is_terminal=True)
        s_hi = StationSpec("Z1", "Z1", "town", "capital_metro", 0.0, 0.0, 10.0, 0.0, 2, is_terminal=True)
        iss = audit_macro_plan(NationalMacroPlan({"Z0": s_low, "Z1": s_hi}, {}, [CorridorSpec("DZ", "DZ", "capital_metro", "Z0:back", "Z1:back", "regional", 2)], []))
        self.assertEqual(len(iss["alignment_warnings"]), 1)

    def test_rollback_interrupt_protection_perturbations_and_validator_hardening(self) -> None:
        # 1. Rollback retains backup if KeyboardInterrupt interrupts restoration
        with tempfile.TemporaryDirectory() as tmpdir:
            p1 = os.path.join(tmpdir, "rail_network.json")
            p2 = os.path.join(tmpdir, "network_geometry.json")
            with open(p1, "w", encoding="utf-8") as f:
                f.write('{"v": 1}')
            with open(p2, "w", encoding="utf-8") as f:
                f.write('{"g": 1}')
            real_replace = os.replace
            cnt = {"n": 0}
            def interrupt_on_restore(src, dst):
                cnt["n"] += 1
                if dst == p2:
                    raise OSError("fail second")
                if dst == p1 and cnt["n"] >= 2:
                    raise KeyboardInterrupt("interrupted during restore")
                return real_replace(src, dst)
            with mock.patch("build_network.os.replace", side_effect=interrupt_on_restore):
                with self.assertRaises(KeyboardInterrupt):
                    _write_json_pair_atomic([(p1, {"v": 2}), (p2, {"g": 2})])
            bak_files = [fn for fn in os.listdir(tmpdir) if fn.startswith(".bak_")]
            self.assertEqual(len(bak_files), 1)

        # 2. Multi-component perturbation connectivity + single-span 2-track closure + active start_e routable fallback + speed + mutual edge intersection
        two_comp = {
            "stations": [
                {"id": "A1", "platform_edge_ids": ["a1_fw", "a1_bw"], "yard_edge_ids": [], "electrification": "none"},
                {"id": "A2", "platform_edge_ids": ["a2_fw", "a2_bw"], "yard_edge_ids": [], "electrification": "none"},
                {"id": "B1", "platform_edge_ids": ["b1_fw", "b1_bw"], "yard_edge_ids": [], "electrification": "none"},
                {"id": "B2", "platform_edge_ids": ["b2_fw", "b2_bw"], "yard_edge_ids": [], "electrification": "none"},
            ],
            "corridors": [
                {"id": "CA", "num_tracks": 2, "line_group": "mainline"},
                {"id": "CB", "num_tracks": 2, "line_group": "mainline"},
            ],
            "nodes": {
                "na0": {"id": "na0", "type": "buffer_stop", "x": 0.0, "y": 0.0, "z": 0.0},
                "na1": {"id": "na1", "type": "signal", "x": 100.0, "y": 0.0, "z": 0.0},
                "na2": {"id": "na2", "type": "signal", "x": 200.0, "y": 0.0, "z": 0.0},
                "na3": {"id": "na3", "type": "buffer_stop", "x": 300.0, "y": 0.0, "z": 0.0},
                "nb0": {"id": "nb0", "type": "buffer_stop", "x": 500.0, "y": 0.0, "z": 0.0},
                "nb1": {"id": "nb1", "type": "signal", "x": 600.0, "y": 0.0, "z": 0.0},
                "nb2": {"id": "nb2", "type": "signal", "x": 700.0, "y": 0.0, "z": 0.0},
                "nb3": {"id": "nb3", "type": "buffer_stop", "x": 800.0, "y": 0.0, "z": 0.0},
            },
            "edges": {
                "dummy_nr_first": {"id": "dummy_nr_first", "from_node": "na1", "to_node": "na0", "reverse_edge_id": "dummy_nr_rev", "routable": False, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "platform", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "electrification": "none", "geometry": [[100.0, 0.0, 0.0], [0.0, 0.0, 0.0]]},
                "dummy_nr_rev": {"id": "dummy_nr_rev", "from_node": "na0", "to_node": "na1", "reverse_edge_id": "dummy_nr_first", "routable": False, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "platform", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "electrification": "none", "geometry": [[0.0, 0.0, 0.0], [100.0, 0.0, 0.0]]},
                "a1_fw": {"id": "a1_fw", "from_node": "na0", "to_node": "na1", "reverse_edge_id": "a1_bw", "station_id": "A1", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "platform", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "electrification": "none", "geometry": [[0.0, 0.0, 0.0], [100.0, 0.0, 0.0]]},
                "a1_bw": {"id": "a1_bw", "from_node": "na1", "to_node": "na0", "reverse_edge_id": "a1_fw", "station_id": "A1", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "platform", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "electrification": "none", "geometry": [[100.0, 0.0, 0.0], [0.0, 0.0, 0.0]]},
                "a2_fw": {"id": "a2_fw", "from_node": "na2", "to_node": "na3", "reverse_edge_id": "a2_bw", "station_id": "A2", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "platform", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "electrification": "none", "geometry": [[200.0, 0.0, 0.0], [300.0, 0.0, 0.0]]},
                "a2_bw": {"id": "a2_bw", "from_node": "na3", "to_node": "na2", "reverse_edge_id": "a2_fw", "station_id": "A2", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "platform", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "electrification": "none", "geometry": [[300.0, 0.0, 0.0], [200.0, 0.0, 0.0]]},
                "CA_s1_TR_b0_fw": {"id": "CA_s1_TR_b0_fw", "corridor_id": "CA", "role": "mainline", "nominal_direction": True, "from_node": "na1", "to_node": "na2", "reverse_edge_id": "CA_s1_TR_b0_bw", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "electrification": "none", "geometry": [[100.0, 0.0, 0.0], [200.0, 0.0, 0.0]]},
                "CA_s1_TR_b0_bw": {"id": "CA_s1_TR_b0_bw", "corridor_id": "CA", "role": "mainline", "nominal_direction": False, "from_node": "na2", "to_node": "na1", "reverse_edge_id": "CA_s1_TR_b0_fw", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "electrification": "none", "geometry": [[200.0, 0.0, 0.0], [100.0, 0.0, 0.0]]},
                "CA_s2_TR_b0_fw": {"id": "CA_s2_TR_b0_fw", "corridor_id": "CA", "role": "mainline", "nominal_direction": True, "from_node": "na1", "to_node": "na2", "reverse_edge_id": "CA_s2_TR_b0_bw", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "electrification": "none", "geometry": [[100.0, 2.0, 0.0], [200.0, 2.0, 0.0]]},
                "CA_s2_TR_b0_bw": {"id": "CA_s2_TR_b0_bw", "corridor_id": "CA", "role": "mainline", "nominal_direction": False, "from_node": "na2", "to_node": "na1", "reverse_edge_id": "CA_s2_TR_b0_fw", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "electrification": "none", "geometry": [[200.0, 2.0, 0.0], [100.0, 2.0, 0.0]]},
                "b1_fw": {"id": "b1_fw", "from_node": "nb0", "to_node": "nb1", "reverse_edge_id": "b1_bw", "station_id": "B1", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "platform", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "electrification": "none", "geometry": [[500.0, 0.0, 0.0], [600.0, 0.0, 0.0]]},
                "b1_bw": {"id": "b1_bw", "from_node": "nb1", "to_node": "nb0", "reverse_edge_id": "b1_fw", "station_id": "B1", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "platform", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "electrification": "none", "geometry": [[600.0, 0.0, 0.0], [500.0, 0.0, 0.0]]},
                "b2_fw": {"id": "b2_fw", "from_node": "nb2", "to_node": "nb3", "reverse_edge_id": "b2_bw", "station_id": "B2", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "platform", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "electrification": "none", "geometry": [[700.0, 0.0, 0.0], [800.0, 0.0, 0.0]]},
                "b2_bw": {"id": "b2_bw", "from_node": "nb3", "to_node": "nb2", "reverse_edge_id": "b2_fw", "station_id": "B2", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "role": "platform", "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "electrification": "none", "geometry": [[800.0, 0.0, 0.0], [700.0, 0.0, 0.0]]},
                "CB_s1_TR_b0_fw": {"id": "CB_s1_TR_b0_fw", "corridor_id": "CB", "role": "mainline", "nominal_direction": True, "from_node": "nb1", "to_node": "nb2", "reverse_edge_id": "CB_s1_TR_b0_bw", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "electrification": "none", "geometry": [[600.0, 0.0, 0.0], [700.0, 0.0, 0.0]]},
                "CB_s1_TR_b0_bw": {"id": "CB_s1_TR_b0_bw", "corridor_id": "CB", "role": "mainline", "nominal_direction": False, "from_node": "nb2", "to_node": "nb1", "reverse_edge_id": "CB_s1_TR_b0_fw", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "track_class": "branch", "max_speed_mps": 20.0, "electrification": "none", "geometry": [[700.0, 0.0, 0.0], [600.0, 0.0, 0.0]]},
            },
            "transitions": [
                {"node_id": "na1", "from_edge": "a1_fw", "to_edge": "CA_s1_TR_b0_fw", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "na1", "from_edge": "a1_fw", "to_edge": "CA_s2_TR_b0_fw", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "na2", "from_edge": "CA_s1_TR_b0_fw", "to_edge": "a2_fw", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "na2", "from_edge": "CA_s2_TR_b0_fw", "to_edge": "a2_fw", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "na3", "from_edge": "a2_fw", "to_edge": "a2_bw", "type": "portal_reversal", "turn_angle_deg": 180.0},
                {"node_id": "na2", "from_edge": "a2_bw", "to_edge": "CA_s1_TR_b0_bw", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "na2", "from_edge": "a2_bw", "to_edge": "CA_s2_TR_b0_bw", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "na1", "from_edge": "CA_s1_TR_b0_bw", "to_edge": "a1_bw", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "na1", "from_edge": "CA_s2_TR_b0_bw", "to_edge": "a1_bw", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "na0", "from_edge": "a1_bw", "to_edge": "a1_fw", "type": "portal_reversal", "turn_angle_deg": 180.0},
                {"node_id": "nb1", "from_edge": "b1_fw", "to_edge": "CB_s1_TR_b0_fw", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "nb2", "from_edge": "CB_s1_TR_b0_fw", "to_edge": "b2_fw", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "nb3", "from_edge": "b2_fw", "to_edge": "b2_bw", "type": "portal_reversal", "turn_angle_deg": 180.0},
                {"node_id": "nb2", "from_edge": "b2_bw", "to_edge": "CB_s1_TR_b0_bw", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "nb1", "from_edge": "CB_s1_TR_b0_bw", "to_edge": "b1_bw", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "nb0", "from_edge": "b1_bw", "to_edge": "b1_fw", "type": "portal_reversal", "turn_angle_deg": 180.0},
            ],
            "signals": [], "switches": [],
        }
        res_strict = validate_graph(two_comp, check_crossings=False)
        self.assertFalse(res_strict["valid"])
        res_ok = validate_graph(two_comp, check_crossings=False, expected_components=[["A1", "A2"], ["B1", "B2"]])
        self.assertTrue(res_ok["valid"], res_ok["errors"])
        p_mc, rep_mc = apply_procedural_perturbations(
            two_comp, PerturbationConfig(seed=4, single_track_outage_prob=1.0, tsr_prob=0.0, platform_outage_prob=0.0)
        )
        # Span-scoped single-track closure only closes one span (CA_s1 or CA_s2, not both!) and keeps CB_s1 open!
        ca_closed = [eid for eid in rep_mc.closed_edges if eid.startswith("CA_")]
        self.assertEqual(len(ca_closed), 2)  # fw+bw of 1 span only
        self.assertEqual([eid for eid in rep_mc.closed_edges if eid.startswith("CB_")], [])
        self.assertTrue(any(s.startswith("CA_s") for s in rep_mc.forced_single_track_spans))

        # Validate active start_e skips initial non-routable edge
        res_p = validate_graph(p_mc, check_crossings=False, expected_components=[["A1", "A2"], ["B1", "B2"]])
        self.assertTrue(res_p["valid"], res_p["errors"])

        # Bad edge geometry + open speed > curve_speed must record validation errors without crashing
        bad_g = copy.deepcopy(two_comp)
        bad_g["edges"]["a1_fw"]["geometry"] = []
        bad_g["edges"]["b1_fw"]["design_speed_mps"] = 10.0
        res_bg = validate_graph(bad_g, check_crossings=True, expected_components=[["A1", "A2"], ["B1", "B2"]])
        self.assertTrue(any("missing valid geometry" in e for e in res_bg["errors"]))
        self.assertTrue(any("exceeds design_speed_mps" in e for e in res_bg["errors"]))

    def test_geometry_submeter_leads_suppressed_and_meter_leads_preserved(self) -> None:
        def _angle_deg(u, v) -> float:
            mu = math.hypot(u[0], u[1])
            mv = math.hypot(v[0], v[1])
            self.assertGreater(mu, 1e-9)
            self.assertGreater(mv, 1e-9)
            cos_a = max(-1.0, min(1.0, (u[0] * v[0] + u[1] * v[1]) / (mu * mv)))
            return math.degrees(math.acos(cos_a))

        # Non-axis-aligned C-bends where sub-meter leads (0.002 m, 0.35 m) would quantize into >5 deg kinks
        ang0 = math.radians(37.0)
        ang1 = math.radians(82.0)
        v0 = (math.cos(ang0), math.sin(ang0))
        v1 = (math.cos(ang1), math.sin(ang1))
        t_min = 200.0
        for lead0, lead1 in ((0.002, 0.0), (0.35, 0.0), (0.0, 0.002), (0.0, 0.35)):
            with self.subTest(lead0=lead0, lead1=lead1):
                t0 = t_min + lead0
                t1 = t_min + lead1
                p0 = (0.0, 0.0)
                p1 = (t0 * v0[0] + t1 * v1[0], t0 * v0[1] + t1 * v1[1])
                pts = generate_tangent_spline(p0, v0, p1, v1, step_m=35.0)
                self.assertGreaterEqual(len(pts), 3)
                # No sub-meter endpoint or interior segments
                self.assertGreaterEqual(math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]), 1.0)
                self.assertGreaterEqual(math.hypot(pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1]), 1.0)
                for i in range(len(pts) - 1):
                    self.assertGreaterEqual(
                        math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]),
                        1.0,
                    )
                # Check kinks after 3-decimal rounding (matching micro_builder 1 mm quantization)
                rpts = [(round(x, 3), round(y, 3)) for x, y in pts]
                self.assertLessEqual(
                    _angle_deg(v0, (rpts[1][0] - rpts[0][0], rpts[1][1] - rpts[0][1])),
                    5.0,
                )
                self.assertLessEqual(
                    _angle_deg((rpts[-1][0] - rpts[-2][0], rpts[-1][1] - rpts[-2][1]), v1),
                    5.0,
                )
                for i in range(1, len(rpts) - 1):
                    seg_a = (rpts[i][0] - rpts[i - 1][0], rpts[i][1] - rpts[i - 1][1])
                    seg_b = (rpts[i + 1][0] - rpts[i][0], rpts[i + 1][1] - rpts[i][1])
                    self.assertLessEqual(_angle_deg(seg_a, seg_b), 5.0)

        # >= 1.0 m leads (2.0 m) must still preserve arc_p0 and arc_p1
        pts_lead0 = generate_tangent_spline((0.0, 0.0), (1.0, 0.0), (102.0, 100.0), (0.0, 1.0), step_m=20.0)
        self.assertAlmostEqual(pts_lead0[1][0], 2.0, places=3)
        self.assertAlmostEqual(pts_lead0[1][1], 0.0, places=3)

        pts_lead1 = generate_tangent_spline((0.0, 0.0), (1.0, 0.0), (100.0, 102.0), (0.0, 1.0), step_m=20.0)
        self.assertAlmostEqual(pts_lead1[-2][0], 100.0, places=3)
        self.assertAlmostEqual(pts_lead1[-2][1], 100.0, places=3)

    def test_validate_graph_branching_switch_coverage_and_non_switch_allowance(self) -> None:
        base_net = {
            "stations": [
                {"id": "S1", "platform_edge_ids": ["p1_fw", "p1_bw"], "yard_edge_ids": [], "electrification": "none"},
                {"id": "S2", "platform_edge_ids": ["b1_fw", "b1_bw"], "yard_edge_ids": [], "electrification": "none"},
                {"id": "S3", "platform_edge_ids": ["m2_fw", "m2_bw", "b2_fw", "b2_bw"], "yard_edge_ids": [], "electrification": "none"},
            ],
            "nodes": {
                "n0": {"id": "n0", "type": "buffer_stop", "x": 0.0, "y": 0.0, "z": 0.0},
                "n_sig": {"id": "n_sig", "type": "signal", "x": 100.0, "y": 0.0, "z": 0.0},
                "n_sw": {"id": "n_sw", "type": "switch", "x": 200.0, "y": 0.0, "z": 0.0},
                "n_end1": {"id": "n_end1", "type": "buffer_stop", "x": 300.0, "y": 0.0, "z": 0.0},
                "n_end2": {"id": "n_end2", "type": "buffer_stop", "x": 300.0, "y": 40.0, "z": 0.0},
            },
            "edges": {
                "p1_fw": {"id": "p1_fw", "from_node": "n0", "to_node": "n_sig", "reverse_edge_id": "p1_bw", "station_id": "S1", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "role": "platform", "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none"},
                "p1_bw": {"id": "p1_bw", "from_node": "n_sig", "to_node": "n0", "reverse_edge_id": "p1_fw", "station_id": "S1", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "role": "platform", "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none"},
                "m1_fw": {"id": "m1_fw", "from_node": "n_sig", "to_node": "n_sw", "reverse_edge_id": "m1_bw", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "role": "mainline", "track_class": "branch", "max_speed_mps": 25.0, "min_radius_m": None, "electrification": "none"},
                "m1_bw": {"id": "m1_bw", "from_node": "n_sw", "to_node": "n_sig", "reverse_edge_id": "m1_fw", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "role": "mainline", "track_class": "branch", "max_speed_mps": 25.0, "min_radius_m": None, "electrification": "none"},
                "m2_fw": {"id": "m2_fw", "from_node": "n_sig", "to_node": "n_end2", "reverse_edge_id": "m2_bw", "station_id": "S3", "routable": True, "length_m": 204.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "role": "platform", "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none"},
                "m2_bw": {"id": "m2_bw", "from_node": "n_end2", "to_node": "n_sig", "reverse_edge_id": "m2_fw", "station_id": "S3", "routable": True, "length_m": 204.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "role": "platform", "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none"},
                "b1_fw": {"id": "b1_fw", "from_node": "n_sw", "to_node": "n_end1", "reverse_edge_id": "b1_bw", "station_id": "S2", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "role": "platform", "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none"},
                "b1_bw": {"id": "b1_bw", "from_node": "n_end1", "to_node": "n_sw", "reverse_edge_id": "b1_fw", "station_id": "S2", "routable": True, "length_m": 100.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "role": "platform", "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none"},
                "b2_fw": {"id": "b2_fw", "from_node": "n_sw", "to_node": "n_end2", "reverse_edge_id": "b2_bw", "station_id": "S3", "routable": True, "length_m": 108.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "role": "platform", "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none"},
                "b2_bw": {"id": "b2_bw", "from_node": "n_end2", "to_node": "n_sw", "reverse_edge_id": "b2_fw", "station_id": "S3", "routable": True, "length_m": 108.0, "max_segment_grade_pct": 0.0, "grade_pct": 0.0, "role": "platform", "track_class": "branch", "max_speed_mps": 20.0, "min_radius_m": None, "electrification": "none"},
            },
            "transitions": [
                {"node_id": "n0", "from_edge": "p1_bw", "to_edge": "p1_fw", "type": "portal_reversal", "turn_angle_deg": 180.0},
                # Non-switch multi-transition signal node using "through" transitions (must be allowed without switch entry)
                {"node_id": "n_sig", "from_edge": "p1_fw", "to_edge": "m1_fw", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "n_sig", "from_edge": "p1_fw", "to_edge": "m2_fw", "type": "through", "turn_angle_deg": 2.0},
                {"node_id": "n_sig", "from_edge": "m1_bw", "to_edge": "p1_bw", "type": "through", "turn_angle_deg": 0.0},
                {"node_id": "n_sig", "from_edge": "m2_bw", "to_edge": "p1_bw", "type": "through", "turn_angle_deg": 2.0},
                # Branching switch node
                {"node_id": "n_sw", "from_edge": "m1_fw", "to_edge": "b1_fw", "type": "switch_normal", "turn_angle_deg": 0.0},
                {"node_id": "n_sw", "from_edge": "m1_fw", "to_edge": "b2_fw", "type": "switch_diverging", "turn_angle_deg": 3.0},
                {"node_id": "n_sw", "from_edge": "b1_bw", "to_edge": "m1_bw", "type": "switch_merge", "turn_angle_deg": 0.0},
                {"node_id": "n_sw", "from_edge": "b2_bw", "to_edge": "m1_bw", "type": "switch_merge", "turn_angle_deg": 3.0},
                {"node_id": "n_end1", "from_edge": "b1_fw", "to_edge": "b1_bw", "type": "portal_reversal", "turn_angle_deg": 180.0},
                {"node_id": "n_end2", "from_edge": "m2_fw", "to_edge": "m2_bw", "type": "portal_reversal", "turn_angle_deg": 180.0},
                {"node_id": "n_end2", "from_edge": "b2_fw", "to_edge": "b2_bw", "type": "portal_reversal", "turn_angle_deg": 180.0},
            ],
            "signals": [],
            "switches": [],
        }

        # 1. Unregistered branching switch node n_sw must fail validation
        res_unreg = validate_graph(base_net, check_crossings=False)
        self.assertFalse(res_unreg["valid"])
        self.assertTrue(any("n_sw" in e for e in res_unreg["errors"]), res_unreg["errors"])
        self.assertFalse(any("n_sig" in e for e in res_unreg["errors"]), res_unreg["errors"])

        # 2. Registering n_sw passes while non-switch multi-transition n_sig remains valid without switch entry
        reg_net = copy.deepcopy(base_net)
        reg_net["switches"].append({
            "id": "n_sw_sw",
            "node_id": "n_sw",
            "region_id": "r1",
            "stem_edge_id": "m1_fw",
            "normal_edge_id": "b1_fw",
            "diverging_edge_id": "b2_fw",
            "turnout_type": "mainline_crossover",
            "normal_speed_mps": 44.44,
            "diverging_speed_mps": 22.22,
            "frog_ratio": "1:12",
            "station_id": None,
            "junction_id": None,
            "corridor_id": None,
        })
        res_ok = validate_graph(reg_net, check_crossings=False)
        self.assertTrue(res_ok["valid"], res_ok["errors"])

        # 3. Switch entry with invalid edge incidence/transition must fail validation
        bad_sw = copy.deepcopy(reg_net)
        bad_sw["switches"][0]["normal_edge_id"] = "b1_bw"
        res_bad_sw = validate_graph(bad_sw, check_crossings=False)
        self.assertFalse(res_bad_sw["valid"])


if __name__ == "__main__":
    unittest.main()
