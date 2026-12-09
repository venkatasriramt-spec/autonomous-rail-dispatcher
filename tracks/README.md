# Custom Physics & Infrastructure Railway World (`tracks/`)

This module compiles, validates, slices, and perturbs the physical **railway infrastructure graph** for the Autonomous Rail Dispatcher. Built directly for custom railway physics and graph-based AI dispatching (replacing the legacy SUMO road-network wrapper), it enforces genuine railway civil engineering, right-hand operations, interlocking topology, and zero-shot regional generalization.

## Architecture Overview

```text
tracks/
├── scripts/
│   ├── rail_engine/
│   │   ├── __init__.py       # Package exports
│   │   ├── standards.py      # TrackProfile specs, turnout geometries, cant/curve physics, region presets
│   │   ├── terrain.py        # Analytic 3D terrain heightfield, Alpine massif, rivers & coastlines
│   │   ├── geometry.py       # Straight+arc alignment, C2 quintic turnouts, grade-constrained Z(s)
│   │   ├── national_map.py   # Curated 5-region dense national macro-plan + invariant audit
│   │   ├── micro_builder.py  # Algorithmic throat ladders, flying wyes, 4-track crossovers, loops, signals
│   │   ├── slicing.py        # Zero-shot subgraph slicer with boundary portals & component checks
│   │   └── perturbations.py  # Procedural episode outages, single-track working & TSR generator
│   ├── build_network.py      # Compiles, validates, and exports rail_network.json & network_geometry.json
│   ├── validate_network.py   # Comprehensive graph, civil-grade, crossing, slice & perturbation verifier
│   ├── plot_network.py       # High-res national map + Capital/Alpine zoom inset preview renderer
│   └── test_tracks.py        # Automated unittest suite
├── network_data/
│   ├── rail_network.json     # Canonical custom-physics rail graph (nodes, edges, switches, signals, blocks, transitions)
│   ├── network_geometry.json # Lightweight UI & viewer geometry/metadata cache
│   └── slices/               # Optional exported train/val/test zero-shot regional subgraph JSONs
├── network_viewer.html       # Batched HTML5 Canvas inspector (class, electrification & structure overlays)
├── README.md
└── requirements.txt
```

## Railway Engineering Standards

- **Running Convention & Signalling:** Right-hand running on double-track (`4.0 m` spacing) and quad-track (`±2.35 m` fast, `±7.50 m` slow) mainlines, equipped with bidirectional signalling (*Gleiswechselbetrieb*) and universal crossovers (`EW 1:26.5` 130 km/h high-speed / `EW 1:14` 80 km/h regional).
- **Curve & Gradient Physics:** Horizontal alignments combine straight leads with constant-radius circular arcs and $C^2$ quintic clothoid-like turnouts ($v_{\max} = \sqrt{R \cdot a_{\text{eff}}}$). Every segment enforces `max_grade <= 2.5%` (heavy freight GAR $\le 1.25\%$, station platforms/yards strictly `0.0%`).
- **Civil Structures:** Ground elevation $Z_{\text{terrain}}(x, y)$ automatically drives bridges/viaducts over rivers and multi-level flyovers (`±6.3 m`, `±12.7 m`, `±19.1 m` vertical separation across flying wyes — `701` grade-separated crossings, `0` flat crossings) and tunnels beneath mountain ridges (*Gotthard Base Tunnel* beneath the 450 m Alpine massif).
- **Traction & Electrification:** Unified `15kV_AC` national core, `25kV_AC` international eastern cross-border corridor (`East_Lakes_Capital` ↔ `East_Border_Terminal`), and unelectrified (`none`) diesel rural/ore/port spurs.
- **Interlocking & Signals:** Throat switch ladders fan out through sequential degree-3 turnouts. Signals are placed at fouling-point clearance distance upstream of switches (`ETCS_L2`, `KS_4ASPECT`, `HL_3ASPECT`, `SHUNT`), never on switch frogs.

## Five Geographic Regions & Zero-Shot Slicing

