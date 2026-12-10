# Autonomous Rail Dispatcher (`dispatcher/`)

Entity-Attention PPO & Hybrid AI train dispatching subsystem operating directly on the physics-based `trains/sim/` (`RailSimulator`) and topological `tracks/` network without external SUMO dependencies.

## Architecture

- **`dispatcher/sim_adapter.py`** (`DispatchableRailSimulator`, `CandidateRouteGenerator`, `SimMetrics`): Wraps `RailSimulator` with real-time section speed pacing (`set_speed_ratio`, `set_speed_cap_mps`), unspawned origin platform reassignment (`reassign_unspawned_route`), voluntary reroute/hold cooldowns (`120s` / `90s`), ghost-collision filtering for mid-tick completed trains, and 4 bounded candidate routing options (`KEEP`, `ALT_PLATFORM`, `PASSING_LOOP`, `DETOUR`).
- **`dispatcher/features.py`** (`FeatureExtractor`): Extracts topology-agnostic, permutation-equivariant observations (`EGO_DIM=30`, `MAX_NEIGHBORS=10`, `NEIGHBOR_DIM=14`, `NUM_ROUTE_OPTIONS=4`, `OPT_DIM=10`), conflict flags (`faster_behind_conflict`, `opposing_st_conflict`), and safety-aware action masks (`route_mask`, `hold_mask`, `speed_mask`).
- **`dispatcher/scenarios.py`** (`ScenarioBank`, `EpisodeSpec`): Generates held-out geographic slices (`alpine_*`, `coastal_*`) with procedural disruptions (`apply_procedural_perturbations`), initial delays, and scheduled breakdowns, plus persistent-rake master timetable windows (`morning_peak`, `evening_peak`, `midday_freight`, `night_owl`, `full_24h`).
- **`dispatcher/env.py`** (`RailDispatchEnv`): Multi-train Gymnasium-compatible dispatch environment with 30s decision intervals and factored masked actions (`route_choice`, `hold`, `speed_pacing`).
- **`dispatcher/model.py`** (`EntityAttentionActorCritic`): Ego MLP + Neighbor Cross-Attention + Fleet Self-Attention + Candidate Route Scorer + Hold/Speed heads + Pooled Critic (~1.1 MB checkpoint, auto-selects CUDA or CPU).
- **`dispatcher/policy.py`** (`NeuralDispatcherPolicy`, `HybridAIDispatcher`): Standalone neural policy (`ai_entity_ppo`) and safety-guarded Hybrid AI dispatcher (`hybrid_ai`) combining learned outage/pacing decisions with deterministic platform, single-track, passing-loop overtake, and green-wave guardrails.
- **`dispatcher/baselines.py`**: Reference policies (`StaticBaseline`, `FIFOBaseline`, `PriorityGreedyBaseline`, `SmartLookaheadBaseline`).
- **`dispatcher/train.py`**: Multi-process (`spawn`) PPO trainer with slot-balanced behavioral cloning warm-start, 3-stage curriculum, and train-ID-aligned GAE (`compute_train_id_gae`).
- **`dispatcher/evaluate.py`** & **`dispatcher/plot_results.py`**: Parallel (`spawn`, `--workers 16`) 6-policy × 6-scenario benchmark suite and Matplotlib reporting.

## Quick Commands

```bash
# Run dispatcher unit tests
.venv/bin/python -m unittest dispatcher/tests/test_dispatcher.py -v

# Train Entity-Attention PPO (CPU multi-worker spawn; CUDA auto-used if available)
.venv/bin/python -m dispatcher.train --updates 24 --workers 12 --bc-steps 3000

# Run full 6-policy x 6-scenario parallel benchmark
.venv/bin/python -m dispatcher.evaluate --model dispatcher/models/best_model.pt --workers 16

# Render training & benchmark comparison plots
.venv/bin/python -m dispatcher.plot_results
```

## Verified Benchmark Results (`best_model.pt`)

Evaluated across 4 held-out disrupted network slices (`s201`–`s204`) and 2 persistent-rake master timetable peaks (`morning_peak` 227 trains, `evening_peak` 214 trains) using `.venv/bin/python -m dispatcher.evaluate --model dispatcher/models/best_model.pt --workers 16` (`108.9s` wall clock on 16 CPU workers):

| Policy | Mean Completion (%) | Total Collisions | Total Deadlocks | Mean Delay (s) | Mean Signal Stops | Mean Wait (s) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `static` | 60.42% | 0 | 5 | 224.20 | 28.50 | 329,429.7 |
| `fifo` | 83.05% | 0 | 3 | 404.20 | 55.50 | 103,453.7 |
| `priority_greedy` | 85.72% | 0 | 2 | 403.71 | 73.00 | 85,429.0 |
| `smart_lookahead` | 86.73% | 0 | 2 | 400.29 | 47.83 | 81,888.3 |
| `ai_entity_ppo` | 82.98% | 0 | 3 | 404.73 | 53.83 | 105,049.0 |
| **`hybrid_ai`** | **86.88%** | **0** | **2** | **393.08** | **43.50** | **83,481.3** |

Selected per-scenario highlights:
- `alpine_zero_shot_test_s201_medium` (24 trains): `hybrid_ai` achieved **24/24 (100.0%)**, 0 deadlocks, `424.0s` total wait (vs `static` 17/24, 1 deadlock, `71,268.0s` wait).
- `master_morning_peak_s42_medium` (227 trains): `hybrid_ai` achieved **200/227 (88.1%)**, 0 deadlocks, `124` signal stops (vs `static` 58/227, 1 deadlock).
- `master_evening_peak_s43_medium` (214 trains): `hybrid_ai` achieved **165/214 (77.1%)**, 0 deadlocks, `83` signal stops, `444.3s` mean delay (vs `fifo` 145/214, `682.5s` delay; `static` 60/214, 1 deadlock).
