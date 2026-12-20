# Autonomous Rail Dispatcher

Welcome to the **Autonomous Rail Dispatcher** (`autonomous-rail-dispatcher`) monorepo. This repository unites microscopic track engineering, procedural network generation, commercial timetabling, rolling stock logistics, and autonomous reinforcement learning dispatching into a single coherent codebase with full version-controlled history.

---

## 1. System Architecture

The monorepo is organized into five isolated yet tightly integrated subsystems:

```
.
├── tracks/                       # Physical Track Infrastructure & Custom-Physics Graph Engine
│   ├── network_data/             # Canonical rail graph JSONs, UI geometry cache & regional slices
│   │   ├── rail_network.json     # Canonical custom-physics rail graph (nodes, edges, switches, signals, blocks)
│   │   ├── network_geometry.json # Lightweight UI & viewer geometry/metadata cache
│   │   └── slices/               # Zero-shot train/val/test regional subgraph JSONs
│   ├── scripts/                  # Rail engine compiler, validator, tests & preview tools
│   │   ├── rail_engine/          # Modular physics/graph engine (standards, terrain, geometry, national_map, micro_builder, slicing, perturbations)
│   │   ├── build_network.py      # Compiles, validates & exports rail_network.json, network_geometry.json & slices
│   │   ├── validate_network.py   # Graph, civil-grade, 3D crossing, reachability, slice & perturbation validator
│   │   ├── plot_network.py       # High-resolution 2D national network preview + Capital/Alpine zoom insets
│   │   ├── test_tracks.py        # Automated unittest suite
│   │   └── current_network_preview.png # Rendered national network preview (generated on demand by plot_network.py)
│   ├── network_viewer.html       # Batched HTML5 Canvas track viewer (class, electrification & structure overlays)
│   ├── README.md                 # Detailed tracks subsystem documentation
│   └── requirements.txt          # Tracks plotting dependencies (matplotlib, numpy)
│
├── trains/                       # Fleet Management, Multi-Day Timetable & 1D Physics / Interlocking Engine
│   ├── data/                     # Authoritative v2 railway data specifications
│   │   ├── rolling_stock_types.json # 12 physical train consist definitions
│   │   ├── timetable.json           # 1,060 scheduled services (571 revenue + ECS + pocket shunts) covering all 149/149 stations
│   │   ├── rakes_roster.json        # 122 physical rakes with dedicated stabling sidings and closed depot cycles
│   │   └── trains.db                # Normalized SQLite relational database
│   ├── sim/                      # Pure-Python 1D physics, routing & interlocking engine
│   │   ├── physics.py               # Power/tractive-effort acceleration, Davis drag, grade gravity, braking
│   │   ├── network_graph.py         # Consist-aware RailGraph & multi-stop Dijkstra router
│   │   ├── interlocking.py          # Atomic reservation of blocks, shared resource_ids & conflict groups
│   │   └── simulator.py             # Multi-day RailSimulator with hold/delay/breakdown/reroute hooks
│   ├── scripts/                  # Timetable compiler, DB exporter, simulator validator & tests
│   │   ├── generate_master_timetable.py # Taktfahrplan + multi-day NightJet + slice episode generator
│   │   ├── export_to_db.py              # Synchronizes JSON datasets into SQLite (trains.db)
│   │   ├── validate_timetable.py        # Static graph/DB/rake audit + 60-hour RailSimulator check
│   │   └── test_trains.py               # Automated unittest suite
│   ├── README.md                 # Detailed trains subsystem documentation
│   └── requirements.txt          # Pure Python 3.10+ stdlib (no external binaries required)
│
├── dispatcher/                   # Autonomous AI Train Dispatching (Entity-Attention PPO & Baselines)
│   ├── sim_adapter.py            # DispatchableRailSimulator, CandidateRouteGenerator, SimMetrics
│   ├── features.py               # Permutation-equivariant state extractor & safety action masks
│   ├── model.py                  # EntityAttentionActorCritic (d_model=256, n_heads=8, 2 fleet layers)
│   ├── policy.py                 # NeuralDispatcherPolicy (ai_entity_ppo) & HybridAIDispatcher (hybrid_ai)
│   ├── baselines.py              # StaticBaseline, FIFOBaseline, PriorityGreedyBaseline, SmartLookaheadBaseline
│   ├── scenarios.py              # Regional slice & full 7-day national timetable scenario generator
│   ├── env.py                    # Multi-train Gymnasium dispatch environment
│   ├── train.py                  # Multi-process PPO + BC warm-start curriculum trainer
│   ├── evaluate.py               # Held-out slice & peak window parallel benchmark runner
│   ├── evaluate_full_timetable.py # 7-day (Mon-Sun) 60-hour whole-timetable benchmark runner
│   ├── plot_results.py           # Training & benchmark Matplotlib plot generator
│   ├── tests/test_dispatcher.py  # Automated dispatcher unit tests
│   ├── models/best_model.pt      # Trained Entity-Attention PPO checkpoint
│   ├── logs/                     # training_metrics.jsonl & evaluations/*.json / *.png
│   └── README.md                 # Detailed Dispatcher AI subsystem documentation
│
├── backend/                      # FastAPI & WebSocket Simulation Server (Pure-Python RailSimulator)
│   ├── main.py                   # Master FastAPI app, GZip, CORS, SPA serving & lifespan
│   ├── run_server.py             # CLI entrypoint (--host, --port, --day, --model, --speed)
│   ├── config.py                 # Central paths, simulation constants & 6-policy registry
│   ├── test_backend.py           # Pytest suite (API, DB, Model B sessions, disruptions, WebSocket)
│   ├── core/                     # SessionManager, SimulationManager, DispatcherBridge, NetworkRepository, Database, TelemetryStreamer
│   ├── routers/                  # simulation, network, timetable, disruption, overrides, analytics, websocket
│   ├── schemas/                  # Pydantic REST & WebSocket telemetry schemas
│   └── requirements.txt          # Backend API dependencies
│
├── frontend/                     # React 19 + Vite 8 Full-Stack Web Application
│   ├── src/
│   │   ├── pages/                # HomePage (/), SimulationPage (/simulation), QueryPage (/query), AboutPage (/about)
│   │   ├── components/           # Navbar, Footer, ErrorBoundary, ScrollToTop & sim/ (RailMapCanvas, DisruptionBuilder, StationFocusCard, TrackDisruptionPanel, TrainInspectorPanel)
│   │   ├── api.js                # Model B ephemeral session ID, fetch & WebSocket helpers
│   │   ├── App.jsx               # Client-side router
│   │   └── index.css             # Dark cyber-railway design tokens
│   ├── .oxlintrc.json            # Frontend linter rules
│   ├── package.json              # React 19, React Router 7, Lucide-React, Vite 8
│   └── vite.config.js            # Port 5173 dev server with /api & /ws reverse-proxy to :8000
│
├── Dockerfile                    # Multi-stage Node 22 + Python 3.12 full-stack container build
├── deploy_cloud_run.sh           # Single-container Google Cloud Run deployment script
├── .dockerignore                 # Container build context exclusions
├── .gcloudignore                 # Cloud Build upload exclusions
├── LICENSE                       # MIT License
├── README.md                     # Monorepo architecture & quick-start guide
├── requirements.txt              # Unified monorepo Python dependencies
└── .gitignore                    # Root-level ignore rules
```