1. `capital_metro` — Two-level *Turmbahnhof* (`Capital_Central_EW` / `_NS`), 4 *Turmbahnhöfe* Kreuz interchanges (`Ostkreuz`, `Nordkreuz`, `Westkreuz`, `Südkreuz`), 16-station orbital Ringbahn with physical connector curves, 4 outer S-Bahn *Kopfbahnhof* terminals, and `Depot_Capital`.
2. `west_industrial` — `West_Metropolis`, Rhine-Mouth Container Terminal, Ruhr diesel ore branch, Estuary refinery freight loop, and double-ended yards (`Depot_West_Steel`, `Depot_Rhine_Port`).
3. `north_maritime` — `Northport_Hub`, `Bayside_City`, `Nordmark` and `Prignitz-Kremmen` flying crossroads, Baltic ferry S-Bahn, diesel coastal peninsula branch, and `Depot_Northport`.
4. `alpine_highlands` — Designed as a clean unseen evaluation subgraph: `Altdorf_Junction`, *Gotthard Base Tunnel* (`high_speed`), parallel single-track *Gotthard Panorama Pass* with `1,000 m` *Ausweichstellen* passing loops, diesel Glacier Peak & SilverMine Gorge branches, and `Depot_Alpine_Ore`.
5. `south_east_delta` — `East_Lakes_Capital` (`15kV`/`25kV` border interchange), `East_Border_Terminal` (`25kV` *Kopfbahnhof*), `Neustadt_Crossroads`, `Donau_River_City`, `Suncoast_Metropolis`, `South_Gateway`, and Southern Plains GAR freight bypass.

## Verified National Graph Metrics

- **Macro Topology:** `149` stations (platforms, sidings, yards), `29` flying wyes, `106` named corridors
- **Microscopic Graph:** `10,409` nodes, `23,654` directed edges, `2,890` interlocked switches, `8,743` signals, `21,742` block sections, `28,453` legal movement transitions (including symmetric 4-track station universal crossovers and headshunt `shunt_reversal` movements)
- **Physics & Safety:** `max_turn_angle_deg = 3.7°`, `max_grade_pct = 2.378%`, `701` grade-separated crossings, `0` flat crossings, `149/149` reachable stations, `136/136` reachable electrified stations
- **Preset Regional Splits (`network_data/slices/`):** `alpine_east_holdout`, `alpine_zero_shot`, and `coastal_industrial_split` (`train` / `val` / `test` JSONs with `boundary_portal` staging nodes, where `test` is a strictly held-out unseen-geography split and `val` is an intentional in-sample geography subset of `train` for episode/seed validation)

## Commands

From the repository root:

```bash
# Build, validate, and export rail_network.json + network_geometry.json + region slices:
python tracks/scripts/build_network.py --export-slices

# Run standalone validation & slicing/perturbation audit:
python tracks/scripts/validate_network.py

# Run unit & integration test suite:
python -m unittest tracks/scripts/test_tracks.py -v

# Install plotting dependencies (optional, required for plot_network.py):
python -m pip install -r tracks/requirements.txt

# Render high-resolution map preview (with Capital & Alpine zoom insets):
python tracks/scripts/plot_network.py

# Serve the interactive Canvas network viewer (open http://127.0.0.1:8000/network_viewer.html):
python -m http.server 8000 --bind 127.0.0.1 --directory tracks
```

## Procedural Episode Perturbations (`rail_engine.perturbations`)

Every training episode can apply deterministic seed-based perturbations via `apply_procedural_perturbations(base_net, PerturbationConfig(seed=..., ensure_station_connectivity=True))` (`ensure_station_connectivity` defaults to `True`):
- **Single-track outages** on 2-track lines (forcing wrong-line *Gleiswechselbetrieb* via crossovers)
- **Quad-to-dual degradations** on 4-track mainlines
- **Temporary Speed Restrictions (TSRs / *Langsamfahrstellen*)** across active blocks
- **Platform maintenance outages** with automatic rollback whenever an outage breaks forward or return reachability across the base active station set.
