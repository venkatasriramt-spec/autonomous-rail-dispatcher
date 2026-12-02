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
import unittest

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from rail_engine import (
    DEFAULT_TERRAIN,
    TRAIN_VAL_TEST_PRESETS,
    TRACK_PROFILES,
    CountryTerrain,
    StationSpec,
    WyeLegSpec,
    JunctionSpec,
    CorridorSpec,
    NationalMacroPlan,
    MicroNetworkBuilder,
    get_port_pose,
    build_national_macro_plan,
    audit_macro_plan,
    build_full_micro_network,
    slice_network_by_regions,
    PerturbationConfig,
    apply_procedural_perturbations,
)
from rail_engine.geometry import (
    compute_polyline_lengths,
    generate_tangent_spline,
    generate_quintic_turnout_offset,
    offset_polyline,
    slice_polyline,
    solve_vertical_profile,
    segment_intersection_min_dz,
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
        zs = [DEFAULT_TERRAIN.elevation(float(x), -40000.0) for x in range(-51000, -41000, 100)]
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
        g2 = builder.build()
        self.assertEqual(len(g1["nodes"]), len(g2["nodes"]))
        self.assertEqual(len(g1["edges"]), len(g2["edges"]))
        self.assertEqual(len(g1["switches"]), len(g2["switches"]))
        self.assertEqual(len(g1["signals"]), len(g2["signals"]))
        self.assertEqual(len(g1["corridors"]), len(g2["corridors"]))

    def test_unidirectional_corridor_and_two_track_mixed_spacing(self) -> None:
        stA = StationSpec("SA", "A", "town", "capital_metro", 0.0, 0.0, 0.0, 180.0, 2, is_terminal=True)
        # Note SA front is buffer; attach to back (+X outward since angle=180 -> back points +X!)
        jC = JunctionSpec(
            "JC", "C", "capital_metro", 2000.0, 0.0, 0.0,
            legs=[
                WyeLegSpec("west", 180.0, 2, "freight", 600.0),
                WyeLegSpec("east", 0.0, 2, "regional", 600.0),
                WyeLegSpec("south", -90.0, 1, "branch", 600.0),
            ],
            connected_pairs=[("west", "east")],
        )
        stD = StationSpec("SD", "D", "town", "capital_metro", 4000.0, 0.0, 0.0, 0.0, 2, is_terminal=True)
        # Regional corridor (4.0m) attaching to freight 2-track leg (4.2m) and bidirectional=False!
        c1 = CorridorSpec("C_AC", "AC", "capital_metro", "SA:back", "JC:west", "regional", 2, bidirectional=False)
        c2 = CorridorSpec("C_CD", "CD", "capital_metro", "JC:east", "SD:back", "regional", 2)
        plan = NationalMacroPlan({"SA": stA, "SD": stD}, {"JC": JunctionSpec(
            "JC", "C", "capital_metro", 2000.0, 0.0, 0.0,
            legs=[WyeLegSpec("west", 180.0, 2, "freight", 600.0), WyeLegSpec("east", 0.0, 2, "regional", 600.0)],
            connected_pairs=[("west", "east")],
        )}, [c1, c2], [])
        net = MicroNetworkBuilder(plan, DEFAULT_TERRAIN).build()
        c_ac = next(c for c in net["corridors"] if c["id"] == "C_AC")
        self.assertFalse(c_ac["bidirectional"])
        non_routable = [eid for eid in c_ac["edge_ids"] if not net["edges"][eid]["routable"]]
        self.assertGreater(len(non_routable), 0)
        # Check validator passes with intentionally non-routable physical reverse edges
        res = validate_graph(net, check_crossings=False)
        self.assertFalse(any("dead-end" in e or "non-routable" in e for e in res["errors"]), res["errors"])
        # Reject track-count mismatch (2-track corridor attached to 1-track leg)
        stE = StationSpec("SE", "E", "town", "capital_metro", 2000.0, -2000.0, 0.0, -90.0, 2, is_terminal=True)
        bad_plan = NationalMacroPlan(
            {"SA": stA, "SD": stD, "SE": stE},
            {"JC": jC},
            [c1, c2, CorridorSpec("Bad", "Bad", "capital_metro", "JC:south", "SE:back", "regional", 2)],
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


if __name__ == "__main__":
    unittest.main()
