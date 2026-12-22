"""
dispatcher/tests/test_dispatcher.py
Unit and integration tests for the AI dispatcher subsystem:
  - DispatchableRailSimulator physics parity and speed pacing control
  - CandidateRouteGenerator (alt platform, passing loop, Gleiswechselbetrieb detour, closed origin reassignment)
  - RailDispatchEnv action masking and multi-train step mechanics
  - EntityAttentionActorCritic forward pass, masked sampling, and train-ID-aligned GAE
  - Zero-shot policy inference on held-out slice
"""

import copy
import json
import os
import sys
import unittest
import numpy as np
import torch

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from dispatcher.baselines import FIFOBaseline, SmartLookaheadBaseline
from dispatcher.env import RailDispatchEnv
from dispatcher.features import EGO_DIM, MAX_NEIGHBORS, NEIGHBOR_DIM, OPT_DIM, build_pool_context, extract_train_observation
from dispatcher.model import EntityAttentionActorCritic
from dispatcher.policy import HybridAIDispatcher, NeuralDispatcherPolicy
from dispatcher.scenarios import ScenarioBank
from dispatcher.sim_adapter import (
    ROUTE_ALT_PLATFORM,
    ROUTE_DETOUR,
    ROUTE_KEEP,
    CandidateRouteGenerator,
    DispatchableRailSimulator,
)
from dispatcher.train import compute_train_id_gae
from tracks.scripts.rail_engine.perturbations import PerturbationConfig, apply_procedural_perturbations
from trains.sim.simulator import RailSimulator