---

## 2. Subsystems Overview

### A. Tracks Infrastructure Subsystem (`tracks/`)
- **Curated 5-Region Custom-Physics Network:** Builds a deterministic 149-station, 106-corridor, 29-flying-wye national railway graph across a 5-tier hierarchy (14 megacities, 27 regional cities, 52 towns, 49 commuter/S-Bahn halts, 7 freight yards) spanning `capital_metro`, `west_industrial`, `north_maritime`, `alpine_highlands`, and `south_east_delta` — with continuous 4-track quad mainlines, a 16-station orbital Ringbahn with 4 *Kreuz* interchanges, S-Bahn *Stammstrecken*, a Freight Outer Bypass (*Güteraußenring* / GAR), single-track mountain passing loops (*Ausweichstellen*), zero-shot regional slicing (`slices/`), and procedural episode perturbations.
- **Physical Engineering Realism:** Models Straight+Circular-Arc and $C^2$ quintic clothoid turnouts, 300 km/h ETCS Level 2 high-speed corridors, grade-separated central hub levels (`Capital_Central_EW` at $z=12\text{ m}$ and `Capital_Central_NS` at $z=24\text{ m}$), 15kV AC / 25kV AC / dual-voltage border catenary (`East_Lakes_Capital`) / unelectrified diesel spurs, universal paired crossovers, graduated signal blocks (`KS_4ASPECT`, `HL_3ASPECT`, `ETCS_L2`, `SHUNT`), and 17 True *Kopfbahnhöfe* terminals with 124 physical buffer stop nodes.
- **Scale & Interlocking:** Outputs **10,409 nodes**, **23,654 directed edges** (`2,890` switches, `8,743` signals, `21,742` block sections, and `28,453` legal transitions) in `tracks/network_data/rail_network.json`, alongside `network_geometry.json` and preset zero-shot split files under `tracks/network_data/slices/`.
- *For detailed track documentation, see [tracks/README.md](tracks/README.md).*

