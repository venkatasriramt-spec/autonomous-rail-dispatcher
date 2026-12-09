# `trains/` — Fleet Specs, Multi-Day Timetable & 1D Physics / Interlocking Engine

Pure-Python (3.10+ stdlib) railway fleet definitions, algorithmic *Taktfahrplan* + cross-midnight multi-day timetable generator, normalized SQLite persistence, and 1D longitudinal physics + block-interlocking simulator built directly on `tracks/network_data/rail_network.json` and `tracks/network_data/slices/*.json`.

---

## Directory Layout

```text
trains/
├── .gitignore
├── README.md
├── requirements.txt                  # Pure Python 3.10+ stdlib (no external SUMO/TraCI dependencies)
├── data/
│   ├── rolling_stock_types.json      # 12 physically parameterized consists + prep/clear/reversal/shunt/servicing specs
│   ├── timetable.json                # Generated 1,060-service schedule (571 revenue + ECS pullouts/returns + pocket shunts)
│   ├── rakes_roster.json             # 122 physical trainsets with dedicated stabling_edge_id & closed depot cycles
│   └── trains.db                     # Normalized SQLite export of fleet, rakes, services, days, and stops
├── sim/
│   ├── __init__.py
│   ├── physics.py                    # 1D traction/Davis drag/grade gravity/neutral-section coasting & braking
│   ├── network_graph.py              # Consist-aware RailGraph (voltage, weight, gauge, platform length, Dijkstra)
│   ├── interlocking.py               # Atomic reservation of blocks, shared bidirectional resource_ids, conflict groups
│   └── simulator.py                  # Multi-day RailSimulator with dispatcher hooks (hold, delay, breakdown, reroute)
└── scripts/
    ├── generate_master_timetable.py  # Algorithmic 24h + multi-day NightJet / Owl S-Bahn / Freight + slice episode generator
    ├── export_to_db.py               # Exports rolling stock, rakes, and timetable into trains/data/trains.db
    ├── validate_timetable.py         # Static graph/DB/rake audit + headless 60-hour RailSimulator verification
    └── test_trains.py                # Unit and integration tests (unittest)
```

---

## Key Capabilities

1. **Consist-Aware Routing (`sim/network_graph.py`)**
   - Filters every edge by `routable`, `active`, `track_gauge_mm`, `capacity_tons >= gross_weight_tons`, `supported_voltages` (`15kV_AC`, `25kV_AC`, `dual_15_25kV`, `none`), and `platform_length_m >= total_length_m`.
   - Allows freight consists to originate, stage, and terminate on `yard_edge_ids`.

2. **1D Longitudinal Physics & Block Interlocking (`sim/physics.py`, `sim/interlocking.py`, `sim/simulator.py`)**
   - Power- and tractive-effort-limited acceleration, Davis resistance ($A + Bv + Cv^2$), grade gravity, and neutral-section pantograph coasting (with low-speed recovery creep `< 3 m/s`).
   - Safe braking-distance lookahead reserves blocks, shared bidirectional single-track `resource_id`s, opposing single-track corridor token sections, atomic station throats, and per-switch `conflict_group`s, releasing blocks only after the train's tail clears them.
   - Full physical rake lifecycle (`chain_rakes=True`): initial overnight stabling (`stabled`), `ecs_pullout`, pre-departure prep, revenue runs, intermediate `cab_reversal_sec` cab-swaps, layover `shunt_to_pocket` / `shunt_to_platform` movements, `ecs_return`, post-arrival servicing, and propagated cascade delays across chained legs.
   - Multi-day time handling (`departure_day_offset`, `arrival_day_offset`) and live dispatcher interventions (`hold_train`, `inject_delay`, `trigger_breakdown`, `reroute_train`).

3. **24h *Taktfahrplan*, Overnight Passenger & Multi-Day Runs (`scripts/generate_master_timetable.py`)**
   - Generates a national clockface timetable across all **149/149 stations** in 5 regions (**1,060 services** = 571 revenue + 240 `ecs_pullout`/`ecs_return` + 249 `shunt_to_pocket`/`shunt_to_platform`, across **122 physical rakes**: High-Speed ICE, 25 kV Border Express, Regional RE/RB/DMU, Capital + Regional S-Bahn, Ringbahn CW/CCW `S41`/`S42`, Heavy & Feeder Freight).
   - Includes **cross-midnight multi-day** runs (`arrival_day_offset = 1`, `cycle_days = 2` rakes) and **nocturnal passenger services** (`NJ101`/`NJ201` `NightExpress` sleepers and `S_OWL` night S-Bahn alongside daytime/nocturnal freight).
   - Provides `generate_episode_timetable(...)` to spawn conflict-rich episodes directly on held-out `tracks/network_data/slices/*.json` graphs.

---

## Usage

Run all commands from the repository root (`autonomous-rail-dispatcher/`):

```powershell
# 1. Generate master timetable & physical rakes roster
python trains\scripts\generate_master_timetable.py

# 2. Export normalized SQLite database (trains/data/trains.db)
python trains\scripts\export_to_db.py

# 3. Validate static graph/DB/rake consistency + 60-hour physics simulation
python trains\scripts\validate_timetable.py

# 4. Run unit and integration test suite
python -m unittest trains\scripts\test_trains.py -v
```