class TestDispatcherAdapterAndEnv(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bank = ScenarioBank(preload_full=False)
        cls.slice_net = cls.bank.get_network("alpine_zero_shot_test")

    def test_simulator_parity_at_full_speed(self) -> None:
        ep = self.bank.build_slice_episode(
            "alpine_zero_shot_test", seed=11, severity="none", num_passenger=6, num_freight=2, inject_disruptions=False
        )
        base_sim = RailSimulator(ep.net_dict, ep.rolling_stock, ep.services, start_sec=ep.start_sec, horizon_sec=3600.0, dt_sec=2.0)
        disp_sim = DispatchableRailSimulator(ep.net_dict, ep.rolling_stock, ep.services, start_sec=ep.start_sec, horizon_sec=3600.0, dt_sec=2.0)

        for _ in range(300):
            base_sim.step()
            disp_sim.step()

        self.assertEqual(base_sim.summary(), disp_sim.summary())

    def test_speed_pacing_reduces_cruise_speed(self) -> None:
        ep = self.bank.build_slice_episode(
            "alpine_zero_shot_test", seed=12, severity="none", num_passenger=2, num_freight=0, inject_disruptions=False
        )
        svc = ep.services[0]
        dep = svc["departure_day_offset"] * 86400.0 + svc["departure_sec"]
        sim = DispatchableRailSimulator(ep.net_dict, ep.rolling_stock, [svc], start_sec=dep, horizon_sec=3600.0, dt_sec=1.0)
        tid = svc["train_number"]
        for _ in range(120):
            sim.step()
        v_full = sim.trains[tid].speed_mps
        self.assertGreater(v_full, 15.0)

        sim.set_speed_ratio(tid, 0.55)
        for _ in range(60):
            sim.step()
        tr = sim.trains[tid]
        cur_vmax = min(float(tr.consist["max_speed_mps"]), float(sim.graph.edges[tr.route_edges[tr.edge_idx]]["max_speed_mps"]))
        self.assertLessEqual(tr.speed_mps, cur_vmax * 0.55 + 0.5)

    def test_candidate_detour_and_origin_reassignment_on_outages(self) -> None:
        ep = self.bank.build_slice_episode(
            "alpine_zero_shot_train", seed=42, severity="heavy", num_passenger=16, num_freight=6, inject_disruptions=False
        )
        sim = DispatchableRailSimulator(ep.net_dict, ep.rolling_stock, ep.services, start_sec=ep.start_sec, horizon_sec=ep.horizon_sec, dt_sec=2.0)
        rg = CandidateRouteGenerator(sim)

        blocked_trains = 0
        fixed_trains = 0
        for tr in sim.trains.values():
            opts = rg.get_candidates(tr)
            if not opts[ROUTE_KEEP].valid:
                blocked_trains += 1
                if opts[ROUTE_DETOUR].valid:
                    self.assertTrue(sim.apply_candidate_option(tr.train_id, opts[ROUTE_DETOUR]))
                    fixed_trains += 1
                elif opts[ROUTE_ALT_PLATFORM].valid:
                    self.assertTrue(sim.apply_candidate_option(tr.train_id, opts[ROUTE_ALT_PLATFORM]))
                    fixed_trains += 1
        self.assertGreater(blocked_trains, 0)
        self.assertGreater(fixed_trains, 0)

    def test_env_masking_model_forward_and_gae(self) -> None:
        ep = self.bank.build_slice_episode("alpine_zero_shot_test", seed=15, severity="medium", num_passenger=8, num_freight=3)
        env = RailDispatchEnv(lambda: ep, max_trains=12, decision_interval_sec=20.0, max_decision_steps=30)
        obs = env.reset()
        self.assertEqual(obs["ego"].shape, (12, EGO_DIM))
        self.assertEqual(obs["neighbors"].shape, (12, MAX_NEIGHBORS, NEIGHBOR_DIM))
        self.assertEqual(obs["route_opts"].shape, (12, 4, OPT_DIM))

        model = EntityAttentionActorCritic(d_model=64)
        obs_t = {k: torch.from_numpy(v[None, ...]) for k, v in obs.items()}
        acts, logp, ent, val = model.sample_and_eval(obs_t)
        self.assertEqual(acts.shape, (1, 12, 3))
        self.assertEqual(val.shape, (1, 12))

        # Backprop check
        loss = (val[obs_t["train_mask"]].mean() - logp[obs_t["train_mask"]].mean() - 0.01 * ent[obs_t["train_mask"]].mean())
        loss.backward()

        # Step env
        c_ids = list(env._controlled_ids)
        next_obs, rew, done, info = env.step(acts[0].numpy())
        self.assertEqual(rew.shape, (12,))
        self.assertIn("controlled_ids", info)

        # GAE alignment check when slot indices swap
        rew_arr = np.zeros((2, 1, 3), dtype=np.float32)
        val_arr = np.zeros((2, 1, 3), dtype=np.float32)
        rew_arr[0, 0, 0] = 1.0
        val_arr[0, 0, 0] = 0.5
        val_arr[1, 0, 1] = 2.0  # Train A moved from slot 0 -> slot 1
        done_arr = np.zeros((2, 1), dtype=bool)
        mask_arr = np.ones((2, 1, 3), dtype=bool)
        c_seq = [[["A", "B", "C"]], [["B", "A", "C"]]]
        adv, ret = compute_train_id_gae(
            rew_arr, val_arr, done_arr, mask_arr, c_seq, [["B", "A", "C"]], np.zeros((1, 3), dtype=np.float32), gamma=1.0, gae_lambda=1.0
        )
        # Train A delta at t=0 should bootstrap from slot 1 at t=1 (val=2.0), not slot 0 (val=0.0)
        self.assertAlmostEqual(float(adv[0, 0, 0]), 1.0 + 2.0 - 0.5 - 2.0, delta=1e-4)  # delta_0 + gae_1 = (1 + 2 - 0.5) + (0 + 0 - 2) = 0.5
        self.assertAlmostEqual(float(ret[0, 0, 0]), 1.0, delta=1e-4)

    def test_neural_policy_zero_shot_execution(self) -> None:
        ep = self.bank.build_slice_episode("alpine_zero_shot_test", seed=21, severity="medium", num_passenger=6, num_freight=2)
        sim = DispatchableRailSimulator(ep.net_dict, ep.rolling_stock, ep.services, start_sec=ep.start_sec, horizon_sec=3600.0, dt_sec=2.0)
        rg = CandidateRouteGenerator(sim)
        for pol in (
            NeuralDispatcherPolicy(checkpoint_path=None, deterministic=True),
            HybridAIDispatcher(checkpoint_path=None, deterministic=True),
        ):
            pol.act(sim, rg)
            sim.step()
        self.assertEqual(sim.collisions, 0)

    def test_stabled_and_turnaround_origin_reassignment(self) -> None:
        ep = self.bank.build_slice_episode(
            "alpine_zero_shot_train", seed=17, severity="none", num_passenger=8, num_freight=2, inject_disruptions=False
        )
        net = copy.deepcopy(ep.net_dict)
        base_sim = DispatchableRailSimulator(
            net, ep.rolling_stock, ep.services, start_sec=ep.start_sec, horizon_sec=3600.0, dt_sec=2.0
        )
        cands = []
        for tr in base_sim.trains.values():
            st = base_sim.graph.edges[tr.route_edges[0]].get("station_id")
            if st and len(base_sim.graph.station_candidate_edges(st, tr.consist, allow_platform=True, allow_yard=True)) >= 2:
                cands.append(tr)
            if len(cands) == 2:
                break
        self.assertEqual(len(cands), 2)

        closed_ids = {tr.route_edges[0] for tr in cands}
        for eid in closed_ids:
            net["edges"][eid]["active"] = False

        sub_svcs = [s for s in ep.services if s["train_number"] in {t.train_id for t in cands}]
        sim = DispatchableRailSimulator(
            net, ep.rolling_stock, sub_svcs, start_sec=ep.start_sec, horizon_sec=3600.0, dt_sec=2.0
        )
        tids = [t.train_id for t in cands]
        sim.trains[tids[0]].status = "stabled"
        sim.trains[tids[1]].status = "turnaround"
        for tid in tids:
            sim.trains[tid].actual_departure_sec = None
            sim.trains[tid].edge_idx = 0
            sim.trains[tid].reserved_blocks.clear()

        rg = CandidateRouteGenerator(sim)
        for tid in tids:
            opts = rg.get_candidates(sim.trains[tid], force_refresh=True)
            self.assertFalse(opts[ROUTE_KEEP].valid)
            self.assertTrue(opts[ROUTE_ALT_PLATFORM].valid)
            self.assertTrue(opts[ROUTE_ALT_PLATFORM].is_origin_reassignment)
            self.assertTrue(sim.apply_candidate_option(tid, opts[ROUTE_ALT_PLATFORM]))
            self.assertTrue(sim.graph.is_edge_compatible(sim.trains[tid].route_edges[0], sim.trains[tid].consist))
        self.assertEqual(sim.metrics.origin_reassignments, 2)

    def test_same_station_ecs_detour_with_closed_dest_and_shunt_reversal(self) -> None:
        tt, _ = self.bank.get_master_timetable()
        full_net = self.bank.get_network("full")
        net = copy.deepcopy(full_net)
        ecs_svcs = [
            s for s in tt
            if s.get("service_type") in ("ecs_pullout", "ecs_return")
            and s.get("origin_station") == s.get("dest_station")
        ]
        chosen = None
        for svc in ecs_svcs:
            dest_eid = svc["route_edges"][-1]
            # Check station has another active edge of same role
            tmp_sim = DispatchableRailSimulator(
                net, self.bank.rolling_stock, [svc], start_sec=0.0, horizon_sec=3600.0, dt_sec=2.0
            )
            tr0 = tmp_sim.trains[svc["train_number"]]
            dest_role = tmp_sim.graph.edges[dest_eid].get("role", "platform")
            alt_edges = [
                e for e in tmp_sim.graph.station_candidate_edges(
                    svc["dest_station"],
                    tr0.consist,
                    allow_platform=(dest_role == "platform"),
                    allow_yard=(dest_role == "yard"),
                )
                if e != dest_eid and e != tr0.route_edges[0]
            ]
            if alt_edges:
                chosen = svc
                break
        self.assertIsNotNone(chosen)
        closed_eid = chosen["route_edges"][-1]
        net["edges"][closed_eid]["active"] = False

        dep = chosen["departure_day_offset"] * 86400.0 + chosen["departure_sec"]
        sim = DispatchableRailSimulator(
            net, self.bank.rolling_stock, [chosen], start_sec=max(0.0, dep - 60.0), horizon_sec=3600.0, dt_sec=2.0
        )
        rg = CandidateRouteGenerator(sim)
        tr = sim.trains[chosen["train_number"]]
        opts = rg.get_candidates(tr, force_refresh=True)
        self.assertFalse(opts[ROUTE_KEEP].valid)
        chosen_opt = opts[ROUTE_DETOUR] if opts[ROUTE_DETOUR].valid else opts[ROUTE_ALT_PLATFORM]
        self.assertTrue(chosen_opt.valid)
        self.assertGreaterEqual(len(chosen_opt.new_edges), 2)
        self.assertTrue(sim.apply_candidate_option(tr.train_id, chosen_opt))

    def test_freight_alt_platform_prefers_yard_and_local_detour_clamps_stops(self) -> None:
        # 1. Local detour preserves subsequent uncompleted intermediate stops
        ep_m = self.bank.build_slice_episode(
            "alpine_zero_shot_train", seed=19, severity="none", num_passenger=8, num_freight=0, inject_disruptions=False
        )
        sim_m = DispatchableRailSimulator(
            ep_m.net_dict, ep_m.rolling_stock, ep_m.services, start_sec=ep_m.start_sec, horizon_sec=3600.0, dt_sec=2.0
        )
        rg_m = CandidateRouteGenerator(sim_m)
        checked_clamp = False
        for tr in sim_m.trains.values():
            plat_indices = [
                k for k in range(2, len(tr.route_edges) - 6)
                if sim_m.graph.edges[tr.route_edges[k]].get("role") == "platform"
                and sim_m.graph.edges[tr.route_edges[k]].get("station_id")
            ]
            for s0 in plat_indices:
                s1 = s0 + 3
                st0 = sim_m.graph.edges[tr.route_edges[s0]]["station_id"]
                alts = [
                    e for e in sim_m.graph.station_candidate_edges(st0, tr.consist, allow_platform=True)
                    if e != tr.route_edges[s0]
                ]
                if not alts:
                    continue
                tr.stop_edge_dwells[s0] = 30.0
                tr.stop_edge_stations[s0] = str(st0)
                tr.stop_edge_dwells[s1] = 30.0
                tr.stop_edge_stations[s1] = sim_m.graph.edges[tr.route_edges[s1]].get("station_id") or "CLAMP_STOP"
                for ae in alts:
                    res = rg_m._build_local_detour(tr, s0, {ae}, penalties={}, prefer_thru=False)
                    if res is not None:
                        # Must clamp rejoin_idx <= s1 and preserve tr.route_edges[s1] in suffix
                        self.assertIn(tr.route_edges[s1], res)
                        checked_clamp = True
                        break
                if checked_clamp:
                    break
            if checked_clamp:
                break
        self.assertTrue(checked_clamp)

        # 2. Freight routed to a passenger platform prefers free yard track on busy terminal
        ep_f = self.bank.build_slice_episode(
            "coastal_industrial_split_test", seed=204, severity="heavy", num_passenger=0, num_freight=8, inject_disruptions=False
        )
        sim_f = DispatchableRailSimulator(
            ep_f.net_dict, ep_f.rolling_stock, ep_f.services, start_sec=ep_f.start_sec, horizon_sec=3600.0, dt_sec=2.0
        )
        rg_f = CandidateRouteGenerator(sim_f)
        found_freight_yard = False
        for tr in sim_f.trains.values():
            end_st = tr.dest_station
            if not end_st or tr.service_class != "Freight":
                continue
            plats = sim_f.graph.station_candidate_edges(end_st, tr.consist, allow_platform=True, allow_yard=False)
            yards = sim_f.graph.station_candidate_edges(end_st, tr.consist, allow_platform=False, allow_yard=True)
            if not (plats and yards):
                continue
            plan_p = sim_f.graph.find_route(
                [tr.origin_station, end_st],
                tr.consist,
                allow_yard_endpoints=False,
                goal_edge_override=plats[:1],
            )
            if plan_p and len(plan_p.edge_ids) >= 5:
                tr.route_edges = list(plan_p.edge_ids)
                tr.cum_edge_end_m, tr.total_length_m = sim_f._compute_cum_lengths(tr.route_edges)
                end_eid = tr.route_edges[-1]
                end_bid = sim_f.graph.block_of_edge.get(end_eid)
                if end_bid:
                    sim_f.interlocking.reserve_block("DUMMY_BLOCKER", end_bid)
                    tr.edge_idx = max(0, len(tr.route_edges) - 3)
                    tr.dist_along_route_m = tr.cum_edge_end_m[tr.edge_idx] - 10.0
                    opts = rg_f.get_candidates(tr, force_refresh=True)
                    if opts[ROUTE_ALT_PLATFORM].valid:
                        self.assertEqual(
                            sim_f.graph.edges[opts[ROUTE_ALT_PLATFORM].new_edges[-1]].get("role"),
                            "yard",
                        )
                        found_freight_yard = True
                        break
        self.assertTrue(found_freight_yard)

    def test_faster_behind_directional_and_hold_mask(self) -> None:
        ep = self.bank.build_slice_episode(
            "alpine_zero_shot_test", seed=25, severity="none", num_passenger=4, num_freight=1, inject_disruptions=False
        )
        # Synthesize two trains sharing the exact same route: slow Regional and faster ICE
        svc_base = copy.deepcopy(max(ep.services, key=lambda x: len(x["route_edges"])))
        self.assertGreaterEqual(len(svc_base["route_edges"]), 20)

        slow_svc = copy.deepcopy(svc_base)
        slow_svc["train_number"] = "SLOW_1"
        slow_svc["service_class"] = "Regional"
        slow_svc["priority"] = 3

        fast_svc = copy.deepcopy(svc_base)
        fast_svc["train_number"] = "FAST_1"
        fast_svc["service_class"] = "HighSpeed"
        fast_svc["priority"] = 1

        sim = DispatchableRailSimulator(
            ep.net_dict, ep.rolling_stock, [slow_svc, fast_svc], start_sec=ep.start_sec, horizon_sec=3600.0, dt_sec=2.0
        )
        rg = CandidateRouteGenerator(sim)
        slow_tr = sim.trains["SLOW_1"]
        fast_tr = sim.trains["FAST_1"]
        slow_tr.priority = 3
        fast_tr.priority = 1
        slow_tr.consist = dict(slow_tr.consist, max_speed_mps=25.0)
        fast_tr.consist = dict(fast_tr.consist, max_speed_mps=69.4)
        slow_tr.status = "running"
        fast_tr.status = "running"

        # Case A: Fast train behind slow train -> faster_behind_conflict = 1.0 & hold_mask enabled
        slow_tr.edge_idx = 8
        fast_tr.edge_idx = 1
        pool = [slow_tr, fast_tr]
        obs_a = extract_train_observation(sim, slow_tr, rg, active_pool=pool, pool_ctx=build_pool_context(sim, pool))
        self.assertEqual(obs_a["ego"][28], 1.0)
        self.assertTrue(bool(obs_a["hold_mask"][1:].any()))

        # Case B: Fast train ahead of slow train -> faster_behind_conflict = 0.0
        slow_tr.edge_idx = 1
        fast_tr.edge_idx = 8
        obs_b = extract_train_observation(sim, slow_tr, rg, active_pool=pool, pool_ctx=build_pool_context(sim, pool))
        self.assertEqual(obs_b["ego"][28], 0.0)

        # Case C: Opposing direction on shared blocks -> faster_behind_conflict = 0.0
        fast_tr.route_edges = list(reversed(slow_tr.route_edges))
        fast_tr.edge_idx = 2
        obs_c = extract_train_observation(sim, slow_tr, rg, active_pool=pool, pool_ctx=build_pool_context(sim, pool))
        self.assertEqual(obs_c["ego"][28], 0.0)

    def test_yield_st_conflict_prevents_mutual_holds_and_broken_down_hold(self) -> None:
        ep = self.bank.build_slice_episode(
            "alpine_zero_shot_test", seed=25, severity="none", num_passenger=4, num_freight=1, inject_disruptions=False
        )
        svc_base = copy.deepcopy(max(ep.services, key=lambda x: len(x["route_edges"])))
        tr_a_svc = copy.deepcopy(svc_base)
        tr_a_svc["train_number"] = "ST_A"
        tr_a_svc["priority"] = 1
        tr_b_svc = copy.deepcopy(svc_base)
        tr_b_svc["train_number"] = "ST_B"
        tr_b_svc["priority"] = 4

        sim = DispatchableRailSimulator(
            ep.net_dict, ep.rolling_stock, [tr_a_svc, tr_b_svc], start_sec=ep.start_sec, horizon_sec=3600.0, dt_sec=2.0
        )
        # Synthesize a single-track span shared in opposite directions ('_fw' vs '_bw') ahead of both trains
        edges = tr_a_svc["route_edges"]
        fwd_eid = f"{edges[6]}_ST_fw"
        rev_eid = f"{edges[6]}_ST_bw"
        sim.graph.edges[fwd_eid] = dict(sim.graph.edges[edges[6]])
        sim.graph.edges[rev_eid] = dict(sim.graph.edges[edges[6]])
        sim.graph.single_track_edge_span[fwd_eid] = "st_span_test"
        sim.graph.single_track_edge_span[rev_eid] = "st_span_test"

        tr_a = sim.trains["ST_A"]
        tr_b = sim.trains["ST_B"]
        tr_a.route_edges = list(edges[:6]) + [fwd_eid] + list(edges[7:12])
        tr_b.route_edges = list(edges[:4]) + [rev_eid] + list(edges[7:12])
        # Keep approach edges non-single-track so both trains sit outside st_span_test
        for eid in set(tr_a.route_edges[:5]) | set(tr_b.route_edges[:4]):
            sim.graph.single_track_edge_span.pop(eid, None)
        tr_a.edge_idx = 1
        tr_b.edge_idx = 1
        tr_a.status = "running"
        tr_b.status = "running"
        tr_a.speed_mps = 20.0
        tr_b.speed_mps = 20.0
        tr_a.priority = 1
        tr_b.priority = 4
        rg = CandidateRouteGenerator(sim)
        pool = [tr_a, tr_b]
        ctx = build_pool_context(sim, pool)

        # Case 1: Higher priority vs lower priority -> only lower priority (ST_B) may hold
        obs_a = extract_train_observation(sim, tr_a, rg, active_pool=pool, pool_ctx=ctx)
        obs_b = extract_train_observation(sim, tr_b, rg, active_pool=pool, pool_ctx=ctx)
        self.assertEqual(obs_a["ego"][29], 1.0)
        self.assertEqual(obs_b["ego"][29], 1.0)
        self.assertFalse(bool(obs_a["hold_mask"][1:].any()))
        self.assertTrue(bool(obs_b["hold_mask"][1:].any()))

        # Case 2: Equal priority & speed -> deterministic tie-break (only ONE train may hold)
        tr_b.priority = 1
        ctx2 = build_pool_context(sim, pool)
        obs_a2 = extract_train_observation(sim, tr_a, rg, active_pool=pool, pool_ctx=ctx2)
        obs_b2 = extract_train_observation(sim, tr_b, rg, active_pool=pool, pool_ctx=ctx2)
        self.assertNotEqual(bool(obs_a2["hold_mask"][1:].any()), bool(obs_b2["hold_mask"][1:].any()))

        # Case 3: Train already inside ST span -> hold_mask disabled even for lower priority
        tr_b.priority = 4
        tr_b.edge_idx = 4  # rev_eid is in st_span_test
        ctx3 = build_pool_context(sim, pool)
        obs_b3 = extract_train_observation(sim, tr_b, rg, active_pool=pool, pool_ctx=ctx3)
        self.assertFalse(bool(obs_b3["hold_mask"][1:].any()))

        # Case 4: Opposing higher-priority train already held or broken_down -> no yield hold
        tr_b.edge_idx = 1
        tr_a.status = "held"
        ctx4 = build_pool_context(sim, pool)
        obs_b4 = extract_train_observation(sim, tr_b, rg, active_pool=pool, pool_ctx=ctx4)
        self.assertFalse(bool(obs_b4["hold_mask"][1:].any()))

        tr_a.status = "broken_down"
        ctx5 = build_pool_context(sim, pool)
        obs_b5 = extract_train_observation(sim, tr_b, rg, active_pool=pool, pool_ctx=ctx5)
        self.assertFalse(bool(obs_b5["hold_mask"][1:].any()))

    def test_tue_light_zero_unroutable_trains_at_t0(self) -> None:
        ep = self.bank.build_full_timetable_day("tue", seed=1002, severity="light")
        sim = DispatchableRailSimulator(
            ep.net_dict,
            ep.rolling_stock,
            ep.services,
            rakes=ep.rakes,
            chain_rakes=ep.chain_rakes,
            start_sec=ep.start_sec,
            horizon_sec=ep.horizon_sec,
            dt_sec=ep.dt_sec,
        )
        rg = CandidateRouteGenerator(sim)
        blocked = 0
        unroutable = []
        for tr in list(sim.trains.values()):
            opts = rg.get_candidates(tr)
            if not opts[ROUTE_KEEP].valid:
                blocked += 1
                if opts[ROUTE_DETOUR].valid:
                    ok = sim.apply_candidate_option(tr.train_id, opts[ROUTE_DETOUR])
                elif opts[ROUTE_ALT_PLATFORM].valid:
                    ok = sim.apply_candidate_option(tr.train_id, opts[ROUTE_ALT_PLATFORM])
                else:
                    ok = False
                if not ok:
                    unroutable.append((tr.train_id, tr.service_type, tr.status))
        self.assertGreater(blocked, 0)
        self.assertEqual(unroutable, [])


if __name__ == "__main__":
    unittest.main()