### B. Fleet, Multi-Day Timetabling & Physics Engine (`trains/`)
- **Rolling Stock Fleet:** 12 physically parameterized consist definitions (`high_speed_emu_300`, `high_speed_intl_25kv`, `high_speed_emu_single`, `nightjet_sleeper`, `regional_emu_120`, `sbahn_emu_100`, `regional_dmu_120`, `electric_trunk_freight`, `heavy_freight_cargo`, `intermodal_container_freight`, `gar_heavy_ore_freight`, `local_pickup_freight`).
- **Master Timetable (*Taktfahrplan* + Multi-Day):** 1,060 scheduled services (571 revenue + 240 ECS pullouts/returns + 249 pocket/platform shunts) serving all **149/149 stations** across 5 regions, including NightJet cross-midnight sleeper cycles (`NJ101`/`NJ201`), nocturnal Owl S-Bahn, Ringbahn CW/CCW (`S41`/`S42`), 25 kV border expresses, and GAR/industrial freight.
- **Chronological Physical Rakes:** 122 physical trainsets tracked end-to-end across closed depot/yard stabling cycles (`stabling_edge_id`) with verified non-overlapping turnarounds, edge-level route continuity, and 1–3 day rotation cycles.
- **Pure-Python 1D Physics & Interlocking (`trains/sim/`):** Headless 60-hour persistent-rake `RailSimulator` verification completes **1,060/1060 runs** with **0 collisions** and **0 deadlocks**.
- *For detailed trains documentation, see [trains/README.md](trains/README.md).*

### C. Autonomous Dispatcher AI Subsystem (`dispatcher/`)
- **Entity-Attention PPO (`EntityAttentionActorCritic`):** Permutation-equivariant actor-critic (`d_model=256`, `n_heads=8`, `n_fleet_layers=2`, Route-to-Neighbor cross-attention) operating directly on `DispatchableRailSimulator` (`EGO_DIM=34`, `MAX_NEIGHBORS=10`, `NEIGHBOR_DIM=14`, `NUM_ROUTE_OPTIONS=4`, `OPT_DIM=13`) with factored masked actions (`route_choice`, `hold`, `speed_pacing`).
- **Six Dispatching Policies:**
  - `hybrid_ai` — Entity-Attention PPO paired with deterministic interlocking guardrails (mandatory outage detours, occupied platform swaps, passing-loop yield checks, single-track meet holds, and green-wave pacing).
  - `ai_entity_ppo` — Standalone neural Entity-Attention PPO policy (`dispatcher/models/best_model.pt`).
  - `smart_lookahead` — Domain-engineered multi-horizon lookahead heuristic.
  - `priority_greedy` — Priority-based single-track holding and platform conflict avoidance.
  - `fifo` — Mandatory outage recovery with FIFO interlocking.
  - `static` — Pure physics & signal interlocking baseline.
