"""
dispatcher/train.py
Parallel Multi-Core CPU / CUDA-Ready PPO Training Pipeline with:
  1. Optional Behavior Cloning (BC) warm-start from SmartLookahead teacher
  2. Multi-process vectorized RailDispatchEnv rollout workers (spawn context)
  3. 3-Stage Curriculum across train slices, perturbations, breakdowns, & master windows
  4. Train-ID-aligned GAE advantage estimation + Invalid-Action-Masked PPO updates
  5. Periodic validation on held-out seeds/val-slices & best checkpoint saving.
"""

import argparse
import concurrent.futures
import contextlib
import copy
import json
import multiprocessing as mp
import os
import random
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

from .env import RailDispatchEnv
from .features import (
    EGO_DIM,
    NEIGHBOR_DIM,
    OPT_DIM,
    _next_stop_info,
    _upcoming_block_set,
    _upcoming_single_track_tokens,
    estimate_train_lateness_sec,
)
from .model import EntityAttentionActorCritic
from .scenarios import EpisodeSpec, ScenarioBank
from .sim_adapter import (
    HOLD_OPTIONS_SEC,
    ROUTE_ALT_PLATFORM,
    ROUTE_DETOUR,
    ROUTE_KEEP,
    ROUTE_PASSING_LOOP,
    SPEED_RATIOS,
    CandidateRouteGenerator,
    DispatchableRailSimulator,
)


DEFAULT_MODEL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models")
DEFAULT_LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")


def _sample_curriculum_spec(
    bank: ScenarioBank,
    rng: random.Random,
    stage: int,
) -> EpisodeSpec:
    """
    Curriculum sampler:
      Stage 0: Regional train slices (`alpine_zero_shot_train`, `coastal_industrial_split_train`)
               with light/medium perturbations + delays.
      Stage 1: Heavy perturbations + breakdowns + dense trains across all train slices.
      Stage 2: Mixed slices + persistent-rake master timetable windows (`morning_peak`, `midday_freight`, `evening_peak`).
    """
    train_slices = [
        "alpine_zero_shot_train",
        "coastal_industrial_split_train",
        "alpine_east_holdout_train",
    ]
    # Bounded pool of perturbation seeds per slice so cached perturbed graphs stay fast in RAM
    seed_pool = [101, 102, 103, 104, 105, 106, 107, 108, 109, 110, 111, 112]
    p_seed = rng.choice(seed_pool)

    if stage == 0:
        sl = rng.choice(train_slices)
        sev = rng.choice(["none", "light", "medium"])
        return bank.build_slice_episode(
            sl,
            seed=p_seed,
            severity=sev,
            num_passenger=rng.randint(14, 22),
            num_freight=rng.randint(4, 8),
            window_hours=2.5,
            horizon_hours=4.5,
            inject_disruptions=True,
            dt_sec=2.0,
        )
    elif stage == 1:
        sl = rng.choice(train_slices)
        sev = rng.choice(["medium", "heavy"])
        return bank.build_slice_episode(
            sl,
            seed=p_seed,
            severity=sev,
            num_passenger=rng.randint(18, 28),
            num_freight=rng.randint(6, 10),
            window_hours=2.5,
            horizon_hours=5.0,
            inject_disruptions=True,
            dt_sec=2.0,
        )
    elif stage == 2:
        if rng.random() < 0.65:
            win = rng.choice(["morning_peak", "midday_freight", "evening_peak", "night_owl"])
            sev = rng.choice(["light", "medium", "heavy"])
            return bank.build_master_window_episode(
                window_name=win,
                seed=rng.choice([41, 42, 43, 44, 45, 46, 47, 48]),
                severity=sev,
                inject_disruptions=True,
                dt_sec=2.0,
                max_rakes=72,
            )
        sl = rng.choice(train_slices)
        sev = rng.choice(["light", "medium", "heavy"])
        return bank.build_slice_episode(
            sl,
            seed=p_seed,
            severity=sev,
            num_passenger=rng.randint(18, 28),
            num_freight=rng.randint(6, 10),
            window_hours=2.5,
            horizon_hours=5.0,
            inject_disruptions=True,
            dt_sec=2.0,
        )
    else:
        if rng.random() < 0.75:
            win = rng.choice(["morning_peak", "midday_freight", "evening_peak", "night_owl"])
            sev = rng.choice(["light", "medium", "heavy"])
            return bank.build_master_window_episode(
                window_name=win,
                seed=rng.choice([41, 42, 43, 44, 45, 46, 47, 48]),
                severity=sev,
                inject_disruptions=True,
                dt_sec=2.0,
                max_rakes=None,
            )
        sl = rng.choice(train_slices)
        sev = rng.choice(["medium", "heavy"])
        return bank.build_slice_episode(
            sl,
            seed=p_seed,
            severity=sev,
            num_passenger=rng.randint(20, 30),
            num_freight=rng.randint(8, 12),
            window_hours=2.5,
            horizon_hours=5.0,
            inject_disruptions=True,
            dt_sec=2.0,
        )


