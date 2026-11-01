# Project History

A chronological log of how this abstract SUMO railway network evolved, from initial concept to the current programmatic data pipeline.

---

### 8 October 2026 — Project Initialization & Pivot to SUMO

**Objective:** Create a clean, dense, programmatic railway network to act as a safe, abstract testing ground for Train Scheduling Reinforcement Learning (RL), abandoning the messy real-world OpenStreetMap (OSM) data from previous ARTEMIS projects.

#### Phase 1: The Move to Abstract Networks
- Identified that previous iterations (`ARTEMIS` and `ARTEMIS_Switzerland`) suffered from severe data quality issues when parsing real-world tracks and GTFS schedules. The noise in the data prevented the RL models from learning scheduling logic.
- Decided to completely restart with a **fake, abstract network** to ensure 100% control over edge cases, topology, and routing.
- Initially wrote a basic `NetworkX` script (`network_builder.py`) to map out a Hub-and-Spoke model with 7 stations in pure Python.

#### Phase 2: Pivoting to SUMO
- Based on external suggestions, we pivoted from a custom `NetworkX` simulator to **SUMO (Simulation of Urban MObility)**.
- SUMO natively handles train kinematics (acceleration, braking), multiple platforms, track speed limits, block signaling, and provides the `TraCI` interface, which is the industry standard for Reinforcement Learning in transit.
- Decided to use a **Procedural Generation (Python)** approach instead of drawing tracks manually in Netedit, allowing us to instantly spin up massive, mathematically perfect rail networks.
- Installed `sumo`, `sumo-tools`, and `sumo-doc` on the virtual machine via `apt-get`.

#### Phase 3: The Dense Network Generator
- Created `scripts/generate_sumo_network.py`, an automated XML builder.
- Designed a structured, hierarchical 10-station topology:
  - **Capital Hub:** A massive central station acting as the primary routing bottleneck (4 platforms).
  - **Regional Cities:** North, East, and West Cities with 2-3 platforms each.
  - **Suburban Stops:** 5 smaller single-platform local stops dotted along the main lines.
  - **High-Speed Bypass:** A diagonal 160km/h route allowing trains to travel directly from the North to the East without congesting the Capital.
- Enforced realism by making every track **bi-directional** (separate forward and backward lanes) and automatically letting SUMO enforce physics limitations (e.g., dynamically reducing speed limits on sharp 90-degree junction turns).
- Automated the execution of `netconvert` within the python script to instantly compile the `.nod.xml`, `.edg.xml`, and `.add.xml` files into the final `dense_network.net.xml`.

#### Phase 4: Project Structuring & Version Control
- Cleaned up the repository, removing the old `NetworkX` scripts and temporary image files.
- Organized the repository into a production-ready structure:
  - `scripts/` for the Python generators.
  - `network_data/` for the compiled SUMO XML outputs.
- Created a `.gitignore` to explicitly ignore Python caches while ensuring the generated `.xml` network files *are* tracked by Git (since the goal of this repo is to produce those exact files).
- Created the main `README.md` to document execution instructions and `netedit` viewing commands.
- Initialized Git tracking and staged the initial files for commit.

#### Phase 5: Curves, Elevation, and Physics Profiles
- Rewrote the generator to use **cubic Bezier curves** (via custom `cubic_bezier` function) for smooth track routing instead of straight segments.
- Added a third axis (**elevation, z-coordinate**) to every node, enabling realistic terrain: mountains, valleys, overpasses, and grade changes.
- Embedded **physics profiles** directly into each track as edge parameters: speed limit, vehicle allow-list (rail, rail_electric), maximum tonnage, electrification voltage, track gauge, rail material, and wear rate — these become core state variables for future RL environments.
- Updated track profiles:
  - `high_speed`: 300 km/h, concrete slab, 25 kV, 2500 ton capacity
  - `regional`: 120 km/h, ballast/concrete, 15 kV, 5000 ton capacity
  - `freight`: 80 km/h, wood sleepers, no voltage, 12000 ton capacity
- These changes were committed as `950f466: feat: add curves, elevation, and physics profiles`.

