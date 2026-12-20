# Autonomous Rail Dispatcher (`dispatcher/`)

Entity-Attention PPO & Hybrid AI train dispatching subsystem operating directly on the physics-based `trains/sim/` (`RailSimulator`) and topological `tracks/` network without external SUMO dependencies.

## Architecture

- **`dispatcher/sim_adapter.py`** (`DispatchableRailSimulator`, `CandidateRouteGenerator`, `SimMetrics`): Wraps `RailSimulator` with real-time section speed pacing (`set_speed_ratio`, `set_speed_cap_mps`), unspawned origin platform reassignment (`reassign_unspawned_route`), voluntary reroute/hold cooldowns (`120s` / `90s`), ghost-collision filtering for mid-tick completed trains, outage contingency recovery (`cancel_train`, `skip_closed_stop_and_bypass`, `short_turn_train`, and spare-rake substitution `_try_substitute_spare_rake`), and 4 bounded candidate routing options (`KEEP`, `ALT_PLATFORM`, `PASSING_LOOP`, `DETOUR`, plus bypass/short-turn route builders).
- **`dispatcher/features.py`** (`FeatureExtractor`): Extracts topology-agnostic, permutation-equivariant observations (`EGO_DIM=34`, `MAX_NEIGHBORS=10`, `NEIGHBOR_DIM=14`, `NUM_ROUTE_OPTIONS=4`, `OPT_DIM=13`) including outbound rake turnaround urgency, station platform saturation, hold cooldown, and per-option conflict threat/ST flags (`faster_behind_conflict`, `opposing_st_conflict`), plus safety-aware action masks (`route_mask`, `hold_mask`, `speed_mask`).
- **`dispatcher/scenarios.py`** (`ScenarioBank`, `EpisodeSpec`): Generates held-out geographic slices (`alpine_*`, `coastal_*`) with procedural disruptions (`apply_procedural_perturbations`), initial delays, and scheduled breakdowns, plus persistent-rake master timetable windows (`morning_peak`, `evening_peak`, `midday_freight`, `night_owl`, `full_24h`, and arbitrary multi-day wrapping windows via `build_multi_day_window`).
- **`dispatcher/env.py`** (`RailDispatchEnv`): Multi-train Gymnasium-compatible dispatch environment with 30s decision intervals and factored masked actions (`route_choice`, `hold`, `speed_pacing`).
- **`dispatcher/model.py`** (`EntityAttentionActorCritic`): Ego MLP + Neighbor Cross-Attention + 2-layer Fleet Coordination Self-Attention + Route-to-Neighbor Cross-Attention Candidate Scorer + Hold/Speed heads + Pooled Critic (`d_model=256`, `n_heads=8`, `n_fleet_layers=2` checkpoint, auto-selects CUDA or CPU).
- **`dispatcher/policy.py`** (`NeuralDispatcherPolicy`, `HybridAIDispatcher`): Standalone neural policy (`ai_entity_ppo`) and safety-guarded Hybrid AI dispatcher (`hybrid_ai`) combining learned outage/pacing decisions with deterministic platform, single-track, passing-loop overtake, and green-wave guardrails.
- **`dispatcher/baselines.py`**: Reference policies (`StaticBaseline`, `FIFOBaseline`, `PriorityGreedyBaseline`, `SmartLookaheadBaseline`).
- **`dispatcher/train.py`**: Multi-process (`spawn`) PPO trainer with NUMA-local CPU threading (`--main-threads`), parallel 10-episode validation, `SmartLookahead` behavioral cloning warm-start, 4-stage curriculum (up to full 122-rake Stage 3 windows), target-KL early stopping, smooth L1 critic loss, and train-ID-aligned GAE (`compute_train_id_gae`).
- **`dispatcher/evaluate.py`**, **`dispatcher/evaluate_full_timetable.py`**, & **`dispatcher/plot_results.py`**: Parallel (`spawn`) slice/peak and 7-day 60-hour whole-timetable benchmark suites and Matplotlib reporting.

## Quick Commands

