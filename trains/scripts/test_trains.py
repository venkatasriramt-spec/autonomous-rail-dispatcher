"""
trains/scripts/test_trains.py
Unit and integration tests for trains/sim/, rolling stock specs,
procedural slice episode generation, rake rotation, SQLite export, and timetable integrity.
"""

import json
import os
import sqlite3
import sys
import tempfile
import unittest

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TRAINS_DIR = os.path.dirname(SCRIPT_DIR)
ROOT_DIR = os.path.dirname(TRAINS_DIR)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from export_to_db import convert_to_sqlite  # noqa: E402
from generate_master_timetable import generate_episode_timetable  # noqa: E402
from tracks.scripts.rail_engine.perturbations import (  # noqa: E402
    PerturbationConfig,
    apply_procedural_perturbations,
)
from trains.sim.interlocking import InterlockingController  # noqa: E402
from trains.sim.network_graph import RailGraph  # noqa: E402
from trains.sim.physics import (  # noqa: E402
    compute_braking_distance_m,
    compute_minimum_runtime_sec,
    compute_net_accel_mps2,
)
from trains.sim.simulator import RailSimulator  # noqa: E402
from validate_timetable import validate_static  # noqa: E402


NET_PATH = os.path.join(ROOT_DIR, "tracks", "network_data", "rail_network.json")
SLICE_PATH = os.path.join(ROOT_DIR, "tracks", "network_data", "slices", "alpine_zero_shot_test.json")
RS_PATH = os.path.join(TRAINS_DIR, "data", "rolling_stock_types.json")
TT_PATH = os.path.join(TRAINS_DIR, "data", "timetable.json")
RAKES_PATH = os.path.join(TRAINS_DIR, "data", "rakes_roster.json")
DB_PATH = os.path.join(TRAINS_DIR, "data", "trains.db")