- **Verified Benchmarks:** Evaluated across 36 held-out slice/peak runs (`dispatcher/evaluate.py`) and 42 full-week 60-hour timetable runs (`dispatcher/evaluate_full_timetable.py`, `Mon`–`Sun`), with **0 collisions** across all policies.
- *For detailed AI dispatcher documentation, see [dispatcher/README.md](dispatcher/README.md).*

### D. FastAPI & WebSocket Simulation Server (`backend/`)
- **Pure-Python Full-Network Runtime (`sim_manager.py`):** Runs `DispatchableRailSimulator` over the entire 149-station / 23,654-edge network across multi-day schedule windows (`mon`–`sun`, wrapping supported), variable playback speed (`0.5x`–`100x`), pure-timetable nominal starts, realistic outage contingencies (reschedule, bypass skip-stop, short-turn, spare rake substitution, cancel), and zero external SUMO dependencies.
- **Model B Multi-User Session Sandboxing (`session_manager.py`):** Each client gets an isolated `SimulationManager` (with shallow-cloned per-session edge states) and dedicated `TelemetryStreamer`, automatic idle session reaping, and **3.0s debounced auto-pause** when all WebSocket viewers disconnect.
- **Hot-Swappable Policies, Outage Builder & One-Time Logs:** Switch across all 6 policies mid-simulation via `/api/sim/model`; inject station/platform outages (`/api/disruption/station`), corridor closures/TSRs (`/api/disruption/corridor`), or edge-level track disruptions (`/api/disruption/track`); override individual trains (`/api/override/train`); and export a one-time post-run CSV/JSON operations report (`/api/sim/logs/export`).
- **High-Frequency Telemetry & SQLite Queries:** GZip-compressed `/api/network` geometry, 4 Hz `/ws/telemetry?sessionId=...` frames with interpolated 2D train poses, read-only SQLite queries (`/api/timetable/*`), and v2 benchmark analytics (`/api/analytics/*`).

### E. Modern Web UI & Simulation Dashboard (`frontend/`)
- **React 19 + Vite 8 Full-Stack Application:** Features 4 core views:
  - **Overview (`/`):** Project blueprint, v2 scale KPIs (149 stations, 23,654 directed edges, 1,060 services, 122 rakes), subsystem cards, and quick launchers.
  - **Simulation Studio (`/simulation`):** Full-network 60 FPS Canvas 2D renderer (`RailMapCanvas`) displaying all 149 stations and track segments with smooth pan/zoom, region/level filters, color modes (`Class`, `Electrification`, `Structure`), live train markers, high-level `DisruptionBuilder` (station/platform & corridor closures/TSRs), inline `StationFocusCard` outage/reopen controls, clickable train interventions (`TrainInspectorPanel`), 6-policy hot-swapper, explicit multi-day 24h window selector, decluttered 5-event `AI Log` feed, and end-of-window completion modal with one-time CSV/JSON log export.
  - **Fleet & Timetables (`/query`):** Searchable, sortable, paginated explorer for all 1,060 scheduled services (with stop-by-stop timeline modal), 149 station boards, 122 physical rakes, and 12 rolling stock consist specs.
  - **Architecture & Metrics (`/about`):** System blueprint and interactive visualizations backed directly by `benchmark_report.json`, `full_timetable_report.json`, and `training_metrics.jsonl`.

