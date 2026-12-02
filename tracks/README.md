# SUMO Country-Scale Dense Railway Network Generator

This module generates the physical **track infrastructure** for a procedural country-scale railway network using SUMO (Simulation of Urban MObility). It produces schema-compliant SUMO XML source files (`nod`, `edg`, `con`, `add`) and structured topology metadata (`railway_graph.json`) with continuous 4-track mainlines, grade-separated interchanges, orbital freight bypasses, suburban S-Bahn networks, and True *Kopfbahnhöfe* terminals.

In the unified monorepo, **tracks** owns physical tracks, junctions, block signals, and stations, while **trains**, **backend**, and **frontend** consume the generated network data.

## Project Structure

```text
tracks/
├── scripts/
│   ├── generator/                  # Modular Procedural Rail Engine package
│   │   ├── __init__.py             # Package exports
│   │   ├── config.py               # GeneratorConfig & physical TRACK_PROFILES
│   │   ├── geography.py            # 5-tier settlement synthesis, terrain & Ringbahn
│   │   ├── topology.py             # National corridor, GAR freight ring & loop routing
│   │   ├── track_geometry.py       # Cubic splines, track offsets, graduated block splits
│   │   ├── stations.py             # Multi-track thru stations & True Kopfbahnhöfe
│   │   ├── corridors.py            # 4-track / 2-track corridors & signal block emitters
│   │   ├── junctions.py            # Universal crossovers, passing loops & pockets
│   │   └── sumo_exporter.py        # SUMO XML compiler, throat interlocking & netconvert
│   ├── generate_country_network.py # Main procedural CLI (50 to 600+ stations)
│   ├── plot_network.py             # Full-network topology preview renderer
│   ├── export_network_geometry.py  # Exports 2D track geometry JSON for frontend/backend
│   └── current_network_preview.png # Rendered national network preview
├── network_data/
│   ├── dense_network.nod.xml       # Nodes (stations, throats, signals, crossovers, buffers)
│   ├── dense_network.edg.xml       # Edges (tracks, speeds, track-profile <param> tags)
│   ├── dense_network.con.xml       # Explicit interlocking & block signal connections
│   ├── dense_network.add.xml       # Platform <trainStop> definitions
│   ├── railway_graph.json          # Structured stations, corridors, Stammstrecken & GAR
│   └── network_geometry.json       # Exported 2D lane/station geometry cache
├── network_viewer.html             # Standalone HTML5 canvas track viewer
├── project_history.md              # Historical evolution log for tracks
├── README.md                       # Architecture and usage guide
├── requirements.txt                # Python dependencies (matplotlib, numpy)
└── .gitignore                      # Git ignore rules
```

## How to Build the Network

### Procedural Country-Scale Generator (50 to 600+ Stations)

From the repository root:

```bash
# Benchmark Scale (50 stations):
python tracks/scripts/generate_country_network.py --stations 50

# Regional Scale (200 stations):
python tracks/scripts/generate_country_network.py --stations 200

# Full National Scale (500 stations, default seed=42):
python tracks/scripts/generate_country_network.py --stations 500

# Custom seed and 4-track quad ratio:
python tracks/scripts/generate_country_network.py --stations 500 --seed 123 --quad-ratio 0.30
```

CLI options:
- `--stations`: Target number of synthesized settlements (default: `50`).
- `--seed`: Random seed for procedural geography (default: `42`).
- `--quad-ratio`: Fraction of trunk corridors upgraded to 4-track continuous quad lines (default: `0.30`).
- `--no-preserve-core`: Perturb anchor coordinates instead of fixing historic core coordinates.
- `--output-dir`: Custom output directory (defaults to `tracks/network_data`).

If `netconvert` is available on `PATH` (for example in Linux/Docker environments), `sumo_exporter.py` also compiles `dense_network.net.xml` automatically. On Windows hosts without `netconvert`, it writes all XML source deliverables (`dense_network.nod.xml`, `dense_network.edg.xml`, `dense_network.con.xml`, `dense_network.add.xml`) and `railway_graph.json`.

## Visualizing the Network

### High-Resolution National Map Preview

```bash
python tracks/scripts/plot_network.py
```

Outputs [`tracks/scripts/current_network_preview.png`](scripts/current_network_preview.png) with tier-based station markers, buffer stops, and color-coded track categories.

### Exporting 2D Geometry JSON

```bash
python tracks/scripts/export_network_geometry.py
```

Stream-parses `dense_network.nod.xml`, `dense_network.edg.xml`, and `railway_graph.json` into [`tracks/network_data/network_geometry.json`](network_data/network_geometry.json), `frontend/public/network_geometry.json`, and `backend/network_geometry.json`.

## Network Architecture (500-Station National Build)