class TestPhysics(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with open(RS_PATH, "r", encoding="utf-8") as f:
            cls.rs = json.load(f)

    def test_neutral_section_coasting(self) -> None:
        ice = self.rs["high_speed_emu_300"]
        a_powered = compute_net_accel_mps2(ice, speed_mps=40.0, grade_pct=0.0, neutral_section=False)
        a_neutral = compute_net_accel_mps2(ice, speed_mps=40.0, grade_pct=0.0, neutral_section=True)
        self.assertGreater(a_powered, 0.0)
        self.assertLess(a_neutral, 0.0)  # Only Davis resistance acts while coasting

    def test_grade_and_braking_distance(self) -> None:
        freight = self.rs["heavy_freight_cargo"]
        d_flat = compute_braking_distance_m(freight, speed_mps=25.0, grade_pct=0.0)
        d_down = compute_braking_distance_m(freight, speed_mps=25.0, grade_pct=-2.0)
        self.assertGreater(d_flat, 0.0)
        self.assertGreater(d_down, d_flat)

    def test_minimum_runtime(self) -> None:
        emu = self.rs["regional_emu_120"]
        edges = [
            {"length_m": 2000.0, "max_speed_mps": 44.4, "grade_pct": 0.0, "neutral_section": False},
            {"length_m": 2000.0, "max_speed_mps": 44.4, "grade_pct": 0.0, "neutral_section": False},
        ]
        uphill_edges = [
            {"length_m": 2000.0, "max_speed_mps": 44.4, "grade_pct": 2.0, "neutral_section": False},
            {"length_m": 2000.0, "max_speed_mps": 44.4, "grade_pct": 2.0, "neutral_section": False},
        ]
        t_no_dwell = compute_minimum_runtime_sec(edges, emu, stop_edge_indices={0, 1})
        t_uphill = compute_minimum_runtime_sec(uphill_edges, emu, stop_edge_indices={0, 1})
        t_with_dwell = compute_minimum_runtime_sec(
            edges, emu, stop_edge_indices={0, 1}, dwell_by_index={0: 60.0}
        )
        self.assertGreater(t_no_dwell, 100.0)
        self.assertGreater(t_uphill, t_no_dwell)
        self.assertAlmostEqual(t_with_dwell - t_no_dwell, 60.0, delta=1.0)


class TestNetworkGraphAndInterlocking(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with open(NET_PATH, "r", encoding="utf-8") as f:
            cls.net = json.load(f)
        with open(RS_PATH, "r", encoding="utf-8") as f:
            cls.rs = json.load(f)
        cls.graph = RailGraph(cls.net)

    def test_voltage_and_weight_compatibility(self) -> None:
        single_volt = self.rs["high_speed_emu_300"]
        intl_dual = self.rs["high_speed_intl_25kv"]
        edges_25kv = [
            eid for eid, e in self.net["edges"].items()
            if e.get("electrification") == "25kV_AC" and e.get("routable", True)
        ]
        self.assertTrue(edges_25kv, "Expected 25kV_AC edges in rail_network.json")
        sample_25 = edges_25kv[0]
        self.assertFalse(self.graph.is_edge_compatible(sample_25, single_volt))
        self.assertTrue(self.graph.is_edge_compatible(sample_25, intl_dual))

        gar = self.rs["gar_heavy_ore_freight"]
        hs_edges = [
            eid for eid, e in self.net["edges"].items()
            if e.get("track_class") == "high_speed" and e.get("routable", True)
        ]
        self.assertTrue(hs_edges)
        self.assertFalse(self.graph.is_edge_compatible(hs_edges[0], gar))

    def test_interlocking_bidirectional_resource_exclusion(self) -> None:
        il = InterlockingController(self.graph)
        shared_blocks = [b for b in self.graph.blocks if b.get("resource_id")]
        self.assertTrue(shared_blocks)
        b1 = shared_blocks[0]
        rid = b1["resource_id"]
        same_res = [b["id"] for b in shared_blocks if b.get("resource_id") == rid]
        b2_id = same_res[1] if len(same_res) > 1 else b1["id"]

        self.assertTrue(il.reserve_block("T1", b1["id"]))
        self.assertFalse(il.reserve_block("T2", b2_id))
        il.release_block("T1", b1["id"])
        self.assertTrue(il.reserve_block("T2", b2_id))

    def test_interlocking_conflict_group_release(self) -> None:
        il = InterlockingController(self.graph)
        b1 = self.graph.blocks[0]["id"]
        b2 = self.graph.blocks[1]["id"]
        self.assertTrue(il.reserve_block("T1", b1, conflict_groups=("X_SW_1",)))
        self.assertTrue(il.reserve_block("T1", b2, conflict_groups=("X_SW_1",)))
        self.assertFalse(il.can_reserve_block("T2", b1, conflict_groups=("X_SW_1",)))
        il.release_block("T1", b1)
        # T1 still holds b2 with X_SW_1
        self.assertFalse(il.can_reserve_block("T2", b1, conflict_groups=("X_SW_1",)))
        il.release_block("T1", b2)
        # Both blocks released -> conflict group X_SW_1 must now be free
        self.assertTrue(il.reserve_block("T2", b1, conflict_groups=("X_SW_1",)))


class TestSimulatorAndEpisodes(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with open(NET_PATH, "r", encoding="utf-8") as f:
            cls.net = json.load(f)
        with open(RS_PATH, "r", encoding="utf-8") as f:
            cls.rs = json.load(f)
        with open(TT_PATH, "r", encoding="utf-8") as f:
            cls.tt = json.load(f)
        with open(RAKES_PATH, "r", encoding="utf-8") as f:
            cls.rakes = json.load(f)
        cls.graph = RailGraph(cls.net)

    def test_cross_midnight_and_overnight_stop_holds(self) -> None:
        nj_services = [
            s for s in self.tt
            if s["service_class"] == "NightExpress" and s.get("service_type", "revenue") == "revenue"
        ]
        self.assertGreaterEqual(len(nj_services), 4)
        svc = nj_services[0]
        self.assertTrue(svc["is_multi_day"])
        self.assertEqual(svc["arrival_day_offset"], 1)

        dep_abs = svc["departure_day_offset"] * 86400.0 + svc["departure_sec"]
        arr_abs = svc["arrival_day_offset"] * 86400.0 + svc["arrival_sec"]
        sim = RailSimulator(
            self.net,
            self.rs,
            [svc],
            start_sec=dep_abs - 300.0,
            horizon_sec=12.0 * 3600.0,
            dt_sec=2.0,
        )
        res = sim.run_until_complete()
        self.assertEqual(res["collisions"], 0)
        self.assertEqual(res["deadlocks"], 0)
        self.assertEqual(res["completed_trains"], 1)
        tr = sim.trains[svc["train_number"]]
        self.assertAlmostEqual(tr.actual_arrival_sec, arr_abs, delta=300.0)

    def test_hold_train_smooth_braking_while_running(self) -> None:
        ice = next(
            s for s in self.tt
            if s["service_class"] == "HighSpeed" and s.get("service_type", "revenue") == "revenue"
        )
        dep = ice["departure_sec"] + ice["departure_day_offset"] * 86400.0
        sim = RailSimulator(self.net, self.rs, [ice], start_sec=dep, horizon_sec=dep + 3600.0, dt_sec=1.0)
        for _ in range(120):
            sim.step()
        tr = sim.trains[ice["train_number"]]
        v_before = tr.speed_mps
        self.assertGreater(v_before, 20.0)
        sim.hold_train(ice["train_number"], sim.time_sec + 120.0)
        sim.step()
        self.assertGreater(tr.speed_mps, 10.0)  # Physical deceleration, not instant 0
        self.assertLess(tr.speed_mps, v_before)
        for _ in range(100):
            sim.step()
        self.assertEqual(tr.speed_mps, 0.0)

    def test_reroute_train_validates_remaps_and_releases_blocks(self) -> None:
        ice = next(s for s in self.tt if s["service_class"] == "HighSpeed")
        dep = ice["departure_sec"] + ice["departure_day_offset"] * 86400.0
        sim = RailSimulator(self.net, self.rs, [ice], start_sec=dep, horizon_sec=dep + 3600.0, dt_sec=1.0)
        for _ in range(15):
            sim.step()
        tn = ice["train_number"]
        tr = sim.trains[tn]
        cur_e = tr.route_edges[tr.edge_idx]
        nxt_e = tr.route_edges[tr.edge_idx + 1]

        # Reject disconnected / wrong-start reroute
        self.assertFalse(sim.reroute_train(tn, [nxt_e]))
        self.assertFalse(sim.reroute_train(tn, [cur_e, "NONEXISTENT_EDGE"]))

        # Valid shorter reroute must remap/drop stale dwells without IndexError and free dropped blocks
        self.assertTrue(sim.reroute_train(tn, [cur_e, nxt_e]))
        sim.step()  # Should not raise IndexError

    def test_turnout_speed_lookahead_compliance(self) -> None:
        ice = next(s for s in self.tt if s["service_class"] == "HighSpeed")
        dep = ice["departure_sec"] + ice["departure_day_offset"] * 86400.0
        sim = RailSimulator(self.net, self.rs, [ice], start_sec=dep, horizon_sec=dep + 2400.0, dt_sec=1.0)
        max_excess = 0.0
        for _ in range(1500):
            sim.step()
            tr = sim.trains[ice["train_number"]]
            if tr.status == "completed":
                break
            ce = sim.graph.edges[tr.route_edges[tr.edge_idx]]
            vmax = min(float(tr.consist["max_speed_mps"]), float(ce["max_speed_mps"]))
            max_excess = max(max_excess, tr.speed_mps - vmax)
        self.assertLessEqual(max_excess, 2.0)

    def test_collision_detection_counts_overlap(self) -> None:
        ice = next(s for s in self.tt if s["service_class"] == "HighSpeed")
        s1 = dict(ice, train_number="COL-1")
        s2 = dict(ice, train_number="COL-2")
        dep = ice["departure_sec"] + ice["departure_day_offset"] * 86400.0
        sim = RailSimulator(self.net, self.rs, [s1, s2], start_sec=dep, horizon_sec=dep + 600.0, dt_sec=1.0)
        # Force both trains physically onto the same track coordinates
        t1, t2 = sim.trains["COL-1"], sim.trains["COL-2"]
        t1.status = t2.status = "running"
        t1.actual_departure_sec = t2.actual_departure_sec = dep
        t1.edge_idx = t2.edge_idx = 5
        t1.dist_along_route_m = t2.dist_along_route_m = t1.cum_edge_end_m[5] - 10.0
        t1.reserved_blocks = [sim.graph.block_of_edge[t1.route_edges[5]]]
        t2.reserved_blocks = [sim.graph.block_of_edge[t2.route_edges[5]]]
        sim.step()
        self.assertGreaterEqual(sim.collisions, 1)

    def test_breakdown_and_dispatcher_hooks(self) -> None:
        svc = next(s for s in self.tt if s["service_class"] == "SBahn")
        dep = svc["departure_sec"] + svc["departure_day_offset"] * 86400.0
        sim = RailSimulator(
            self.net,
            self.rs,
            [svc],
            start_sec=dep - 10.0,
            horizon_sec=dep + 7200.0,
            dt_sec=1.0,
        )
        for _ in range(30):
            sim.step()
        tn = svc["train_number"]
        sim.trigger_breakdown(tn, 30.0)
        self.assertEqual(sim.trains[tn].status, "broken_down")
        for _ in range(40):
            sim.step()
        self.assertIn(sim.trains[tn].status, ("running", "dwelling", "completed"))

    def test_rake_rotation_and_static_integrity(self) -> None:
        res = validate_static(self.graph, self.rs, self.tt, self.rakes)
        self.assertEqual(res["errors"], [])

    def test_zero_shot_slice_episode_generator(self) -> None:
        self.assertTrue(os.path.exists(SLICE_PATH), f"Missing slice: {SLICE_PATH}")
        with open(SLICE_PATH, "r", encoding="utf-8") as f:
            slice_net = json.load(f)
        ep_services = generate_episode_timetable(
            slice_net,
            self.rs,
            seed=123,
            window_start_sec=7.0 * 3600.0,
            window_hours=2.0,
            num_passenger_services=6,
            num_adhoc_freight=2,
        )
        self.assertGreaterEqual(len(ep_services), 4)
        sim = RailSimulator(
            slice_net,
            self.rs,
            ep_services,
            start_sec=7.0 * 3600.0,
            horizon_sec=13.0 * 3600.0,
            dt_sec=2.0,
        )
        res = sim.run_until_complete()
        self.assertEqual(res["collisions"], 0)
        self.assertGreaterEqual(res["completed_trains"], 1)

    def test_sqlite_db_export_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = os.path.join(tmpdir, "test_trains.db")
            convert_to_sqlite(data_dir=os.path.join(TRAINS_DIR, "data"), db_path=tmp_db)
            conn = sqlite3.connect(tmp_db)
            cur = conn.cursor()
            n_svcs = cur.execute("SELECT COUNT(*) FROM train_services").fetchone()[0]
            n_multi = cur.execute("SELECT COUNT(*) FROM train_services WHERE is_multi_day = 1").fetchone()[0]
            n_night_pax = cur.execute(
                "SELECT COUNT(*) FROM train_services WHERE is_nocturnal = 1 AND service_class != 'Freight'"
            ).fetchone()[0]
            n_ecs = cur.execute(
                "SELECT COUNT(*) FROM train_services WHERE service_type IN ('ecs_pullout', 'ecs_return')"
            ).fetchone()[0]
            n_rakes = cur.execute("SELECT COUNT(*) FROM physical_rakes").fetchone()[0]
            n_stabling = cur.execute("SELECT COUNT(*) FROM physical_rakes WHERE stabling_edge_id != ''").fetchone()[0]
            conn.close()
            self.assertEqual(n_svcs, len(self.tt))
            self.assertEqual(n_rakes, len(self.rakes))
            self.assertEqual(n_stabling, len(self.rakes))
            self.assertGreater(n_ecs, 0)
            self.assertGreater(n_multi, 0)
            self.assertGreater(n_night_pax, 0)

    def test_simulator_enforces_switch_conflict_groups(self) -> None:
        # Find two transitions sharing the same switch conflict_group but landing on distinct blocks
        by_cg = {}
        for tr in self.net["transitions"]:
            cg = tr.get("conflict_group")
            if cg:
                by_cg.setdefault(cg, []).append(tr)
        pair = None
        for cg, trs in by_cg.items():
            for i in range(len(trs)):
                for j in range(i + 1, len(trs)):
                    b1 = self.graph.block_of_edge.get(trs[i]["to_edge"])
                    b2 = self.graph.block_of_edge.get(trs[j]["to_edge"])
                    b1_from = self.graph.block_of_edge.get(trs[i]["from_edge"])
                    b2_from = self.graph.block_of_edge.get(trs[j]["from_edge"])
                    if (
                        b1 and b2 and b1 != b2 and b1_from and b2_from and b1_from != b2_from
                        and self.graph.blocks_by_id[b1]["resource_id"] != self.graph.blocks_by_id[b2]["resource_id"]
                        and self.graph.blocks_by_id[b1_from]["resource_id"] != self.graph.blocks_by_id[b2_from]["resource_id"]
                    ):
                        pair = (cg, trs[i], trs[j], b1, b2)
                        break
                if pair:
                    break
            if pair:
                break
        self.assertIsNotNone(pair)
        cg, tr1, tr2, b1, b2 = pair
        svc_base = {
            "service_class": "Regional",
            "rolling_stock_type": "regional_dmu_120",
            "departure_day_offset": 0,
            "departure_sec": 3600.0,
            "arrival_day_offset": 0,
            "arrival_sec": 4200.0,
            "stops": [],
        }
        s1 = dict(svc_base, train_number="CG-1", route_edges=[tr1["from_edge"], tr1["to_edge"]])
        s2 = dict(svc_base, train_number="CG-2", route_edges=[tr2["from_edge"], tr2["to_edge"]])
        sim = RailSimulator(self.net, self.rs, [s1, s2], start_sec=3595.0, horizon_sec=3700.0, dt_sec=1.0)
        sim.step()
        # Run a few steps so CG-1 tries to reserve b1 ahead (locking switch conflict_group `cg`)
        for _ in range(8):
            sim.step()
        # Both trains cannot hold conflict_group `cg` simultaneously
        self.assertEqual(sim.interlocking.conflict_owner.get(cg), "CG-1")
        self.assertFalse(sim.interlocking.can_reserve_block("CG-2", b2, conflict_groups=(cg,)))

    def test_simulator_reversal_stops_for_cab_swap(self) -> None:
        rev_svc = next(
            s for s in self.tt
            if any(
                "reversal" in self.graph.transition_map.get((s["route_edges"][i], s["route_edges"][i + 1]), {}).get("type", "")
                for i in range(len(s["route_edges"]) - 1)
            )
        )
        dep = rev_svc["departure_day_offset"] * 86400.0 + rev_svc["departure_sec"]
        sim = RailSimulator(self.net, self.rs, [rev_svc], start_sec=dep - 10.0, horizon_sec=dep + 14400.0, dt_sec=2.0)
        saw_reversal_stop = False
        tr = sim.trains[rev_svc["train_number"]]
        for _ in range(7200):
            sim.step()
            if tr.status in ("reversing", "dwelling") and tr.completed_reversals:
                self.assertEqual(tr.speed_mps, 0.0)
                saw_reversal_stop = True
                break
            if tr.status == "completed":
                break
        self.assertTrue(saw_reversal_stop, f"Expected cab-swap stop at reversal for {rev_svc['train_number']}")

    def test_persistent_rake_lifecycle_and_delay_propagation(self) -> None:
        # Pick a rake that has an ECS pullout + revenue + ECS return chain
        svc_by_num = {s["train_number"]: s for s in self.tt}
        chosen_rk = next(
            r for r in self.rakes
            if len(r["service_numbers"]) >= 3
            and any(svc_by_num[tn].get("service_type") == "ecs_pullout" for tn in r["service_numbers"])
            and any(svc_by_num[tn].get("service_type") == "ecs_return" for tn in r["service_numbers"])
        )
        rk_svcs = [svc_by_num[tn] for tn in chosen_rk["service_numbers"]]
        first_dep = rk_svcs[0]["departure_day_offset"] * 86400.0 + rk_svcs[0]["departure_sec"]
        sim = RailSimulator(
            self.net,
            self.rs,
            rk_svcs,
            start_sec=max(0.0, first_dep - 600.0),
            horizon_sec=48.0 * 3600.0,
            dt_sec=4.0,
            rakes=[chosen_rk],
            chain_rakes=True,
        )
        first_tn = rk_svcs[0]["train_number"]
        second_tn = rk_svcs[1]["train_number"]
        self.assertEqual(sim.trains[first_tn].status, "stabled")
        self.assertEqual(sim.trains[second_tn].status, "waiting_inbound")
        self.assertTrue(sim.trains[first_tn].reserved_blocks)

        # Delay the ECS pullout enough to knock-on delay the first revenue leg
        second_dep = rk_svcs[1]["departure_day_offset"] * 86400.0 + rk_svcs[1]["departure_sec"]
        pull_rt = rk_svcs[0]["planned_runtime_sec"]
        sim.inject_delay(first_tn, (second_dep - first_dep) - pull_rt + 600.0)

        res = sim.run_until_complete()
        self.assertEqual(res["collisions"], 0)
        self.assertEqual(res["completed_trains"], len(rk_svcs))
        self.assertIn(chosen_rk["rake_id"], sim.stabled_rakes_at_end)
        self.assertGreater(sim.trains[second_tn].actual_departure_sec, second_dep)

    def test_forced_single_track_outage_prevents_head_on_deadlock(self) -> None:
        pnet, rep = apply_procedural_perturbations(self.net, PerturbationConfig(seed=42))
        self.assertIn("Alpine_Descent_s3", rep.forced_single_track_spans)
        # Route opposing trains between Flüelen_See and Schwyz_Tal across the forced single-track span Alpine_Descent_s3
        consist = self.rs["regional_emu_120"]
        pg = RailGraph(pnet)
        r_bw = pg.find_route(["Flüelen_See", "Schwyz_Tal"], consist, prefer_thru=False)
        r_fw = pg.find_route(["Schwyz_Tal", "Flüelen_See"], consist, prefer_thru=False)
        self.assertIsNotNone(r_bw)
        self.assertIsNotNone(r_fw)
        assert r_bw is not None and r_fw is not None
        self.assertIn("Alpine_Descent_s3_TL_b0_bw", pg.single_track_edge_span)
        self.assertIn("Alpine_Descent_s3_TL_b0_fw", pg.single_track_edge_span)
        base_svc = {
            "service_class": "Regional",
            "rolling_stock_type": "regional_emu_120",
            "departure_day_offset": 0,
            "departure_sec": 3600.0,
            "arrival_day_offset": 0,
            "arrival_sec": 4500.0,
            "stops": [],
        }
        s1 = dict(base_svc, train_number="FST-BW", route_edges=r_bw.edge_ids)
        s2 = dict(base_svc, train_number="FST-FW", route_edges=r_fw.edge_ids)
        sim = RailSimulator(pnet, self.rs, [s1, s2], start_sec=3600.0, horizon_sec=3600.0, dt_sec=2.0)
        res = sim.run_until_complete()
        self.assertEqual(res["collisions"], 0)
        self.assertEqual(res["deadlocks"], 0)
        self.assertEqual(res["completed_trains"], 2)

    def test_reroute_train_updates_chained_next_leg_continuity(self) -> None:
        svc_by_num = {s["train_number"]: s for s in self.tt}
        chosen = None
        for rk in self.rakes:
            if len(rk["service_numbers"]) < 2:
                continue
            leg0 = svc_by_num[rk["service_numbers"][0]]
            leg1 = svc_by_num[rk["service_numbers"][1]]
            dest_st = self.graph.edges[leg0["route_edges"][-1]].get("station_id")
            if not dest_st:
                continue
            consist0 = self.rs[leg0["rolling_stock_type"]]
            alts = [
                e for e in self.graph.station_candidate_edges(dest_st, consist0, allow_platform=True)
                if e != leg0["route_edges"][-1]
            ]
            for alt in alts:
                alt_route = self.graph.find_leg_route([leg0["route_edges"][0]], {alt}, consist0)
                if alt_route and alt_route[-1] != leg0["route_edges"][-1]:
                    chosen = (rk, leg0, leg1, alt_route)
                    break
            if chosen:
                break
        self.assertIsNotNone(chosen)
        rk, leg0, leg1, alt_route = chosen
        dep0 = leg0["departure_day_offset"] * 86400.0 + leg0["departure_sec"]
        sim = RailSimulator(
            self.net,
            self.rs,
            [leg0, leg1],
            start_sec=max(0.0, dep0 - 600.0),
            horizon_sec=12.0 * 3600.0,
            dt_sec=4.0,
            rakes=[rk],
            chain_rakes=True,
        )
        while sim.trains[leg0["train_number"]].status in ("stabled", "scheduled") and sim.time_sec < dep0 + 600.0:
            sim.step()
        self.assertTrue(sim.reroute_train(leg0["train_number"], alt_route))

        handoff_checked = False
        for _ in range(5000):
            sim.step()
            t0 = sim.trains[leg0["train_number"]]
            t1 = sim.trains[leg1["train_number"]]
            if t0.status == "completed" and not handoff_checked:
                dest_eid = t0.route_edges[-1]
                start_eid = t1.route_edges[0]
                dest_bid = self.graph.block_of_edge[dest_eid]
                start_bid = self.graph.block_of_edge[start_eid]
                self.assertEqual(t1.status, "turnaround")
                self.assertEqual(
                    self.graph.blocks_by_id[dest_bid]["resource_id"],
                    self.graph.blocks_by_id[start_bid]["resource_id"],
                )
                handoff_checked = True
            if t0.status == "completed" and t1.status == "completed":
                break
        self.assertTrue(handoff_checked)
        self.assertEqual(sim.collisions, 0)
        self.assertEqual(sim.deadlocks, 0)

    def test_pocket_shunt_rake_cycle(self) -> None:
        svc_by_num = {s["train_number"]: s for s in self.tt}
        chosen_rk = next(
            r for r in self.rakes
            if any(svc_by_num[tn].get("service_type") == "shunt_to_pocket" for tn in r["service_numbers"])
            and any(svc_by_num[tn].get("service_type") == "shunt_to_platform" for tn in r["service_numbers"])
        )
        rk_svcs = [svc_by_num[tn] for tn in chosen_rk["service_numbers"]]
        first_dep = rk_svcs[0]["departure_day_offset"] * 86400.0 + rk_svcs[0]["departure_sec"]
        sim = RailSimulator(
            self.net,
            self.rs,
            rk_svcs,
            start_sec=max(0.0, first_dep - 600.0),
            horizon_sec=72.0 * 3600.0,
            dt_sec=4.0,
            rakes=[chosen_rk],
            chain_rakes=True,
        )
        res = sim.run_until_complete()
        self.assertEqual(res["collisions"], 0)
        self.assertEqual(res["deadlocks"], 0)
        self.assertEqual(res["completed_trains"], len(rk_svcs))
        self.assertIn(chosen_rk["rake_id"], sim.stabled_rakes_at_end)

    def test_corridor_rail_span_covers_four_track_corridors(self) -> None:
        quad_edges = [
            eid for eid, e in self.net["edges"].items()
            if e.get("corridor_id") == "Stadtbahn_West_Outer"
            and e.get("role") in ("fast", "slow")
            and not e.get("station_id")
            and not e.get("junction_id")
        ]
        self.assertGreater(len(quad_edges), 0)
        for eid in quad_edges:
            self.assertIn(eid, self.graph.corridor_rail_span)
            self.assertNotIn(eid, self.graph.single_track_edge_span)

    def test_wrong_line_active_double_track_prevents_head_on_deadlock(self) -> None:
        # Close Donau_NW_Approach_TR so eastbound traffic must cross to Lpost wrong-line before Wye_Donau_NW
        import copy
        pnet = copy.deepcopy(self.net)
        for eid, e in pnet["edges"].items():
            if eid.startswith("Donau_NW_Approach_TR_"):
                e["active"] = False
                e["operational_status"] = "closed_maintenance"
        pg = RailGraph(pnet)
        consist = self.rs["regional_emu_120"]
        r_fw = pg.find_route(["Neustadt_Crossroads", "Donau_River_City"], consist, prefer_thru=False)
        r_bw = pg.find_route(["Donau_River_City", "Neustadt_Crossroads"], consist, prefer_thru=False)
        self.assertIsNotNone(r_fw)
        self.assertIsNotNone(r_bw)
        assert r_fw is not None and r_bw is not None
        base_svc = {
            "service_class": "Regional",
            "rolling_stock_type": "regional_emu_120",
            "departure_day_offset": 0,
            "departure_sec": 3600.0,
            "arrival_day_offset": 0,
            "arrival_sec": 4800.0,
            "stops": [],
        }
        s_fw = dict(base_svc, train_number="WL-FW", route_edges=r_fw.edge_ids)
        s_bw = dict(base_svc, train_number="WL-BW", route_edges=r_bw.edge_ids)
        sim = RailSimulator(pnet, self.rs, [s_fw, s_bw], start_sec=3600.0, horizon_sec=3600.0, dt_sec=2.0)
        res = sim.run_until_complete()
        self.assertEqual(res["collisions"], 0)
        self.assertEqual(res["deadlocks"], 0)
        self.assertEqual(res["completed_trains"], 2)

    def test_freight_routing_prefers_yard_over_sole_platform(self) -> None:
        gar = self.rs["heavy_freight_cargo"]
        plan = self.graph.find_route(
            ["Depot_Rhine_Port", "Port_Chem_Dock"],
            gar,
            allow_yard_endpoints=True,
        )
        self.assertIsNotNone(plan)
        assert plan is not None
        self.assertEqual(self.graph.edges[plan.edge_ids[-1]]["role"], "yard")

    def test_chained_rake_reroute_handles_closed_next_dest_and_stabled_origin(self) -> None:
        import copy
        svc_by_num = {s["train_number"]: s for s in self.tt}
        chosen = None
        for rk in self.rakes:
            if len(rk["service_numbers"]) < 2:
                continue
            l0 = svc_by_num[rk["service_numbers"][0]]
            l1 = svc_by_num[rk["service_numbers"][1]]
            st0_dest = self.graph.edges[l0["route_edges"][-1]].get("station_id")
            st1_dest = self.graph.edges[l1["route_edges"][-1]].get("station_id")
            if not st0_dest or not st1_dest:
                continue
            c0 = self.rs[l0["rolling_stock_type"]]
            c1 = self.rs[l1["rolling_stock_type"]]
            alts0 = [e for e in self.graph.station_candidate_edges(st0_dest, c0, allow_platform=True) if e != l0["route_edges"][-1]]
            alts1 = [e for e in self.graph.station_candidate_edges(st1_dest, c1, allow_platform=True) if e != l1["route_edges"][-1]]
            if alts0 and alts1:
                alt_r0 = self.graph.find_leg_route([l0["route_edges"][0]], {alts0[0]}, c0, allow_yard_transit=True)
                if alt_r0 and alt_r0[-1] != l0["route_edges"][-1]:
                    chosen = (rk, l0, l1, alt_r0)
                    break
        self.assertIsNotNone(chosen)
        rk, l0, l1, alt_r0 = chosen

        pnet = copy.deepcopy(self.net)
        # Close leg 1's nominal destination platform
        l1_dest = l1["route_edges"][-1]
        l1_dest_rev = pnet["edges"][l1_dest].get("reverse_edge_id")
        pnet["edges"][l1_dest]["active"] = False
        if l1_dest_rev:
            pnet["edges"][l1_dest_rev]["active"] = False

        dep0 = l0["departure_day_offset"] * 86400.0 + l0["departure_sec"]
        sim = RailSimulator(
            pnet,
            self.rs,
            [l0, l1],
            start_sec=max(0.0, dep0 - 600.0),
            horizon_sec=12.0 * 3600.0,
            dt_sec=4.0,
            rakes=[rk],
            chain_rakes=True,
        )
        # Reassign stabled leg 0 route onto alt_r0 even while leg 1's nominal destination is closed
        self.assertTrue(sim.reassign_unspawned_route(l0["train_number"], alt_r0))
        res = sim.run_until_complete()
        self.assertEqual(res["collisions"], 0)
        self.assertEqual(res["deadlocks"], 0)
        self.assertEqual(res["completed_trains"], 2)


if __name__ == "__main__":
    unittest.main()
