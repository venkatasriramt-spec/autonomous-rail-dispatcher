# Autonomous Rail Dispatcher (`dispatcher/`)

Entity-Attention PPO & Hybrid AI train dispatching subsystem operating directly on the physics-based `trains/sim/` (`RailSimulator`) and topological `tracks/` network without external SUMO dependencies.

## Architecture

- **`dispatcher/sim_adapter.py`** (`DispatchableRailSimulator`, `CandidateRouteGenerator`, `SimMetrics`): Wraps `RailSimulator` with real-time section speed pacing (`set_speed_ratio`, `set_speed_cap_mps`), unspawned origin platform reassignment (`reassign_unspawned_route`), voluntary reroute/hold cooldowns (`120s` / `90s`), ghost-collision filtering for mid-tick completed trains, outage contingency recovery (`cancel_train`, `skip_closed_stop_and_bypass`, `short_turn_train`, and spare-rake substitution `_try_substitute_spare_rake`), and 4 bounded candidate routing options (`KEEP`, `ALT_PLATFORM`, `PASSING_LOOP`, `DETOUR`, plus bypass/short-turn route builders).
- **`dispatcher/features.py`** (`FeatureExtractor`): Extracts topology-agnostic, permutation-equivariant observations (`EGO_DIM=30`, `MAX_NEIGHBORS=10`, `NEIGHBOR_DIM=14`, `NUM_ROUTE_OPTIONS=4`, `OPT_DIM=10`), conflict flags (`faster_behind_conflict`, `opposing_st_conflict`), and safety-aware action masks (`route_mask`, `hold_mask`, `speed_mask`).
- **`dispatcher/scenarios.py`** (`ScenarioBank`, `EpisodeSpec`): Generates held-out geographic slices (`alpine_*`, `coastal_*`) with procedural disruptions (`apply_procedural_perturbations`), initial delays, and scheduled breakdowns, plus persistent-rake master timetable windows (`morning_peak`, `evening_peak`, `midday_freight`, `night_owl`, `full_24h`, and arbitrary multi-day wrapping windows via `build_multi_day_window`).
- **`dispatcher/env.py`** (`RailDispatchEnv`): Multi-train Gymnasium-compatible dispatch environment with 30s decision intervals and factored masked actions (`route_choice`, `hold`, `speed_pacing`).
- **`dispatcher/model.py`** (`EntityAttentionActorCritic`): Ego MLP + Neighbor Cross-Attention + Fleet Self-Attention + Candidate Route Scorer + Hold/Speed heads + Pooled Critic (`d_model=256`, `n_heads=8` checkpoint, auto-selects CUDA or CPU).
- **`dispatcher/policy.py`** (`NeuralDispatcherPolicy`, `HybridAIDispatcher`): Standalone neural policy (`ai_entity_ppo`) and safety-guarded Hybrid AI dispatcher (`hybrid_ai`) combining learned outage/pacing decisions with deterministic platform, single-track, passing-loop overtake, and green-wave guardrails.
- **`dispatcher/baselines.py`**: Reference policies (`StaticBaseline`, `FIFOBaseline`, `PriorityGreedyBaseline`, `SmartLookaheadBaseline`).
- **`dispatcher/train.py`**: Multi-process (`spawn`) PPO trainer with inverse-frequency balanced behavioral cloning warm-start, 3-stage curriculum, target-KL early stopping, and train-ID-aligned GAE (`compute_train_id_gae`).
- **`dispatcher/evaluate.py`**, **`dispatcher/evaluate_full_timetable.py`**, & **`dispatcher/plot_results.py`**: Parallel (`spawn`) slice/peak and 7-day 60-hour whole-timetable benchmark suites and Matplotlib reporting.

## Quick Commands

```bash
# Run dispatcher unit tests
.venv/bin/python -m unittest dispatcher/tests/test_dispatcher.py -v

# Train Entity-Attention PPO (auto-selects CUDA V100 + CPU rollout workers)
.venv/bin/python -m dispatcher.train --device cuda --num-workers 10 --max-trains 48 --rollout-steps 160 --total-updates 40 --ppo-epochs 6 --minibatch-size 128 --bc-steps 4000 --lr 2.5e-4 --ent-coef 0.015 --d-model 256 --n-heads 8 --target-kl 0.02

# Run full 6-policy x 6-scenario parallel benchmark (slices + peak windows)
.venv/bin/python -m dispatcher.evaluate --model dispatcher/models/best_model.pt --workers 10

# Run full 7-day (Mon-Sun) 60-hour whole-timetable benchmark
.venv/bin/python -m dispatcher.evaluate_full_timetable --model dispatcher/models/best_model.pt --workers 10

# Render training & benchmark comparison plots
.venv/bin/python -m dispatcher.plot_results
```

## Verified Benchmark Results (`best_model.pt`, `d_model=256`, `n_heads=8`)

### 1. Held-Out Slices & Peak Master Windows (`dispatcher/evaluate.py`, 36 runs on 10 workers)

| Policy | Mean Completion (%) | Total Collisions | Total Deadlocks | Mean Delay (s) | Mean On-Time (%) | Mean Signal Stops | Mean Wait (s) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `static` | 60.42% | 0 | 5 | 224.20 | 57.28% | 28.50 | 329,429.7 |
| `fifo` | 83.05% | 0 | 3 | 404.20 | 47.09% | 55.50 | 103,453.7 |
| `priority_greedy` | 84.95% | 0 | 3 | 405.01 | 47.20% | 77.33 | 76,409.3 |
| **`smart_lookahead`** | **86.73%** | **0** | **2** | 398.12 | 45.56% | 47.33 | 81,129.7 |
| `ai_entity_ppo` | 86.65% | 0 | 2 | 380.02 | 46.80% | **39.17** | 79,981.0 |
| `hybrid_ai` | 85.27% | 0 | 3 | **379.54** | **47.06%** | **39.17** | 83,526.7 |

*(On `master_morning_peak_s42_medium`, standalone `ai_entity_ppo` achieved `204/227` (`89.9%`), ahead of `priority_greedy` (`200/227`) and `smart_lookahead` (`199/227`).)*

### 2. Full 7-Day (`Mon`–`Sun`) 60-Hour Whole-Timetable Benchmark (`dispatcher/evaluate_full_timetable.py`, 42 runs in `3199.0s` on 10 workers)

Covers all `1,060` services / `122` rakes on `Mon`–`Fri` (`mon` nominal, `tue` light, `wed`/`thu` medium, `fri` heavy) and all `1,032` `'Daily'` services / `116` rakes on `Sat`–`Sun` (`sat` light, `sun` medium):

| Policy | Mean Comp (%) | Revenue Comp (%) | Rakes Stabled (%) | Collisions | Total Deadlocks | Mean Delay (s) | On-Time (%) | Mean Stops |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `static` | 36.14% | 32.31% | 25.76% | 0 | 20 | 161.69 | 75.60% | 177.29 |
| `fifo` | 70.00% | 68.46% | 51.89% | 0 | 12 | 2056.09 | 60.82% | 446.29 |
| `priority_greedy` | 74.42% | 74.52% | 56.62% | 0 | 12 | 1840.91 | 63.16% | 472.14 |
| **`smart_lookahead`** | **75.80%** | **76.05%** | **58.74%** | **0** | **12** | 1729.45 | 62.84% | 377.29 |
| `ai_entity_ppo` | 71.87% | 71.86% | 52.53% | 0 | 12 | 1618.86 | **64.68%** | 370.14 |
| `hybrid_ai` | 74.92% | 75.20% | 57.22% | 0 | 12 | **1596.86** | 63.15% | **362.29** |
