"""
dispatcher/policy.py
Inference wrapper for the trained EntityAttentionActorCritic policy.
Works on any network size (slices or full 149-station national network) and any number
of active trains by encoding all controllable trains in a single permutation-equivariant pass.
"""

from typing import Dict, List, Optional
import numpy as np
import torch

from .baselines import BaseDispatcherPolicy
from .features import (
    EGO_DIM,
    MAX_NEIGHBORS,
    NEIGHBOR_DIM,
    OPT_DIM,
    _next_stop_info,
    _upcoming_block_set,
    _upcoming_single_track_tokens,
    build_pool_context,
    estimate_train_lateness_sec,
    extract_train_observation,
    select_controllable_trains,
)
from .model import EntityAttentionActorCritic
from .sim_adapter import (
    HOLD_OPTIONS_SEC,
    NUM_ROUTE_OPTIONS,
    ROUTE_ALT_PLATFORM,
    ROUTE_DETOUR,
    ROUTE_KEEP,
    ROUTE_PASSING_LOOP,
    SPEED_RATIOS,
    CandidateRouteGenerator,
    DispatchableRailSimulator,
)


class NeuralDispatcherPolicy(BaseDispatcherPolicy):
    name = "ai_entity_ppo"

    def __init__(
        self,
        checkpoint_path: Optional[str] = None,
        device: Optional[str] = None,
        max_trains_per_step: int = 64,
        deterministic: bool = True,
    ) -> None:
        self.device = torch.device(device if device else ("cuda" if torch.cuda.is_available() else "cpu"))
        self.max_trains_per_step = max_trains_per_step
        self.deterministic = deterministic

        d_model = 128
        n_heads = 4
        n_fleet_layers = 2
        ego_dim = EGO_DIM
        neighbor_dim = NEIGHBOR_DIM
        opt_dim = OPT_DIM
        state_dict = None
        if checkpoint_path:
            ckpt = torch.load(checkpoint_path, map_location=self.device, weights_only=True)
            if isinstance(ckpt, dict) and "model_state_dict" in ckpt:
                d_model = int(ckpt.get("d_model", 128))
                n_heads = int(ckpt.get("n_heads", 4))
                n_fleet_layers = int(ckpt.get("n_fleet_layers", 2))
                ego_dim = int(ckpt.get("ego_dim", EGO_DIM))
                neighbor_dim = int(ckpt.get("neighbor_dim", NEIGHBOR_DIM))
                opt_dim = int(ckpt.get("opt_dim", OPT_DIM))
                state_dict = ckpt["model_state_dict"]
            else:
                state_dict = ckpt
        self.model = EntityAttentionActorCritic(
            ego_dim=ego_dim,
            neighbor_dim=neighbor_dim,
            opt_dim=opt_dim,
            d_model=d_model,
            n_heads=n_heads,
            n_fleet_layers=n_fleet_layers,
        ).to(self.device)
        if state_dict is not None:
            self.model.load_state_dict(state_dict)
        self.model.eval()

    def act(self, sim: DispatchableRailSimulator, route_gen: CandidateRouteGenerator) -> None:
        selected = select_controllable_trains(sim, max_trains=self.max_trains_per_step)
        if not selected:
            return

        N = len(selected)
        ego = np.zeros((1, N, EGO_DIM), dtype=np.float32)
        neighbors = np.zeros((1, N, MAX_NEIGHBORS, NEIGHBOR_DIM), dtype=np.float32)
        neighbor_mask = np.zeros((1, N, MAX_NEIGHBORS), dtype=bool)
        route_opts = np.zeros((1, N, NUM_ROUTE_OPTIONS, OPT_DIM), dtype=np.float32)
        route_mask = np.zeros((1, N, NUM_ROUTE_OPTIONS), dtype=bool)
        hold_mask = np.ones((1, N, len(HOLD_OPTIONS_SEC)), dtype=bool)
        speed_mask = np.ones((1, N, len(SPEED_RATIOS)), dtype=bool)
        train_mask = np.ones((1, N), dtype=bool)

        active_pool = [
            o for o in sim.trains.values()
            if o.status not in ("completed", "cancelled", "waiting_inbound")
        ]
        pool_ctx = build_pool_context(sim, active_pool)

        cands_by_tid = {}
        for i, tr in enumerate(selected):
            obs_i = extract_train_observation(sim, tr, route_gen, active_pool=active_pool, pool_ctx=pool_ctx)
            cands_by_tid[tr.train_id] = route_gen.get_candidates(tr)
            ego[0, i] = obs_i["ego"]
            neighbors[0, i] = obs_i["neighbors"]
            neighbor_mask[0, i] = obs_i["neighbor_mask"]
            route_opts[0, i] = obs_i["route_opts"]
            route_mask[0, i] = obs_i["route_mask"]
            hold_mask[0, i] = obs_i["hold_mask"]
            speed_mask[0, i] = obs_i["speed_mask"]

        obs_t = {
            "ego": torch.from_numpy(ego).to(self.device),
            "neighbors": torch.from_numpy(neighbors).to(self.device),
            "neighbor_mask": torch.from_numpy(neighbor_mask).to(self.device),
            "route_opts": torch.from_numpy(route_opts).to(self.device),
            "route_mask": torch.from_numpy(route_mask).to(self.device),
            "hold_mask": torch.from_numpy(hold_mask).to(self.device),
            "speed_mask": torch.from_numpy(speed_mask).to(self.device),
            "train_mask": torch.from_numpy(train_mask).to(self.device),
        }

        with torch.no_grad():
            if self.deterministic:
                acts = self.model.act_deterministic(obs_t)[0].cpu().numpy()
            else:
                acts, _, _, _ = self.model.sample_and_eval(obs_t)
                acts = acts[0].cpu().numpy()

        acted_tids = set()
        for i, tr in enumerate(selected):
            r_act, h_act, s_act = int(acts[i, 0]), int(acts[i, 1]), int(acts[i, 2])
            if r_act != ROUTE_KEEP:
                opt = cands_by_tid[tr.train_id][r_act]
                if opt.valid and sim.apply_candidate_option(tr.train_id, opt):
                    route_gen.invalidate(tr.train_id)
                    acted_tids.add(tr.train_id)
            if 0 < h_act < len(HOLD_OPTIONS_SEC):
                if sim.apply_hold(tr.train_id, HOLD_OPTIONS_SEC[h_act]):
                    acted_tids.add(tr.train_id)
            if 0 <= s_act < len(SPEED_RATIOS):
                sim.set_speed_ratio(tr.train_id, SPEED_RATIOS[s_act])
        return acted_tids


