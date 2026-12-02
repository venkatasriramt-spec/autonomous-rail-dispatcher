"""
national_map.py
Curated Dense National Railway Macro-Plan across 5 geographically coherent regions:
  1. capital_metro    : Two-level Capital Central Turmbahnhof, 4 Kreuz Turmbahnhöfe,
                        16-stop Orbital Ringbahn, S-Bahn Stammstrecken & radial branches
  2. west_industrial  : West Metropolis, Rhine-Mouth Container Port, Ruhr heavy diesel
                        mining/steel spurs, suburban S-Bahn & double-ended marshalling yards
  3. north_maritime   : Nordhafen Ocean Terminal, Bayside Maritime City, Naval Shipyard,
                        Nordmark Flying Wye, coastal lines & diesel Fjord peninsula
  4. alpine_highlands : Altdorf Junction, Gotthard Base Tunnel (250-300 km/h) + parallel
                        Single-Track Panorama Pass (with passing loops) + Glacier branches
  5. south_east_delta : East Lakes (15kV<->25kV interchange), East Continental Border (25kV
                        Kopfbahnhof), Neustadt, Donau River City, Suncoast & South Delta

Invariants enforced by audit_macro_plan():
- Every station throat port (:back / :front) and every wye leg port accepts AT MOST ONE
  macro corridor (1:1 port attachment -> clean throat ladders, zero 48-edge collisions).
- Every corridor exits and enters within aligned cones (no 180-deg wraparounds).
- Zero unintended flat crossings (all inter-corridor crossings are grade-separated flyovers).
"""

from dataclasses import dataclass, field
from typing import Any, List, Tuple, Dict, Optional
import math

from .terrain import CountryTerrain, DEFAULT_TERRAIN
from .geometry import Point2D, segment_intersection_min_dz


@dataclass
class StationSpec:
    """Macro definition of a station, halt, terminal, or double-ended freight yard."""
    id: str
    name: str
    tier: str                 # megacity | regional_city | town | commuter_halt | freight_yard
    region_id: str
    x: float
    y: float
    z: float
    angle_deg: float          # Axis pointing from back (-u) to front (+u)
    platforms: int = 2
    yards: int = 0
    thru_tracks: int = 0      # 0 or 2 express center through-tracks
    thru_profile: str = "high_speed"
    platform_length_m: float = 420.0
    is_terminal: bool = False         # True Kopfbahnhof (open at 'back' only, buffers at 'front')
    num_pockets: int = 0              # Median reversing pocket tracks (Kehrgleise)
    electrification: str = "15kV_AC"  # "15kV_AC" | "25kV_AC" | "none" | "dual_15_25kV"
    turmbahnhof_group: Optional[str] = None
    corridor_id: Optional[str] = None


@dataclass
class WyeLegSpec:
    """One arm of a flying wye / grade-separated junction."""
    leg_name: str
    out_angle_deg: float      # Outward direction pointing away from junction center
    num_tracks: int = 2
    profile: str = "regional"
    leg_radius_m: float = 1500.0


@dataclass
class JunctionSpec:
    """Macro definition of a flying wye / grade-separated junction outside station throats."""
    id: str
    name: str
    region_id: str
    x: float
    y: float
    z: float
    legs: List[WyeLegSpec]
    connected_pairs: List[Tuple[str, str]]
    grade_separated: bool = True


@dataclass
class IntermediateStopSpec:
    """Intermediate station placed algorithmically at fractional position along a macro corridor."""
    id: str
    name: str
    frac: float
    tier: str = "town"
    platforms: int = 2
    yards: int = 0
    thru_tracks: int = 0
    platform_length_m: float = 360.0
    num_pockets: int = 0


@dataclass
class CorridorSpec:
    """Macro railway corridor connecting two exact ports (station:back/front or junction:leg)."""
    id: str
    name: str
    region_id: str
    from_node: str
    to_node: str
    profile: str
    num_tracks: int = 2
    waypoints: List[Point2D] = field(default_factory=list)
    stops: List[IntermediateStopSpec] = field(default_factory=list)
    prefer_tunnel: bool = False
    elevated_viaduct_offset_m: float = 0.0  # >0 forces smooth elevated flyover clearance
    crossover_spacing_m: float = 7000.0
    passing_loops: int = 0
    bidirectional: bool = True
    line_group: str = "mainline"


@dataclass
class NationalMacroPlan:
    stations: Dict[str, StationSpec]
    junctions: Dict[str, JunctionSpec]
    corridors: List[CorridorSpec]
    turmbahnhof_transfers: List[Dict[str, Any]]


def _angle_deg(dx: float, dy: float) -> float:
    return round(math.degrees(math.atan2(dy, dx)), 2)


