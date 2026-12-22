# Autonomous Rail Dispatcher (`dispatcher/`)

Entity-Attention PPO & Hybrid AI train dispatching subsystem operating directly on the physics-based `trains/sim/` (`RailSimulator`) and topological `tracks/` network without external SUMO dependencies.

## Architecture

- **`dispatcher/sim_adapter.py`** (`DispatchableRailSimulator`, `CandidateRouteGenerator`, `SimMetrics`): Wraps `RailSimulator` with real-time section speed pacing (`set_speed_ratio`, `set_speed_cap_mps`), unspawned origin platform reassignment (`reassign_unspawned_route`), voluntary reroute/hold cooldowns (`120s` / `90s`), ghost-collision filtering for mid-tick completed trains, outage contingency recovery (`cancel_train`, `skip_closed_stop_and_bypass`, `short_turn_train`, and spare-rake substitution `_try_substitute_spare_rake`), and 4 bounded candidate routing options (`KEEP`, `ALT_PLATFORM`, `PASSING_LOOP`, `DETOUR`, plus bypass/short-turn route builders).
- **`dispatcher/features.py`** (`FeatureExtractor`): Extracts topology-agnostic, permutation-equivariant observations (`EGO_DIM=34`, `MAX_NEIGHBORS=10`, `NEIGHBOR_DIM=14`, `NUM_ROUTE_OPTIONS=4`, `OPT_DIM=13`) including outbound rake turnaround urgency, station platform saturation, hold cooldown, and per-option conflict threat/ST flags (`faster_behind_conflict`, `opposing_st_conflict`), plus safety-aware action masks (`route_mask`, `hold_mask`, `speed_mask`) with unidirectional single-track yielding (`yield_st_conflict`) to prevent mutual lockstep holds.
- **`dispatcher/scenarios.py`** (`ScenarioBank`, `EpisodeSpec`): Generates held-out geographic slices (`alpine_*`, `coastal_*`) with procedural disruptions (`apply_procedural_perturbations`), initial delays, and scheduled breakdowns, plus persistent-rake master timetable windows (`morning_peak`, `evening_peak`, `midday_freight`, `night_owl`, `full_24h`, and arbitrary multi-day wrapping windows via `build_multi_day_window`).
- **`dispatcher/env.py`** (`RailDispatchEnv`): Multi-train Gymnasium-compatible dispatch environment with 30s decision intervals and factored masked actions (`route_choice`, `hold`, `speed_pacing`).
- **`dispatcher/model.py`** (`EntityAttentionActorCritic`): Ego MLP + Neighbor Cross-Attention + 3-layer Fleet Coordination Self-Attention + Route-to-Neighbor Cross-Attention Candidate Scorer + Hold/Speed heads + Pooled Critic (`d_model=384`, `n_heads=8`, `n_fleet_layers=3`, `bfloat16` AMP-ready, auto-selects CUDA or CPU).
- **`dispatcher/policy.py`** (`NeuralDispatcherPolicy`, `HybridAIDispatcher`): Standalone neural policy (`ai_entity_ppo`) and safety-guarded Hybrid AI dispatcher (`hybrid_ai`) combining learned outage/pacing decisions with deterministic platform, single-track, passing-loop overtake, and green-wave guardrails.
- **`dispatcher/baselines.py`**: Reference policies (`StaticBaseline`, `FIFOBaseline`, `PriorityGreedyBaseline`, `SmartLookaheadBaseline`).
- **`dispatcher/train.py`**: Multi-process (`spawn`) PPO trainer with double-buffered async rollout prefetching on a dedicated CUDA stream (`--async-rollout`), CUDA `bfloat16` AMP + pinned transfers, parallel 10-episode validation with balanced composite scoring (`2.0*comp + 1.5*ot - 0.04*del - 80*dl`), `SmartLookahead` behavioral cloning warm-start + linearly decaying BC-anchor KL regularization (`--bc-kl-coef`, reaching `0.0` at 70%), long-horizon GAE (`--gamma 0.995`), 4-stage curriculum (up to full 122-rake Stage 3 windows), optional Stage-3 checkpoint snapshots (`--save-late-dir`), target-KL early stopping, clipped smooth-L1 critic loss, and train-ID-aligned GAE (`compute_train_id_gae`).
- **`dispatcher/evaluate.py`**, **`dispatcher/evaluate_full_timetable.py`**, & **`dispatcher/plot_results.py`**: Parallel (`spawn`) slice/peak and 7-day 60-hour whole-timetable benchmark suites and Matplotlib reporting.

## Quick Commands