class HybridAIDispatcher(NeuralDispatcherPolicy):
    """
    Neuro-symbolic production dispatcher combining Entity-Attention PPO
    (outage routing, speed pacing, learned conflict priors) with deterministic
    interlocking conflict guardrails (busy-platform reassignment, passing-loop
    overtakes, single-track opposing meet holding, and green-wave braking guard).
    """

    name = "hybrid_ai"

    def act(self, sim: DispatchableRailSimulator, route_gen: CandidateRouteGenerator) -> None:
        # 1. Run neural Entity-Attention policy first (outage detours, learned routing/speed/holds)
        acted_tids = super().act(sim, route_gen) or set()

        # 2. Conflict-resolution guardrail layer for trains not yet diverted/held by neural policy
        active = [
            tr for tr in sim.trains.values()
            if tr.status not in ("completed", "cancelled", "waiting_inbound", "broken_down")
        ]
        block_claimants = {}
        token_claims = {}
        for tr in active:
            if tr.status in ("scheduled", "stabled", "turnaround") and tr.scheduled_departure_sec - sim.time_sec > 180.0:
                continue
            for bid in _upcoming_block_set(sim, tr, horizon_edges=14):
                block_claimants.setdefault(bid, []).append(tr)
            for tok in _upcoming_single_track_tokens(sim, tr, horizon_edges=16):
                late = estimate_train_lateness_sec(sim, tr)
                token_claims.setdefault(tok, []).append((tr.priority, -late, tr))

        for tr in active:
            if tr.status in ("scheduled", "stabled", "turnaround") and tr.scheduled_departure_sec - sim.time_sec > 240.0:
                continue
            opts = route_gen.get_candidates(tr)
            if not opts[ROUTE_KEEP].valid:
                for ch in (ROUTE_DETOUR, ROUTE_ALT_PLATFORM):
                    if opts[ch].valid and sim.apply_candidate_option(tr.train_id, opts[ch]):
                        route_gen.invalidate(tr.train_id)
                        break
                continue

            # Guardrail A: Reassign occupied destination/stop platform
            dist_stop, _, stop_eid = _next_stop_info(sim, tr)
            if stop_eid and (dist_stop < 10000.0 or tr.speed_mps < 0.5):
                sbid = sim.graph.block_of_edge.get(stop_eid)
                sowner = (sim.interlocking.block_owner.get(sbid) or sim.interlocking.current_owner_of_resource(sbid)) if sbid else None
                if sowner is not None and sowner != tr.train_id and opts[ROUTE_ALT_PLATFORM].valid and opts[ROUTE_ALT_PLATFORM].target_platform_free:
                    if sim.apply_candidate_option(tr.train_id, opts[ROUTE_ALT_PLATFORM]):
                        route_gen.invalidate(tr.train_id)
                        continue

            # Guardrail B: Passing-loop overtake when faster higher-priority train catches up
            if tr.train_id in acted_tids:
                continue
            cur_role_b = sim.graph.edges.get(tr.route_edges[tr.edge_idx], {}).get("role", "")
            if cur_role_b not in ("passing_loop", "slow") and opts[ROUTE_PASSING_LOOP].valid and opts[ROUTE_PASSING_LOOP].extra_time_sec <= 240.0:
                my_blocks = _upcoming_block_set(sim, tr, horizon_edges=10)
                should_loop = (tr.speed_mps < 0.5 and opts[ROUTE_KEEP].conflicts_count > 0)
                if not should_loop and tr.priority >= 3:
                    for bid in my_blocks:
                        for other in block_claimants.get(bid, ()):
                            if (
                                other.train_id != tr.train_id
                                and other.priority < tr.priority
                                and float(other.consist["max_speed_mps"]) > float(tr.consist["max_speed_mps"]) + 5.0
                            ):
                                should_loop = True
                                break
                        if should_loop:
                            break
                if should_loop and sim.apply_candidate_option(tr.train_id, opts[ROUTE_PASSING_LOOP]):
                    route_gen.invalidate(tr.train_id)
                    if tr.priority >= 3:
                        sim.apply_hold(tr.train_id, 45.0)
                    continue

            # Guardrail C: Single-track opposing meet hold for lower-priority train
            # (skip if neural policy already acted on this train or train is already held)
            cur_tok = sim.graph.single_track_edge_span.get(tr.route_edges[tr.edge_idx])
            my_tokens = _upcoming_single_track_tokens(sim, tr, horizon_edges=12)
            held_st = (tr.train_id in acted_tids) or (sim.time_sec < tr.hold_until_sec - 1.0)
            if not held_st:
                for tok, my_dir in my_tokens.items():
                    if tok == cur_tok:
                        continue
                    for o_prio, _, other in token_claims.get(tok, []):
                        if other.train_id == tr.train_id or other.status != "running" or other.speed_mps < 1.0:
                            continue
                        o_tokens = _upcoming_single_track_tokens(sim, other, horizon_edges=14)
                        if o_tokens.get(tok) != my_dir and o_prio < tr.priority:
                            sim.apply_hold(tr.train_id, 60.0)
                            held_st = True
                            break
                    if held_st:
                        break

            # Guardrail D: Green-wave speed pacing if an upcoming block is occupied
            if tr.status == "running" and not held_st and sim.train_speed_ratio.get(tr.train_id, 1.0) >= 0.99:
                for k in range(tr.edge_idx + 1, min(len(tr.route_edges), tr.edge_idx + 10)):
                    bid = sim.graph.block_of_edge.get(tr.route_edges[k])
                    if bid:
                        owner = sim.interlocking.block_owner.get(bid) or sim.interlocking.current_owner_of_resource(bid)
                        if owner is not None and owner != tr.train_id:
                            e_len = float(sim.graph.edges[tr.route_edges[k]]["length_m"])
                            d_conf = max(0.0, (tr.cum_edge_end_m[k] - e_len) - tr.dist_along_route_m)
                            if d_conf < 1200.0 and tr.speed_mps > 12.0:
                                sim.set_speed_ratio(tr.train_id, 0.70)
                            elif d_conf < 2400.0 and tr.speed_mps > 25.0:
                                sim.set_speed_ratio(tr.train_id, 0.85)
                            break