### F. Operational Foundations & Track Design Inspirations
While the railway network graph is entirely synthetic and fictional, its scheduling philosophy and physical track engineering are directly inspired by proven gold-standard international railway practices:
- **Periodic Integrated Timetable (*Taktfahrplan* Inspiration):** The master schedule operates on symmetrical, repeating clockface departure cadences (e.g., :00, :15, :30, :45) inspired by the Swiss *Taktfahrplan* network paradigm. This maximizes passenger interchange synchronization while creating predictable harmonic headway spacing.
- **Scissors Crossovers (Double X-Crossings):** Station throats and inter-corridor junctions incorporate prototypical double scissors crossovers (paired universal X-crossings), permitting simultaneous parallel routing and dynamic opposite-track diversions during track maintenance or platform congestion.
- **Dynamic Passing Loops & Overtake Sidings:** High-speed corridors feature grade-separated passing loops and alpine sidings where autonomous AI dispatchers hold slower heavy-freight consists to let express passenger trains overtake without speed degradation.
- **Diamond Crossings & Ladder Turnouts:** Multi-track junction throat networks model physical turnout geometry and speed restrictions (diverging routes restricted to 40–80 km/h; mainline through-tracks up to 300 km/h).

---

## 3. Quick-Start Guide

### Prerequisites
- **Python 3.10+** (`3.12` in Docker — pure-Python simulation engine, PyTorch dispatcher, and FastAPI backend, no SUMO required).
- **Node.js (v20+ / v22 in Docker) & npm** (for the React 19 + Vite 8 frontend).

### Installation
```bash
git clone https://github.com/venkatasriramt-spec/autonomous-rail-dispatcher.git
cd autonomous-rail-dispatcher
python -m pip install -r requirements.txt
cd frontend && npm install && cd ..
```

---

## 4. Operational Workflow & Execution Pipeline

#### Step 1: Compile, Validate & Slice Physical Tracks (Optional — pre-generated in `tracks/network_data/`)
```bash
python tracks/scripts/build_network.py --export-slices
python tracks/scripts/validate_network.py
python -m unittest tracks/scripts/test_tracks.py -v
```

#### Step 2: Generate Timetable, Sync SQLite & Validate 60-Hour Physics (Optional — pre-generated in `trains/data/`)
```bash
python trains/scripts/generate_master_timetable.py
python trains/scripts/export_to_db.py
python trains/scripts/validate_timetable.py
python -m unittest trains/scripts/test_trains.py -v
```

#### Step 3: Train & Evaluate Autonomous Dispatcher AI
```bash
python -m unittest dispatcher/tests/test_dispatcher.py -v
python -m dispatcher.evaluate --model dispatcher/models/best_model.pt --workers 10
python -m dispatcher.evaluate_full_timetable --model dispatcher/models/best_model.pt --workers 10
```

#### Step 4: Launch Full-Stack Web Simulation Platform
```bash
# Terminal 1: Start FastAPI & WebSocket Server (Port 8000)
python backend/run_server.py --port 8000 --host 127.0.0.1

# Terminal 2: Start React 19 + Vite Frontend (Port 5173)
cd frontend && npm run dev
```
*Open [http://127.0.0.1:5173](http://127.0.0.1:5173) in your browser to interact with the real-time simulation, custom track disruptions, timetable explorer, and analytics.*

```bash
# Run backend API & WebSocket tests
pytest backend/test_backend.py -v

# Optional: Build and deploy full-stack container (React UI + FastAPI backend) to Google Cloud Run
bash ./deploy_cloud_run.sh
```

---

## 5. Subsystem Documentation Links

- **Track Network Architecture & Topology:** [tracks/README.md](tracks/README.md)
- **Train Scheduling, Rolling Stock & SQL Database:** [trains/README.md](trains/README.md)
- **Autonomous Dispatcher AI & RL System:** [dispatcher/README.md](dispatcher/README.md)

---

## 6. Author & License

* **Project:** Autonomous Rail Dispatcher
* **Author / Contributor:**
  * **Venkata Sriram Topalli** ([@venkatasriramt-spec](https://github.com/venkatasriramt-spec))
* **License:** [MIT License](LICENSE)