```bash
# Run dispatcher unit tests
.venv/bin/python -m unittest dispatcher/tests/test_dispatcher.py -v

# Train Entity-Attention PPO on NVIDIA L4 GPU + 28 CPU rollout workers (Stage 0-3)
PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True .venv/bin/python -m dispatcher.train --device cuda --num-workers 28 --max-trains 96 --rollout-steps 96 --total-updates 120 --ppo-epochs 5 --minibatch-size 256 --bc-steps 9600 --bc-kl-coef 0.02 --gamma 0.995 --lr 2.5e-4 --ent-coef 0.012 --d-model 384 --n-heads 8 --n-fleet-layers 3 --target-kl 0.025 --eval-every 10

# Resume Stage 3 pure-PPO convergence with async double-buffered rollouts (U120 -> U200)
PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True .venv/bin/python -m dispatcher.train --device cuda --resume dispatcher/models/best_model.pt --num-workers 28 --max-trains 96 --rollout-steps 128 --total-updates 80 --ppo-epochs 5 --minibatch-size 512 --bc-steps 0 --bc-kl-coef 0.0 --min-stage 3 --gamma 0.995 --lr 8e-5 --lr-floor-frac 0.15 --ent-coef 0.004 --ent-floor-frac 0.15 --d-model 384 --n-heads 8 --n-fleet-layers 3 --target-kl 0.025 --eval-every 10 --async-rollout

# Run full 6-policy x 6-scenario parallel benchmark (slices + peak windows)
.venv/bin/python -m dispatcher.evaluate --model dispatcher/models/best_model.pt --workers 24

# Run full 7-day (Mon-Sun) 60-hour whole-timetable benchmark
.venv/bin/python -m dispatcher.evaluate_full_timetable --model dispatcher/models/best_model.pt --workers 24

# Render training & benchmark comparison plots
.venv/bin/python -m dispatcher.plot_results
```

## Verified Benchmark Results (`best_model.pt`, `U200` = `U120 + 80` Stage-3 async PPO, `d_model=384`, `n_heads=8`, `n_fleet_layers=3`)

### 1. Held-Out Slices & Peak Master Windows (`dispatcher/evaluate.py`, 36 runs in `77.5s` on 24 workers)

| Policy | Mean Completion (%) | Total Collisions | Total Deadlocks | Mean Delay (s) | Mean On-Time (%) | Mean Signal Stops | Mean Wait (s) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `static` | 61.61% | 0 | 5 | 226.84 | 54.82% | 28.67 | 325,078.7 |
| `fifo` | 91.37% | 0 | 1 | 434.86 | 42.24% | 57.67 | 73,971.0 |
| `priority_greedy` | 95.05% | 0 | 0 | 437.64 | 40.84% | 67.17 | 46,047.3 |
| `smart_lookahead` | **95.20%** | **0** | **0** | 417.73 | 39.55% | 42.83 | 46,362.0 |
| `ai_entity_ppo` | 94.90% | **0** | **0** | **406.13** | 39.29% | 38.50 | 45,359.7 |
| **`hybrid_ai`** | 94.98% | **0** | **0** | 415.56 | **39.58%** | **37.83** | **45,127.0** |

### 2. Full 7-Day (`Mon`–`Sun`) 60-Hour Whole-Timetable Benchmark (`dispatcher/evaluate_full_timetable.py`, 42 runs in `1150.9s` on 24 workers)

Covers all `1,060` services / `122` rakes on `Mon`–`Fri` (`mon` nominal, `tue` light, `wed`/`thu` medium, `fri` heavy) and all `1,032` `'Daily'` services / `116` rakes on `Sat`–`Sun` (`sat` light, `sun` medium):

| Policy | Mean Comp (%) | Revenue Comp (%) | Rakes Stabled (%) | Collisions | Total Deadlocks | Mean Delay (s) | On-Time (%) | Mean Stops | Mean Wait (s) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `static` | 36.14% | 32.31% | 25.76% | 0 | 20 | 161.52 | 75.60% | 176.43 | 15,562,048.6 |
| `fifo` | 81.60% | 80.38% | 61.60% | 0 | 13 | 2714.62 | 55.20% | 649.57 | 7,052,364.0 |
| `priority_greedy` | 86.53% | 87.51% | 71.94% | 0 | 11 | 2190.13 | 59.69% | 642.29 | 5,155,365.7 |
| `smart_lookahead` | 89.23% | 90.06% | 74.71% | 0 | **11** | 2000.77 | 59.05% | 551.29 | 4,505,574.9 |
| `ai_entity_ppo` | 87.03% | 87.43% | 71.87% | 0 | **11** | **1790.42** | **60.47%** | **515.29** | 5,037,263.4 |
| **`hybrid_ai`** | **89.70%** | **90.85%** | **76.70%** | **0** | **11** | 1993.68 | 58.48% | 552.00 | **4,194,924.6** |

*(Compared with `smart_lookahead`, `hybrid_ai` raises 7-day completion by `+0.47 percentage points`, revenue completion by `+0.79 percentage points`, and rakes stabled by `+1.99 percentage points` (`76.70%` vs `74.71%`), while cutting mean wait by `310.7k s` (`-6.9%`) and tying deadlocks at `11`. Standalone `ai_entity_ppo` beats `smart_lookahead` on 7-day delay (`-210.4s`, `-10.5%`), on-time (`+1.42 percentage points`), and signal stops (`-36.0`).)*