#### Phase 6: Pivot to Fully Random Procedural Layouts
- Redesigned the generator from a deterministic 10-station layout to a **fully random but reproducible** network (via `random.seed(42)`).
- **Location types:** 6 cities (major hubs), 12 towns (regional stops), and 4 depots (freight/maintenance yards — no passenger platforms). Each has a random position (±15 km), elevation (0–400 m), and track orientation.
- **Connectivity:** Built a **minimum spanning tree (Kruskal's algorithm)** to guarantee full connectivity, then added extra random "loop" edges to create alternative routes and redundancy.
- **Complex yards:** Each location is a multi-track yard with platform tracks, yard/storage tracks, and dedicated "throat" junctions for smooth merging/diverging. Tracks connect throat-to-throat across the network using cubic Bezier curves that follow terrain.
- **Output:** The same three XML sources (`nod.xml`, `edg.xml`, `add.xml`) are generated and compiled via `netconvert` into `dense_network.net.xml`, preserving bi-directional tracks, curved shapes, elevation, and physics profiles.
- This phase represents the current state of the working tree — run the generator to produce a fresh, valid SUMO network ready for RL experiments.

### 10 October 2026 — Realism Overhaul & Simulation Verification

**Objective:** Eliminate critical topological and geometric flaws (disconnected entry lanes, 14% grade spikes, switch angle conflicts) and establish an operational train simulation pipeline.

#### Phase 7: Geometry, Interlocking, and Physics Fixes
- **Tangent Vector Alignment & Lead Tracks:** Introduced straight tangent approach leads at station throats and wide turning radii for reverse curves, ensuring zero angular discrepancy at switch nodes.
- **Arc-Length Parameterized Elevation:** Replaced parametric $t$ elevation interpolation with cumulative 2D horizontal arc-length ($s$) parameterization and flat throat approaches, guaranteeing maximum track gradient ≤ 1.5%–2.0% everywhere and eliminating all 14% micro-segment slope anomalies.
- **Explicit Throat Interlocking (`dense_network.con.xml`):** Generated formal interlocking connection tables mapping inbound mainline tracks cleanly to station platforms, and platform exits to outbound mainlines, eliminating hairpin turns across throats and reducing topology error nodes to zero (`broken="0"`).
- **Curvature-Aware Speed Profiling:** Embedded dynamic civil engineering speed limit calculations ($v = \sqrt{R_{\min} \cdot a_{\text{lat}}}$) into block generation.
- **Simulation Pipeline (`duarouter` & `.sumocfg`):** Added automated generation of 70 multi-class train routes (high-speed express, regional commuter, and freight) compiled via `duarouter`, along with `dense_network.sumocfg` for immediate testing in `sumo` or `sumo-gui`.

#### Phase 8: Isolation of Track Infrastructure & Natural Railway Corridor Overhaul
- **Separation of Concerns (Tracks Only):** Completely removed all train-related simulation files (`.rou.xml`, `.trips.xml`, `.sumocfg`) and routing toolchains (`duarouter`). Trains and schedules are now isolated in a dedicated downstream repository, keeping this directory 100% focused on physical track infrastructure (rails, switches, block signals, platforms).
- **Elimination of Extreme Twists and Jagged Turns:** Replaced arbitrary lateral offsets and perpendicular station orientations with continuous, physics-grounded railway corridors:
  - *Corridor 1 (East-West Trunk):* Sweeps across 27 km with minimum curvature radii R ≥ 4,000 m to 17,000 m, matching real-world 300 km/h high-speed rail standards.
  - *Corridor 2 (North-South Spine):* Straight, monotonic inter-city alignment passing cleanly through City_3 grand crossing hub (R ≥ 25,000 m).
  - *Corridor 3 (Northwest Alpine Line):* Branches naturally northwest from City_2 with smooth turnout geometry (R = 1,974 m) into mountain terrain.
  - *Corridor 4 (Southern Coastal Arc):* Parabolic curve eliminating all 180° hairpin loops and unnatural troughs (R ≥ 1,076 m to 3,400 m).
  - *Diagonal Bypass & Spurs:* Direct high-speed bypass (R = 11,304 m) and smooth logistics depot spurs (R ≥ 960 m).
- **Topology Verification:** `railway_topology.xml` confirmed with **0 broken nodes**, 0 driving angle conflicts, and 0 disconnected lanes.

#### Phase 9: Grade-Separated Bi-Level Hub & Flyover Interchange Ramp at City_3
- **Motivation:** In Phase 8, `City_3` served as the central junction where Corridor 1 (East-West High-Speed Trunk) and Corridor 2 (North-South Regional Spine) intersected at a shared vertical grade (Z = 20 m). While functional, this flat junction risked severe throughput bottlenecks, scheduling gridlock, and conflicting crossing movements between high-speed and regional trains.
- **Bi-Level Station Architecture:**
  - Split `City_3` into two vertically segregated, grade-separated levels:
    - **Lower Level (`City_3_EW`):** Sub-grade concourse at elevation Z = 12.0 m servicing the East-West High-Speed Trunk with 4 passenger platforms (900 m length) and 2 storage/staging yards.
    - **Upper Level (`City_3_NS`):** Elevated viaduct structure at elevation Z = 26.0 m servicing the North-South Regional Spine with 4 passenger platforms (900 m length) and 1 storage/staging yard.
    - **Vertical Headroom:** A full 14.0 m of vertical clearance between the crossing alignments, completely eliminating at-grade diamond crossings and collision hazards.
- **Grade-Separated Flyover Interchange Ramp (`transfer_City_3_EW_NS`):**
  - Designed and constructed a dedicated 789 m connecting track in the Northwest quadrant linking the western throat of `City_3_EW` (`City_3_EW_Throat1`) to the northern throat of `City_3_NS` (`City_3_NS_Throat1`).
  - Climbs from Z = 12.0 m to Z = 26.0 m with a gentle 1.77% civil engineering gradient, comfortably below the maximum permissible railway grade (≤ 2.0%).
  - Smooth curvature with minimum turning radius R_min ≥ 1,167 m, enabling safe, high-capacity bidirectional transfers between Corridor 1 and Corridor 2 without interfering with through traffic.
- **Dedicated Visualization Tooling:**
  - Implemented `scripts/plot_bilevel_hub.py` to generate a high-resolution dual-panel diagnostic visualizer:
    1. A spatial plan view mapping platform alignments, yard tracks, throat junctions, and the curved flyover ramp in the junction bounding box ($X \in [4200, 6200]$, $Y \in [500, 2500]$).
    2. A cross-sectional elevation profile along the intersecting corridors demonstrating the 14 m vertical clearance and the 1.77% ramp gradient.
  - Automatically exports to `scripts/city3_bilevel_hub.png`.
- **Topological & Compilation Verification:**
  - Recompiled the entire network via `netconvert` with zero fatal errors or broken nodes.
  - Validated `network_data/railway_topology.xml`: confirmed clean topology across all 164 nodes, 374 edges, 126 train stops, and 458 explicit connections.

#### Phase 10: Express Through-Tracks at Intermediate Towns (4-Track Stations)
- **Motivation:** In previous network iterations, all intermediate town stations (`Town_1` through `Town_12`) only had platform stopping tracks speed-restricted to 13.89 m/s (50 km/h). Non-stopping high-speed express trains on Corridor 1 (300 km/h) and fast regional trains on Corridors 2 and 4 (120 km/h) were artificially forced to brake down to 50 km/h through every intermediate town, causing massive travel time penalties and unrealistic energy consumption.
- **4-Track Station Architecture (Shinkansen / LGV Standard):**
  - Upgraded 10 intermediate towns (`Town_1`, `Town_2`, `Town_3` on Corridor 1; `Town_4`, `Town_5`, `Town_6`, `Town_7` on Corridor 2; `Town_10`, `Town_11`, `Town_12` on Corridor 4) to the standard 4-track (+1 yard) layout:
    - **2 Center Express Through-Tracks (`{stn}_thru_1`, `{stn}_thru_2`):** Positioned along the mainline centerline at offsets ±2.5 m. They operate at full corridor line speed (300 km/h / 83.33 m/s on Corridor 1; 120 km/h / 33.33 m/s on Corridors 2 and 4). They feature zero `<trainStop>` platforms, allowing express services to run through intermediate towns without decelerating.
    - **2 Flanking Platform Loops (`{stn}_plat_1`, `{stn}_plat_2`):** Positioned at lateral offsets ±8.5 m, speed-restricted to 13.89 m/s (50 km/h), each equipped with a 340 m `<trainStop>` platform for stopping passenger trains.
    - **1 Outer Service Siding (`{stn}_yard_1`):** At lateral offset +14.5 m, speed 5.55 m/s (20 km/h) for maintenance and freight layovers.
- **Turnout Lead Distance & Switch Geometry:**
  - Extended station throat switch lead distance `t_dist` to 220.0 m for stations with express through-tracks.
  - Yields an effective switch lead radius of R ≈ 8,000 m, ensuring through-trains maintain mainline speed with zero angular discrepancy or speed reduction warnings.
- **Platform Inset Geometry:**
  - Positioned platform `<trainStop>` elements strictly between `t_lead + 30.0` and `t_lead + length - 30.0` on the platform loops, ensuring that stopped trains rest entirely on parallel tangent tracks and never foul turnout switch blades.
- **Variable Shadowing Bug Resolution:**
  - Resolved a coordinate shadowing bug in `build_angled_yard` where `for y in range(yards):` accidentally clobbered the station's Y-coordinate parameter (`y = -3200` was overwritten to `0`), restoring geographic alignment across southern arc stations (`Town_10`).
- **Topological & Compilation Verification:**
  - Compiled `network_data/dense_network.net.xml` with `netconvert`.
  - Evaluated `network_data/railway_topology.xml`: confirmed **0 broken nodes**, 0 driving angle conflicts, and 0 disconnected lanes across 158 nodes, 398 edges, 116 train stops, and 518 explicit connections.
- **Visualization Suite:**
  - Updated `scripts/plot_network.py` with distinct neon cyan (`#00f0ff`) rendering for express through-tracks, regenerating `scripts/current_network_preview.png`.
  - Implemented `scripts/plot_station_layout.py` which renders `scripts/station_4track_layout.png`, providing a clean engineering schematic of through-tracks, platform loops, island platforms, and switch throat tapers.

#### Phase 11: Mid-Corridor High-Speed Universal Crossovers (*Überleitstellen*)
- **Motivation:** On long inter-city rail lines (such as the 27 km East–West high-speed corridor and the 24 km North–South regional spine), operating without mid-corridor crossovers created extreme operational vulnerability. Any track maintenance, stalled freight train, or signal anomaly forced trains into single-line working or complete service suspension across the entire 10–15 km section between stations. Furthermore, fast express trains (300 km/h) running behind slower local or freight services could not overtake mid-corridor.
- **Paired Universal Crossover Engineering (4-Switch Interlocking Layout):**
  - Designed and implemented sequential paired universal crossovers avoiding high-speed diamond frogs (modeled after French LGV *Points de Transition* / German ICE *Überleitstellen*):
    - **Total Footprint:** 380 m total interlocking zone (150 m turnout lead + 80 m tangent buffer + 150 m turnout lead).
    - **Turnout Geometry & Curvature:** Natural rail cubic spline transitions with effective curve radius R ≈ 1,000 m and 0.0° departure/arrival tangent discrepancy relative to the mainline tracks.
    - **Speed Limits:** High-speed mainline through tracks retain full 300 km/h (83.33 m/s) line speed; diagonal turnout tracks permit 160 km/h (44.44 m/s) on high-speed corridors and 80 km/h (22.22 m/s) on regional corridors.
  - Installed 8 universal crossovers (32 switch nodes) across the trunk railway corridors:
    - 4 on Corridor 1 (East–West Mainline): `c1_Town_1_City_2_xov` (~km 6.5), `c1_City_2_Town_2_xov` (~km 11.5), `c1_Town_2_City_3_EW_xov` (~km 16.5), `c1_City_3_EW_Town_3_xov` (~km 21.5).
    - 2 on Corridor 2 (North–South Spine): `c2_Town_4_Town_5_xov` (~km 5.5), `c2_Town_6_Town_7_xov` (~km 17.0).
    - 2 on Corridor 4 (Southern Coastal Arc): `c4_Town_10_Town_11_xov`, `c4_Depot_2_Town_12_xov`.
- **Bidirectional Block Signaling & Reverse Running:**
  - Implemented `generate_bidi_blocks` across all approach, mid-zone, and departure blocks with paired `<edge ... bidi="..." />` attributes.
  - Enabled dynamic wrong-way running (*Gleiswechselbetrieb* / *banalisation des voies*), permitting trains to divert around track maintenance or blockage and return to their designated track at the next crossover.
  - Integrated alternate departure routing in station throat interlockings to support bidirectional dispatching.
- **Topological & Compilation Verification:**
  - Compiled `network_data/dense_network.net.xml` with `netconvert`.
  - Evaluated `network_data/railway_topology.xml`: confirmed **0 broken nodes**, 0 driving angle conflicts, and 0 disconnected lanes across 186 nodes, 458 edges, 116 train stops, and 566 explicit connections.
  - All 32 crossover switch nodes validated cleanly with `in="3" out="3"`.
- **Visualization Suite:**
  - Updated `scripts/plot_network.py` with amber (`#f59e0b`) rendering and diamond markers for crossover installations, regenerating `scripts/current_network_preview.png`.
  - Implemented `scripts/plot_crossover.py` producing `scripts/crossover_layout.png`, showing a detailed CAD-level engineering schematic of the 380 m paired crossover layout with dimensions, switch points, track centers, and speed limits.

#### Phase 12: Graduated Block Signaling, Alpine Freight Passing Loop (*Überholgleis*), and Terminal Turn-Around Pocket Tracks (*Kopfmachen*)
- **Motivation:** Three realism defects remained on the physical track infrastructure:
  1. *Uniform Signal Block Density:* Mainline tracks previously used static ~1,000 m block sections regardless of proximity to station throats or open high-speed stretches, causing artificial capacity bottlenecks near station throats where braking/accelerating trains require tighter headway compression (~500 m), and sub-optimal high-speed braking buffers on open 300 km/h stretches.
  2. *Mountain Line Freight Bottleneck:* On Corridor 3 (`Town_8` to `Town_9`), trains climb a steep mountain gradient (+11.8‰ / 50 m elevation gain over 4.2 km). Without a mid-corridor passing siding, heavy 12,000 t freight trains crawling uphill at 40–60 km/h blocked all following regional passenger services across the entire mountain district.
  3. *Dead-End Terminal Reversal Deadlocks:* Major terminus stations (`City_4`, `City_6`) and logistics depots (`Depot_1`, `Depot_3`, `Depot_4`) lacked tail tracks and buffer stops. Arriving trains had no operational infrastructure to clear passenger platforms, reverse driving direction (*Kopfmachen*), or lay over without occupying revenue platforms or fouling mainline throats.

- **Feature A: Graduated Signal Block Density (Tapered Headway Signaling):**
  - Engineered a mathematical cosine taper function `compute_graduated_block_splits`:

    $$
    \ell(s) = \ell_{\min} + \frac{1 - \cos(\pi \cdot w(s))}{2} \cdot (\ell_{\max} - \ell_{\min})
    $$

    where $w(s) = \min\left(1.0, \frac{\min(s, L - s)}{D_{\text{taper}}}\right)$ with an 1,800 m transition zone.
  - Slices blocks smoothly from 550 m near station throats / crossover switches up to 1,400 m on open high-speed track (300 km/h), from 500 m up to 1,000 m on regional corridors (120 km/h), and 500 m to 800 m on freight lines (80 km/h).
  - Dynamically slices bidirectional track shapes at exact arc-length splits using `slice_points_by_distance`, preserving curvature and 3D elevations.

- **Feature B: Alpine Freight Passing Loop (*Überholgleis*) on Corridor 3:**
  - Designed and implemented a double-ended 1,200 m freight passing siding midway between `Town_8` and `Town_9` on Corridor 3 (`c3_Town_8_Town_9_loop`):
    - **Siding Envelope:** 150 m lead turnout (`lead_in`) + 900 m parallel tangent siding (`siding`) + 150 m lead turnout (`lead_out`).
    - **Lateral Offset:** Built at +8.0 m parallel offset (6.0 m clear spacing from Track 1).
    - **Capacity & Track Limits:** Rated for 12,000 t heavy bulk freight trains at 16.67 m/s (60 km/h). Straight through-track retains full line speed (33.33 m/s / 120 km/h).
    - **Interlocking:** Entry turnout `swA` and exit turnout `swB` equipped with `rail_signal` nodes and complete forward/backward switch connection matrices in `dense_network.con.xml`.

- **Feature C: Terminal Turn-Around Pocket Tracks & Buffer Stops (*Kopfmachen* Infrastructure):**
  - Constructed dedicated parallel tail tracks and dead-end buffer stops at end terminals:
    - **`City_4` (High-Speed Eastern Terminus):** 2 parallel tail tracks (450 m length, speed 13.89 m/s / 50 km/h, 25 kV electric, concrete slab) terminating at buffer stops `City_4_buf_1`, `City_4_buf_2`.
    - **`City_6` (Southern Regional Terminus):** 2 parallel tail tracks (450 m length, speed 13.89 m/s / 50 km/h, 15 kV electric, ballast) terminating at buffer stops `City_6_buf_1`, `City_6_buf_2`.
    - **`Depot_1`, `Depot_3`, `Depot_4` (Heavy Freight Logistics Termini):** 4 parallel storage pocket tracks each (300 m length, speed 5.55 m/s / 20 km/h, 12,000 t capacity, wood sleepers) with dead-end buffer stops `Depot_*_buf_1` through `_buf_4`.
  - **Buffer Stop Modeling:** Modeled using SUMO node attribute `type="dead_end"` and edge parameters `<param key="buffer_stop" value="true"/>` and `<param key="is_tail_track" value="true"/>`.
  - **Interlocking:** Outbound platform edges feed into all pocket tracks through throat interlocking Throat 2 scissors fan, and reversing departures connect directly back into platform departure edges.

- **Topological & Compilation Verification:**
  - Compiled cleanly with `netconvert`: **Exit code 0**.
  - Evaluated `network_data/railway_topology.xml`: **0 error nodes**, **0 broken nodes**, **0 angle conflicts**, **0 disconnected lanes** across 288 nodes, 696 edges, 116 train stops, and 903 explicit connections.
  - All 16 buffer stop dead-end nodes validated cleanly as `railNodeType in="1" out="1"`.
  - All 34 switches (32 crossover switches + 2 passing loop switches) validated with 0 geometric defects.

- **Visualization Suite:**
  - Updated `scripts/plot_network.py` with rose (`#f43f5e`) pocket tracks, lime (`#a3e635`) passing siding, square buffer stops, and comprehensive multi-class legend, regenerating `scripts/current_network_preview.png`.
  - Implemented `scripts/plot_passing_loop.py` producing `scripts/alpine_passing_loop.png`, showcasing the 2D plan view of the siding and the +11.8‰ mountain grade profile.
  - Implemented `scripts/plot_terminal_pockets.py` producing `scripts/terminal_pocket_tracks.png`, showcasing 4-panel multi-terminal layouts for `City_4`, `City_6`, `Depot_1`, and `Depot_3`.

---

### 12 October 2026 — Fleet Lifecycle Operations & Buffer Stop Reversals

#### Phase 13: Full Rolling Stock Lifecycle Track Infrastructure Overhaul
- **Motivation:** To support realistic fleet lifecycle operations from morning depot rollout to evening stabling—preventing train consist overhangs, vehicle access restrictions, and dead-end trapping—seven fundamental track engineering changes were implemented:
  1. *Depot Pocket & Siding Expansion:* Increased pocket track lengths at `Depot_1`, `Depot_3`, and `Depot_4` from 300 m to **500 m**, accommodating full 400 m High-Speed EMUs (`high_speed_emu_300`) and 420 m freight consists (`heavy_freight_cargo`) without switch foul or throat overhang.
  2. *Depot & Access Spur Electrification:* Updated the `freight` profile to `allow="rail rail_electric"` and `voltage="25000"`, enabling electric passenger EMUs (such as Corridor 1 rakes `HS-Rake-01` through `10`) to physically enter and stable at their designated home base (`Depot_4`) via `spur_City_3_EW_Depot_4`.
  3. *Buffer Stop Reversing Connections:* Injected explicit `<connection from="..._fw" to="..._bw"/>` elements across all 21 buffer stop nodes (`*_buf_*`). This transforms dead-end stubs into interlocked reversing points, preventing trains from getting permanently trapped in pocket tracks.
  4. *Western Terminus Turnaround (`City_1`):* Added 3 parallel electrified high-speed pocket tracks (`City_1_pocket_1_fw/bw` through `_3_fw/bw`, L = 450 m) with buffer stops (`City_1_buf_1/2/3`) extending west of `City_1_Throat1`. Inbound Corridor 1 trains arriving on `City_1_plat_*_bw` can now pull into a pocket track, reverse, and return east on Corridor 1 via `City_1_plat_*_fw` without being forced onto Corridor 4.
  5. *Northern Terminus Turnaround (`City_5`):* Added 2 parallel regional pocket tracks (`City_5_pocket_1_fw/bw`, `City_5_pocket_2_fw/bw`, L = 450 m) with buffer stops (`City_5_buf_1/2`) north of `City_5_Throat1`, enabling Corridor 2 and Bypass terminating trains to reverse without travelling 6 km down the freight spur into `Depot_3`.
  6. *Bi-Directional Throat Interlocking Routing (Same-Platform Turnarounds):* Wired scissors crossover connections at station throats linking platform backward edges to forward edges (`plat_bw -> plat_fw` at Throat 1; `plat_fw -> plat_bw` at Throat 2). Trains can now execute fast cab-swap reversals directly at station platforms (*Kopfmachen*).
  7. *Overnight Stabling Sidings:* Expanded yard tracks at `City_1` from 2 to 5 electrified stabling tracks (L = 800 m) and at `City_4` from 2 to 4 stabling tracks, providing overnight stabling capacity for high-speed rakes directly at their commercial departure terminals.

- **Topological & Compilation Verification:**
  - Recompiled cleanly via `netconvert`: **Exit code 0**.
  - Evaluated `network_data/railway_topology.xml`: **0 error nodes**, **0 broken nodes**, **0 angle conflicts**, **0 disconnected lanes** across 294 nodes, 712 edges, 116 train stops, and 1,029 explicit connections.
  - All 21 buffer stop nodes validated cleanly as `railNodeType in="1" out="1"`.
  - Audited against `/home/venkatasriramt/Desktop/trains/scripts/export_to_sumo.py`: all 242 trips compiled with **100% verified routes** (242/242).

---

### 13 October 2026 — Interlocking Refinements & Dedicated Freight Layover Capacity

#### Phase 14: Terminal Yard Ladder Expansion, Pocket Clearance & Interlocking Disambiguation
- **Motivation:** Following an operational capacity audit against full-lifecycle fleet requirements (31 physical trainsets), severe bottlenecks, switch geometry penalties, and track clearance deficits were resolved:
  1. *Yard Ladder Capacity Expansion:*
     - `City_1`: Expanded stabling yard tracks from 5 to **16 dedicated electrified tracks** (L = 800 m), eliminating the -11 track deficit and providing an individual physical home for all 16 assigned trainsets (5 HS, 6 REG-C1, 5 REG-C4).
     - `City_5`: Expanded stabling yard tracks from 2 to **6 dedicated electrified tracks** (L = 800 m), providing full individual capacity for all 6 assigned regional rakes (`REG-C2-01` to `06`).
     - `City_3_EW` & `City_3_NS`: Expanded from 2 & 1 to **4 yard tracks each** (L = 900 m), plus 2 high-speed pocket tracks at `City_3_EW` for on-site staging at the central bi-level interchange hub.
     - `City_4`: Expanded to **6 stabling tracks** (L = 800 m).
     - `City_6`: Expanded to **4 stabling tracks** (L = 800 m).
  2. *Pocket Track Clearance Extension (≥500 m Clear Standing Length):*
     - Accounted for junction cluster boundary clipping (~73m) at major station throats by increasing nominal pocket lengths to **550m–600m** (`City_1` 580m, `City_4` 550m, `City_5` 580m, `City_6` 550m, `City_3_EW` 580m, `Depot_1/3/4` 600m).
     - Verified netconvert lane lengths: every pocket track across the network maintains between **485.6m and 598.8m** clear lane standing length, ensuring 400m High-Speed EMUs (`high_speed_emu_300`) and 420m freights (`heavy_freight_cargo`) clear fouling points with 85m to 178m margin.
  3. *Throat Turnaround Disambiguation & Interlocking Refinement:*
     - Replaced all-to-all cross-platform permutations with deterministic pairwise same-track reversals (`for fw, bw in zip(plat_fw, plat_bw): connect bw -> fw`).
     - Strictly excluded express through-tracks (`*_thru_*`) from turnaround connections.
     - Scaled station switch lead lengths with track counts (`lead_extra`), easing turnout fan angles from 22° down to < 10° (R > 300 m).
  4. *Compilation & Geometry Verification:*
     - **Microscopic Overlaps:** 0 warnings (reduced from 9 to 0).
     - **Sharp Turnout Speed Reductions:** 1 warning across the entire network (reduced from 105 to 1, a 99% reduction).
     - **Topology Audit:** 0 error nodes, 0 broken nodes, 0 angle conflicts, 0 disconnected lanes across 296 nodes, 738 edges, 116 train stops.
     - **Downstream Routing:** Tested against `trains/scripts/export_to_sumo.py` with 100% verified route compilation across all continuous rakes.

#### Phase 15: Strategic Freight Layover Capacity Expansion at City Hubs (`City_1`, `City_2`, `City_5`)
- **Motivation:** In downstream operational simulations, heavy freight trains running across Corridor 1, Corridor 2, Corridor 3, and the High-Speed Diagonal Bypass required dedicated staging sidings at intermediate and terminus city junctions without blocking passenger platform tracks or passenger EMU overnight stabling berths:
  1. *Western Terminus Freight Capacity (`City_1`):* Expanded stabling yard tracks from 16 to **18 dedicated full-length (800 m) electrified tracks**, providing 2 dedicated freight layover sidings alongside the 16 passenger EMU stabling berths (5 HS, 6 REG-C1, 5 REG-C4).
  2. *Northern Terminus Freight Capacity (`City_5`):* Expanded stabling yard tracks from 6 to **8 dedicated full-length (800 m) tracks**, allocating 2 dedicated freight layover sidings alongside the 6 regional passenger rakes (`REG-C2-01` to `06`).
  3. *Alpine & Bypass Junction Staging (`City_2`):* Expanded stabling yard tracks from 2 to **4 dedicated full-length (900 m) tracks**, doubling siding capacity at this critical tri-directional nodal junction where Corridor 1 (East-West Trunk), Corridor 3 (Alpine Mountain Line), and the High-Speed Diagonal Bypass (`bypass_City_2_City_5`) converge.
- **Topological & Compilation Verification:**
  - Recompiled cleanly via `netconvert` with zero fatal errors: **Exit code 0**.
  - Evaluated `network_data/railway_topology.xml`: **0 error nodes**, **0 broken nodes**, **0 angle conflicts**, **0 disconnected lanes** across **291 nodes**, **776 plain edges**, **116 train stops**, and **1,614 explicit connections** in `dense_network.con.xml` (**3,932 compiled connections** in `dense_network.net.xml`).
  - All 23 buffer stop dead-end nodes validated cleanly as `railNodeType in="1" out="1"`.
  - All 34 switches (32 crossover switches + 2 passing loop switches) validated with 0 geometric defects.

---

### 14 October 2026 — Monorepo Architecture Integration

#### Phase 16: Unified Railway Monorepo Namespace Restructuring
- **Motivation:** To unite track infrastructure generation and train timetabling/simulation under a single repository while preserving 100% of historical Git commits, documentation, and metadata:
  1. *Subdirectory Namespace Isolation:* Relocated all track network files, compilation scripts, visualization tools, and documentation into a dedicated `tracks/` subdirectory.
  2. *Dependency Specification:* Added `requirements.txt` for `matplotlib` and `numpy` visualization tooling and cleaned legacy virtual environments.
  3. *Zero-Data-Loss History Preservation:* Prepared repository tree for non-conflicting Git merge with the `trains` repository via `--allow-unrelated-histories`.

#### Phase 17: Post-Merge Visualization Tooling & Script Robustness
- **Visualization Script Corrections:**
  - `scripts/plot_bilevel_hub.py`: Fixed station legend key lookups from non-existent `yard_5` tracks to `City_3_EW_yard_1_fw` and `City_3_NS_yard_1_fw`, resolving KeyError warnings during schematic generation.
  - *Dynamic Path Resolution:* Upgraded all rendering and generation scripts (`plot_*.py`, `generate_sumo_network.py`) with dynamic root/sibling/subfolder path detection, ensuring they execute reliably from any working directory.
  - *Environment Cleanup:* Removed broken legacy test virtual environment (`test_venv`).

#### Phase 18: Full-System Monorepo Integration & Dynamic Dispatcher Interlocking Validation
- **Dynamic Interlocking Verification:**
  - Validated physical track connectivity and reachability (`findRoute`) against all 19 stations, 8 universal crossovers, the Alpine passing loop, and terminal pockets under dynamic AI dispatcher platform swaps.
  - Confirmed 0 topology errors, 0 switch angle conflicts, 0 collisions, and 0 emergency teleports across continuous 24-hour multi-day simulation stress testing.
  - Preserved standalone track compilation pipelines (`generate_sumo_network.py`, `netconvert`) while seamlessly feeding compiled network XMLs into downstream `trains/` and `dispatcher/` subsystems.

---

### 25 October 2026 — Google Maps-Style Microscopic Railway Geometry & Infrastructure Visualization

#### Phase 19: Scale-Adaptive Track Geometry, X Crossovers, Passing Loops & Buffer Stops
- **Motivation:** Prior frontend canvas rendering flattened complex track topology and clamped stroke width so severely that crossovers, loops, and dead-ends became sub-pixel invisible or overlapped at various zoom levels.
- **Architectural & Visualization Enhancements:**
  1. *Microscopic Geometry Parsing (`backend/core/network_geometry.py`, `backend/schemas/models.py`):*
     - Extracted 23 buffer stops with orientation angles (`angle_deg` via `math.atan2(dy, dx)`), 268 interlocking signals (`rail_signal` junctions), and 31 high-level track feature complexes (8 Double Diamond X Crossovers, 12 Dynamic Passing Loops and Express Thru Bypasses).
     - Serialized all 2,742 lanes into `frontend/public/network_geometry.json` for zero-latency browser rendering.
  2. *Scale-Adaptive Canvas Rendering (`frontend/src/pages/SimulationPage.jsx`):*
     - Replaced hard gauge clamping with scale-adaptive minimum screen pixel widths (`minScreenPx = scale < 0.12 ? 1.6 : (scale < 0.5 ? 1.8 : 2.2)`), guaranteeing tracks never disappear at overview zoom and never bloat or overlap at platform zoom.
     - Implemented authentic railway graphics:
       - **Double-Diamond X Crossovers:** Rendered in vivid Amber/Coral (`#f59e0b` / `#fbbf24`) with switch diamond frogs and intersection points.
       - **Dynamic Passing Loops & Express Thrus:** Highlighted in Emerald Teal (`#14b8a6`) and Electric Cyan (`#00f0ff`).
       - **Buffer Stop Terminating Points:** Authentic hydraulic bumper crossbars with alternating red/white hazard stripes, twin red warning reflectors, and perpendicular orientation.
       - **Railway Signals:** Multi-aspect signal plates with luminous aspect lenses along station throats and crossovers.
  3. *Google Maps Infrastructure Bar & Directory Explorer (`SimulationPage.jsx`, `SimulationPage.css`):*
     - Centered floating glassmorphic infrastructure toolbar with one-click layer filters and real-time element counters (`X Crossovers (488)`, `Passing Loops (76)`, `Buffer Stops (23)`, `Signals (268)`).
     - Railway Infrastructure Directory drawer allowing instant search and smooth camera flight (`zoomToFeature`) directly to any crossover, loop, or dead-end terminus across the network.
     - Floating Feature Inspector HUD card displaying operational specifications (design speed, turnout count, coordinates, and dispatcher operational guidance).
     - Zoom tools upgraded to zoom smoothly around the canvas viewport center.

#### Phase 20: Deep Microscopic Zoom (60x), Dual Parallel Steel Rails & Network Topology Accuracy Clean-Up
- **Deflection Angle & Path Filtering (`backend/core/network_geometry.py`):**
  - Identified 329 internal turnaround/loopback connection lanes synthesized by SUMO `netconvert` with severe deflection angles (> 42°, up to 112.7°) inside station switch throats, which produced jagged polygonal loop artifacts across junctions.
  - Implemented deflection angle threshold (≤ 42°) and path-length ratio filtering (< 1.35× chord distance), pruning artificial loops from 1,966 to 1,637 authentic forward turnouts and crossings.
  - Regenerated clean network geometry: exactly 2,413 lanes, 23 buffer stops, 268 signals, and 31 key track features.
- **Ultra-Deep Microscopic Zoom (Up to 60.0x) (`frontend/src/pages/SimulationPage.jsx`):**
  - Expanded canvas zoom scale limits from previous 4.0/6.0 cap up to 60.0 (10x-15x increase), allowing 1 real-world meter to equal 60 screen pixels.
  - Calibrated quick-zoom presets for passing loops (14.0x), crossovers (12.0x), and buffer stops (24.0x).
- **Photorealistic Track Bed & UIC Dual-Rail Infrastructure:**
  - Standard UIC dual parallel steel rails (1.435 m gauge offset by ±0.7175 m perpendicular to tangents) with gleaming silver railhead strokes (`#f8fafc`).
  - Dark slate ballast bed (3.2 m physical width) with ballast shoulder borders.
  - Individual railroad cross-ties (sleepers) placed periodically along track segments (0.75 m – 1.2 m step).
  - Switch diamond frog plates with gold intersection points at crossover points.
  - Real-world metric scaling for buffer stop bumpers (2.6 m) squarely spanning both rails, and signals (0.7 m × 1.8 m).
- **Viewport Bounding-Box Culling:**
  - Implemented real-time geometric viewport culling (`vpMinX`, `vpMaxX`, `vpMinY`, `vpMaxY`) for high frame rate (60 FPS) rendering during rapid panning and deep zoom.

#### Phase 21: Junction Throat Substructure Isolation, HUD Card Peer Navigation & Clean Map Filter
- **Junction Throat Substructure Isolation (`frontend/src/pages/SimulationPage.jsx`):**
  - *Problem:* In high-density station throats (e.g. `City_1_Throat1`), drawing 3.5m ballast beds and cross-ties (sleepers) for every internal connector lane (`lane.is_internal`) created a massive overlapping grey/slate polygon slab and an unnatural carpet of criss-crossing sleeper hashes pointing in conflicting directions.
  - *Fix:* Restricted ballast beds (dark bed `#090e17` and shoulder borders `#1e293b`) and periodic cross-ties (`#334155`) strictly to continuous running tracks (`!lane.is_internal`).
  - *Clean Switch Turnouts:* Internal switch turnouts now render as clean steel blade connector lines (`#94a3b8`, width 0.2 m) bridging switch departure points cleanly without overlapping ballast slabs or redundant railhead fragments.
  - *Passing Loop Endpoint Cleanup:* Eliminated artificial multi-meter green circles (`ctx.arc`) rendered at passing loop switch nodes, restoring clean turnout geometry.
- **Turnaround Connection Pruning (`backend/core/network_geometry.py`):**
  - Discovered 291 SUMO `netconvert` turnaround connections (`<connection dir="t">`) generating U-turns inside junction throats.
  - Indexed all `dir="t"` connection vias and dropped internal turnaround lanes from the parsed network model, ensuring only physical, forward-branching turnouts and crossings are passed to the frontend.
  - Synchronized `frontend/public/network_geometry.json` (773 KB).
- **Infrastructure Card Peer Navigation (`SimulationPage.jsx`, `SimulationPage.css`):**
  - Added dynamic peer group resolution (`getPeerFeatures`) grouping track features into cyclical categories:
    - *Passing Loops & Express Bypasses* (23 features)
    - *X Crossovers* (8 features)
    - *Buffer Stops* (23 features)
    - *Signals* (268 nodes)
  - Integrated `[ < Prev ] Feature X of Y [ Next > ]` navigation strip into the floating Feature Inspector HUD card.
  - Added keyboard arrow support (`ArrowLeft` / `ArrowRight` / `ArrowUp` / `ArrowDown`) allowing instant cycling through all peer features across the network.
  - Added cyclical click behavior to the top infrastructure toolbar buttons (`Passing Loops`, `X Crossovers`, `Buffer Stops`, `Signals`).
- **Clean Map Filter & Overlay Labels Toggle:**
  - Added `Clean Map` toolbar button (`activeFeatureLayer = 'none'`), de-selecting active features, hiding floating text tags, and presenting the pristine track layout.
  - Added `🏷️ Labels ON / OFF` toggle button (`showOverlayLabels`) in the infrastructure toolbar.
- **Scale-Adaptive Track Widths & Gap Elimination (`SimulationPage.jsx`):**
  - *Problem:* When zoomed out to network overview, storage yards, stabling sidings, terminal reversal pockets, and depot spurs were vanishing into sub-pixel fractions (0.016 px to 0.024 px) because their line widths were clamped with `Math.min(0.8, ...)` and drawn in faint 45% opacity slate. This produced artificial visual gaps where terminal buffer stops appeared to float in empty space.
  - *Fix:* Replaced clamping with non-clamping, scale-adaptive formulas guaranteeing minimum screen pixel widths at all zoom scales (`wYard`, `wPlatform`, `wPocket`, `wSpur`, `wSwitch`).
  - *Corridor 4 & Spur Classification:* Fixed categorization in `backend/core/network_geometry.py` so Corridor 4 (`c4_`) is classified as `regional` and dedicated depot access tracks (`spur_`) are classified as `spur` rather than disappearing under `yard`.
  - *Result:* 100% continuous track connectivity with zero visual dropouts across the entire 30 km network.
- **Interactive Railway Track Legend (`SimulationPage.jsx`, `SimulationPage.css`):**
  - Added an interactive **Railway Network Legend** HUD card accessible via the `Legend` toolbar button.
  - Displays color swatches, line styles, design speeds, and operational descriptions across:
    - *High-Speed Express Trunk* (300 km/h, Electric Cyan)
    - *Regional Passenger Spine* (120 km/h, Deep Amber)
    - *Maintenance Depot Spurs* (80 km/h, Royal Purple)
    - *Passenger Platform Bays* (50 km/h, Glowing Gold)
    - *Stabling & Storage Yards* (20 km/h, Slate Steel)
    - *Reversal Pockets & Tail Tracks* (50 km/h, Mint Green)
    - *Passing Loops & Overtaking* (60 km/h, Emerald Teal)
    - *Double Diamond X Crossovers* (160 km/h, Amber with Gold Diamond plate)
    - *Buffer Stops (Dead Ends)* (0 km/h, Crimson Crossbar with hazard stripes)
    - *Interlocking Signals* (Aspect Lens)
  - Features dynamic positioning that shifts side-by-side with the Feature Focus Card to prevent UI overlap.





---

### 1 November 2026 — Procedural Country-Scale Railway World Generation Engine

#### Phase 22: Modular RailWorld Engine (50 to 600+ Stations, Continuous 4-Track Mainlines & Planar Mesh)
- **Motivation:** The previous network architecture was constrained to a single 902-line monolithic script with 22 hardcoded stations arranged along 4 isolated corridors. Scaling to country density (50 to 600+ stations) required a fundamental architectural transition from manual coordinate tuning to a domain-driven **Procedural Railway World Generation Engine**.
- **Engine Architecture (`tracks/scripts/generator/`):**
  1. *Master Configuration (config.py):* Encapsulates physical track profiles (high-speed 300 km/h, regional 120-160 km/h, commuter 100 km/h, freight 80 km/h, yard 20 km/h) and dynamic bounding box scaling ($W, H \propto \sqrt{N}$).
  2. *Procedural Geography & Settlements (geography.py):*
     - Hierarchical 5-tier settlement synthesis: Megacity Hubs (Tier 1, 8-14 platforms), Regional Cities (Tier 2, 6-8 platforms), Intermediate 4-Track Towns (Tier 3), Metropolitan S-Bahn Commuter Halts (Tier 4, 2 platforms, 220 m length), and Freight Classification Yards (Tier 5, 6-12 tracks).
     - Multi-octave continuous terrain elevation ($z(x, y)$) modeling alpine massifs in the northwest, rolling central foothills, and southern/eastern coastal plains.
     - Preserves the founding 22 historic core stations for backward compatibility while procedurally expanding the nation around them.
  3. *Graph Theory & Planar Mesh Routing (`topology.py`):*
     - Replaces linear tree corridors with a true country mesh using non-crossing segment intersection tests and Kruskal's Minimum Spanning Tree (MST).
     - Adds planar $\beta$-skeleton loop redundancy for secondary regional links and orbital bypasses.
     - Automatically promotes high-centrality inter-city corridors to **Continuous 4-Track Quad Mainlines** (2 dedicated high-speed express tracks at ±2.0m + 2 regional/freight tracks at ±6.5m).
     - Generates S-Bahn radial feeder loops linking commuter halts directly to metropolitan centers.
  4. *Microscopic Civil Engineering & Interlocking (stations.py, corridors.py, junctions.py):*
     - Natural cubic Bezier splines with arc-length parameterized 3D elevation smoothing.
     - Scale-adaptive station throat switch leads eliminating sharp turnout fan angles.
     - Paired 4-switch high-speed universal crossovers (Überleitstellen), double-ended Alpine freight passing loops (Überholgleise), and dead-end buffer stop pocket tracks for cab reversals (Kopfmachen).
  5. *SUMO Exporter & Graph Metadata (sumo_exporter.py):*
     - Generates schema-compliant XMLs: dense_network.nod.xml, dense_network.edg.xml, dense_network.con.xml, and dense_network.add.xml.
     - Serializes complete topological metadata to `tracks/network_data/railway_graph.json` for consumption by downstream services and frontend renderers.
- **Scalability Benchmarks Verified:**
  - *Benchmark Country Scale (N = 50 stations):* 50 settlements, 82 corridors synthesized in ~2 seconds (155 KB nodes, 2.72 MB edges, 601 KB connections, 31 KB platform stops).
  - *National Country Scale (N = 500 stations):* 500 settlements, 808 corridors synthesized in ~20 seconds (1.62 MB nodes, 27.37 MB edges, 5.79 MB connections, 304 KB platform stops, 253 KB topology JSON).
- **Visualization Suite:**
  - Upgraded `tracks/scripts/plot_network.py` with multi-tier scale-adaptive label placement, dual data-source fallback (supporting both compiled dense_network.net.xml and raw edg.xml/dense_network.nod.xml), and high-resolution dark railway preview export to current_network_preview.png.

---

### 1 November 2026 — Corridor-Centric & Regional-Grid Architecture (Orderly 500-Station National Network)

#### Phase 23: Elimination of Mesh Entanglement & Structured Transit Atlas Engineering
- **Motivation:** Following initial procedural mesh generation, visual auditing revealed unconstrained Delaunay loops and alternating radius sawtooth patterns. A national railway system requires realistic structural order: straight multi-track trunk spines, concentric orbital rings, clean perpendicular regional grids, collinear station throat tangents (0° deflection), and radial commuter starbursts.
- **Architectural Enhancements:**
  1. *Corridor-Centric Hierarchy (`tracks/scripts/generator/geography.py`):*
     - **Trans-National 4-Track Quad Trunks (180 km & 130 km):** High-speed 300 km/h express + 160 km/h regional tracks along East-West and North-South spines with continuous 4-track alignment.
     - **Diagonal Expressways:** High-speed corridors connecting alpine passes to southern river maritime gateways.
     - **Capital Orbital Ringbahn (Radius R = 18 km):** 16 stations arranged in a smooth circular orbital loop, linked cyclically (0 -> 1 -> ... -> 15 -> 0) with station angles tangent to the circle (theta + 90 deg).
     - **Intermediate Regional Grid:** Secondary rectangular cross-grid connecting regional hubs with clean 45-degree chamfers.
     - **Metropolitan S-Bahn Commuter Networks:** 8-city radial suburban networks (4-8 radial spokes per city, 4 halts per spoke).
     - **Scenic & Industrial Regional Branch Corridors (Nebenbahnen):** 12 dedicated branch lines terminating at scenic fjords, bays, alpine valleys, and timber ridges, complete with buffer stops (*Kopfmachen*).
     - **Freight Marshalling Hubs:** 8 heavy classification yards positioned parallel to mainline arteries.
  2. *Collinear Throat Tangents & Zero-Curvature Alignment (`tracks/scripts/generator/topology.py`):*
     - Replaced unconstrained Delaunay / planar triangulation with deterministic sequential corridor route sequencing.
     - Guaranteed 0° entrance deflection: station throat vectors match inter-station corridor vectors, eliminating S-bends, loops, and corkscrews.
     - Multi-station intermediate segments are sorted along the corridor vector v = p_end - p_start, ensuring monotonic station-to-station progression.
- **Verification & Deliverables:**
  - Synthesized exactly 500 stations and 511 inter-station corridors in 7.0s.
  - Deliverables updated in `tracks/network_data/`:
    - dense_network.nod.xml (603 KB, 3,450+ nodes)
    - dense_network.edg.xml (11.38 MB, 16,260+ edges)
    - dense_network.con.xml (2.04 MB, microscopic switch connections)
    - dense_network.add.xml (267 KB, passenger platform loops and <trainStop> entries)
    -  `tracks/network_data/railway_graph.json` (211 KB, full topological metadata)
  - Rendered high-performance preview in `tracks/scripts/current_network_preview.png` (2.4s render time), visually confirming an orderly, symmetrical, national transit atlas.

---

### 1 November 2026 — Authentic Organic National Rail Architecture (The Realistic Middle Ground)

#### Phase 24: Realistic Asymmetric Topography & Curving Corridor Engineering
- **Motivation:** User feedback identified that while Phase 23 eliminated tangled mesh loops, the resulting 8-fold radial symmetry was too rigid, sterile, and mathematical (resembling a snowflake or circuit diagram rather than a real nation shaped by geography). A real country rail network (like Germany's DB, Switzerland's SBB, or the UK) requires an organic balance: realistic asymmetric landforms, coastlines, mountain massifs, and river basins, while strictly preserving 0-degree station throat deflection and high-speed multi-track engineering.
- **Architectural Enhancements:**
  1. *Asymmetric National Geography (`tracks/scripts/generator/geography.py`):*
     - **Northwest Alpine Massif:** High mountain passes, Gotthard-style summit terminals, and winding alpine valley descents (Alpine_Summit, Alpine_Junction).
     - **Northern Maritime Coast:** Long sweeping coastal railway serving naval dockyards, container terminals, and fjord towns (Northport_Hub, Bayside_City).
     - **Western Industrial Heartland:** River-mouth port and heavy manufacturing valley corridors (West_Metropolis, Rivermouth_Port).
     - **Southern Delta & Suncoast:** Maritime estuary wetlands and coastal resort promenades (South_Gateway, Suncoast_Metropolis).
     - **Eastern Great Lakes & University Valleys:** Rolling plains and lakefront lines connecting to the continental border (East_Lakes_Capital, Northeast_Junction, East_Border_Terminal).
     - **Central River Basin:** Capital metropolis with an organic elliptical Ringbahn and 5 asymmetric suburban radial lines.
  2. *Curving Catmull-Rom Rail Splines & Collinear Station Tangents (`tracks/scripts/generator/topology.py`):*
     - Multi-point parametric splines allow lines to follow gentle, natural terrain curves (large radius, high-speed alignment).
     - Every station placed along a curve has its throat heading aligned exactly to the local curve tangent (0-degree deflection), preventing corkscrew switch entries.
     - 24 realistic regional branch corridors (*Nebenbahnen*) terminating at scenic peaks, fjords, mines, and river delta wetlands with buffer stops (*Kopfmachen*).
- **Verification & Deliverables:**
  - Synthesized exactly 500 stations and 516 inter-station corridors in 7.8s:
    - 14 Megacity Hubs (Tier 1)
    - 48 Regional Cities (Tier 2)
    - 329 Towns (Tier 3)
    - 101 Suburban S-Bahn Halts (Tier 4)
    - 8 Freight Marshalling Yards (Tier 5)
  - Deliverables updated in `tracks/network_data/`:
    - dense_network.nod.xml (717 KB, 3,840+ nodes)
    - dense_network.edg.xml (13.20 MB, 18,260+ edges)
    - dense_network.con.xml (2.44 MB, microscopic switch connections)
    - dense_network.add.xml (296 KB, passenger platform loops and <trainStop> entries)
    -  `tracks/network_data/railway_graph.json` (223 KB, complete topological metadata)
  - Rendered high-performance preview in `tracks/scripts/current_network_preview.png` (2.5s render time), visually confirming an authentic, living national railway map.

---

### 1 November 2026 — Zero-Conflict Rail Infrastructure (Interchange Hubs, Kreuz Integration, Regional Loops & Stammstrecken)

#### Phase 25: Planar Crossing Resolution, Ringbahn Kreuz Hubs, Redundancy Loops & S-Bahn Stammstrecken
- **Motivation:** Following Phase 24's organic curved railway synthesis, an operational graph audit identified flat line-intersection conflicts (unintegrated line crossings), lack of direct interchange where radial lines intersected the Capital Ringbahn, dead-end branch vulnerabilities without routing redundancy, and isolated radial S-Bahn commuter spokes terminating at central buffers. In world-class railway networks (e.g. Berlin, Tokyo, Munich, Vienna), intersecting lines meet at multi-level interchange hubs, branch termini are looped for circular operational flexibility, and suburban commuter spokes link through the urban center via through-running diameter lines (*Stammstrecken*).
- **Architectural Enhancements:**
  1. *Authoritative National Interchange Junction Stations & Grade-Separated Flyovers (`tracks/scripts/generator/geography.py`, `topology.py`):*
     - Replaced open-country planar track crossings with 5 Authoritative National Interchange Junction Stations:
       - `Junction_Alpine_Midland` (Altdorf-Midland Crossroads Interchange, 6 platforms, 2 pocket tracks)
       - `Junction_North_Crossroads` (Nordmark Grand Interchange, 8 platforms, 4 pocket tracks)
       - `Junction_South_Crossroads` (South Delta Plains Interchange, 6 platforms, 2 pocket tracks)
       - `Junction_East_Crossroads` (Donau-Lakes Crossroads Interchange, 8 platforms, 4 pocket tracks)
       - `Junction_Southwest_Coast` (West Coast Estuary Interchange, 6 platforms, 2 pocket tracks)
     - Implemented grade-separated viaduct flyovers where lines bypass without stopping (e.g. `Diagonal_Bay_To_Capital` flying over `Midland_Central` with $\Delta z = 14.12\text{ m}$ clearance).
     - Rerouted `Branch_Southern_Highlands` eastward into the mountain ridges, resolving overlap with the Suncoast high-speed corridor.
  2. *Integration of Capital Ringbahn with 4-Way Kreuz Interchange Hubs:*
     - Upgraded the 4 cardinal Ringbahn stations into multi-level 4-way interchange hubs modeled after Berlin's Ostkreuz, Nordkreuz (Gesundbrunnen), Westkreuz, and Südkreuz:
       - `Ringkreuz Ost` (Ostkreuz Grand Interchange, $x=9000.0, y=-4000.0$)
       - `Ringkreuz Nord` (Gesundbrunnen Grand Interchange, $x=-8000.0, y=11000.0$)
       - `Ringkreuz West` (Westkreuz Grand Interchange, $x=-25000.0, y=-4000.0$)
       - `Ringkreuz Süd` (Südkreuz Grand Interchange, $x=-8000.0, y=-19000.0$)
     - Each Kreuz hub is equipped with 8 platforms, 4 pocket/yard tracks, 4 high-speed express through-tracks, and double terminal pockets.
     - Radial trunk lines (West Metropolis, Alpine High-Speed Descent, East Lakes, Continental Border, Northport Hub, South Gateway, River Valley, and diagonals) route directly into these Kreuz hubs, eliminating all 14 previous unintegrated Ringbahn crossings.
  3. *Regional Redundancy Loops for Dead-End Branches:*
     - Connected 8 proximate dead-end branch termini into continuous circular regional loop corridors:
       - `Loop_Alpine_Peaks` (`Branch_Glacier_Peak_Terminus` $\leftrightarrow$ `Branch_Matterhorn_View_Terminus`)
       - `Loop_Northport_Harbor` (`Branch_DeepSea_Container_Dock_Terminus` $\leftrightarrow$ `Branch_Naval_Shipyard_Terminus`)
       - `Loop_Rivermouth_Industrial` (`Branch_Estuary_Oil_Refinery_Terminus` $\leftrightarrow$ `Branch_Petrochemical_Dock_Terminus`)
       - `Loop_Suncoast_Riviera` (`Branch_Riviera_Promenade_Terminus` $\leftrightarrow$ `Branch_Cape_Lighthouse_Terminus`)
       - `Loop_Highlands_Vineyards` (`Branch_Southern_Highlands_Terminus` $\leftrightarrow$ `Branch_Vineyard_Hills_Terminus`)
       - `Loop_Southern_Border_Forest` (`Branch_Eastern_Pine_Forest_Terminus` $\leftrightarrow$ `Branch_Continental_Border_Post_Terminus`)
       - `Loop_Northern_Lakes_Customs` (`Branch_Crystal_Lake_Resort_Terminus` $\leftrightarrow$ `Branch_Customs_Logistics_Park_Terminus`)
       - `Loop_Delta_Wetlands` (`Branch_Rhone_Delta_Wetlands_Terminus` $\leftrightarrow$ `Branch_SaltMarsh_Terminal_Terminus`)
     - Eliminated forced dead-end turnarounds, allowing continuous round-trip loop operation and disaster-recovery rerouting.
  4. *Through-Running S-Bahn Diameter Lines (Stammstrecken):*
     - Reconfigured commuter radials to radiate directly from the 4 Kreuz hubs, linked across the central core by dedicated 4-track trunk lines:
       - **S1 North-South Stammstrecke (Nord-Süd-Tunnel):** North Airport $\longleftrightarrow$ Nordkreuz $\longleftrightarrow$ Capital Central NS Viaduct ($z=26\text{ m}$) $\longleftrightarrow$ Südkreuz $\longleftrightarrow$ South Valley.
       - **S2 East-West Stadtbahn Stammstrecke:** West Forest $\longleftrightarrow$ Westkreuz $\longleftrightarrow$ Capital Central EW Stadtbahn ($z=12\text{ m}$) $\longleftrightarrow$ Ostkreuz $\longleftrightarrow$ East Suburbs.
       - **S41/S42 Vollring:** 16-station continuous orbital passenger ring connecting all 4 Kreuz hubs.
     - Full topological and service metadata serialized into `railway_graph.json`.
- **Verification & Deliverables:**
  - Synthesized exactly 500 settlements and 528 inter-station corridors:
    - 14 Megacity Hubs
    - 71 Regional Cities (including 5 National Junction Interchanges and 4 Grand Kreuz Hubs)
    - 260 Intermediate Towns
    - 147 Suburban S-Bahn Commuter Halts
    - 8 Freight Marshalling Yards
  - Interlocking graph verified with 0 flat planar crossing frog conflicts.
  - Deliverables generated in `tracks/network_data/`:
    - `dense_network.nod.xml` (748 KB)
    - `dense_network.edg.xml` (13.76 MB, 18,750 track segments)
    - `dense_network.con.xml` (2.46 MB)
    - `dense_network.add.xml` (317 KB)
    - `railway_graph.json` (231 KB)
  - Rendered high-resolution preview in `tracks/scripts/current_network_preview.png`, confirming prioritized labeling of all Kreuz hubs and interchanges.

## Phase 26: Capacity Signalling, Freight Outer Bypass (GAR), True Kopfbahnhöfe, and Microscopic Track Viewer (2026-11-01)
- **Goal:** Implement and verify four rail infrastructure improvements: (1) Headway-optimized intermediate block signalling, (2) Dedicated Freight Outer Bypass (*Güteraußenring* - GAR) and Triangle Wye hubs, (3) Station realism with True *Kopfbahnhöfe* (terminal stations with buffer aprons), and (4) Standalone interactive microscopic track viewer matching website/backend visualization capabilities.
- **Architectural Enhancements:**
  1. *Capacity & Throughput (Graduated Block Signalling):*
     - Replaced coarse fixed block sizing with operational profile-based block splits in `compute_graduated_block_splits`:
       - S-Bahn Commuter: 350 m – 700 m blocks (calibrated for 90-second minimum headway).
       - Regional Lines: 450 m – 950 m blocks.
       - High-Speed Trunks: 600 m – 1,400 m blocks.
     - Generated explicit in-line pass-through connections in `dense_network.con.xml` at all intermediate block signal nodes (`_fw_b` and `_bw_b`), preventing ambiguous route selection and expanding the interlocking connection matrix to 32,637 connections (31,351 block signal connections).
  2. *Freight & Network Routing (Güteraußenring & Triangle Wyes):*
     - Established the 10-sector 360-degree orbital heavy freight bypass ring (`GAR_Gueter_Aussenring`) routing bulk freight around the Capital metropolitan core and connecting all 8 national freight logistics depots (`Depot_1` to `Depot_8`).
     - Profiled GAR corridors with heavy freight specifications (25.0 m/s max speed, 22.5 t axle load, gentle gradients $\le 12.5$‰).
     - Formalized 5 National Triangle Wye Hubs (`Junction_Alpine_Midland`, `Junction_North_Crossroads`, `Junction_East_Crossroads`, `Junction_South_Crossroads`, `Junction_Southwest_Coast`) enabling non-stop directional turning between radial trunks and the outer orbital bypass.
     - Adjusted `CapSBahn_NorthwestLakes` endpoint waypoint to prevent planar clipping with `Midland_Central_1`, achieving 0 flat crossings across the national network.
  3. *Station Realism (True Kopfbahnhöfe with Buffer Aprons):*
     - Implemented single-throat Kopfbahnhof architecture with physical dead-end buffer stops (*Prellböcke*) and transverse concourse aprons (*Querbahnsteig*).
     - Replaced through-track looping at terminus stations with individual buffer stop nodes (`{station}_buf_{type}_{num}`), explicit buffer turnaround connections, and buffer-stop train stops.
     - Converted 29 terminal stations into True Kopfbahnhöfe (including `East_Border_Terminal` 8-platform Grand Terminal, all 20 S-Bahn commuter spoke terminal halts, and 8 heavy freight logistics yards).
  4. *Microscopic Interactive Network Track Viewer & Geometry Exporter:*
     - Developed `tracks/scripts/export_network_geometry.py` stream-parsing 20,784 microscopic track lanes, switch ladders, buffer stops, and station metadata into `network_geometry.json` (8.38 MB).
     - Synchronized geometry cache to `tracks/network_data/`, `frontend/public/`, and `backend/`.
     - Built standalone high-performance HTML5 Canvas viewer (`tracks/network_viewer.html`) featuring deep pan & zoom (down to 1:1 track sleeper/ballast resolution), category color-coding, station HUD inspector cards, instant autocomplete search & fly-to, preset camera jumps, and legend.
     - Re-rendered static national map preview in `tracks/scripts/current_network_preview.png`.
- **Verification & Deliverables:**
  - 500 settlements synthesized across 528 inter-station corridors.
  - 20,784 microscopic track lanes and 226 physical buffer stop nodes generated in XML deliverables.
  - Exactly 1 2D intersection (`corr_Diagonal_Bay_To_Capital_8` $\leftrightarrow$ `corr_Midland_Central_5`), verified as grade-separated flyover with $\Delta z = 14.12\text{ m}$; 0 flat crossing frog conflicts.
  - Deliverables generated:
    - `dense_network.nod.xml` (869,920 bytes)
    - `dense_network.edg.xml` (14,861,059 bytes)
    - `dense_network.con.xml` (4,069,566 bytes)
    - `dense_network.add.xml` (317,495 bytes)
    - `railway_graph.json` (247,823 bytes)
    - `network_geometry.json` (8,387,892 bytes)
    - `tracks/network_viewer.html`

