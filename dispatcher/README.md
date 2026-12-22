# Autonomous Rail Dispatcher (`dispatcher/`)

Entity-Attention PPO & Hybrid AI train dispatching subsystem operating directly on the physics-based `trains/sim/` (`RailSimulator`) and topological `tracks/` network without external SUMO dependencies.

## Architecture

- **`dispatcher/sim_adapter.py`** (`DispatchableRailSimulator`, `CandidateRouteGenerator`, `SimMetrics`): Wraps `RailSimulator` with real-time section speed pacing (`set_speed_ratio`, `set_speed_cap_mps`), unspawned origin platform reassignment (`reassign_unspawned_route`), voluntary reroute/hold cooldowns (`120s` / `90s`), ghost-collision filtering for mid-tick completed trains, outage contingency recovery (`cancel_train`, `skip_closed_stop_and_bypass`, `short_turn_train`, and spare-rake substitution `_try_substitute_spare_rake`), and 4 bounded candidate routing options (`KEEP`, `ALT_PLATFORM`, `PASSING_LOOP`, `DETOUR`, plus bypass/short-turn route builders).
- **`dispatcher/features.py`** (`FeatureExtractor`): Extracts topology-agnostic, permutation-equivariant observations (`EGO_DIM=34`, `MAX_NEIGHBORS=10`, `NEIGHBOR_DIM=14`, `NUM_ROUTE_OPTIONS=4`, `OPT_DIM=13`) including outbound rake turnaround urgency, station platform saturation, hold cooldown, and per-option conflict threat/ST flags (`faster_behind_conflict`, `opposing_st_conflict`), plus safety-aware action masks (`route_mask`, `hold_mask`, `speed_mask`).
- **`dispatcher/scenarios.py`** (`ScenarioBank`, `EpisodeSpec`): Generates held-out geographic slices (`alpine_*`, `coastal_*`) with procedural disruptions (`apply_procedural_perturbations`), initial delays, and scheduled breakdowns, plus persistent-rake master timetable windows (`morning_peak`, `evening_peak`, `midday_freight`, `night_owl`, `full_24h`, and arbitrary multi-day wrapping windows via `build_multi_day_window`).
- **`dispatcher/env.py`** (`RailDispatchEnv`): Multi-train Gymnasium-compatible dispatch environment with 30s decision intervals and factored masked actions (`route_choice`, `hold`, `speed_pacing`).
- **`dispatcher/model.py`** (`EntityAttentionActorCritic`): Ego MLP + Neighbor Cross-Attention + 3-layer Fleet Coordination Self-Attention + Route-to-Neighbor Cross-Attention Candidate Scorer + Hold/Speed heads + Pooled Critic (`d_model=384`, `n_heads=8`, `n_fleet_layers=3`, `bfloat16` AMP-ready, auto-selects CUDA or CPU).
- **`dispatcher/policy.py`** (`NeuralDispatcherPolicy`, `HybridAIDispatcher`): Standalone neural policy (`ai_entity_ppo`) and safety-guarded Hybrid AI dispatcher (`hybrid_ai`) combining learned outage/pacing decisions with deterministic platform, single-track, passing-loop overtake, and green-wave guardrails.
- **`dispatcher/baselines.py`**: Reference policies (`StaticBaseline`, `FIFOBaseline`, `PriorityGreedyBaseline`, `SmartLookaheadBaseline`).
- **`dispatcher/train.py`**: Multi-process (`spawn`) PPO trainer with CUDA `bfloat16` AMP + pinned transfers, parallel 10-episode validation, `SmartLookahead` behavioral cloning warm-start + linearly decaying BC-anchor KL regularization (`--bc-kl-coef`, reaching `0.0` at 70%), long-horizon GAE (`--gamma 0.995`), 4-stage curriculum (up to full 122-rake Stage 3 windows), target-KL early stopping, clipped smooth-L1 critic loss, and train-ID-aligned GAE (`compute_train_id_gae`).
- **`dispatcher/evaluate.py`**, **`dispatcher/evaluate_full_timetable.py`**, & **`dispatcher/plot_results.py`**: Parallel (`spawn`) slice/peak and 7-day 60-hour whole-timetable benchmark suites and Matplotlib reporting.

## Quick Commands

