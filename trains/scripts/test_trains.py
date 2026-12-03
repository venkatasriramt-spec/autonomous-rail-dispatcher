"""
trains/scripts/test_trains.py
Unit and integration tests for trains/sim/, rolling stock specs,
procedural slice episode generation, SQLite export, and timetable integrity.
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
if TRAINS_DIR not in sys.path:
    sys.path.insert(0, TRAINS_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from export_to_db import convert_to_sqlite  # noqa: E402
from generate_master_timetable import generate_episode_timetable  # noqa: E402
from sim.interlocking import InterlockingController  # noqa: E402
from sim.network_graph import RailGraph  # noqa: E402
from sim.physics import (  # noqa: E402
    compute_braking_distance_m,
    compute_minimum_runtime_sec,
    compute_net_accel_mps2,
)
from sim.simulator import RailSimulator  # noqa: E402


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
            {"length_m": 2000.0, "max_speed_mps": 44.4, "avg_grade_pct": 0.0, "neutral_section": False},
            {"length_m": 2000.0, "max_speed_mps": 44.4, "avg_grade_pct": 0.0, "neutral_section": False},
        ]
        t_no_dwell = compute_minimum_runtime_sec(edges, emu, stop_edge_indices={0, 1})
        t_with_dwell = compute_minimum_runtime_sec(
            edges, emu, stop_edge_indices={0, 1}, dwell_by_index={0: 60.0}
        )
        self.assertGreater(t_no_dwell, 100.0)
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
        # Find a block that has a shared resource_id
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

    def test_cross_midnight_and_signal_holding(self) -> None:
        # Pick one NightExpress multi-day service and run simulator from 22:00 to 07:00 (+1d)
        nj_services = [s for s in self.tt if s["service_class"] == "NightExpress"]
        self.assertGreaterEqual(len(nj_services), 2)
        svc = nj_services[0]
        self.assertTrue(svc["is_multi_day"])
        self.assertEqual(svc["arrival_day_offset"], 1)

        sim = RailSimulator(
            self.net,
            self.rs,
            [svc],
            start_sec=21.0 * 3600.0,
            horizon_sec=32.0 * 3600.0,
            dt_sec=2.0,
        )
        res = sim.run_until_complete()
        # Interlocking must prevent any collision even under uncoordinated random episode traffic
        self.assertEqual(res["collisions"], 0)
        self.assertGreaterEqual(res["completed_trains"], 1)
        self.assertEqual(res["completed_trains"], 1)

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
        # Advance until active
        for _ in range(30):
            sim.step()
        tn = svc["train_number"]
        sim.trigger_breakdown(tn, 30.0)
        self.assertEqual(sim.trains[tn].status, "broken_down")
        for _ in range(40):
            sim.step()
        self.assertIn(sim.trains[tn].status, ("running", "dwelling", "finished"))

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
        # Interlocking must prevent any collision even under uncoordinated random episode traffic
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
            n_rakes = cur.execute("SELECT COUNT(*) FROM physical_rakes").fetchone()[0]
            conn.close()
            self.assertEqual(n_svcs, len(self.tt))
            self.assertEqual(n_rakes, len(self.rakes))
            self.assertGreater(n_multi, 0)
            self.assertGreater(n_night_pax, 0)


if __name__ == "__main__":
    unittest.main()