def build_national_macro_plan(terrain: CountryTerrain = DEFAULT_TERRAIN) -> NationalMacroPlan:
    stations: Dict[str, StationSpec] = {}
    junctions: Dict[str, JunctionSpec] = {}
    corridors: List[CorridorSpec] = []
    transfers: List[Dict[str, Any]] = []

    def add_stn(s: StationSpec) -> None:
        assert s.id not in stations, f"Duplicate station id: {s.id}"
        stations[s.id] = s

    def add_junc(j: JunctionSpec) -> None:
        assert j.id not in junctions, f"Duplicate junction id: {j.id}"
        junctions[j.id] = j

    def add_corr(c: CorridorSpec) -> None:
        corridors.append(c)

    # =========================================================================
    # 1. CAPITAL METROPOLITAN REGION (capital_metro)
    # =========================================================================
    add_stn(StationSpec(
        id="Capital_Central_EW", name="Capital Central (Lower EW Hall)",
        tier="megacity", region_id="capital_metro",
        x=-8000.0, y=-4000.0, z=12.0, angle_deg=0.0,
        platforms=8, yards=0, thru_tracks=2, thru_profile="high_speed",
        platform_length_m=460.0, num_pockets=2, turmbahnhof_group="Capital_Central"
    ))
    add_stn(StationSpec(
        id="Capital_Central_NS", name="Capital Central (Upper NS Viaduct)",
        tier="megacity", region_id="capital_metro",
        x=-8000.0, y=-4000.0, z=24.0, angle_deg=90.0,
        platforms=8, yards=0, thru_tracks=2, thru_profile="high_speed",
        platform_length_m=460.0, num_pockets=2, turmbahnhof_group="Capital_Central"
    ))
    transfers.append({
        "group": "Capital_Central", "lower": "Capital_Central_EW", "upper": "Capital_Central_NS",
        "type": "turmbahnhof_pedestrian_interchange", "walk_time_s": 240,
    })

    # Capital Central Inner Flying Wyes
    add_junc(JunctionSpec(
        id="Wye_CapCenter_West", name="Tiergarten West Central Wye",
        region_id="capital_metro", x=-14500.0, y=-4000.0, z=12.0,
        legs=[
            WyeLegSpec("west", 180.0, 4, "high_speed", 1100.0),
            WyeLegSpec("east", 0.0, 4, "high_speed", 1100.0),
            WyeLegSpec("north", 52.0, 2, "regional_fast", 1100.0),
        ],
        connected_pairs=[("west", "east"), ("west", "north")]
    ))
    add_junc(JunctionSpec(
        id="Wye_CapCenter_East", name="Ostbahnhof Central Wye",
        region_id="capital_metro", x=-1500.0, y=-4000.0, z=12.0,
        legs=[
            WyeLegSpec("west", 180.0, 4, "high_speed", 1100.0),
            WyeLegSpec("east", 0.0, 4, "high_speed", 1100.0),
            WyeLegSpec("south", -128.0, 2, "regional_fast", 1100.0),
        ],
        connected_pairs=[("west", "east"), ("east", "south")]
    ))
    add_junc(JunctionSpec(
        id="Wye_CapCenter_North", name="Humboldthafen North Viaduct Wye",
        region_id="capital_metro", x=-8000.0, y=2500.0, z=24.0,
        legs=[
            WyeLegSpec("south", -90.0, 4, "high_speed", 1100.0),
            WyeLegSpec("north", 90.0, 4, "high_speed", 1100.0),
            WyeLegSpec("sw", -142.0, 2, "regional_fast", 1100.0),
        ],
        connected_pairs=[("south", "north"), ("north", "sw")]
    ))
    add_junc(JunctionSpec(
        id="Wye_CapCenter_South", name="Gleisdreieck South Viaduct Wye",
        region_id="capital_metro", x=-8000.0, y=-10500.0, z=24.0,
        legs=[
            WyeLegSpec("north", 90.0, 4, "high_speed", 1100.0),
            WyeLegSpec("south", -90.0, 4, "high_speed", 1100.0),
            WyeLegSpec("ne", 38.0, 2, "regional_fast", 1100.0),
        ],
        connected_pairs=[("north", "south"), ("south", "ne")]
    ))

    # 16-Stop Capital Orbital Ringbahn + 4 Turmbahnhof Kreuz Hubs
    cx, cy = -8000.0, -4000.0
    rx, ry = 16500.0, 14500.0
    ring_names_ordered = [
        "Ostkreuz", "Frankfurter Allee", "Landsberger Allee", "Greifswalder Straße",
        "Nordkreuz", "Wedding", "Beusselstraße", "Jungfernheide",
        "Westkreuz", "Halensee", "Bundesplatz", "Innsbrucker Platz",
        "Südkreuz", "Tempelhof", "Neukölln", "Treptower Park",
    ]
    kreuz_cfg = {
        0: ("Ostkreuz", 0.0, "Ostkreuz_Radial"),
        4: ("Nordkreuz", 90.0, "Nordkreuz_Radial"),
        8: ("Westkreuz", 180.0, "Westkreuz_Radial"),
        12: ("Südkreuz", -90.0, "Südkreuz_Radial"),
    }
    for i in range(16):
        theta = i * (2.0 * math.pi / 16.0)
        ox = round(cx + rx * math.cos(theta), 1)
        oy = round(cy + ry * math.sin(theta), 1)
        tx = -rx * math.sin(theta)
        ty = ry * math.cos(theta)
        o_angle = _angle_deg(tx, ty)
        sid = f"Ringbahn_{i+1}"
        if i in kreuz_cfg:
            k_label, rad_angle, rad_id = kreuz_cfg[i]
            add_stn(StationSpec(
                id=sid, name=f"{k_label} (Ringbahn Level)",
                tier="regional_city", region_id="capital_metro",
                x=ox, y=oy, z=12.0, angle_deg=o_angle,
                platforms=4, yards=0, thru_tracks=0,
                platform_length_m=280.0, num_pockets=1, turmbahnhof_group=k_label,
                corridor_id="Ringbahn_Orbital"
            ))
            add_stn(StationSpec(
                id=rad_id, name=f"{k_label} (Mainline Viaduct)",
                tier="regional_city", region_id="capital_metro",
                x=ox, y=oy, z=24.0, angle_deg=rad_angle,
                platforms=6, yards=0, thru_tracks=2, thru_profile="high_speed",
                platform_length_m=420.0, num_pockets=1, turmbahnhof_group=k_label,
            ))
            transfers.append({
                "group": k_label, "lower": sid, "upper": rad_id,
                "type": "turmbahnhof_pedestrian_interchange", "walk_time_s": 180,
            })
        else:
            add_stn(StationSpec(
                id=sid, name=f"S {ring_names_ordered[i]}",
                tier="commuter_halt", region_id="capital_metro",
                x=ox, y=oy, z=12.0, angle_deg=o_angle,
                platforms=2, yards=0, thru_tracks=0,
                platform_length_m=220.0, corridor_id="Ringbahn_Orbital"
            ))

    # Ringbahn-to-Mainline Connecting Wyes (so S-Bahn Ringbahn & radial network are 100% physically unified!)
    # Placed smoothly between Ringbahn_16 -> Ringbahn_1 (SE curve) and Ringbahn_8 -> Ringbahn_9 (NW curve)
    add_junc(JunctionSpec(
        id="Wye_Ringbahn_Ost", name="Ostkreuz Ringbahn Connector Wye",
        region_id="capital_metro", x=8000.0, y=-6800.0, z=12.0,
        legs=[
            WyeLegSpec("south", -112.0, 2, "commuter", 1200.0),
            WyeLegSpec("north", 82.0, 2, "commuter", 1200.0),
            WyeLegSpec("east_conn", 15.0, 2, "commuter", 1200.0),
        ],
        connected_pairs=[("south", "north"), ("south", "east_conn")]
    ))
    add_junc(JunctionSpec(
        id="Wye_Ringbahn_West", name="Westkreuz Ringbahn Connector Wye",
        region_id="capital_metro", x=-24000.0, y=-1200.0, z=12.0,
        legs=[
            WyeLegSpec("north", 68.0, 2, "commuter", 1200.0),
            WyeLegSpec("south", -98.0, 2, "commuter", 1200.0),
            WyeLegSpec("west_conn", -155.0, 2, "commuter", 1200.0),
        ],
        connected_pairs=[("north", "south"), ("north", "west_conn")]
    ))

    for i in range(16):
        if i == 15:
            add_corr(CorridorSpec(
                id="Ringbahn_Seg_16_pre", name="Ringbahn Orbital Sector 16a",
                region_id="capital_metro",
                from_node="Ringbahn_16:front", to_node="Wye_Ringbahn_Ost:south",
                profile="commuter", num_tracks=2, line_group="ringbahn"
            ))
            add_corr(CorridorSpec(
                id="Ringbahn_Seg_16_post", name="Ringbahn Orbital Sector 16b",
                region_id="capital_metro",
                from_node="Wye_Ringbahn_Ost:north", to_node="Ringbahn_1:back",
                profile="commuter", num_tracks=2, line_group="ringbahn"
            ))
        elif i == 7:
            add_corr(CorridorSpec(
                id="Ringbahn_Seg_8_pre", name="Ringbahn Orbital Sector 8a",
                region_id="capital_metro",
                from_node="Ringbahn_8:front", to_node="Wye_Ringbahn_West:north",
                profile="commuter", num_tracks=2, line_group="ringbahn"
            ))
            add_corr(CorridorSpec(
                id="Ringbahn_Seg_8_post", name="Ringbahn Orbital Sector 8b",
                region_id="capital_metro",
                from_node="Wye_Ringbahn_West:south", to_node="Ringbahn_9:back",
                profile="commuter", num_tracks=2, line_group="ringbahn"
            ))
        else:
            add_corr(CorridorSpec(
                id=f"Ringbahn_Seg_{i+1}", name=f"Ringbahn Orbital Sector {i+1}",
                region_id="capital_metro",
                from_node=f"Ringbahn_{i+1}:front",
                to_node=f"Ringbahn_{((i+1)%16)+1}:back",
                profile="commuter", num_tracks=2, line_group="ringbahn"
            ))

    # Outer Ringkreuz Flying Wyes (note: Nordkreuz & Ostkreuz use 1550m legs so HS curves stay >= 280 km/h!)
    add_junc(JunctionSpec(
        id="Wye_Westkreuz_Outer", name="Spandau-Westkreuz Flying Wye",
        region_id="capital_metro", x=-30500.0, y=-4000.0, z=18.0,
        legs=[
            WyeLegSpec("east", 0.0, 4, "high_speed", 1500.0),
            WyeLegSpec("west", 180.0, 4, "high_speed", 1500.0),
            WyeLegSpec("nw", 132.0, 2, "regional_fast", 1400.0),
            WyeLegSpec("sbahn_w", -155.0, 2, "commuter", 1200.0),
            WyeLegSpec("ring_ne", 32.0, 2, "commuter", 1100.0),
        ],
        connected_pairs=[("east", "west"), ("east", "nw"), ("east", "sbahn_w"), ("west", "ring_ne"), ("sbahn_w", "ring_ne")]
    ))
    add_junc(JunctionSpec(
        id="Wye_Ostkreuz_Outer", name="Rummelsburg-Ostkreuz Flying Wye",
        region_id="capital_metro", x=14500.0, y=-4000.0, z=18.0,
        legs=[
            WyeLegSpec("west", 180.0, 4, "high_speed", 1600.0),
            WyeLegSpec("east", 16.0, 4, "high_speed", 1600.0),
            WyeLegSpec("ne", 55.0, 2, "regional", 1300.0),
            WyeLegSpec("sbahn_e", -12.0, 2, "commuter", 1200.0),
            WyeLegSpec("depot_se", -52.0, 2, "freight", 1300.0),
            WyeLegSpec("ring_sw", -152.0, 2, "commuter", 1100.0),
        ],
        connected_pairs=[("west", "east"), ("west", "ne"), ("west", "sbahn_e"), ("west", "depot_se"), ("east", "ring_sw"), ("sbahn_e", "ring_sw")]
    ))
    add_junc(JunctionSpec(
        id="Wye_Nordkreuz_Outer", name="Blankenburg-Nordkreuz Flying Wye",
        region_id="capital_metro", x=-8000.0, y=16500.0, z=18.0,
        legs=[
            WyeLegSpec("south", -90.0, 4, "high_speed", 1600.0),
            WyeLegSpec("north", 62.0, 4, "high_speed", 1600.0),
            WyeLegSpec("nw", 125.0, 2, "regional", 1300.0),
            WyeLegSpec("sbahn_n", 95.0, 2, "commuter", 1200.0),
        ],
        connected_pairs=[("south", "north"), ("south", "nw"), ("south", "sbahn_n")]
    ))
    add_junc(JunctionSpec(
        id="Wye_Südkreuz_Outer", name="Mariendorf-Südkreuz Flying Wye",
        region_id="capital_metro", x=-8000.0, y=-24500.0, z=18.0,
        legs=[
            WyeLegSpec("north", 90.0, 4, "high_speed", 1500.0),
            WyeLegSpec("south", -95.0, 4, "high_speed", 1500.0),
            WyeLegSpec("se", -6.0, 2, "high_speed", 1600.0),
            WyeLegSpec("depot_ne", 45.0, 2, "freight", 1300.0),
            WyeLegSpec("sbahn_s", -58.0, 2, "commuter", 1200.0),
        ],
        connected_pairs=[("north", "south"), ("north", "se"), ("south", "depot_ne"), ("north", "sbahn_s")]
    ))

    # Ringbahn <-> Outer Mainline Connectors (Verbindungskurven!)
    add_corr(CorridorSpec(
        id="Ringbahn_Ost_Curve", name="Ostkreuz Ringbahn Connector Curve",
        region_id="capital_metro", from_node="Wye_Ringbahn_Ost:east_conn", to_node="Wye_Ostkreuz_Outer:ring_sw",
        profile="commuter", num_tracks=2, line_group="chord"
    ))
    add_corr(CorridorSpec(
        id="Ringbahn_West_Curve", name="Westkreuz Ringbahn Connector Curve",
        region_id="capital_metro", from_node="Wye_Westkreuz_Outer:ring_ne", to_node="Wye_Ringbahn_West:west_conn",
        profile="commuter", num_tracks=2, line_group="chord"
    ))

    # Central Quadrant Connectors
    add_corr(CorridorSpec(
        id="Chord_CapCenter_NW", name="Capital Central NW Quadrant Chord",
        region_id="capital_metro", from_node="Wye_CapCenter_West:north", to_node="Wye_CapCenter_North:sw",
        profile="regional_fast", num_tracks=2, line_group="chord"
    ))
    add_corr(CorridorSpec(
        id="Chord_CapCenter_SE", name="Capital Central SE Quadrant Chord",
        region_id="capital_metro", from_node="Wye_CapCenter_East:south", to_node="Wye_CapCenter_South:ne",
        profile="regional_fast", num_tracks=2, line_group="chord"
    ))

    # Stadtbahn & NS Spine inside Capital Metro (4-track Quad!)
    add_corr(CorridorSpec(
        id="Stadtbahn_West_Outer", name="Stadtbahn West (Westkreuz-Tiergarten)",
        region_id="capital_metro", from_node="Westkreuz_Radial:back", to_node="Wye_CapCenter_West:west",
        profile="high_speed", num_tracks=4, line_group="mainline",
        stops=[IntermediateStopSpec("Cap_Charlottenburg", "Berlin-Charlottenburg", 0.50, "town", 4, 0, 2, 340.0)]
    ))
    add_corr(CorridorSpec(
        id="Stadtbahn_West_Inner", name="Stadtbahn West (Tiergarten-Central)",
        region_id="capital_metro", from_node="Wye_CapCenter_West:east", to_node="Capital_Central_EW:back",
        profile="high_speed", num_tracks=4, line_group="mainline",
        stops=[IntermediateStopSpec("Cap_Zoo", "Zoologischer Garten", 0.48, "regional_city", 4, 0, 2, 360.0)]
    ))
    add_corr(CorridorSpec(
        id="Stadtbahn_East_Inner", name="Stadtbahn East (Central-Ostbahnhof)",
        region_id="capital_metro", from_node="Capital_Central_EW:front", to_node="Wye_CapCenter_East:west",
        profile="high_speed", num_tracks=4, line_group="mainline",
        stops=[IntermediateStopSpec("Cap_Alex", "Alexanderplatz", 0.50, "regional_city", 4, 0, 2, 360.0)]
    ))
    add_corr(CorridorSpec(
        id="Stadtbahn_East_Outer", name="Stadtbahn East (Ostbahnhof-Ostkreuz)",
        region_id="capital_metro", from_node="Wye_CapCenter_East:east", to_node="Ostkreuz_Radial:back",
        profile="high_speed", num_tracks=4, line_group="mainline",
        stops=[IntermediateStopSpec("Cap_Warschauer", "Warschauer Straße", 0.50, "town", 4, 0, 2, 340.0)]
    ))

    add_corr(CorridorSpec(
        id="NS_Spine_South_Outer", name="NS Spine South (Südkreuz-Gleisdreieck)",
        region_id="capital_metro", from_node="Südkreuz_Radial:back", to_node="Wye_CapCenter_South:south",
        profile="high_speed", num_tracks=4, line_group="mainline",
        stops=[IntermediateStopSpec("Cap_Yorck", "Yorckstraße", 0.50, "commuter_halt", 2, 0, 2, 260.0)]
    ))
    add_corr(CorridorSpec(
        id="NS_Spine_South_Inner", name="NS Spine South (Gleisdreieck-Central)",
        region_id="capital_metro", from_node="Wye_CapCenter_South:north", to_node="Capital_Central_NS:back",
        profile="high_speed", num_tracks=4, line_group="mainline",
        stops=[IntermediateStopSpec("Cap_Potsdamer", "Potsdamer Platz", 0.50, "regional_city", 4, 0, 2, 340.0)]
    ))
    add_corr(CorridorSpec(
        id="NS_Spine_North_Inner", name="NS Spine North (Central-Humboldthafen)",
        region_id="capital_metro", from_node="Capital_Central_NS:front", to_node="Wye_CapCenter_North:south",
        profile="high_speed", num_tracks=4, line_group="mainline",
        stops=[IntermediateStopSpec("Cap_Friedrich", "Reinickendorfer Straße", 0.50, "commuter_halt", 2, 0, 2, 260.0)]
    ))
    add_corr(CorridorSpec(
        id="NS_Spine_North_Outer", name="NS Spine North (Humboldthafen-Nordkreuz)",
        region_id="capital_metro", from_node="Wye_CapCenter_North:north", to_node="Nordkreuz_Radial:back",
        profile="high_speed", num_tracks=4, line_group="mainline",
        stops=[IntermediateStopSpec("Cap_Gesundbrunnen", "Gesundbrunnen Vorfeld", 0.50, "town", 4, 0, 2, 340.0)]
    ))

    add_corr(CorridorSpec(
        id="Westkreuz_To_OuterWye", name="Westkreuz Outer Approach",
        region_id="capital_metro", from_node="Westkreuz_Radial:front", to_node="Wye_Westkreuz_Outer:east",
        profile="high_speed", num_tracks=4, line_group="mainline"
    ))
    add_corr(CorridorSpec(
        id="Ostkreuz_To_OuterWye", name="Ostkreuz Outer Approach",
        region_id="capital_metro", from_node="Ostkreuz_Radial:front", to_node="Wye_Ostkreuz_Outer:west",
        profile="high_speed", num_tracks=4, line_group="mainline"
    ))
    add_corr(CorridorSpec(
        id="Nordkreuz_To_OuterWye", name="Nordkreuz Outer Approach",
        region_id="capital_metro", from_node="Nordkreuz_Radial:front", to_node="Wye_Nordkreuz_Outer:south",
        profile="high_speed", num_tracks=4, line_group="mainline"
    ))
    add_corr(CorridorSpec(
        id="Südkreuz_To_OuterWye", name="Südkreuz Outer Approach",
        region_id="capital_metro", from_node="Südkreuz_Radial:front", to_node="Wye_Südkreuz_Outer:north",
        profile="high_speed", num_tracks=4, line_group="mainline"
    ))

    # Capital Outer S-Bahn Terminal Spokes (True Kopfbahnhöfe!)
    add_stn(StationSpec(
        id="CapSBahn_West_Term", name="Falkensee S-Bahn Terminal",
        tier="commuter_halt", region_id="capital_metro",
        x=-46000.0, y=-15000.0, z=15.0, angle_deg=-152.0,
        platforms=3, yards=1, platform_length_m=240.0, is_terminal=True
    ))
    add_corr(CorridorSpec(
        id="SBahn_Cap_West", name="S-Bahn West Falkensee Line",
        region_id="capital_metro", from_node="Wye_Westkreuz_Outer:sbahn_w", to_node="CapSBahn_West_Term:back",
        profile="commuter", num_tracks=2, line_group="sbahn",
        stops=[
            IntermediateStopSpec("CapS_W1", "Spandau West", 0.28, "commuter_halt", 2, 0, 0, 220.0),
            IntermediateStopSpec("CapS_W2", "Staaken", 0.56, "commuter_halt", 2, 0, 0, 220.0),
            IntermediateStopSpec("CapS_W3", "Dallgow", 0.80, "commuter_halt", 2, 0, 0, 220.0),
        ]
    ))

    add_stn(StationSpec(
        id="CapSBahn_East_Term", name="Strausberg Nord S-Bahn Terminal",
        tier="commuter_halt", region_id="capital_metro",
        x=32000.0, y=-8000.0, z=16.0, angle_deg=-12.0,
        platforms=3, yards=1, platform_length_m=240.0, is_terminal=True
    ))
    add_corr(CorridorSpec(
        id="SBahn_Cap_East", name="S-Bahn East Strausberg Line",
        region_id="capital_metro", from_node="Wye_Ostkreuz_Outer:sbahn_e", to_node="CapSBahn_East_Term:back",
        profile="commuter", num_tracks=2, line_group="sbahn",
        stops=[
            IntermediateStopSpec("CapS_E1", "Lichtenberg", 0.25, "commuter_halt", 2, 0, 0, 220.0),
            IntermediateStopSpec("CapS_E2", "Mahlsdorf", 0.54, "commuter_halt", 2, 0, 0, 220.0),
            IntermediateStopSpec("CapS_E3", "Hoppegarten", 0.80, "commuter_halt", 2, 0, 0, 220.0),
        ]
    ))

    # Airport S-Bahn terminates cleanly at BER Airport South of GAR Midland viaduct (avoiding crossing!)
    add_stn(StationSpec(
        id="CapSBahn_Airport_Term", name="Capital Airport BER Terminal",
        tier="regional_city", region_id="capital_metro",
        x=-8500.0, y=24500.0, z=16.0, angle_deg=92.0,
        platforms=4, yards=2, platform_length_m=340.0, is_terminal=True
    ))
    add_corr(CorridorSpec(
        id="SBahn_Cap_NorthAirport", name="Capital Airport Express Line",
        region_id="capital_metro", from_node="Wye_Nordkreuz_Outer:sbahn_n", to_node="CapSBahn_Airport_Term:back",
        profile="commuter", num_tracks=2, line_group="sbahn",
        stops=[
            IntermediateStopSpec("CapS_N1", "Pankow Nord", 0.35, "commuter_halt", 2, 0, 0, 220.0),
            IntermediateStopSpec("CapS_N2", "Karow", 0.70, "commuter_halt", 2, 0, 0, 220.0),
        ]
    ))

    add_stn(StationSpec(
        id="CapSBahn_South_Term", name="Teltow-Königs Wusterhausen S-Bahn Terminal",
        tier="commuter_halt", region_id="capital_metro",
        x=4000.0, y=-42000.0, z=15.0, angle_deg=-58.0,
        platforms=3, yards=1, platform_length_m=240.0, is_terminal=True
    ))
    add_corr(CorridorSpec(
        id="SBahn_Cap_South", name="S-Bahn South Teltow Line",
        region_id="capital_metro", from_node="Wye_Südkreuz_Outer:sbahn_s", to_node="CapSBahn_South_Term:back",
        profile="commuter", num_tracks=2, line_group="sbahn",
        stops=[
            IntermediateStopSpec("CapS_S1", "Lankwitz", 0.28, "commuter_halt", 2, 0, 0, 220.0),
            IntermediateStopSpec("CapS_S2", "Lichterfelde Süd", 0.56, "commuter_halt", 2, 0, 0, 220.0),
            IntermediateStopSpec("CapS_S3", "Teltow Stadt", 0.80, "commuter_halt", 2, 0, 0, 220.0),
        ]
    ))

    # Double-Ended Capital Classification Yard (outside Ringbahn, linking Ostkreuz <-> Südkreuz!)
    add_stn(StationSpec(
        id="Depot_Capital", name="Rummelsburg Marshalling & ICE Depot",
        tier="freight_yard", region_id="capital_metro",
        x=18000.0, y=-15000.0, z=14.0, angle_deg=-118.0,
        platforms=0, yards=8, platform_length_m=720.0, is_terminal=False
    ))
    add_corr(CorridorSpec(
        id="Chord_Ost_To_DepotCap", name="Rummelsburg Yard North Lead",
        region_id="capital_metro", from_node="Wye_Ostkreuz_Outer:depot_se", to_node="Depot_Capital:back",
        profile="freight", num_tracks=2, line_group="gar"
    ))
    add_corr(CorridorSpec(
        id="Chord_DepotCap_To_Sued", name="Rummelsburg Yard South Lead",
        region_id="capital_metro", from_node="Depot_Capital:front", to_node="Wye_Südkreuz_Outer:depot_ne",
        profile="freight", num_tracks=2, line_group="gar",
        waypoints=[(6500.0, -18500.0)]
    ))

    # =========================================================================
    # 2. WEST INDUSTRIAL & RHINE ESTUARY (west_industrial)
    # =========================================================================
    add_stn(StationSpec(
        id="West_Metropolis", name="West Industrial Metropolis Hbf",
        tier="megacity", region_id="west_industrial",
        x=-70000.0, y=-8000.0, z=18.0, angle_deg=186.0,
        platforms=8, yards=2, thru_tracks=2, thru_profile="high_speed",
        platform_length_m=450.0, num_pockets=2
    ))
    add_junc(JunctionSpec(
        id="Wye_West_East", name="Duisburg-West Midland Flying Wye",
        region_id="west_industrial", x=-57000.0, y=-8000.0, z=17.0,
        legs=[
            WyeLegSpec("east", 0.0, 4, "high_speed", 1600.0),
            WyeLegSpec("west", 180.0, 4, "high_speed", 1600.0),
            WyeLegSpec("ne", 52.0, 2, "freight", 1500.0),
            WyeLegSpec("se", -42.0, 1, "freight_diesel", 1200.0),
        ],
        connected_pairs=[("east", "west"), ("west", "ne"), ("west", "se")]
    ))
    add_junc(JunctionSpec(
        id="Wye_West_Port", name="Rhine-West Estuary Flying Wye",
        region_id="west_industrial", x=-81500.0, y=-10500.0, z=10.0,
        legs=[
            WyeLegSpec("east", 12.0, 4, "high_speed", 1600.0),
            WyeLegSpec("sw", -94.0, 4, "high_speed", 1600.0),
            WyeLegSpec("north", 78.0, 2, "regional", 1400.0),
            WyeLegSpec("yard_sw", -140.0, 2, "freight", 1400.0),
            WyeLegSpec("sbahn_nw", 155.0, 2, "commuter", 1200.0),
        ],
        connected_pairs=[("east", "sw"), ("sw", "north"), ("east", "yard_sw"), ("east", "sbahn_nw")]
    ))
    add_junc(JunctionSpec(
        id="Wye_Southwest_Estuary", name="Rhine-Mouth South Estuary Wye",
        region_id="west_industrial", x=-79500.0, y=-34500.0, z=6.0,
        legs=[
            WyeLegSpec("nw", 156.0, 2, "regional_fast", 1400.0),
            WyeLegSpec("ne", 82.0, 4, "high_speed", 1500.0),
            WyeLegSpec("yard_n", 115.0, 2, "freight", 1400.0),
            WyeLegSpec("se", -25.0, 2, "freight", 1500.0),
            WyeLegSpec("south_w", -115.0, 1, "freight_diesel", 1200.0),
            WyeLegSpec("south_e", -58.0, 1, "freight_diesel", 1200.0),
        ],
        connected_pairs=[
            ("nw", "ne"), ("nw", "se"), ("ne", "se"),
            ("yard_n", "se"), ("yard_n", "south_w"),
            ("ne", "south_w"), ("ne", "south_e"), ("nw", "south_e")
        ]
    ))
    add_stn(StationSpec(
        id="Rivermouth_Port", name="Rhine-Mouth Container Terminal",
        tier="megacity", region_id="west_industrial",
        x=-90000.0, y=-30000.0, z=3.5, angle_deg=155.0,
        platforms=6, yards=4, thru_tracks=0, platform_length_m=440.0, is_terminal=True
    ))
    add_stn(StationSpec(
        id="Depot_West_Steel", name="Ruhr Heavy Steel & Coal Yard",
        tier="freight_yard", region_id="west_industrial",
        x=-51000.0, y=5000.0, z=20.0, angle_deg=48.0,
        platforms=0, yards=10, platform_length_m=760.0, is_terminal=False
    ))
    add_stn(StationSpec(
        id="Depot_Rhine_Port", name="Rhine-Mouth Intermodal Marshalling Yard",
        tier="freight_yard", region_id="west_industrial",
        x=-84000.0, y=-23500.0, z=5.0, angle_deg=-75.0,
        platforms=0, yards=8, platform_length_m=740.0, is_terminal=False
    ))

    # West Metropolis Suburban S-Bahn Line
    add_stn(StationSpec(
        id="WestS_Krefeld_Term", name="Krefeld Rhine S-Bahn Terminal",
        tier="commuter_halt", region_id="west_industrial",
        x=-96000.0, y=-5000.0, z=8.0, angle_deg=155.0,
        platforms=3, yards=1, platform_length_m=240.0, is_terminal=True
    ))
    add_corr(CorridorSpec(
        id="SBahn_West_Krefeld", name="West Metro S-Bahn Rhine Line",
        region_id="west_industrial", from_node="Wye_West_Port:sbahn_nw", to_node="WestS_Krefeld_Term:back",
        profile="commuter", num_tracks=2, line_group="sbahn",
        stops=[
            IntermediateStopSpec("WestS_Mülheim", "Mülheim Hafen", 0.35, "commuter_halt", 2, 0, 0, 220.0),
            IntermediateStopSpec("WestS_Moers", "Moers", 0.70, "commuter_halt", 2, 0, 0, 220.0),
        ]
    ))

    # Unelectrified Diesel Industrial & Mining Spurs
    add_stn(StationSpec(
        id="Ruhr_Mining_Term", name="Ruhr Coal & Ore Basin Terminal",
        tier="town", region_id="west_industrial",
        x=-44000.0, y=-22000.0, z=22.0, angle_deg=-42.0,
        platforms=2, yards=4, platform_length_m=680.0, is_terminal=True, electrification="none"
    ))
    add_corr(CorridorSpec(
        id="Spur_Ruhr_Mining", name="Ruhr Diesel Heavy Ore Branch",
        region_id="west_industrial", from_node="Wye_West_East:se", to_node="Ruhr_Mining_Term:back",
        profile="freight_diesel", num_tracks=1, passing_loops=1, line_group="branch",
        stops=[
            IntermediateStopSpec("Ruhr_Essen_Mine", "Essen Zollverein", 0.34, "town", 2, 2, 0, 340.0),
            IntermediateStopSpec("Ruhr_Bochum_Mine", "Bochum Colliery", 0.68, "town", 2, 2, 0, 360.0),
        ]
    ))

    # Port Refinery Diesel Freight Loop (cleanly oriented angles!)
    add_stn(StationSpec(
        id="Port_Oil_Refinery", name="Estuary Oil Refinery Dock",
        tier="town", region_id="west_industrial",
        x=-91000.0, y=-47000.0, z=3.0, angle_deg=-70.0,
        platforms=1, yards=4, platform_length_m=640.0, is_terminal=False, electrification="none"
    ))
    add_stn(StationSpec(
        id="Port_Chem_Dock", name="Petrochemical Freight Quay",
        tier="town", region_id="west_industrial",
        x=-75000.0, y=-49000.0, z=3.0, angle_deg=48.0,
        platforms=1, yards=4, platform_length_m=640.0, is_terminal=False, electrification="none"
    ))
    add_corr(CorridorSpec(
        id="Loop_Port_West", name="Estuary Refinery West Spur",
        region_id="west_industrial", from_node="Wye_Southwest_Estuary:south_w", to_node="Port_Oil_Refinery:back",
        profile="freight_diesel", num_tracks=1, passing_loops=1, line_group="branch"
    ))
    add_corr(CorridorSpec(
        id="Loop_Port_Cross", name="Petrochemical Quay Connector",
        region_id="west_industrial", from_node="Port_Oil_Refinery:front", to_node="Port_Chem_Dock:back",
        profile="freight_diesel", num_tracks=1, passing_loops=0, line_group="branch"
    ))
    add_corr(CorridorSpec(
        id="Loop_Port_Return", name="Estuary Quay Return",
        region_id="west_industrial", from_node="Port_Chem_Dock:front", to_node="Wye_Southwest_Estuary:south_e",
        profile="freight_diesel", num_tracks=1, passing_loops=0, line_group="branch"
    ))

    # West Mainline Segments (4-Track Quad!)
    add_corr(CorridorSpec(
        id="EW_West_Trunk", name="Western High-Speed Corridor (Westkreuz-Duisburg)",
        region_id="west_industrial", from_node="Wye_Westkreuz_Outer:west", to_node="Wye_West_East:east",
        profile="high_speed", num_tracks=4, line_group="mainline",
        stops=[
            IntermediateStopSpec("Brandenburg_Hbf", "Brandenburg an der Havel", 0.25, "regional_city", 4, 2, 2, 420.0),
            IntermediateStopSpec("Genthin_West", "Genthin", 0.50, "town", 2, 1, 2, 340.0),
            IntermediateStopSpec("Magdeburg_Ost", "Magdeburg Hbf", 0.74, "regional_city", 4, 2, 2, 420.0),
            IntermediateStopSpec("Helmstedt_West", "Helmstedt", 0.89, "town", 2, 1, 2, 340.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="EW_WestMetro_Link", name="West Metropolis Approach",
        region_id="west_industrial", from_node="Wye_West_East:west", to_node="West_Metropolis:back",
        profile="high_speed", num_tracks=4, line_group="mainline"
    ))
    add_corr(CorridorSpec(
        id="EW_WestMetro_To_PortWye", name="West Metro-Estuary Trunk",
        region_id="west_industrial", from_node="West_Metropolis:front", to_node="Wye_West_Port:east",
        profile="high_speed", num_tracks=4, line_group="mainline",
        stops=[IntermediateStopSpec("Oberhausen_West", "Oberhausen", 0.50, "town", 2, 1, 2, 340.0)]
    ))
    add_corr(CorridorSpec(
        id="EW_Port_Approach", name="Rhine-Mouth High-Speed Spur",
        region_id="west_industrial", from_node="Wye_West_Port:sw", to_node="Wye_Southwest_Estuary:ne",
        profile="high_speed", num_tracks=4, line_group="mainline",
        stops=[IntermediateStopSpec("Venlo_Rhein", "Venlo Bridge", 0.50, "town", 2, 1, 2, 340.0)]
    ))
    add_corr(CorridorSpec(
        id="EW_Port_Terminal_In", name="Rhine-Mouth Port Terminal Lead",
        region_id="west_industrial", from_node="Wye_Southwest_Estuary:nw", to_node="Rivermouth_Port:back",
        profile="regional_fast", num_tracks=2, line_group="mainline"
    ))
    add_corr(CorridorSpec(
        id="Freight_Port_Depot_Link", name="Port Intermodal Freight Chord",
        region_id="west_industrial", from_node="Wye_West_Port:yard_sw", to_node="Depot_Rhine_Port:back",
        profile="freight", num_tracks=2, line_group="gar"
    ))
    add_corr(CorridorSpec(
        id="Freight_Depot_Port_Exit", name="Port Yard South Chord",
        region_id="west_industrial", from_node="Depot_Rhine_Port:front", to_node="Wye_Southwest_Estuary:yard_n",
        profile="freight", num_tracks=2, line_group="gar"
    ))
    add_corr(CorridorSpec(
        id="GAR_West_Steel_In", name="Ruhr Steel Yard South Lead",
        region_id="west_industrial", from_node="Wye_West_East:ne", to_node="Depot_West_Steel:back",
        profile="freight", num_tracks=2, line_group="gar"
    ))

    # =========================================================================
    # 3. ALPINE MASSIF & GOTTHARD PASS (alpine_highlands - Held-Out Test Region!)
    # =========================================================================
    add_junc(JunctionSpec(
        id="Wye_Alpine_Midland", name="Altdorf-Midland Flying Crossroads",
        region_id="alpine_highlands", x=-35000.0, y=22000.0, z=28.0,
        legs=[
            WyeLegSpec("se", -52.0, 2, "regional_fast", 1500.0),
            WyeLegSpec("nw", 132.0, 2, "high_speed", 1600.0),
            WyeLegSpec("sw", -132.0, 2, "freight", 1500.0),
            WyeLegSpec("east", 12.0, 2, "freight", 1500.0),
        ],
        connected_pairs=[("se", "nw"), ("sw", "nw"), ("sw", "east"), ("nw", "east")]
    ))
    add_stn(StationSpec(
        id="Altdorf_Junction", name="Altdorf Alpine Hub",
        tier="megacity", region_id="alpine_highlands",
        x=-56000.0, y=48000.0, z=84.0, angle_deg=135.0,
        platforms=8, yards=4, thru_tracks=2, thru_profile="high_speed",
        platform_length_m=440.0, num_pockets=2
    ))
    add_junc(JunctionSpec(
        id="Wye_Altdorf_South", name="Erstfeld-Altdorf Valley Wye",
        region_id="alpine_highlands", x=-50000.0, y=42000.0, z=68.0,
        legs=[
            WyeLegSpec("nw", 135.0, 2, "high_speed", 1500.0),
            WyeLegSpec("se", -45.0, 2, "high_speed", 1500.0),
            WyeLegSpec("sw", -115.0, 2, "freight", 1400.0),
            WyeLegSpec("ne", 52.0, 2, "regional_fast", 1400.0),
        ],
        connected_pairs=[("nw", "se"), ("nw", "sw"), ("se", "ne")]
    ))
    add_junc(JunctionSpec(
        id="Wye_Altdorf_North", name="Gotthard North Portal Wye",
        region_id="alpine_highlands", x=-61000.0, y=53000.0, z=92.0,
        legs=[
            WyeLegSpec("se", -45.0, 2, "high_speed", 1500.0),
            WyeLegSpec("nw_tunnel", 135.0, 2, "high_speed", 1600.0),
            WyeLegSpec("north_pass", 82.0, 1, "regional", 1200.0),
            WyeLegSpec("west_gorge", 172.0, 1, "branch", 1000.0),
        ],
        connected_pairs=[("se", "nw_tunnel"), ("se", "north_pass"), ("se", "west_gorge")]
    ))
    add_junc(JunctionSpec(
        id="Wye_Gotthard_South", name="Göschenen Summit Junction",
        region_id="alpine_highlands", x=-71000.0, y=63000.0, z=112.0,
        legs=[
            WyeLegSpec("se_tunnel", -45.0, 2, "high_speed", 1500.0),
            WyeLegSpec("east_pass", 25.0, 1, "regional", 1200.0),
            WyeLegSpec("nw", 135.0, 2, "high_speed", 1500.0),
        ],
        connected_pairs=[("se_tunnel", "nw"), ("east_pass", "nw")]
    ))
    add_stn(StationSpec(
        id="Gotthard_Summit", name="Gotthard Alpine Summit Hub",
        tier="megacity", region_id="alpine_highlands",
        x=-76500.0, y=68500.0, z=118.0, angle_deg=135.0,
        platforms=6, yards=4, thru_tracks=2, thru_profile="high_speed",
        platform_length_m=420.0, num_pockets=2
    ))
    add_stn(StationSpec(
        id="Depot_Alpine_Ore", name="Altdorf Alpine Freight & Banker Yard",
        tier="freight_yard", region_id="alpine_highlands",
        x=-59000.0, y=35000.0, z=54.0, angle_deg=45.0,
        platforms=0, yards=6, platform_length_m=700.0, is_terminal=False
    ))

    # Alpine Connections
    add_corr(CorridorSpec(
        id="Cap_To_AlpineMidland", name="Capital-Midland Diagonal Trunk",
        region_id="alpine_highlands", from_node="Wye_Westkreuz_Outer:nw", to_node="Wye_Alpine_Midland:se",
        profile="regional_fast", num_tracks=2, line_group="mainline",
        stops=[
            IntermediateStopSpec("Falkensee_Nord", "Brieselang", 0.32, "town", 2, 0, 0, 300.0),
            IntermediateStopSpec("Nauen_Havelland", "Nauen", 0.65, "town", 2, 1, 2, 340.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="GAR_West_AlpineMidland", name="GAR West-Midland Freight Bypass",
        region_id="alpine_highlands", from_node="Depot_West_Steel:front", to_node="Wye_Alpine_Midland:sw",
        profile="freight", num_tracks=2, line_group="gar",
        stops=[
            IntermediateStopSpec("Tangermünde_Elbe", "Tangermünde", 0.34, "town", 2, 1, 0, 340.0),
            IntermediateStopSpec("Stendal_Freight", "Stendal Güterbf", 0.68, "town", 2, 2, 0, 680.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="Alpine_Descent", name="Alpine Midland-Erstfeld Trunk",
        region_id="alpine_highlands", from_node="Wye_Alpine_Midland:nw", to_node="Wye_Altdorf_South:se",
        profile="high_speed", num_tracks=2, line_group="mainline",
        stops=[
            IntermediateStopSpec("Zug_See", "Zug Lake", 0.25, "town", 2, 1, 2, 340.0),
            IntermediateStopSpec("Schwyz_Tal", "Schwyz Tal", 0.52, "town", 2, 1, 2, 360.0),
            IntermediateStopSpec("Flüelen_See", "Flüelen Lake", 0.78, "regional_city", 4, 1, 2, 400.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="Altdorf_South_Approach", name="Altdorf South Approach",
        region_id="alpine_highlands", from_node="Wye_Altdorf_South:nw", to_node="Altdorf_Junction:back",
        profile="high_speed", num_tracks=2, line_group="mainline"
    ))
    add_corr(CorridorSpec(
        id="Altdorf_North_Approach", name="Altdorf North Approach",
        region_id="alpine_highlands", from_node="Altdorf_Junction:front", to_node="Wye_Altdorf_North:se",
        profile="high_speed", num_tracks=2, line_group="mainline"
    ))
    add_corr(CorridorSpec(
        id="Gotthard_Base_Tunnel", name="Gotthard Base Tunnel (NEAT)",
        region_id="alpine_highlands", from_node="Wye_Altdorf_North:nw_tunnel", to_node="Wye_Gotthard_South:se_tunnel",
        profile="high_speed", num_tracks=2, prefer_tunnel=True, line_group="mainline"
    ))
    add_corr(CorridorSpec(
        id="Gotthard_Panorama_Pass", name="Gotthard Old Panorama Line (Single-Track)",
        region_id="alpine_highlands", from_node="Wye_Altdorf_North:north_pass", to_node="Wye_Gotthard_South:east_pass",
        profile="regional", num_tracks=1, passing_loops=1, line_group="regional",
        waypoints=[(-56000.0, 64000.0), (-62500.0, 71000.0)],
        stops=[
            IntermediateStopSpec("Gurtnellen_Pass", "Gurtnellen", 0.28, "commuter_halt", 2, 0, 0, 240.0),
            IntermediateStopSpec("Wassen_Spiral", "Wassen Bergstation", 0.54, "town", 2, 0, 0, 260.0),
            IntermediateStopSpec("Göschenen_Pass", "Göschenen", 0.80, "town", 2, 1, 0, 280.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="Gotthard_Summit_Approach", name="Gotthard Summit Portal Approach",
        region_id="alpine_highlands", from_node="Wye_Gotthard_South:nw", to_node="Gotthard_Summit:back",
        profile="high_speed", num_tracks=2, line_group="mainline"
    ))
    add_corr(CorridorSpec(
        id="West_Foothill_South", name="Rhine Foothill Freight & Regional",
        region_id="alpine_highlands", from_node="Wye_West_Port:north", to_node="Depot_Alpine_Ore:back",
        profile="regional", num_tracks=2, line_group="regional",
        waypoints=[(-74000.0, 14000.0), (-67000.0, 26000.0)],
        stops=[
            IntermediateStopSpec("Karlsruhe_West", "Karlsruhe Rhein", 0.25, "regional_city", 4, 1, 0, 380.0),
            IntermediateStopSpec("Offenburg_Tal", "Offenburg", 0.52, "town", 2, 1, 0, 320.0),
            IntermediateStopSpec("Freiburg_Rhein", "Freiburg im Breisgau", 0.78, "regional_city", 4, 2, 0, 380.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="West_Foothill_North", name="Alpine Ore Yard-Erstfeld Link",
        region_id="alpine_highlands", from_node="Depot_Alpine_Ore:front", to_node="Wye_Altdorf_South:sw",
        profile="freight", num_tracks=2, line_group="gar"
    ))

    # Unelectrified Alpine Scenic & Ore Branches
    add_stn(StationSpec(
        id="Glacier_Peak_Term", name="Glacier Peak Alpine Terminal",
        tier="town", region_id="alpine_highlands",
        x=-90000.0, y=81000.0, z=146.0, angle_deg=135.0,
        platforms=2, yards=1, platform_length_m=240.0, is_terminal=True, electrification="none"
    ))
    add_corr(CorridorSpec(
        id="Branch_Glacier_Peak", name="Glacier Peak Scenic Diesel Line",
        region_id="alpine_highlands", from_node="Gotthard_Summit:front", to_node="Glacier_Peak_Term:back",
        profile="branch", num_tracks=1, passing_loops=1, line_group="branch",
        stops=[IntermediateStopSpec("Andermatt_Berg", "Andermatt Berg", 0.50, "commuter_halt", 2, 0, 0, 220.0)]
    ))

    add_stn(StationSpec(
        id="SilverMine_Gorge_Term", name="SilverMine Gorge Ore Terminal",
        tier="town", region_id="alpine_highlands",
        x=-83000.0, y=46000.0, z=110.0, angle_deg=-165.0,
        platforms=2, yards=2, platform_length_m=320.0, is_terminal=True, electrification="none"
    ))
    add_corr(CorridorSpec(
        id="Branch_SilverMine_Gorge", name="SilverMine Gorge Diesel Branch",
        region_id="alpine_highlands", from_node="Wye_Altdorf_North:west_gorge", to_node="SilverMine_Gorge_Term:back",
        profile="branch", num_tracks=1, passing_loops=1, line_group="branch",
        stops=[IntermediateStopSpec("Uri_Gorge", "Uri Valley Halt", 0.52, "commuter_halt", 2, 0, 0, 220.0)]
    ))

    # =========================================================================
    # 4. NORTH MARITIME COAST & PORTS (north_maritime)
    # =========================================================================
    # Add Wye_Kremmen on Diagonal_Bay_Capital / GAR intersection so BOTH connect & stay grade-separated!
    add_junc(JunctionSpec(
        id="Wye_Kremmen", name="Prignitz-Kremmen Flying Crossroads",
        region_id="north_maritime", x=-20500.0, y=35500.0, z=22.0,
        legs=[
            WyeLegSpec("se", -52.0, 2, "regional", 1400.0),
            WyeLegSpec("nw", 128.0, 2, "regional", 1400.0),
            WyeLegSpec("sw", -158.0, 2, "freight", 1400.0),
            WyeLegSpec("ne", -12.0, 2, "freight", 1400.0),
        ],
        connected_pairs=[("se", "nw"), ("sw", "ne"), ("nw", "ne")]
    ))
    add_junc(JunctionSpec(
        id="Wye_Nordmark", name="Nordmark Grand Flying Crossroads",
        region_id="north_maritime", x=2500.0, y=30000.0, z=20.0,
        legs=[
            WyeLegSpec("south", -115.0, 4, "high_speed", 1600.0),
            WyeLegSpec("north", 75.0, 4, "high_speed", 1600.0),
            WyeLegSpec("west", 168.0, 2, "freight", 1500.0),
            WyeLegSpec("east", 24.0, 2, "freight", 1500.0),
        ],
        connected_pairs=[("south", "north"), ("west", "east"), ("south", "east"), ("north", "west")]
    ))
    add_junc(JunctionSpec(
        id="Wye_Bayside_West", name="Bayside West Approach Wye",
        region_id="north_maritime", x=-38500.0, y=61500.0, z=10.0,
        legs=[
            WyeLegSpec("ne", 28.0, 2, "regional_fast", 1400.0),
            WyeLegSpec("sw", -125.0, 2, "regional_fast", 1400.0),
            WyeLegSpec("se", -45.0, 2, "regional", 1400.0),
        ],
        connected_pairs=[("sw", "ne"), ("se", "ne")]
    ))
    add_stn(StationSpec(
        id="Bayside_City", name="Bayside Maritime City Hbf",
        tier="megacity", region_id="north_maritime",
        x=-33000.0, y=64500.0, z=8.0, angle_deg=25.0,
        platforms=6, yards=2, thru_tracks=2, thru_profile="regional_fast",
        platform_length_m=420.0, num_pockets=1
    ))
    add_junc(JunctionSpec(
        id="Wye_Bayside_East", name="Bayside East Coastal Wye",
        region_id="north_maritime", x=-27500.0, y=66500.0, z=8.0,
        legs=[
            WyeLegSpec("sw", -155.0, 2, "regional_fast", 1400.0),
            WyeLegSpec("east", 5.0, 2, "regional_fast", 1400.0),
            WyeLegSpec("nw", 138.0, 1, "branch", 1200.0),
        ],
        connected_pairs=[("sw", "east"), ("east", "nw")]
    ))
    add_junc(JunctionSpec(
        id="Wye_Northport_South", name="Nordhafen Maritime Flying Wye",
        region_id="north_maritime", x=12000.0, y=62000.0, z=7.0,
        legs=[
            WyeLegSpec("south", -90.0, 4, "high_speed", 1500.0),
            WyeLegSpec("north", 90.0, 4, "high_speed", 1500.0),
            WyeLegSpec("west", 172.0, 2, "regional_fast", 1400.0),
            WyeLegSpec("se", -25.0, 2, "freight", 1400.0),
            WyeLegSpec("sbahn_ne", 32.0, 2, "commuter", 1200.0),
        ],
        connected_pairs=[("south", "north"), ("west", "north"), ("west", "se"), ("north", "se"), ("south", "sbahn_ne")]
    ))
    add_stn(StationSpec(
        id="Northport_Hub", name="Nordhafen Ocean Terminal",
        tier="megacity", region_id="north_maritime",
        x=12000.0, y=73500.0, z=4.5, angle_deg=90.0,
        platforms=8, yards=4, thru_tracks=0,
        platform_length_m=450.0, is_terminal=True
    ))
    add_stn(StationSpec(
        id="Depot_Northport", name="Nordhafen Container Classification Yard",
        tier="freight_yard", region_id="north_maritime",
        x=24000.0, y=66000.0, z=4.5, angle_deg=-30.0,
        platforms=0, yards=8, platform_length_m=740.0, is_terminal=False
    ))

    # Northport S-Bahn Baltic Resort Branch
    add_stn(StationSpec(
        id="NorthS_Warnemünde_Term", name="Warnemünde Ferry S-Bahn Terminal",
        tier="commuter_halt", region_id="north_maritime",
        x=32000.0, y=79000.0, z=4.0, angle_deg=38.0,
        platforms=3, yards=1, platform_length_m=240.0, is_terminal=True
    ))
    add_corr(CorridorSpec(
        id="SBahn_North_Baltic", name="Nordhafen S-Bahn Ferry Line",
        region_id="north_maritime", from_node="Wye_Northport_South:sbahn_ne", to_node="NorthS_Warnemünde_Term:back",
        profile="commuter", num_tracks=2, line_group="sbahn",
        stops=[
            IntermediateStopSpec("NorthS_Hafen", "Überseehafen", 0.35, "commuter_halt", 2, 0, 0, 220.0),
            IntermediateStopSpec("NorthS_Ostseebad", "Ostseebad", 0.70, "commuter_halt", 2, 0, 0, 220.0),
        ]
    ))

    # North-South High-Speed Spine
    add_corr(CorridorSpec(
        id="NS_North_Mid", name="North High-Speed Trunk (Nordkreuz-Nordmark)",
        region_id="north_maritime", from_node="Wye_Nordkreuz_Outer:north", to_node="Wye_Nordmark:south",
        profile="high_speed", num_tracks=4, line_group="mainline",
        stops=[IntermediateStopSpec("Oranienburg_Hbf", "Oranienburg", 0.50, "town", 2, 1, 2, 340.0)]
    ))
    add_corr(CorridorSpec(
        id="NS_North_Outer", name="North High-Speed Trunk (Nordmark-Nordhafen)",
        region_id="north_maritime", from_node="Wye_Nordmark:north", to_node="Wye_Northport_South:south",
        profile="high_speed", num_tracks=4, line_group="mainline",
        stops=[
            IntermediateStopSpec("Neustrelitz_Hbf", "Neustrelitz", 0.34, "regional_city", 4, 1, 2, 400.0),
            IntermediateStopSpec("Waren_Müritz", "Waren (Müritz)", 0.60, "town", 2, 1, 2, 340.0),
            IntermediateStopSpec("Güstrow_Nord", "Güstrow", 0.82, "town", 2, 1, 2, 340.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="Northport_Terminal_Approach", name="Nordhafen Terminal Approach",
        region_id="north_maritime", from_node="Wye_Northport_South:north", to_node="Northport_Hub:back",
        profile="high_speed", num_tracks=4, line_group="mainline"
    ))

    # Bayside & Coastal Corridors + Prignitz GAR Crossroads
    add_corr(CorridorSpec(
        id="NorthCoast_West", name="Alpine-Bayside Coastal Connector",
        region_id="north_maritime", from_node="Wye_Altdorf_South:ne", to_node="Wye_Bayside_West:sw",
        profile="regional_fast", num_tracks=2, line_group="regional",
        stops=[
            IntermediateStopSpec("Lüneburg_Heide", "Lüneburg", 0.35, "town", 2, 1, 0, 320.0),
            IntermediateStopSpec("Schwerin_See", "Schwerin Hbf", 0.70, "regional_city", 4, 1, 0, 380.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="Diagonal_Cap_Kremmen", name="Capital-Prignitz Regional Line",
        region_id="north_maritime", from_node="Wye_Nordkreuz_Outer:nw", to_node="Wye_Kremmen:se",
        profile="regional", num_tracks=2, line_group="regional",
        stops=[IntermediateStopSpec("Neuruppin_See", "Neuruppin", 0.52, "town", 2, 1, 0, 300.0)]
    ))
    add_corr(CorridorSpec(
        id="Diagonal_Kremmen_Bay", name="Prignitz-Bayside Regional Line",
        region_id="north_maritime", from_node="Wye_Kremmen:nw", to_node="Wye_Bayside_West:se",
        profile="regional", num_tracks=2, line_group="regional",
        stops=[
            IntermediateStopSpec("Wittstock_Heide", "Wittstock", 0.36, "town", 2, 0, 0, 280.0),
            IntermediateStopSpec("Parchim_Nord", "Parchim", 0.72, "town", 2, 1, 0, 300.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="Bayside_West_In", name="Bayside West Approach",
        region_id="north_maritime", from_node="Wye_Bayside_West:ne", to_node="Bayside_City:back",
        profile="regional_fast", num_tracks=2, line_group="regional"
    ))
    add_corr(CorridorSpec(
        id="Bayside_East_Out", name="Bayside East Departure",
        region_id="north_maritime", from_node="Bayside_City:front", to_node="Wye_Bayside_East:sw",
        profile="regional_fast", num_tracks=2, line_group="regional"
    ))
    add_corr(CorridorSpec(
        id="NorthCoast_Mid", name="Northern Maritime Coast (Bayside-Nordhafen)",
        region_id="north_maritime", from_node="Wye_Bayside_East:east", to_node="Wye_Northport_South:west",
        profile="regional_fast", num_tracks=2, line_group="regional",
        stops=[
            IntermediateStopSpec("Wismar_Hafen", "Wismar Coast", 0.34, "town", 2, 1, 2, 320.0),
            IntermediateStopSpec("Rostock_Hbf", "Rostock Maritime", 0.68, "regional_city", 4, 2, 2, 400.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="GAR_Midland_WestHalf", name="Midland GAR Freight (Alpine-Prignitz)",
        region_id="north_maritime", from_node="Wye_Alpine_Midland:east", to_node="Wye_Kremmen:sw",
        profile="freight", num_tracks=2, line_group="gar",
        stops=[IntermediateStopSpec("Kyritz_Freight", "Kyritz Güterbf", 0.50, "town", 2, 2, 0, 680.0)]
    ))
    add_corr(CorridorSpec(
        id="GAR_Midland_EastHalf", name="Midland GAR Freight (Prignitz-Nordmark)",
        region_id="north_maritime", from_node="Wye_Kremmen:ne", to_node="Wye_Nordmark:west",
        profile="freight", num_tracks=2, line_group="gar",
        stops=[IntermediateStopSpec("Gransee_Freight", "Gransee Güterbf", 0.50, "town", 2, 1, 0, 380.0)]
    ))
    add_corr(CorridorSpec(
        id="Northport_Yard_West", name="Nordhafen Freight Bypass Chord",
        region_id="north_maritime", from_node="Wye_Northport_South:se", to_node="Depot_Northport:back",
        profile="freight", num_tracks=2, line_group="gar"
    ))

    # Scenic Diesel Coastal Peninsula Branch
    add_stn(StationSpec(
        id="NorthFjord_Term", name="NorthFjord Peninsula Lighthouse",
        tier="commuter_halt", region_id="north_maritime",
        x=-52000.0, y=80000.0, z=5.0, angle_deg=142.0,
        platforms=2, yards=1, platform_length_m=220.0, is_terminal=True, electrification="none"
    ))
    add_corr(CorridorSpec(
        id="Branch_NorthFjord", name="NorthFjord Diesel Coastal Branch",
        region_id="north_maritime", from_node="Wye_Bayside_East:nw", to_node="NorthFjord_Term:back",
        profile="branch", num_tracks=1, passing_loops=1, line_group="branch",
        waypoints=[(-37000.0, 75000.0)],
        stops=[IntermediateStopSpec("Fjord_Village", "Kühlungsborn", 0.52, "commuter_halt", 2, 0, 0, 220.0)]
    ))

    # =========================================================================
    # 5. SOUTH DELTA, SUNCOAST & EAST LAKES (25 kV BORDER) (south_east_delta)
    # =========================================================================
    add_junc(JunctionSpec(
        id="Wye_Neustadt_West", name="Neustadt West Flying Wye",
        region_id="south_east_delta", x=42000.0, y=49000.0, z=28.0,
        legs=[
            WyeLegSpec("nw", 142.0, 2, "regional_fast", 1400.0),
            WyeLegSpec("west", -158.0, 2, "freight", 1400.0),
            WyeLegSpec("sw", -132.0, 2, "regional", 1400.0),
            WyeLegSpec("east", -18.0, 2, "regional_fast", 1400.0),
        ],
        connected_pairs=[("nw", "east"), ("west", "east"), ("sw", "east"), ("nw", "sw")]
    ))
    add_stn(StationSpec(
        id="Neustadt_Crossroads", name="Neustadt Northeast Rail Hub",
        tier="megacity", region_id="south_east_delta",
        x=48500.0, y=46000.0, z=30.0, angle_deg=-72.0,
        platforms=8, yards=4, thru_tracks=2, thru_profile="regional_fast",
        platform_length_m=420.0, num_pockets=1
    ))
    add_junc(JunctionSpec(
        id="Wye_East_Crossroads", name="Oder-Lakes Flying Crossroads",
        region_id="south_east_delta", x=45000.0, y=8000.0, z=18.0,
        legs=[
            WyeLegSpec("west", -162.0, 4, "high_speed", 1600.0),
            WyeLegSpec("east", 12.0, 4, "high_speed", 1600.0),
            WyeLegSpec("north", 84.0, 2, "freight", 1500.0),
            WyeLegSpec("south", -96.0, 2, "freight", 1500.0),
        ],
        connected_pairs=[("west", "east"), ("north", "south"), ("west", "north"), ("east", "south")]
    ))
    add_junc(JunctionSpec(
        id="Wye_EastLakes_West", name="East Lakes Approach Wye",
        region_id="south_east_delta", x=60500.0, y=10500.0, z=21.0,
        legs=[
            WyeLegSpec("west", -168.0, 4, "high_speed", 1400.0),
            WyeLegSpec("east", 12.0, 4, "high_speed", 1400.0),
            WyeLegSpec("sw", -108.0, 2, "freight", 1400.0),
            WyeLegSpec("sbahn_se", -45.0, 2, "commuter", 1200.0),
        ],
        connected_pairs=[("west", "east"), ("east", "sw"), ("west", "sbahn_se")]
    ))
    add_stn(StationSpec(
        id="East_Lakes_Capital", name="East Lakes Metropolitan Hub (15kV/25kV)",
        tier="megacity", region_id="south_east_delta",
        x=68000.0, y=12000.0, z=22.0, angle_deg=16.0,
        platforms=8, yards=4, thru_tracks=2, thru_profile="high_speed_25kv",
        platform_length_m=450.0, num_pockets=2, electrification="dual_15_25kV"
    ))
    add_stn(StationSpec(
        id="East_Border_Terminal", name="East Continental Gateway (25kV Kopfbahnhof)",
        tier="megacity", region_id="south_east_delta",
        x=92000.0, y=22000.0, z=15.0, angle_deg=22.0,
        platforms=8, yards=4, thru_tracks=0,
        platform_length_m=450.0, is_terminal=True, electrification="25kV_AC"
    ))
    add_junc(JunctionSpec(
        id="Wye_Donau_NW", name="Donau River North Flying Wye",
        region_id="south_east_delta", x=37500.0, y=-20000.0, z=16.0,
        legs=[
            WyeLegSpec("west", 162.0, 2, "high_speed", 1500.0),
            WyeLegSpec("north", 78.0, 2, "freight", 1500.0),
            WyeLegSpec("ne", 36.0, 2, "freight", 1400.0),
            WyeLegSpec("se", -45.0, 2, "high_speed", 1500.0),
        ],
        connected_pairs=[("west", "se"), ("north", "se"), ("ne", "se"), ("ne", "west"), ("west", "north")]
    ))
    add_stn(StationSpec(
        id="Donau_River_City", name="Donau River Metropolis",
        tier="megacity", region_id="south_east_delta",
        x=42500.0, y=-25500.0, z=14.0, angle_deg=-52.0,
        platforms=8, yards=4, thru_tracks=2, thru_profile="high_speed",
        platform_length_m=440.0, num_pockets=1
    ))
    add_junc(JunctionSpec(
        id="Wye_South_Crossroads", name="South Delta Plains Flying Wye",
        region_id="south_east_delta", x=-11000.0, y=-50000.0, z=10.0,
        legs=[
            WyeLegSpec("north", 86.0, 4, "high_speed", 1600.0),
            WyeLegSpec("south", -92.0, 2, "high_speed", 1600.0),
            WyeLegSpec("nw", 162.0, 2, "freight", 1500.0),
            WyeLegSpec("east", 4.0, 2, "freight", 1500.0),
            WyeLegSpec("se", -45.0, 2, "freight", 1400.0),
        ],
        connected_pairs=[("north", "south"), ("nw", "east"), ("south", "nw"), ("nw", "se"), ("north", "se")]
    ))
    add_junc(JunctionSpec(
        id="Wye_South_Gateway", name="South Delta Gateway Flying Wye",
        region_id="south_east_delta", x=-11500.0, y=-66500.0, z=5.0,
        legs=[
            WyeLegSpec("north", 90.0, 2, "high_speed", 1500.0),
            WyeLegSpec("ne", 35.0, 2, "freight", 1400.0),
            WyeLegSpec("east", 5.0, 2, "regional_fast", 1400.0),
            WyeLegSpec("south", -95.0, 2, "high_speed", 1500.0),
        ],
        connected_pairs=[("north", "south"), ("north", "east"), ("ne", "south")]
    ))
    add_stn(StationSpec(
        id="South_Gateway", name="South Delta Gateway Hbf",
        tier="megacity", region_id="south_east_delta",
        x=-12000.0, y=-74000.0, z=4.0, angle_deg=-95.0,
        platforms=8, yards=4, thru_tracks=0,
        platform_length_m=440.0, is_terminal=True
    ))
    add_junc(JunctionSpec(
        id="Wye_Suncoast_North", name="Suncoast Riviera Flying Wye",
        region_id="south_east_delta", x=52000.0, y=-51000.0, z=7.0,
        legs=[
            WyeLegSpec("nw", 125.0, 2, "high_speed", 1500.0),
            WyeLegSpec("se", -50.0, 4, "high_speed", 1500.0),
            WyeLegSpec("west", -165.0, 2, "freight", 1400.0),
            WyeLegSpec("sw", -142.0, 2, "regional_fast", 1400.0),
            WyeLegSpec("sbahn_ne", 38.0, 2, "commuter", 1200.0),
        ],
        connected_pairs=[("nw", "se"), ("west", "se"), ("sw", "se"), ("nw", "sbahn_ne")]
    ))
    add_stn(StationSpec(
        id="Suncoast_Metropolis", name="Suncoast Resort Metropolis",
        tier="megacity", region_id="south_east_delta",
        x=58500.0, y=-58500.0, z=6.0, angle_deg=-50.0,
        platforms=8, yards=4, thru_tracks=2, thru_profile="high_speed",
        platform_length_m=440.0, num_pockets=2
    ))

    # Double-ended Freight Classification Yards in South/East
    add_stn(StationSpec(
        id="Depot_East_Lakes", name="East Lakes Automotive & Grain Yard",
        tier="freight_yard", region_id="south_east_delta",
        x=52000.0, y=-6000.0, z=18.0, angle_deg=-130.0,
        platforms=0, yards=8, platform_length_m=740.0, is_terminal=False
    ))
    add_stn(StationSpec(
        id="Depot_South_Delta", name="South Delta Chemical & Bulk Yard",
        tier="freight_yard", region_id="south_east_delta",
        x=-3500.0, y=-58500.0, z=6.0, angle_deg=-95.0,
        platforms=0, yards=8, platform_length_m=740.0, is_terminal=False
    ))

    # East Lakes S-Bahn Shore Line
    add_stn(StationSpec(
        id="LakesS_Crystal_Term", name="Crystal Lake Resort Terminal",
        tier="commuter_halt", region_id="south_east_delta",
        x=82000.0, y=-6000.0, z=18.0, angle_deg=-35.0,
        platforms=3, yards=1, platform_length_m=240.0, is_terminal=True
    ))
    add_corr(CorridorSpec(
        id="SBahn_EastLakes_Shore", name="East Lakes S-Bahn South Shore",
        region_id="south_east_delta", from_node="Wye_EastLakes_West:sbahn_se", to_node="LakesS_Crystal_Term:back",
        profile="commuter", num_tracks=2, line_group="sbahn",
        stops=[
            IntermediateStopSpec("LakesS_TechPark", "Lakes Tech Campus", 0.35, "commuter_halt", 2, 0, 0, 220.0),
            IntermediateStopSpec("LakesS_Marina", "Seebad Marina", 0.70, "commuter_halt", 2, 0, 0, 220.0),
        ]
    ))

    # Corridors linking North/Capital <-> South-East
    add_corr(CorridorSpec(
        id="NorthCoast_East", name="Nordhafen-Neustadt Baltic Corridor",
        region_id="south_east_delta", from_node="Depot_Northport:front", to_node="Wye_Neustadt_West:nw",
        profile="regional_fast", num_tracks=2, line_group="regional",
        stops=[
            IntermediateStopSpec("Stralsund_Ost", "Stralsund", 0.42, "regional_city", 4, 1, 0, 360.0),
            IntermediateStopSpec("Greifswald_See", "Greifswald", 0.72, "town", 2, 1, 0, 320.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="GAR_Midland_East", name="Midland GAR Freight (Nordmark-Neustadt)",
        region_id="south_east_delta", from_node="Wye_Nordmark:east", to_node="Wye_Neustadt_West:west",
        profile="freight", num_tracks=2, line_group="gar",
        stops=[IntermediateStopSpec("Pasewalk_Freight", "Pasewalk Güterbf", 0.50, "town", 2, 2, 0, 680.0)]
    ))
    add_corr(CorridorSpec(
        id="Diagonal_Ostkreuz_Neustadt", name="Capital-Neustadt Regional Line",
        region_id="south_east_delta", from_node="Wye_Ostkreuz_Outer:ne", to_node="Wye_Neustadt_West:sw",
        profile="regional", num_tracks=2, line_group="regional",
        stops=[
            IntermediateStopSpec("Bernau_Nord", "Bernau", 0.25, "commuter_halt", 2, 0, 0, 240.0),
            IntermediateStopSpec("Eberswalde_Hbf", "Eberswalde", 0.50, "town", 2, 1, 0, 320.0),
            IntermediateStopSpec("Angermünde_Ost", "Angermünde", 0.76, "town", 2, 1, 0, 320.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="Neustadt_Approach", name="Neustadt West Approach",
        region_id="south_east_delta", from_node="Wye_Neustadt_West:east", to_node="Neustadt_Crossroads:back",
        profile="regional_fast", num_tracks=2, line_group="mainline"
    ))

    # East High-Speed Trunk (15kV -> 25kV border change at East_Lakes_Capital!)
    add_corr(CorridorSpec(
        id="EW_East_Outer", name="East High-Speed Trunk (Ostkreuz-Oder)",
        region_id="south_east_delta", from_node="Wye_Ostkreuz_Outer:east", to_node="Wye_East_Crossroads:west",
        profile="high_speed", num_tracks=4, line_group="mainline",
        stops=[
            IntermediateStopSpec("Erkner_Spree", "Erkner", 0.22, "commuter_halt", 2, 0, 2, 260.0),
            IntermediateStopSpec("Fürstenwalde_Spree", "Fürstenwalde", 0.48, "town", 2, 1, 2, 340.0),
            IntermediateStopSpec("Frankfurt_Oder", "Frankfurt (Oder)", 0.78, "regional_city", 4, 2, 2, 420.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="EW_East_Lakes_Pre", name="Oder-Lakes High-Speed (15kV)",
        region_id="south_east_delta", from_node="Wye_East_Crossroads:east", to_node="Wye_EastLakes_West:west",
        profile="high_speed", num_tracks=4, line_group="mainline",
        stops=[IntermediateStopSpec("Küstrin_See", "Küstrin Lakes", 0.50, "town", 2, 1, 2, 340.0)]
    ))
    add_corr(CorridorSpec(
        id="EW_East_Lakes_In", name="East Lakes Hub Approach",
        region_id="south_east_delta", from_node="Wye_EastLakes_West:east", to_node="East_Lakes_Capital:back",
        profile="high_speed", num_tracks=4, line_group="mainline"
    ))
    add_corr(CorridorSpec(
        id="EW_East_Border_25kV", name="Continental Border High-Speed (25kV AC)",
        region_id="south_east_delta", from_node="East_Lakes_Capital:front", to_node="East_Border_Terminal:back",
        profile="high_speed_25kv", num_tracks=2, line_group="mainline",
        stops=[IntermediateStopSpec("Border_Customs_Pass", "Oderbrücke Grenzbf", 0.52, "town", 2, 2, 2, 640.0)]
    ))

    # Eastern GAR Meridian + Lakes-Donau Connectors
    add_corr(CorridorSpec(
        id="GAR_East_North", name="Eastern Meridian GAR (Neustadt-Oder)",
        region_id="south_east_delta", from_node="Neustadt_Crossroads:front", to_node="Wye_East_Crossroads:north",
        profile="freight", num_tracks=2, line_group="gar",
        stops=[IntermediateStopSpec("Schwedt_Hafen", "Schwedt Industriebf", 0.50, "town", 2, 2, 0, 680.0)]
    ))
    add_corr(CorridorSpec(
        id="GAR_East_South", name="Eastern Meridian GAR (Oder-Donau)",
        region_id="south_east_delta", from_node="Wye_East_Crossroads:south", to_node="Wye_Donau_NW:north",
        profile="freight", num_tracks=2, line_group="gar",
        stops=[IntermediateStopSpec("Eisenhüttenstadt", "Eisenhüttenstadt Steel", 0.50, "town", 2, 2, 0, 680.0)]
    ))
    add_corr(CorridorSpec(
        id="Lakes_To_DepotEast", name="East Lakes-Automotive Yard Link",
        region_id="south_east_delta", from_node="Wye_EastLakes_West:sw", to_node="Depot_East_Lakes:back",
        profile="freight", num_tracks=2, line_group="gar"
    ))
    add_corr(CorridorSpec(
        id="DepotEast_To_Donau", name="Automotive Yard-Donau Link",
        region_id="south_east_delta", from_node="Depot_East_Lakes:front", to_node="Wye_Donau_NW:ne",
        profile="freight", num_tracks=2, line_group="gar"
    ))
    add_corr(CorridorSpec(
        id="Donau_NW_Approach", name="Donau River North Approach",
        region_id="south_east_delta", from_node="Wye_Donau_NW:se", to_node="Donau_River_City:back",
        profile="high_speed", num_tracks=2, line_group="mainline"
    ))

    # South High-Speed Spine + Suncoast + GAR Southern Plains
    add_corr(CorridorSpec(
        id="NS_South_Mid", name="South High-Speed Trunk (Südkreuz-South Plains)",
        region_id="south_east_delta", from_node="Wye_Südkreuz_Outer:south", to_node="Wye_South_Crossroads:north",
        profile="high_speed", num_tracks=4, line_group="mainline",
        stops=[
            IntermediateStopSpec("Ludwigsfelde_Süd", "Ludwigsfelde", 0.22, "commuter_halt", 2, 0, 2, 260.0),
            IntermediateStopSpec("Jüterbog_Hbf", "Jüterbog", 0.48, "town", 2, 1, 2, 340.0),
            IntermediateStopSpec("Wittenberg_Elbe", "Lutherstadt Wittenberg", 0.76, "regional_city", 4, 1, 2, 400.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="NS_South_Outer", name="South Delta Trunk (South Plains-Gateway Wye)",
        region_id="south_east_delta", from_node="Wye_South_Crossroads:south", to_node="Wye_South_Gateway:north",
        profile="high_speed", num_tracks=2, line_group="mainline",
        stops=[IntermediateStopSpec("Dessau_Delta", "Dessau Delta", 0.50, "town", 2, 1, 2, 360.0)]
    ))
    add_corr(CorridorSpec(
        id="South_Gateway_In", name="South Delta Gateway Terminal Approach",
        region_id="south_east_delta", from_node="Wye_South_Gateway:south", to_node="South_Gateway:back",
        profile="high_speed", num_tracks=2, line_group="mainline"
    ))
    add_corr(CorridorSpec(
        id="River_Valley_Trunk", name="Donau River Valley High-Speed",
        region_id="south_east_delta", from_node="Wye_Südkreuz_Outer:se", to_node="Wye_Donau_NW:west",
        profile="high_speed", num_tracks=2, line_group="mainline",
        stops=[
            IntermediateStopSpec("Lübbenau_Spreewald", "Lübbenau", 0.36, "town", 2, 1, 2, 340.0),
            IntermediateStopSpec("Cottbus_Hbf", "Cottbus", 0.70, "regional_city", 4, 2, 2, 420.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="Suncoast_Trunk", name="Donau-Suncoast High-Speed",
        region_id="south_east_delta", from_node="Donau_River_City:front", to_node="Wye_Suncoast_North:nw",
        profile="high_speed", num_tracks=2, line_group="mainline",
        stops=[
            IntermediateStopSpec("Passau_Sued", "Passau Süd", 0.36, "regional_city", 4, 1, 2, 400.0),
            IntermediateStopSpec("Regensburg_Coast", "Regensburg", 0.72, "town", 2, 1, 2, 360.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="Suncoast_Approach", name="Suncoast Hub Approach",
        region_id="south_east_delta", from_node="Wye_Suncoast_North:se", to_node="Suncoast_Metropolis:back",
        profile="high_speed", num_tracks=4, line_group="mainline"
    ))
    add_corr(CorridorSpec(
        id="GAR_South_Plains_West", name="GAR Southern Plains West",
        region_id="south_east_delta", from_node="Wye_Southwest_Estuary:se", to_node="Wye_South_Crossroads:nw",
        profile="freight", num_tracks=2, line_group="gar",
        stops=[
            IntermediateStopSpec("Paderborn_Plains", "Paderborn", 0.24, "town", 2, 1, 0, 360.0),
            IntermediateStopSpec("Kassel_Freight", "Kassel Güterbf", 0.50, "town", 2, 2, 0, 680.0),
            IntermediateStopSpec("Erfurt_Plains", "Erfurt Süd", 0.76, "regional_city", 4, 2, 0, 420.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="GAR_South_Plains_East", name="GAR Southern Plains East",
        region_id="south_east_delta", from_node="Wye_South_Crossroads:east", to_node="Wye_Suncoast_North:west",
        profile="freight", num_tracks=2, line_group="gar",
        stops=[
            IntermediateStopSpec("Gera_Freight", "Gera", 0.35, "town", 2, 2, 0, 680.0),
            IntermediateStopSpec("Zwickau_Plains", "Zwickau Süd", 0.70, "town", 2, 2, 0, 680.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="South_Maritime_Coast", name="South Delta-Suncoast Maritime Line",
        region_id="south_east_delta", from_node="Wye_South_Gateway:east", to_node="Wye_Suncoast_North:sw",
        profile="regional_fast", num_tracks=2, line_group="regional",
        waypoints=[(20000.0, -68000.0)],
        stops=[
            IntermediateStopSpec("Delta_Port_West", "Delta Port West", 0.34, "town", 2, 1, 0, 340.0),
            IntermediateStopSpec("Riviera_Bay", "Riviera Bay", 0.68, "regional_city", 4, 1, 0, 360.0),
        ]
    ))
    add_corr(CorridorSpec(
        id="South_Depot_In", name="South Delta Yard North Lead",
        region_id="south_east_delta", from_node="Wye_South_Crossroads:se", to_node="Depot_South_Delta:back",
        profile="freight", num_tracks=2, line_group="gar"
    ))
    add_corr(CorridorSpec(
        id="South_Depot_Out", name="South Delta Yard South Lead",
        region_id="south_east_delta", from_node="Depot_South_Delta:front", to_node="Wye_South_Gateway:ne",
        profile="freight", num_tracks=2, line_group="gar"
    ))

    # Scenic South Coast Diesel Branch + Suncoast Suburban S-Bahn
    add_stn(StationSpec(
        id="SunS_Beaches_Term", name="Suncoast East Beaches S-Bahn Terminal",
        tier="commuter_halt", region_id="south_east_delta",
        x=76000.0, y=-39000.0, z=5.0, angle_deg=32.0,
        platforms=3, yards=1, platform_length_m=240.0, is_terminal=True
    ))
    add_corr(CorridorSpec(
        id="SBahn_Suncoast_Beaches", name="Suncoast S-Bahn Beach Express",
        region_id="south_east_delta", from_node="Wye_Suncoast_North:sbahn_ne", to_node="SunS_Beaches_Term:back",
        profile="commuter", num_tracks=2, line_group="sbahn",
        stops=[
            IntermediateStopSpec("SunS_Strand", "Sonnenstrand", 0.36, "commuter_halt", 2, 0, 0, 220.0),
            IntermediateStopSpec("SunS_Dunes", "Dünenbad", 0.70, "commuter_halt", 2, 0, 0, 220.0),
        ]
    ))

    add_stn(StationSpec(
        id="Suncoast_Riviera_Term", name="Suncoast Cape Lighthouse Terminal",
        tier="town", region_id="south_east_delta",
        x=78000.0, y=-72000.0, z=4.5, angle_deg=-35.0,
        platforms=2, yards=1, platform_length_m=260.0, is_terminal=True, electrification="none"
    ))
    add_corr(CorridorSpec(
        id="Branch_Riviera_Cape", name="Suncoast Cape Diesel Branch",
        region_id="south_east_delta", from_node="Suncoast_Metropolis:front", to_node="Suncoast_Riviera_Term:back",
        profile="branch", num_tracks=1, passing_loops=1, line_group="branch",
        stops=[IntermediateStopSpec("Cape_Promenade", "Cape Riviera Promenade", 0.50, "commuter_halt", 2, 0, 0, 220.0)]
    ))

    return NationalMacroPlan(
        stations=stations,
        junctions=junctions,
        corridors=corridors,
        turmbahnhof_transfers=transfers,
    )


def get_port_pose(plan: NationalMacroPlan, port_ref: str) -> Tuple[float, float, float, Tuple[float, float], int]:
    """
    Returns (x, y, z, outward_unit_vec, num_tracks) for a macro port reference.
    """
    nid, pname = port_ref.split(":")
    if nid in plan.stations:
        s = plan.stations[nid]
        rad = math.radians(s.angle_deg)
        ux, uy = math.cos(rad), math.sin(rad)
        attached_tracks = next(
            (c.num_tracks for c in plan.corridors if c.from_node == port_ref or c.to_node == port_ref),
            2,
        )
        if pname == "front":
            if s.is_terminal:
                raise ValueError(f"Cannot attach corridor to front (buffer end) of terminal {nid}")
            return (s.x, s.y, s.z, (ux, uy), attached_tracks)
        elif pname == "back":
            return (s.x, s.y, s.z, (-ux, -uy), attached_tracks)
        raise ValueError(f"Unknown station port {port_ref}")
    elif nid in plan.junctions:
        j = plan.junctions[nid]
        leg = next((lg for lg in j.legs if lg.leg_name == pname), None)
        assert leg is not None, f"Unknown junction leg {port_ref}"
        rad = math.radians(leg.out_angle_deg)
        return (j.x, j.y, j.z, (math.cos(rad), math.sin(rad)), leg.num_tracks)
    raise ValueError(f"Unknown node {nid} in port {port_ref}")


def audit_macro_plan(plan: NationalMacroPlan) -> Dict[str, List[str]]:
    """Checks 1:1 port uniqueness, endpoint alignment, and cross-corridor intersections."""
    issues: Dict[str, List[str]] = {"port_collisions": [], "alignment_warnings": [], "crossings": []}
    port_owners: Dict[str, str] = {}

    for c in plan.corridors:
        for p in (c.from_node, c.to_node):
            if p in port_owners:
                issues["port_collisions"].append(f"Port {p} shared by {port_owners[p]} and {c.id}")
            port_owners[p] = c.id

        x0, y0, _, v0, _ = get_port_pose(plan, c.from_node)
        x1, y1, _, v1_out, _ = get_port_pose(plan, c.to_node)
        pts_2d = [(x0, y0)] + list(c.waypoints) + [(x1, y1)]
        legs = [
            (pts_2d[k + 1][0] - pts_2d[k][0], pts_2d[k + 1][1] - pts_2d[k][1])
            for k in range(len(pts_2d) - 1)
        ]
        first_leg = next(((dx, dy) for dx, dy in legs if math.hypot(dx, dy) > 1e-3), None)
        last_leg = next(((dx, dy) for dx, dy in reversed(legs) if math.hypot(dx, dy) > 1e-3), None)
        if first_leg is not None and last_leg is not None:
            l0 = math.hypot(*first_leg)
            l1 = math.hypot(*last_leg)
            u0x, u0y = first_leg[0] / l0, first_leg[1] / l0
            u1x, u1y = last_leg[0] / l1, last_leg[1] / l1
            dot0 = v0[0] * u0x + v0[1] * u0y
            dot1 = (-v1_out[0]) * u1x + (-v1_out[1]) * u1y
            if dot0 < 0.25 or dot1 < 0.25:
                issues["alignment_warnings"].append(
                    f"Corridor {c.id} ({c.from_node}->{c.to_node}): dot0={dot0:.2f}, dot1={dot1:.2f}"
                )

    polys: List[Tuple[str, List[Tuple[float, float, float]], List[Optional[str]]]] = []
    for c in plan.corridors:
        x0, y0, z0, _, _ = get_port_pose(plan, c.from_node)
        x1, y1, z1, _, _ = get_port_pose(plan, c.to_node)
        raw_xy = [(x0, y0)] + list(c.waypoints) + [(x1, y1)]
        cum = [0.0]
        for k in range(len(raw_xy) - 1):
            cum.append(cum[-1] + math.hypot(raw_xy[k + 1][0] - raw_xy[k][0], raw_xy[k + 1][1] - raw_xy[k][1]))
        tot = cum[-1]
        pts = [
            (px, py, z0 + (z1 - z0) * (cum[k] / tot if tot > 1e-6 else 0.0))
            for k, (px, py) in enumerate(raw_xy)
        ]
        nids: List[Optional[str]] = [c.from_node.split(":")[0]] + [None] * max(0, len(pts) - 2) + [c.to_node.split(":")[0]]
        polys.append((c.id, pts, nids))

    # Narrow intentional Turmbahnhof grade-separated crossings strictly to the named Kreuz interchange hubs
    grade_sep_ringbahn_hubs = {
        frozenset({"Ringbahn_Seg_1", "Ostkreuz_To_OuterWye"}): ("Ringbahn_1", "Ostkreuz_Radial"),
        frozenset({"Ringbahn_Seg_4", "Nordkreuz_To_OuterWye"}): ("Ringbahn_5", "Nordkreuz_Radial"),
        frozenset({"Ringbahn_Seg_5", "Nordkreuz_To_OuterWye"}): ("Ringbahn_5", "Nordkreuz_Radial"),
        frozenset({"Ringbahn_Seg_8_post", "Westkreuz_To_OuterWye"}): ("Ringbahn_9", "Westkreuz_Radial"),
        frozenset({"Ringbahn_Seg_9", "Westkreuz_To_OuterWye"}): ("Ringbahn_9", "Westkreuz_Radial"),
        frozenset({"Ringbahn_Seg_12", "Südkreuz_To_OuterWye"}): ("Ringbahn_13", "Südkreuz_Radial"),
        frozenset({"Ringbahn_Seg_13", "Südkreuz_To_OuterWye"}): ("Ringbahn_13", "Südkreuz_Radial"),
    }

    def is_intended_turmbahnhof_crossing(c1: str, c2: str, ix: float, iy: float, dz: float) -> bool:
        hub_pair = grade_sep_ringbahn_hubs.get(frozenset({c1, c2}))
        if not hub_pair or dz < 6.0:
            return False
        ring_id, rad_id = hub_pair
        st_ring = plan.stations.get(ring_id)
        st_rad = plan.stations.get(rad_id)
        if not st_ring or not st_rad:
            return False
        hub_radius = max(st_ring.platform_length_m, st_rad.platform_length_m) * 0.75 + 285.0
        return (
            math.hypot(ix - st_ring.x, iy - st_ring.y) <= hub_radius
            and math.hypot(ix - st_rad.x, iy - st_rad.y) <= hub_radius
        )

    def _is_stacked_turmbahnhof_touch(n1: Optional[str], n2: Optional[str], dz: float) -> bool:
        if dz < 6.0 or not n1 or not n2 or n1 == n2:
            return False
        s1 = plan.stations.get(n1)
        s2 = plan.stations.get(n2)
        return (
            s1 is not None
            and s2 is not None
            and s1.turmbahnhof_group is not None
            and s1.turmbahnhof_group == s2.turmbahnhof_group
        )

    for i in range(len(polys)):
        c1, p1, nids1 = polys[i]
        for j in range(i + 1, len(polys)):
            c2, p2, nids2 = polys[j]
            for a_i in range(len(p1) - 1):
                a, b = p1[a_i], p1[a_i + 1]
                for b_i in range(len(p2) - 1):
                    c_, d = p2[b_i], p2[b_i + 1]
                    dz_min = segment_intersection_min_dz(a, b, c_, d)
                    if dz_min is None:
                        continue

                    # Exempt shared macro nodes only on non-overlapping touches
                    shared_node_pair = None
                    coincident_nids = None
                    for pa, na in ((a, nids1[a_i]), (b, nids1[a_i + 1])):
                        for pc, nc in ((c_, nids2[b_i]), (d, nids2[b_i + 1])):
                            if math.hypot(pa[0] - pc[0], pa[1] - pc[1]) <= 1e-6:
                                if na is not None and na == nc:
                                    shared_node_pair = na
                                elif na is not None and nc is not None:
                                    coincident_nids = (na, nc)

                    denom = (b[0] - a[0]) * (d[1] - c_[1]) - (b[1] - a[1]) * (d[0] - c_[0])
                    if abs(denom) <= 1e-6:
                        use_x = max(abs(b[0] - a[0]), abs(d[0] - c_[0])) >= max(abs(b[1] - a[1]), abs(d[1] - c_[1]))
                        r1 = sorted((a[0], b[0])) if use_x else sorted((a[1], b[1]))
                        r2 = sorted((c_[0], d[0])) if use_x else sorted((c_[1], d[1]))
                        overlap_len = min(r1[1], r2[1]) - max(r1[0], r2[0])
                        if overlap_len <= 1e-6:
                            if shared_node_pair is not None:
                                continue
                            if coincident_nids is not None and _is_stacked_turmbahnhof_touch(*coincident_nids, dz_min):
                                continue
                        if dz_min >= 6.0:
                            continue
                        issues["crossings"].append(f"{c1} overlaps {c2} (dz={dz_min:.2f}m)")
                    else:
                        if shared_node_pair is not None:
                            continue
                        if coincident_nids is not None and _is_stacked_turmbahnhof_touch(*coincident_nids, dz_min):
                            continue
                        t = max(0.0, min(1.0, ((c_[0] - a[0]) * (d[1] - c_[1]) - (c_[1] - a[1]) * (d[0] - c_[0])) / denom))
                        ix = a[0] + t * (b[0] - a[0])
                        iy = a[1] + t * (b[1] - a[1])
                        if dz_min >= 6.0 or is_intended_turmbahnhof_crossing(c1, c2, ix, iy, dz_min):
                            continue
                        issues["crossings"].append(f"{c1} crosses {c2} (dz={dz_min:.2f}m)")
    return issues