```bash
# Run dispatcher unit tests
.venv/bin/python -m unittest dispatcher/tests/test_dispatcher.py -v

# Train Entity-Attention PPO on NVIDIA L4 GPU + 28 CPU rollout workers
PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True .venv/bin/python -m dispatcher.train --device cuda --num-workers 28 --max-trains 96 --rollout-steps 96 --total-updates 120 --ppo-epochs 5 --minibatch-size 256 --bc-steps 9600 --bc-kl-coef 0.02 --gamma 0.995 --lr 2.5e-4 --ent-coef 0.012 --d-model 384 --n-heads 8 --n-fleet-layers 3 --target-kl 0.025 --eval-every 10

# Run full 6-policy x 6-scenario parallel benchmark (slices + peak windows)
.venv/bin/python -m dispatcher.evaluate --model dispatcher/models/best_model.pt --workers 24

# Run full 7-day (Mon-Sun) 60-hour whole-timetable benchmark
.venv/bin/python -m dispatcher.evaluate_full_timetable --model dispatcher/models/best_model.pt --workers 24

# Render training & benchmark comparison plots
.venv/bin/python -m dispatcher.plot_results
```

## Verified Benchmark Results (`best_model.pt`, `U120`, `d_model=384`, `n_heads=8`, `n_fleet_layers=3`)

### 1. Held-Out Slices & Peak Master Windows (`dispatcher/evaluate.py`, 36 runs in `77.2s` on 24 workers)

| Policy | Mean Completion (%) | Total Collisions | Total Deadlocks | Mean Delay (s) | Mean On-Time (%) | Mean Signal Stops | Mean Wait (s) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `static` | 61.61% | 0 | 5 | 226.84 | 54.82% | 28.67 | 325,078.7 |
| `fifo` | 91.37% | 0 | 1 | 434.86 | 42.24% | 57.67 | 73,971.0 |
| `priority_greedy` | 95.05% | 0 | 0 | 437.64 | 40.84% | 67.17 | 46,047.3 |
| **`smart_lookahead`** | **95.20%** | **0** | **0** | **417.73** | 39.55% | **42.83** | 46,362.0 |
| `ai_entity_ppo` | 95.13% | 0 | 0 | 430.99 | 38.95% | 48.33 | **45,317.0** |
| `hybrid_ai` | 88.96% | 0 | 1 | 423.53 | **40.65%** | 52.50 | 57,369.7 |

*(Standalone `ai_entity_ppo` achieves `0/0` collisions/deadlocks across all 6 slice/peak scenarios, while `hybrid_ai` hit `1` deadlock on `alpine_east_holdout_test_s203_medium` (`17/27` vs `27/27` for `ai_entity_ppo` alone).)*

### 2. Full 7-Day (`Mon`–`Sun`) 60-Hour Whole-Timetable Benchmark (`dispatcher/evaluate_full_timetable.py`, 42 runs in `1195.6s` on 24 workers)

Covers all `1,060` services / `122` rakes on `Mon`–`Fri` (`mon` nominal, `tue` light, `wed`/`thu` medium, `fri` heavy) and all `1,032` `'Daily'` services / `116` rakes on `Sat`–`Sun` (`sat` light, `sun` medium):

| Policy | Mean Comp (%) | Revenue Comp (%) | Rakes Stabled (%) | Collisions | Total Deadlocks | Mean Delay (s) | On-Time (%) | Mean Stops |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `static` | 36.14% | 32.31% | 25.76% | 0 | 20 | 161.52 | 75.60% | 176.43 |
| `fifo` | 81.60% | 80.38% | 61.60% | 0 | 13 | 2714.62 | 55.20% | 649.57 |
| `priority_greedy` | 86.53% | 87.51% | 71.94% | 0 | 11 | 2190.13 | 59.69% | 642.29 |
| `smart_lookahead` | 89.23% | 90.06% | **74.71%** | 0 | **11** | 2000.77 | 59.05% | 551.29 |
| `ai_entity_ppo` | 87.23% | 87.82% | 71.52% | 0 | **11** | 2004.07 | **59.85%** | **508.86** |
| **`hybrid_ai`** | **89.41%** | **90.58%** | 73.10% | 0 | 12 | **1779.59** | 59.37% | 519.71 |

*(On `Wed (Medium)` and `Fri (Heavy)`, `hybrid_ai` completed `910/1060` and `933/1060` trains vs `smart_lookahead`'s `829/1060` and `876/1060` (`+81` and `+57` trains respectively), cutting 7-day mean delay by `221.2s` (`-11.1%`) vs `smart_lookahead`.)*