def _compute_teacher_actions(env: RailDispatchEnv, cur_obs: Dict[str, np.ndarray]) -> np.ndarray:
    """Computes SmartLookahead teacher actions (N, 3) for the current controlled trains."""
    assert env.sim is not None and env.route_gen is not None
    sim = env.sim
    rg = env.route_gen
    N = env.max_trains
    acts = np.zeros((N, 3), dtype=np.int64)  # default KEEP, 0s hold, 100% speed

    active = [
        tr for tr in sim.trains.values()
        if tr.status not in ("completed", "waiting_inbound", "broken_down")
    ]
    block_claimants: Dict[str, List[Any]] = {}
    token_claims: Dict[str, List[Tuple[int, float, Any]]] = {}
    for tr in active:
        if tr.status in ("scheduled", "stabled", "turnaround") and tr.scheduled_departure_sec - sim.time_sec > 180.0:
            continue
        for bid in _upcoming_block_set(sim, tr, horizon_edges=14):
            block_claimants.setdefault(bid, []).append(tr)
        for tok in _upcoming_single_track_tokens(sim, tr, horizon_edges=16):
            late = estimate_train_lateness_sec(sim, tr)
            token_claims.setdefault(tok, []).append((tr.priority, -late, tr))

    for i, tid in enumerate(env._controlled_ids):
        tr = sim.trains[tid]
        if tr.status == "broken_down":
            continue
        opts = rg.get_candidates(tr)
        r_act = ROUTE_KEEP
        h_act = 0
        s_act = 0

        if not opts[ROUTE_KEEP].valid:
            if opts[ROUTE_DETOUR].valid:
                r_act = ROUTE_DETOUR
            elif opts[ROUTE_ALT_PLATFORM].valid:
                r_act = ROUTE_ALT_PLATFORM
        else:
            dist_stop, _, stop_eid = _next_stop_info(sim, tr)
            rerouted = False
            if stop_eid and (dist_stop < 10000.0 or tr.speed_mps < 0.5):
                sbid = sim.graph.block_of_edge.get(stop_eid)
                sowner = (sim.interlocking.block_owner.get(sbid) or sim.interlocking.current_owner_of_resource(sbid)) if sbid else None
                if sowner is not None and sowner != tr.train_id and opts[ROUTE_ALT_PLATFORM].valid and opts[ROUTE_ALT_PLATFORM].target_platform_free:
                    r_act = ROUTE_ALT_PLATFORM
                    rerouted = True

            cur_role_b = sim.graph.edges.get(tr.route_edges[tr.edge_idx], {}).get("role", "")
            if not rerouted and cur_role_b not in ("passing_loop", "slow") and opts[ROUTE_PASSING_LOOP].valid and opts[ROUTE_PASSING_LOOP].extra_time_sec <= 240.0:
                should_loop = (tr.speed_mps < 0.5 and opts[ROUTE_KEEP].conflicts_count > 0) or (
                    tr.priority >= 3 and cur_obs["ego"][i, 28] > 0.5
                )
                if not should_loop and tr.priority >= 3:
                    for bid in _upcoming_block_set(sim, tr, horizon_edges=10):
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
                if should_loop:
                    r_act = ROUTE_PASSING_LOOP
                    if tr.priority >= 3:
                        h_act = 1  # 45s hold in passing loop

            if r_act == ROUTE_KEEP:
                cur_tok = sim.graph.single_track_edge_span.get(tr.route_edges[tr.edge_idx])
                my_tokens = _upcoming_single_track_tokens(sim, tr, horizon_edges=12)
                held_st = False
                for tok, my_dir in my_tokens.items():
                    if tok == cur_tok:
                        continue
                    for o_prio, _, other in token_claims.get(tok, []):
                        if other.train_id == tr.train_id or other.status != "running" or other.speed_mps < 1.0:
                            continue
                        o_tokens = _upcoming_single_track_tokens(sim, other, horizon_edges=14)
                        if o_tokens.get(tok) != my_dir and o_prio < tr.priority:
                            h_act = 1  # 45s hold
                            held_st = True
                            break
                    if held_st:
                        break

                if tr.status == "running" and not held_st:
                    dist_conflict_m = 5000.0
                    for k in range(tr.edge_idx + 1, min(len(tr.route_edges), tr.edge_idx + 12)):
                        bid = sim.graph.block_of_edge.get(tr.route_edges[k])
                        if bid:
                            owner = sim.interlocking.block_owner.get(bid) or sim.interlocking.current_owner_of_resource(bid)
                            if owner is not None and owner != tr.train_id:
                                e_len = float(sim.graph.edges[tr.route_edges[k]]["length_m"])
                                dist_conflict_m = max(0.0, (tr.cum_edge_end_m[k] - e_len) - tr.dist_along_route_m)
                                break
                    if dist_conflict_m < 1200.0 and tr.speed_mps > 12.0:
                        s_act = 2  # 0.70
                    elif dist_conflict_m < 2400.0 and tr.speed_mps > 25.0:
                        s_act = 1  # 0.85

        if not cur_obs["route_mask"][i, r_act]:
            r_act = ROUTE_KEEP if cur_obs["route_mask"][i, ROUTE_KEEP] else int(np.argmax(cur_obs["route_mask"][i]))
        if not cur_obs["hold_mask"][i, h_act]:
            h_act = 0
        if not cur_obs["speed_mask"][i, s_act]:
            s_act = 0

        acts[i, 0] = r_act
        acts[i, 1] = h_act
        acts[i, 2] = s_act
    return acts


def _worker_loop(conn: Any, worker_id: int, base_seed: int, max_trains: int) -> None:
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    torch.set_num_threads(1)
    rng = random.Random(base_seed + worker_id * 101)
    bank = ScenarioBank(preload_full=False)
    stage_box = [0]

    def _fn() -> EpisodeSpec:
        return _sample_curriculum_spec(bank, rng, stage_box[0])

    env = RailDispatchEnv(_fn, max_trains=max_trains, decision_interval_sec=30.0, max_decision_steps=600)
    obs = env.reset()

    while True:
        cmd, payload = conn.recv()
        if cmd == "get_obs":
            conn.send((obs, list(env._controlled_ids)))
        elif cmd == "set_stage":
            stage_box[0] = int(payload)
            conn.send(True)
        elif cmd == "reset_spec":
            env.max_decision_steps = 700
            obs = env.reset(spec=payload)
            conn.send((obs, list(env._controlled_ids)))
        elif cmd == "reset_random":
            env.max_decision_steps = 600
            obs = env.reset()
            conn.send((obs, list(env._controlled_ids)))
        elif cmd == "teacher_act":
            conn.send(_compute_teacher_actions(env, obs))
        elif cmd == "step":
            next_obs, rew, done, info = env.step(payload)
            ep_summary = info.get("summary") if done else None
            c_ids = info.get("controlled_ids", [])
            if done:
                next_obs = env.reset()
            obs = next_obs
            next_c_ids = list(env._controlled_ids)
            conn.send((next_obs, rew, done, c_ids, next_c_ids, ep_summary))
        elif cmd == "step_no_reset":
            next_obs, rew, done, info = env.step(payload)
            ep_summary = info.get("summary") if done else None
            obs = next_obs
            conn.send((next_obs, done, ep_summary))
        elif cmd == "close":
            conn.close()
            break