### 1. Settlement Hierarchy (500 Total)
- **Tier 1 — Megacity Hubs (14):** Asymmetric geographic hubs including a grade-separated central hub (`Capital_Central_EW` at `z=12 m` and `Capital_Central_NS` at `z=26 m`, connected by `transfer_Capital`), `Alpine_Junction`, `Alpine_Summit`, `Northport_Hub`, `Bayside_City`, `West_Metropolis`, `Rivermouth_Port`, `South_Gateway`, `Suncoast_Metropolis`, `East_Lakes_Capital`, `Northeast_Junction`, `Southeast_River_City`, and `East_Border_Terminal`.
- **Tier 2 — Regional Cities (71):** Includes 5 National Triangle Wye / Crossroads Interchanges (`Junction_Alpine_Midland`, `Junction_North_Crossroads`, `Junction_South_Crossroads`, `Junction_East_Crossroads`, `Junction_Southwest_Coast`), 4 multi-level Ringbahn Kreuz hubs (`Capital_Ringbahn_1` Ostkreuz, `_5` Nordkreuz, `_9` Westkreuz, `_13` Südkreuz), and major corridor intermediate cities.
- **Tier 3 — Towns (260):** 4-track intermediate trunk stations (2 express through-tracks + 2 flanking platform loops + yard siding) and regional loop/branch towns.
- **Tier 4 — Commuter Halts (147):** Orbital Ringbahn stops (`Capital_Ringbahn_*`) and metropolitan S-Bahn radial spokes.
- **Tier 5 — Freight Marshalling Yards (8):** `Depot_1` through `Depot_8`, connected via dedicated freight spurs.

### 2. Core Infrastructure Features
- **Continuous 4-Track Quad Trunks & Crossovers:** Fast center pair (`±2.0 m` offset, up to `83.33 m/s` / `300 km/h`) + slow outer pair (`±6.5 m` offset, `33.33 m/s`), with 380 m paired universal crossovers (`_xov1`, `_xov2`) placed on mid-corridor segments where length allows.
- **Graduated Block Signalling & Explicit In-Line Interlocking:** Block lengths taper near throats and expand mid-corridor (`600–1400 m` high-speed, `450–950 m` regional, `350–700 m` commuter/freight), with explicit `<connection>` pass-throughs emitted at every intermediate signal node.
- **Through-Running S-Bahn Stammstrecken & Vollring:**
  - `Stammstrecke_S1_NorthSouth` (`CapSBahn_NorthAirport` ↔ Nordkreuz ↔ `Capital_Central_NS` ↔ Südkreuz ↔ `CapSBahn_SouthValley`)
  - `Stammstrecke_S2_EastWest` (`CapSBahn_WestForest` ↔ Westkreuz ↔ `Capital_Central_EW` ↔ Ostkreuz ↔ `CapSBahn_EastSuburbs`)
  - `Ringbahn_S41_S42` (16-station orbital ring connecting all four Kreuz hubs)
- **Regional Redundancy Loops:** 8 circular regional/freight loops (`Loop_Alpine_Peaks`, `Loop_Northport_Harbor`, `Loop_Rivermouth_Industrial`, `Loop_Suncoast_Riviera`, `Loop_Highlands_Vineyards`, `Loop_Southern_Border_Forest`, `Loop_Northern_Lakes_Customs`, `Loop_Delta_Wetlands`) eliminating isolated dead-end branches.
- **Freight Outer Bypass (*Güteraußenring* / GAR):** 10-sector outer freight orbital loop interconnecting the 5 Triangle Wye interchange junctions and routing bulk freight around the Capital core.
- **True *Kopfbahnhöfe* Terminals:** 29 single-throat terminal stations (including `East_Border_Terminal`, 20 S-Bahn spoke end halts, and all 8 freight depots) with physical dead-end buffer stops (`{station}_buf_{type}_{num}`) and explicit buffer turnaround connections.

## Track Profiles & Edge Metadata

All edges embed SUMO `<param>` tags (`capacity_tons`, `voltage`, `gauge`, `material`, `wear_rate`) defined in `TRACK_PROFILES` (`tracks/scripts/generator/config.py`):
- `high_speed`: `83.33 m/s` (`300 km/h`), `rail_electric`, `2500 t`, `25000 V`, `concrete`
- `regional_fast`: `44.44 m/s` (`160 km/h`), `rail rail_electric`, `4000 t`, `25000 V`, `concrete`
- `regional`: `33.33 m/s` (`120 km/h`), `rail rail_electric`, `5000 t`, `15000 V`, `ballast`
- `commuter`: `27.78 m/s` (`100 km/h`), `rail rail_electric`, `3000 t`, `15000 V`, `ballast`
- `freight`: `22.22 m/s` (`80 km/h`), `rail rail_electric`, `12000 t`, `25000 V`, `ballast`
- `platform`: `13.89 m/s` (`50 km/h`), `rail rail_electric`, `5000 t`, `25000 V`, `concrete`
- `yard`: `5.55 m/s` (`20 km/h`), `rail rail_electric`, `12000 t`, `25000 V`, `ballast`
