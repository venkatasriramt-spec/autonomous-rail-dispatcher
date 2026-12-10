"""
dispatcher/tests/test_dispatcher.py
Unit and integration tests for the AI dispatcher subsystem:
  - DispatchableRailSimulator physics parity and speed pacing control
  - CandidateRouteGenerator (alt platform, passing loop, Gleiswechselbetrieb detour, closed origin reassignment)
  - RailDispatchEnv action masking and multi-train step mechanics
  - EntityAttentionActorCritic forward pass, masked sampling, and train-ID-aligned GAE
  - Zero-shot policy inference on held-out slice
"""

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
        self.assertEqual(obs["ego"].shape, (12, 30))
        self.assertEqual(obs["neighbors"].shape, (12, 10, 14))
        self.assertEqual(obs["route_opts"].shape, (12, 4, 10))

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


if __name__ == "__main__":
    unittest.main()