def _stack_obs(obs_list: List[Dict[str, np.ndarray]], device: torch.device) -> Dict[str, torch.Tensor]:
    keys = obs_list[0].keys()
    if device.type == "cuda":
        return {
            k: torch.from_numpy(np.stack([o[k] for o in obs_list], axis=0)).pin_memory().to(device, non_blocking=True)
            for k in keys
        }
    return {
        k: torch.from_numpy(np.stack([o[k] for o in obs_list], axis=0)).to(device)
        for k in keys
    }


def _masked_kl(cur_logits: torch.Tensor, ref_logits: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
    """Mean KL(current || reference) over active train slots (inputs in fp32 with -1e9 invalid mask)."""
    c_l = cur_logits[mask]
    r_l = ref_logits[mask]
    p_c = F.softmax(c_l, dim=-1)
    lp_c = F.log_softmax(c_l, dim=-1)
    lp_r = F.log_softmax(r_l, dim=-1)
    return (p_c * (lp_c - lp_r)).sum(dim=-1).mean()


def compute_train_id_gae(
    rewards: np.ndarray,           # (T, W, N)
    values: np.ndarray,            # (T, W, N)
    dones: np.ndarray,             # (T, W)
    train_masks: np.ndarray,       # (T, W, N)
    c_ids_seq: List[List[List[str]]],       # [T][W][<=N]
    next_c_ids_last: List[List[str]],       # [W][<=N]
    last_values: np.ndarray,       # (W, N)
    gamma: float = 0.99,
    gae_lambda: float = 0.95,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Computes exact Generalized Advantage Estimation (GAE) per (worker, train_id),
    matching each train's value across time even as its slot index shifts!
    """
    T, W, N = rewards.shape
    advantages = np.zeros_like(rewards, dtype=np.float32)

    for w in range(W):
        gae_by_tid: Dict[str, float] = {}
        next_val_by_tid: Dict[str, float] = {}
        for j, tid in enumerate(next_c_ids_last[w]):
            next_val_by_tid[tid] = float(last_values[w, j])

        for t in range(T - 1, -1, -1):
            if dones[t, w]:
                gae_by_tid.clear()
                cur_next_vals: Dict[str, float] = {}
            else:
                cur_next_vals = next_val_by_tid

            new_next_vals: Dict[str, float] = {}
            tids_t = c_ids_seq[t][w]
            for i, tid in enumerate(tids_t):
                if not train_masks[t, w, i]:
                    continue
                nv = cur_next_vals.get(tid, 0.0)
                delta = rewards[t, w, i] + gamma * nv - values[t, w, i]
                prev_gae = gae_by_tid.get(tid, 0.0) if not dones[t, w] else 0.0
                adv = delta + gamma * gae_lambda * prev_gae
                advantages[t, w, i] = adv
                gae_by_tid[tid] = adv
                new_next_vals[tid] = float(values[t, w, i])

            # If episode ended at step t, next step (t-1 looking forward) sees episode boundary handled above;
            # otherwise propagate values from step t as next_vals for step t-1.
            next_val_by_tid = new_next_vals

    returns = advantages + values
    return advantages, returns


def _collect_rollout(
    conns: List[Any],
    policy_model: EntityAttentionActorCritic,
    device: torch.device,
    use_amp: bool,
    T: int,
    W: int,
    N: int,
    gamma: float,
    cuda_stream: Optional[Any] = None,
    stop_event: Optional[threading.Event] = None,
) -> Optional[Dict[str, Any]]:
    """Collects T steps across W workers (optionally on a dedicated CUDA stream) and computes train-ID GAE."""
    obs_buf: List[List[Dict[str, np.ndarray]]] = []
    act_buf = np.zeros((T, W, N, 3), dtype=np.int64)
    logp_buf = np.zeros((T, W, N), dtype=np.float32)
    val_buf = np.zeros((T, W, N), dtype=np.float32)
    rew_buf = np.zeros((T, W, N), dtype=np.float32)
    done_buf = np.zeros((T, W), dtype=bool)
    mask_buf = np.zeros((T, W, N), dtype=bool)
    c_ids_seq: List[List[List[str]]] = []
    ep_summaries: List[Dict[str, Any]] = []

    t_roll_start = time.time()
    policy_model.eval()
    for c in conns:
        c.send(("get_obs", None))
    cur_res = [c.recv() for c in conns]
    cur_obs = [r[0] for r in cur_res]
    cur_cids = [r[1] for r in cur_res]

    stream_cm = torch.cuda.stream(cuda_stream) if cuda_stream is not None else contextlib.nullcontext()
    amp_cm = torch.amp.autocast("cuda", dtype=torch.bfloat16) if use_amp else contextlib.nullcontext()
    with stream_cm:
        for t in range(T):
            if stop_event is not None and stop_event.is_set():
                return None
            obs_buf.append(cur_obs)
            c_ids_seq.append(cur_cids)
            obs_t = _stack_obs(cur_obs, device)
            with torch.no_grad(), amp_cm:
                acts_t, logp_t, _, vals_t = policy_model.sample_and_eval(obs_t)
            acts_np = acts_t.cpu().numpy()
            act_buf[t] = acts_np
            logp_buf[t] = logp_t.cpu().numpy()
            val_buf[t] = vals_t.cpu().numpy()
            mask_buf[t] = np.stack([o["train_mask"] for o in cur_obs], axis=0)

            for w in range(W):
                conns[w].send(("step", acts_np[w]))

            next_obs_list = []
            next_cids_list = []
            for w in range(W):
                n_obs, rew, done, _, n_cids, summ = conns[w].recv()
                rew_buf[t, w] = rew
                done_buf[t, w] = done
                next_obs_list.append(n_obs)
                next_cids_list.append(n_cids)
                if summ is not None:
                    ep_summaries.append(summ)
            cur_obs = next_obs_list
            cur_cids = next_cids_list

        last_obs_t = _stack_obs(cur_obs, device)
        with torch.no_grad(), amp_cm:
            _, _, _, last_vals_t = policy_model.forward(last_obs_t)
        last_vals_np = last_vals_t.cpu().numpy()
        if cuda_stream is not None:
            cuda_stream.synchronize()
    rollout_sec = time.time() - t_roll_start

    adv_buf, ret_buf = compute_train_id_gae(
        rew_buf, val_buf, done_buf, mask_buf, c_ids_seq, cur_cids, last_vals_np, gamma=gamma
    )
    return {
        "obs_buf": obs_buf,
        "act_buf": act_buf,
        "logp_buf": logp_buf,
        "val_buf": val_buf,
        "rew_buf": rew_buf,
        "done_buf": done_buf,
        "mask_buf": mask_buf,
        "adv_buf": adv_buf,
        "ret_buf": ret_buf,
        "ep_summaries": ep_summaries,
        "rollout_sec": rollout_sec,
    }


def evaluate_checkpoint(
    model: EntityAttentionActorCritic,
    device: torch.device,
    bank: ScenarioBank,
    max_trains: int = 48,
    conns: Optional[List[Any]] = None,
    use_amp: bool = False,
) -> Dict[str, Any]:
    """Evaluates current model deterministically on a held-out validation suite (parallelized when workers available)."""
    model.eval()
    val_specs = [
        bank.build_slice_episode("alpine_zero_shot_val", seed=77, severity="medium", num_passenger=18, num_freight=6),
        bank.build_slice_episode("coastal_industrial_split_val", seed=88, severity="heavy", num_passenger=18, num_freight=6),
        bank.build_slice_episode("alpine_east_holdout_val", seed=99, severity="medium", num_passenger=18, num_freight=6),
        bank.build_master_window_episode("morning_peak", seed=99, severity="medium", max_rakes=72),
        bank.build_master_window_episode("morning_peak", seed=42, severity="none", inject_disruptions=False, max_rakes=48),
        bank.build_master_window_episode("morning_peak", seed=45, severity="heavy", max_rakes=None),
        bank.build_master_window_episode("evening_peak", seed=43, severity="medium", max_rakes=None),
        bank.build_master_window_episode("evening_peak", seed=46, severity="heavy", max_rakes=72),
        bank.build_master_window_episode("midday_freight", seed=44, severity="heavy", max_rakes=None),
        bank.build_master_window_episode("night_owl", seed=47, severity="medium", max_rakes=None),
    ]
    total_done = 0
    total_trains = 0
    total_deadlocks = 0
    delays: List[float] = []
    on_time_vals: List[float] = []

    if conns is not None and len(conns) >= len(val_specs):
        k_val = len(val_specs)
        val_conns = conns[:k_val]
        for idx, spec in enumerate(val_specs):
            val_conns[idx].send(("reset_spec", spec))
        cur_obs = [c.recv()[0] for c in val_conns]
        active_idx = list(range(k_val))

        while active_idx:
            obs_t = _stack_obs([cur_obs[i] for i in active_idx], device)
            amp_cm = torch.amp.autocast("cuda", dtype=torch.bfloat16) if (use_amp and device.type == "cuda") else contextlib.nullcontext()
            with torch.no_grad(), amp_cm:
                acts_np = model.act_deterministic(obs_t).cpu().numpy()
            for pos, i in enumerate(active_idx):
                val_conns[i].send(("step_no_reset", acts_np[pos]))
            next_active: List[int] = []
            for i in active_idx:
                n_obs, done, summ = val_conns[i].recv()
                cur_obs[i] = n_obs
                if done:
                    assert summ is not None
                    total_done += summ["completed_trains"]
                    total_trains += summ["total_trains"]
                    total_deadlocks += summ["deadlocks"]
                    delays.append(summ["mean_delay_sec"])
                    on_time_vals.append(summ["on_time_pct"])
                else:
                    next_active.append(i)
            active_idx = next_active

        # Restore workers back to random curriculum episodes
        for c in val_conns:
            c.send(("reset_random", None))
        for c in val_conns:
            c.recv()
    else:
        for spec in val_specs:
            env = RailDispatchEnv(lambda s=spec: s, max_trains=max_trains, decision_interval_sec=30.0, max_decision_steps=700)
            obs = env.reset(spec=spec)
            done = False
            while not done:
                obs_t = {k: torch.from_numpy(v[None, ...]).to(device) for k, v in obs.items()}
                with torch.no_grad():
                    acts = model.act_deterministic(obs_t)[0].cpu().numpy()
                obs, _, done, info = env.step(acts)
            summ = info["summary"]
            total_done += summ["completed_trains"]
            total_trains += summ["total_trains"]
            total_deadlocks += summ["deadlocks"]
            delays.append(summ["mean_delay_sec"])
            on_time_vals.append(summ["on_time_pct"])

    model.train()
    return {
        "val_completion_pct": round(100.0 * total_done / max(1, total_trains), 2),
        "val_deadlocks": total_deadlocks,
        "val_mean_delay_sec": round(float(np.mean(delays)), 2),
        "val_on_time_pct": round(float(np.mean(on_time_vals)), 2),
    }


def train(args: argparse.Namespace) -> None:
    os.makedirs(args.model_dir, exist_ok=True)
    os.makedirs(args.log_dir, exist_ok=True)
    torch.manual_seed(args.seed)
    np.random.seed(args.seed)
    random.seed(args.seed)

    device = torch.device(args.device if args.device else ("cuda" if torch.cuda.is_available() else "cpu"))
    use_amp = bool(device.type == "cuda" and not args.no_amp)
    if device.type == "cuda":
        torch.set_float32_matmul_precision("high")
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
    main_threads = 1
    if device.type == "cpu":
        cpu_cnt = os.cpu_count() or 8
        main_threads = args.main_threads if args.main_threads else min(22, max(4, cpu_cnt // 2))
        torch.set_num_threads(main_threads)

    use_async = bool(args.async_rollout and device.type == "cuda")
    print(
        f"[Train] Device={device}, AMP_BF16={use_amp}, AsyncRollout={use_async}, MainThreads={main_threads}, "
        f"Workers={args.num_workers}, MaxTrains={args.max_trains}, Updates={args.total_updates}, "
        f"Rollout={args.rollout_steps}, Minibatch={args.minibatch_size}, "
        f"d_model={args.d_model}, n_heads={args.n_heads}, fleet_layers={args.n_fleet_layers}, "
        f"gamma={args.gamma}, bc_kl_coef={args.bc_kl_coef}, ent_coef={args.ent_coef}, "
        f"lr={args.lr}, min_stage={args.min_stage}"
    )

    model = EntityAttentionActorCritic(
        d_model=args.d_model,
        n_heads=args.n_heads,
        n_fleet_layers=args.n_fleet_layers,
    ).to(device)
    if args.resume and os.path.exists(args.resume):
        ckpt = torch.load(args.resume, map_location=device, weights_only=True)
        sd = ckpt["model_state_dict"] if isinstance(ckpt, dict) and "model_state_dict" in ckpt else ckpt
        model.load_state_dict(sd)
        print(f"[Train] Resumed weights from {args.resume}")
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)

    ctx = mp.get_context("spawn")
    conns = []
    procs = []
    for wid in range(args.num_workers):
        parent_c, child_c = ctx.Pipe()
        p = ctx.Process(target=_worker_loop, args=(child_c, wid, args.seed, args.max_trains), daemon=True)
        p.start()
        child_c.close()
        conns.append(parent_c)
        procs.append(p)

    val_bank = ScenarioBank(preload_full=False)
    t_start = time.time()

    try:
        # --- Optional Behavior Cloning Warm-Start ---
        if args.bc_steps > 0:
            print(f"[BC] Collecting {args.bc_steps} expert rollout steps across {args.num_workers} workers...")
            for c in conns:
                c.send(("set_stage", 2))
            for c in conns:
                c.recv()
            bc_obs_buf: List[Dict[str, np.ndarray]] = []
            bc_act_buf: List[np.ndarray] = []

            for c in conns:
                c.send(("get_obs", None))
            cur_obs = [c.recv()[0] for c in conns]

            n_bc_iters = max(1, args.bc_steps // args.num_workers)
            for _ in range(n_bc_iters):
                for c in conns:
                    c.send(("teacher_act", None))
                t_acts = [c.recv() for c in conns]
                for w in range(args.num_workers):
                    tm = cur_obs[w]["train_mask"]
                    has_active_decision = bool(tm.any() and (t_acts[w][tm] != 0).any())
                    if has_active_decision or (random.random() < 0.25):
                        bc_obs_buf.append(cur_obs[w])
                        bc_act_buf.append(t_acts[w])
                    conns[w].send(("step", t_acts[w]))
                cur_obs = [c.recv()[0] for c in conns]
            print(f"  [BC] Balanced dataset: {len(bc_obs_buf)} multi-train frames")

            # Train 10 balanced conflict epochs + 2 gentle calibration epochs (preserve exploration entropy for PPO)
            n_samples = len(bc_obs_buf)
            indices = np.arange(n_samples)
            model.train()
            for ep in range(12):
                np.random.shuffle(indices)
                ep_loss = 0.0
                n_mb = 0
                r_pos_hit, r_pos_tot = 0, 0
                h_pos_hit, h_pos_tot = 0, 0
                s_pos_hit, s_pos_tot = 0, 0
                calibrating = (ep >= 10)
                for start in range(0, n_samples, args.minibatch_size):
                    mb_idx = indices[start : start + args.minibatch_size]
                    obs_t = _stack_obs([bc_obs_buf[j] for j in mb_idx], device)
                    act_t = torch.from_numpy(np.stack([bc_act_buf[j] for j in mb_idx], axis=0)).to(device)
                    amp_cm = torch.amp.autocast("cuda", dtype=torch.bfloat16) if use_amp else contextlib.nullcontext()
                    with amp_cm:
                        r_log, h_log, s_log, _ = model(obs_t)
                    tm = obs_t["train_mask"]
                    if not tm.any():
                        continue
                    r_all = act_t[..., 0][tm]
                    h_all = act_t[..., 1][tm]
                    s_all = act_t[..., 2][tm]
                    if calibrating:
                        keep_slot = (r_all > 0) | (h_all > 0) | (s_all > 0) | (torch.rand_like(r_all.float()) < 0.35)
                    else:
                        keep_slot = (r_all > 0) | (h_all > 0) | (s_all > 0) | (torch.rand_like(r_all.float()) < 0.16)
                    if not keep_slot.any():
                        continue
                    r_tgt = r_all[keep_slot]
                    h_tgt = h_all[keep_slot]
                    s_tgt = s_all[keep_slot]
                    r_lg = r_log[tm][keep_slot]
                    h_lg = h_log[tm][keep_slot]
                    s_lg = s_log[tm][keep_slot]
                    n_r0 = float((r_tgt == 0).sum().item())
                    n_rvol = float(((r_tgt == 1) | (r_tgt == 2)).sum().item())
                    n_h0 = float((h_tgt == 0).sum().item())
                    n_hpos = float((h_tgt > 0).sum().item())
                    n_s0 = float((s_tgt == 0).sum().item())
                    n_spos = float((s_tgt > 0).sum().item())
                    cap = 4.5 if calibrating else 8.0
                    h_cap = 2.0 if calibrating else 3.0
                    pos_w_r = min(cap, max(2.0, 0.5 * n_r0 / max(1.0, n_rvol)))
                    pos_w_h = min(h_cap, max(1.2, 0.5 * n_h0 / max(1.0, n_hpos)))
                    pos_w_s = min(3.0, max(1.2, 0.5 * n_s0 / max(1.0, n_spos)))
                    w_r = torch.where((r_tgt == 1) | (r_tgt == 2), pos_w_r, torch.where(r_tgt == 3, 3.0, 1.0))
                    w_h = torch.where(h_tgt > 0, pos_w_h, 1.0)
                    w_s = torch.where(s_tgt > 0, pos_w_s, 1.0)
                    loss_r = (F.cross_entropy(r_lg, r_tgt, reduction="none") * w_r).mean()
                    loss_h = (F.cross_entropy(h_lg, h_tgt, reduction="none") * w_h).mean()
                    loss_s = (F.cross_entropy(s_lg, s_tgt, reduction="none") * w_s).mean()
                    loss = loss_r + loss_h + loss_s
                    optimizer.zero_grad()
                    loss.backward()
                    nn.utils.clip_grad_norm_(model.parameters(), 0.5)
                    optimizer.step()
                    ep_loss += float(loss.item())
                    n_mb += 1
                    vol_mask = (r_tgt == 1) | (r_tgt == 2)
                    if vol_mask.any():
                        r_pos_hit += int((r_lg.argmax(dim=-1)[vol_mask] == r_tgt[vol_mask]).sum().item())
                        r_pos_tot += int(vol_mask.sum().item())
                    if (h_tgt > 0).any():
                        hm = h_tgt > 0
                        h_pos_hit += int((h_lg.argmax(dim=-1)[hm] == h_tgt[hm]).sum().item())
                        h_pos_tot += int(hm.sum().item())
                    if (s_tgt > 0).any():
                        sm = s_tgt > 0
                        s_pos_hit += int((s_lg.argmax(dim=-1)[sm] == s_tgt[sm]).sum().item())
                        s_pos_tot += int(sm.sum().item())
                acc_str = (
                    f" vol_r={100.0 * r_pos_hit / max(1, r_pos_tot):.1f}%({r_pos_tot})"
                    f" hold={100.0 * h_pos_hit / max(1, h_pos_tot):.1f}%({h_pos_tot})"
                    f" spd={100.0 * s_pos_hit / max(1, s_pos_tot):.1f}%({s_pos_tot})"
                )
                print(f"  [BC Epoch {ep + 1}/12] loss={ep_loss / max(1, n_mb):.4f}{acc_str}")

        # Snapshot frozen BC/resume anchor policy for KL-regularized PPO
        anchor_model: Optional[EntityAttentionActorCritic] = None
        if args.bc_kl_coef > 0.0 and (args.bc_steps > 0 or (args.resume and os.path.exists(args.resume))):
            anchor_model = copy.deepcopy(model).eval()
            for p in anchor_model.parameters():
                p.requires_grad_(False)

        # --- PPO Training Loop ---
        best_score = -1e9
        best_stage = -1
        last_val_metrics: Optional[Dict[str, Any]] = None
        if args.save_late_dir:
            os.makedirs(args.save_late_dir, exist_ok=True)
        rollout_model = copy.deepcopy(model).eval() if use_async else model
        if use_async:
            for p in rollout_model.parameters():
                p.requires_grad_(False)
        rollout_stream = torch.cuda.Stream(device=device) if use_async else None
        rollout_exec = concurrent.futures.ThreadPoolExecutor(max_workers=1) if use_async else None
        rollout_stop_event = threading.Event() if use_async else None
        pending_rollout: Optional[concurrent.futures.Future] = None
        stage_set_to: Optional[int] = None
        amp_cm = torch.amp.autocast("cuda", dtype=torch.bfloat16) if use_amp else contextlib.nullcontext()

        def _stage_for(u: int) -> int:
            f = u / max(1, args.total_updates)
            st = 0 if f < 0.08 else (1 if f < 0.25 else (2 if f < 0.55 else 3))
            return max(args.min_stage, st)

        log_path = os.path.join(args.log_dir, "training_metrics.jsonl")
        try:
            with open(log_path, "w", encoding="utf-8") as log_f:
                for update in range(1, args.total_updates + 1):
                    frac = update / max(1, args.total_updates)
                    # Cosine LR, entropy, & linear BC-KL schedule: explore conflicts early, tighten precision later
                    cos_f = 0.5 * (1.0 + np.cos(np.pi * frac))
                    cur_lr = args.lr * (args.lr_floor_frac + (1.0 - args.lr_floor_frac) * cos_f)
                    cur_ent_coef = args.ent_coef * (args.ent_floor_frac + (1.0 - args.ent_floor_frac) * cos_f)
                    cur_bc_kl_coef = args.bc_kl_coef * max(0.0, 1.0 - frac / 0.70)
                    for pg in optimizer.param_groups:
                        pg["lr"] = float(cur_lr)
                    stage = _stage_for(update)
                    if stage >= 2 and best_stage < 2:
                        best_score = -1e9
                    best_stage = max(best_stage, stage)

                    T = args.rollout_steps
                    W = args.num_workers
                    N = args.max_trains

                    # Collect rollout for this update (or await prefetched background rollout)
                    if pending_rollout is not None:
                        roll_data = pending_rollout.result()
                        pending_rollout = None
                    else:
                        if stage_set_to != stage:
                            for c in conns:
                                c.send(("set_stage", stage))
                            for c in conns:
                                c.recv()
                            stage_set_to = stage
                        roll_data = _collect_rollout(conns, model, device, use_amp, T, W, N, args.gamma, cuda_stream=None)

                    # Double-buffer: prefetch rollout (update + 1) on CPU workers while L4 updates on this rollout
                    will_eval = (update % args.eval_every == 0) or (update == args.total_updates)
                    if use_async and rollout_exec is not None and (not will_eval) and update < args.total_updates:
                        next_stage = _stage_for(update + 1)
                        if stage_set_to != next_stage:
                            for c in conns:
                                c.send(("set_stage", next_stage))
                            for c in conns:
                                c.recv()
                            stage_set_to = next_stage
                        rollout_model.load_state_dict(model.state_dict())
                        torch.cuda.synchronize(device)
                        pending_rollout = rollout_exec.submit(
                            _collect_rollout,
                            conns,
                            rollout_model,
                            device,
                            use_amp,
                            T,
                            W,
                            N,
                            args.gamma,
                            rollout_stream,
                            rollout_stop_event,
                        )

                    obs_buf = roll_data["obs_buf"]
                    act_buf = roll_data["act_buf"]
                    logp_buf = roll_data["logp_buf"]
                    val_buf = roll_data["val_buf"]
                    rew_buf = roll_data["rew_buf"]
                    mask_buf = roll_data["mask_buf"]
                    adv_buf = roll_data["adv_buf"]
                    ret_buf = roll_data["ret_buf"]
                    ep_summaries = roll_data["ep_summaries"]
                    rollout_sec = roll_data["rollout_sec"]

                    # Flatten valid (t, w) steps for PPO update
                    t_upd_start = time.time()
                    flat_obs = [obs_buf[t][w] for t in range(T) for w in range(W)]
                    flat_act = act_buf.reshape(T * W, N, 3)
                    flat_logp = logp_buf.reshape(T * W, N)
                    flat_val = val_buf.reshape(T * W, N)
                    flat_adv = adv_buf.reshape(T * W, N)
                    flat_ret = ret_buf.reshape(T * W, N)
                    flat_mask = mask_buf.reshape(T * W, N)

                    # Normalize advantages over active train slots only
                    valid_adv = flat_adv[flat_mask]
                    if valid_adv.size > 1:
                        adv_mean = float(valid_adv.mean())
                        adv_std = float(valid_adv.std() + 1e-8)
                        flat_adv = (flat_adv - adv_mean) / adv_std

                    model.train()
                    total_samples = T * W
                    inds = np.arange(total_samples)
                    pg_losses, vf_losses, ent_vals = [], [], []

                    for _ in range(args.ppo_epochs):
                        np.random.shuffle(inds)
                        approx_kls: List[float] = []
                        for start in range(0, total_samples, args.minibatch_size):
                            mb = inds[start : start + args.minibatch_size]
                            mb_obs = _stack_obs([flat_obs[j] for j in mb], device)
                            mb_act = torch.from_numpy(flat_act[mb]).to(device, non_blocking=True)
                            mb_old_logp = torch.from_numpy(flat_logp[mb]).to(device, non_blocking=True)
                            mb_old_val = torch.from_numpy(flat_val[mb]).to(device, non_blocking=True)
                            mb_adv = torch.from_numpy(flat_adv[mb]).to(device, non_blocking=True)
                            mb_ret = torch.from_numpy(flat_ret[mb]).to(device, non_blocking=True)
                            mb_mask = torch.from_numpy(flat_mask[mb]).to(device, non_blocking=True)

                            if not mb_mask.any():
                                continue

                            with amp_cm:
                                r_log, h_log, s_log, new_val = model.forward(mb_obs)
                                d_r = torch.distributions.Categorical(logits=r_log)
                                d_h = torch.distributions.Categorical(logits=h_log)
                                d_s = torch.distributions.Categorical(logits=s_log)
                                new_logp = d_r.log_prob(mb_act[..., 0]) + d_h.log_prob(mb_act[..., 1]) + d_s.log_prob(mb_act[..., 2])
                                ent = d_r.entropy() + d_h.entropy() + d_s.entropy()

                            log_ratio = new_logp - mb_old_logp
                            ratio = torch.exp(log_ratio)
                            with torch.no_grad():
                                approx_kl = float((((ratio - 1.0) - log_ratio)[mb_mask]).mean().item())
                            approx_kls.append(approx_kl)
                            surr1 = ratio * mb_adv
                            surr2 = torch.clamp(ratio, 1.0 - args.clip_coef, 1.0 + args.clip_coef) * mb_adv
                            pg_loss = -torch.min(surr1, surr2)[mb_mask].mean()

                            if args.clip_vloss:
                                v_clipped = mb_old_val + torch.clamp(new_val - mb_old_val, -args.clip_coef, args.clip_coef)
                                vf_loss_unclipped = F.smooth_l1_loss(new_val[mb_mask], mb_ret[mb_mask], reduction="none", beta=2.0)
                                vf_loss_clipped = F.smooth_l1_loss(v_clipped[mb_mask], mb_ret[mb_mask], reduction="none", beta=2.0)
                                vf_loss = 0.5 * torch.max(vf_loss_unclipped, vf_loss_clipped).mean()
                            else:
                                vf_loss = 0.5 * F.smooth_l1_loss(new_val[mb_mask], mb_ret[mb_mask], beta=2.0)

                            ent_loss = ent[mb_mask].mean()
                            loss = pg_loss + args.vf_coef * vf_loss - float(cur_ent_coef) * ent_loss

                            if anchor_model is not None and cur_bc_kl_coef > 0.0:
                                with torch.no_grad(), amp_cm:
                                    ar_log, ah_log, as_log, _ = anchor_model.forward(mb_obs)
                                bc_kl = _masked_kl(r_log, ar_log, mb_mask) + _masked_kl(h_log, ah_log, mb_mask) + _masked_kl(s_log, as_log, mb_mask)
                                loss = loss + float(cur_bc_kl_coef) * bc_kl
                            optimizer.zero_grad(set_to_none=True)
                            loss.backward()
                            nn.utils.clip_grad_norm_(model.parameters(), 0.5)
                            optimizer.step()

                            pg_losses.append(float(pg_loss.item()))
                            vf_losses.append(float(vf_loss.item()))
                            ent_vals.append(float(ent_loss.item()))
                        if args.target_kl > 0.0 and approx_kls and float(np.mean(approx_kls)) > args.target_kl:
                            break

                    upd_sec = time.time() - t_upd_start
                    mean_ep_rew = float(rew_buf[mask_buf].mean()) if mask_buf.any() else 0.0
                    mean_comp = float(np.mean([100.0 * s["completed_trains"] / max(1, s["total_trains"]) for s in ep_summaries])) if ep_summaries else 0.0
                    mean_del = float(np.mean([s["mean_delay_sec"] for s in ep_summaries])) if ep_summaries else 0.0
                    mean_ot = float(np.mean([s["on_time_pct"] for s in ep_summaries])) if ep_summaries else 0.0
                    tot_dl = int(sum(s["deadlocks"] for s in ep_summaries))

                    record: Dict[str, Any] = {
                        "update": update,
                        "stage": stage,
                        "elapsed_sec": round(time.time() - t_start, 1),
                        "rollout_sec": round(rollout_sec, 2),
                        "update_sec": round(upd_sec, 2),
                        "mean_train_rew": round(mean_ep_rew, 4),
                        "pg_loss": round(float(np.mean(pg_losses)), 4) if pg_losses else 0.0,
                        "vf_loss": round(float(np.mean(vf_losses)), 4) if vf_losses else 0.0,
                        "entropy": round(float(np.mean(ent_vals)), 4) if ent_vals else 0.0,
                        "ep_count": len(ep_summaries),
                        "ep_comp_pct": round(mean_comp, 2),
                        "ep_delay_sec": round(mean_del, 2),
                        "ep_on_time_pct": round(mean_ot, 2),
                        "ep_deadlocks": tot_dl,
                    }

                    if will_eval:
                        val_metrics = evaluate_checkpoint(model, device, val_bank, max_trains=max(32, args.max_trains), conns=conns, use_amp=use_amp)
                        stage_set_to = None
                        last_val_metrics = val_metrics
                        record.update(val_metrics)
                        # Balanced composite score: completion, on-time, delay, and heavy deadlock penalty
                        score = (
                            val_metrics["val_completion_pct"] * 2.0
                            + val_metrics["val_on_time_pct"] * 1.5
                            - 0.04 * val_metrics["val_mean_delay_sec"]
                            - 80.0 * val_metrics["val_deadlocks"]
                        )
                        record["val_score"] = round(score, 2)
                        ckpt_payload = {
                            "model_state_dict": model.state_dict(),
                            "update": update,
                            "val_metrics": val_metrics,
                            "d_model": args.d_model,
                            "n_heads": args.n_heads,
                            "n_fleet_layers": args.n_fleet_layers,
                            "ego_dim": EGO_DIM,
                            "neighbor_dim": NEIGHBOR_DIM,
                            "opt_dim": OPT_DIM,
                        }
                        if args.save_late_dir and stage >= 3:
                            torch.save(ckpt_payload, os.path.join(args.save_late_dir, f"u{update:03d}.pt"))
                        if score > best_score:
                            best_score = score
                            torch.save(ckpt_payload, os.path.join(args.model_dir, "best_model.pt"))
                            record["saved_best"] = True

                    log_f.write(json.dumps(record) + "\n")
                    log_f.flush()
                    print(
                        f"[U{update:03d}/{args.total_updates} S{stage}] "
                        f"roll={rollout_sec:.2f}s upd={upd_sec:.2f}s "
                        f"rew={record['mean_train_rew']:.3f} vf={record['vf_loss']:.3f} ent={record['entropy']:.3f} comp={record['ep_comp_pct']:.1f}% "
                        f"ot={record['ep_on_time_pct']:.1f}% del={record['ep_delay_sec']:.1f}s dl={tot_dl}"
                        + (
                            f" | VAL comp={record['val_completion_pct']}% ot={record['val_on_time_pct']}% del={record['val_mean_delay_sec']}s score={record['val_score']}"
                            + (" *" if record.get("saved_best") else "")
                            if "val_completion_pct" in record
                            else ""
                        )
                    )
        finally:
            if pending_rollout is not None:
                if rollout_stop_event is not None:
                    rollout_stop_event.set()
                # Unblock any in-flight conns[w].recv() before joining the background rollout thread
                for p in procs:
                    if p.is_alive():
                        p.terminate()
                for c in conns:
                    try:
                        c.close()
                    except Exception:
                        pass
                try:
                    pending_rollout.result(timeout=5.0)
                except Exception:
                    pass
            if rollout_exec is not None:
                rollout_exec.shutdown(wait=False)

        # Save final checkpoint too (with final val_metrics when evaluated)
        final_payload: Dict[str, Any] = {
            "model_state_dict": model.state_dict(),
            "update": args.total_updates,
            "d_model": args.d_model,
            "n_heads": args.n_heads,
            "n_fleet_layers": args.n_fleet_layers,
            "ego_dim": EGO_DIM,
            "neighbor_dim": NEIGHBOR_DIM,
            "opt_dim": OPT_DIM,
        }
        if last_val_metrics is not None:
            final_payload["val_metrics"] = last_val_metrics
        torch.save(final_payload, os.path.join(args.model_dir, "final_model.pt"))
    finally:
        for c in conns:
            try:
                c.send(("close", None))
            except Exception:
                pass
        for p in procs:
            p.join(timeout=2.0)
            if p.is_alive():
                p.terminate()


def main() -> None:
    cpu_cnt = os.cpu_count() or 8
    default_workers = min(28, max(4, cpu_cnt - 4)) if torch.cuda.is_available() else min(44, max(4, cpu_cnt // 2))
    parser = argparse.ArgumentParser(description="Train Entity-Attention PPO Rail Dispatcher")
    parser.add_argument("--num-workers", type=int, default=default_workers)
    parser.add_argument("--main-threads", type=int, default=None)
    parser.add_argument("--max-trains", type=int, default=48)
    parser.add_argument("--rollout-steps", type=int, default=160)
    parser.add_argument("--total-updates", type=int, default=90)
    parser.add_argument("--ppo-epochs", type=int, default=4)
    parser.add_argument("--minibatch-size", type=int, default=128)
    parser.add_argument("--bc-steps", type=int, default=3600)
    parser.add_argument("--bc-kl-coef", type=float, default=0.02)
    parser.add_argument("--gamma", type=float, default=0.995)
    parser.add_argument("--lr", type=float, default=3e-4)
    parser.add_argument("--clip-coef", type=float, default=0.2)
    parser.add_argument("--clip-vloss", action="store_true", default=True)
    parser.add_argument("--no-clip-vloss", dest="clip_vloss", action="store_false")
    parser.add_argument("--no-amp", action="store_true", default=False)
    parser.add_argument("--async-rollout", action="store_true", default=True)
    parser.add_argument("--no-async-rollout", dest="async_rollout", action="store_false")
    parser.add_argument("--lr-floor-frac", type=float, default=0.15)
    parser.add_argument("--ent-floor-frac", type=float, default=0.08)
    parser.add_argument("--save-late-dir", type=str, default=None)
    parser.add_argument("--vf-coef", type=float, default=0.5)
    parser.add_argument("--ent-coef", type=float, default=0.025)
    parser.add_argument("--d-model", type=int, default=128)
    parser.add_argument("--n-heads", type=int, default=4)
    parser.add_argument("--n-fleet-layers", type=int, default=2)
    parser.add_argument("--target-kl", type=float, default=0.025)
    parser.add_argument("--eval-every", type=int, default=5)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--device", type=str, default=None)
    parser.add_argument("--resume", type=str, default=None)
    parser.add_argument("--min-stage", type=int, default=0)
    parser.add_argument("--model-dir", type=str, default=DEFAULT_MODEL_DIR)
    parser.add_argument("--log-dir", type=str, default=DEFAULT_LOG_DIR)
    args = parser.parse_args()
    train(args)


if __name__ == "__main__":
    main()