```bash
# Run dispatcher unit tests
.venv/bin/python -m unittest dispatcher/tests/test_dispatcher.py -v

# Train Entity-Attention PPO on 44-core CPU (88 vCPU c3-standard-88, 22 NUMA-local main threads)
.venv/bin/python -m dispatcher.train --device cpu --num-workers 44 --main-threads 22 --max-trains 80 --rollout-steps 64 --total-updates 70 --ppo-epochs 4 --minibatch-size 128 --bc-steps 6000 --lr 2.5e-4 --ent-coef 0.015 --d-model 256 --n-heads 8 --n-fleet-layers 2 --target-kl 0.02 --eval-every 5

# Run full 6-policy x 6-scenario parallel benchmark (slices + peak windows)
.venv/bin/python -m dispatcher.evaluate --model dispatcher/models/best_model.pt --workers 36

# Run full 7-day (Mon-Sun) 60-hour whole-timetable benchmark
.venv/bin/python -m dispatcher.evaluate_full_timetable --model dispatcher/models/best_model.pt --workers 42

# Render training & benchmark comparison plots
.venv/bin/python -m dispatcher.plot_results
```

## Verified Benchmark Results (`best_model.pt`, `d_model=256`, `n_heads=8`, `n_fleet_layers=2`)

### 1. Held-Out Slices & Peak Master Windows (`dispatcher/evaluate.py`, 36 runs in `51.1s` on 36 workers)

| Policy | Mean Completion (%) | Total Collisions | Total Deadlocks | Mean Delay (s) | Mean On-Time (%) | Mean Signal Stops | Mean Wait (s) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `static` | 61.61% | 0 | 5 | 226.84 | 54.82% | 28.67 | 325,078.7 |
| `fifo` | 91.37% | 0 | 1 | 434.86 | 42.24% | 57.67 | 73,971.0 |
| `priority_greedy` | 95.05% | 0 | 0 | 437.64 | 40.84% | 67.17 | 46,047.3 |
| **`smart_lookahead`** | **95.20%** | **0** | **0** | 417.73 | 39.55% | **42.83** | 46,362.0 |
| `ai_entity_ppo` | 94.82% | 0 | 0 | **408.27** | 40.33% | 49.83 | 51,798.0 |
| `hybrid_ai` | 95.06% | 0 | 0 | 413.37 | **40.35%** | 51.50 | **44,256.7** |

### 2. Full 7-Day (`Mon`–`Sun`) 60-Hour Whole-Timetable Benchmark (`dispatcher/evaluate_full_timetable.py`, 42 runs in `566.7s` on 42 workers)

Covers all `1,060` services / `122` rakes on `Mon`–`Fri` (`mon` nominal, `tue` light, `wed`/`thu` medium, `fri` heavy) and all `1,032` `'Daily'` services / `116` rakes on `Sat`–`Sun` (`sat` light, `sun` medium):

| Policy | Mean Comp (%) | Revenue Comp (%) | Rakes Stabled (%) | Collisions | Total Deadlocks | Mean Delay (s) | On-Time (%) | Mean Stops |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `static` | 36.14% | 32.31% | 25.76% | 0 | 20 | 161.52 | 75.60% | 176.43 |
| `fifo` | 81.60% | 80.38% | 61.60% | 0 | 13 | 2714.62 | 55.20% | 649.57 |
| `priority_greedy` | 86.53% | 87.51% | 71.94% | 0 | 11 | 2190.13 | 59.69% | 642.29 |
| **`smart_lookahead`** | **89.23%** | **90.06%** | **74.71%** | **0** | **11** | 2000.77 | 59.05% | 551.29 |
| `ai_entity_ppo` | 86.60% | 87.28% | 72.12% | 0 | 11 | 2022.54 | **60.95%** | **526.57** |
| `hybrid_ai` | 88.74% | 89.83% | 73.54% | 0 | 12 | **1899.61** | 60.39% | 545.29 |

*(On `Fri (Heavy)`, `hybrid_ai` achieved `929/1060` (`87.6%` completion, `89.0%` revenue, `86/122` rakes) vs `smart_lookahead` `876/1060` (`82.6%` completion, `84.2%` revenue, `84/122` rakes).)*
