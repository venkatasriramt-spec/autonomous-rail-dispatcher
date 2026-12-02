"""
topology.py
Authentic organic national railway topology generator.
Constructs natural, smoothly curving, collinear running tracks along
designated organic national corridors, maritime coasts, alpine valleys,
and commuter networks. Ensures zero S-bends or corkscrews.
"""

import math
from typing import List, Dict, Tuple, Optional, Set, Any

from .config import GeneratorConfig
from .geography import Settlement

class RailwayCorridor:
    """Represents an engineered multi-track railway corridor between two stations."""
    def __init__(
        self,
        id: str,
        from_id: str,
        from_throat_idx: int,
        to_id: str,
        to_throat_idx: int,
        profile: str,
        num_tracks: int = 2,
        has_crossover: bool = False,
        has_passing_loop: bool = False,
        v0_override: Optional[Tuple[float, float]] = None,
        v1_override: Optional[Tuple[float, float]] = None,
        cd0: Optional[float] = None,
        cd1: Optional[float] = None
    ):
        self.id = id
        self.from_id = from_id
        self.from_throat_idx = from_throat_idx
        self.to_id = to_id
        self.to_throat_idx = to_throat_idx
        self.profile = profile
        self.num_tracks = num_tracks
        self.has_crossover = has_crossover
        self.has_passing_loop = has_passing_loop
        self.v0_override = v0_override
        self.v1_override = v1_override
        self.cd0 = cd0
        self.cd1 = cd1

def generate_railway_topology(
    settlements: List[Settlement],
    cfg: GeneratorConfig,
    preserve_historic_core: bool = True
) -> List[RailwayCorridor]:
    """
    Constructs an organic, geographically authentic corridor network linking all settlements.
    """
    corridors: List[RailwayCorridor] = []
    connected_pairs: Set[Tuple[str, str]] = set()
    stn_map = {s.id: s for s in settlements}

    def add_corridor_seg(
        cid: str,
        u_id: str,
        v_id: str,
        profile: str = "regional",
        tracks: int = 2,
        has_xov: bool = False,
        has_loop: bool = False,
        v0_ovr: Optional[Tuple[float, float]] = None,
        v1_ovr: Optional[Tuple[float, float]] = None
    ):
        pair = tuple(sorted([u_id, v_id]))
        if pair in connected_pairs or u_id == v_id:
            return
        if u_id not in stn_map or v_id not in stn_map:
            return
        connected_pairs.add(pair)

        s_from = stn_map[u_id]
        s_to = stn_map[v_id]
        dx = s_to.x - s_from.x
        dy = s_to.y - s_from.y
        dist = math.hypot(dx, dy)
        bearing = (dx / dist, dy / dist) if dist > 0 else (1.0, 0.0)

        # Determine throat indices by matching station orientation vector
        theta_from = math.radians(s_from.angle)
        u_from = (math.cos(theta_from), math.sin(theta_from))
        dot_from = bearing[0] * u_from[0] + bearing[1] * u_from[1]
        t_from = 2 if dot_from >= 0 else 1

        theta_to = math.radians(s_to.angle)
        u_to = (math.cos(theta_to), math.sin(theta_to))
        dot_to = (-bearing[0]) * u_to[0] + (-bearing[1]) * u_to[1]
        t_to = 2 if dot_to >= 0 else 1

        corridors.append(RailwayCorridor(
            id=cid,
            from_id=u_id,
            from_throat_idx=t_from,
            to_id=v_id,
            to_throat_idx=t_to,
            profile=profile,
            num_tracks=tracks,
            has_crossover=has_xov,
            has_passing_loop=has_loop,
            v0_override=v0_ovr,
            v1_override=v1_ovr
        ))

    # 1. Authoritative Per-Corridor Specifications
    # Explicit mapping containing profile and baseline track count, using Settlement corridor_key
    CORRIDOR_SPECS: Dict[str, Dict[str, Any]] = {
        # Trans-National 4-Track Quad Super-Trunk Spines
        "Stadtbahn_West": {"endpoints": ("Capital_Ringbahn_9", "Capital_Central_EW"), "corridor_key": "c_stadtbahn_w", "profile": "high_speed", "quad_rank": 1},
        "Stadtbahn_East": {"endpoints": ("Capital_Central_EW", "Capital_Ringbahn_1"), "corridor_key": "c_stadtbahn_e", "profile": "high_speed", "quad_rank": 2},
        "NS_Spine_North": {"endpoints": ("Capital_Ringbahn_5", "Capital_Central_NS"), "corridor_key": "c_ns_spine_n", "profile": "high_speed", "quad_rank": 3},
        "NS_Spine_South": {"endpoints": ("Capital_Central_NS", "Capital_Ringbahn_13"), "corridor_key": "c_ns_spine_s", "profile": "high_speed", "quad_rank": 4},

        "EW_Port_To_WestMetro": {"endpoints": ("Rivermouth_Port", "West_Metropolis"), "corridor_key": "c_ew_port", "profile": "high_speed", "quad_rank": 5},
        "EW_WestMain": {"endpoints": ("West_Metropolis", "Capital_Ringbahn_9"), "corridor_key": "c_ew_west", "profile": "high_speed", "quad_rank": 6},
        "EW_East_Outer": {"endpoints": ("Capital_Ringbahn_1", "Junction_East_Crossroads"), "corridor_key": "c_ew_east_out", "profile": "high_speed", "quad_rank": 7},
        "EW_East_Border": {"endpoints": ("Junction_East_Crossroads", "East_Lakes_Capital"), "corridor_key": "c_ew_east_border", "profile": "high_speed", "quad_rank": 8},
        "EW_EastBorder": {"endpoints": ("East_Lakes_Capital", "East_Border_Terminal"), "corridor_key": "c_ew_border", "profile": "high_speed", "quad_rank": 9},

        "NS_North_Outer": {"endpoints": ("Northport_Hub", "Junction_North_Crossroads"), "corridor_key": "c_ns_north_out", "profile": "high_speed", "quad_rank": 10},
        "NS_North_Mid": {"endpoints": ("Junction_North_Crossroads", "Capital_Ringbahn_5"), "corridor_key": "c_ns_north_mid", "profile": "high_speed", "quad_rank": 11},
        "NS_South_Mid": {"endpoints": ("Capital_Ringbahn_13", "Junction_South_Crossroads"), "corridor_key": "c_ns_south_mid", "profile": "high_speed", "quad_rank": 12},
        "NS_South_Outer": {"endpoints": ("Junction_South_Crossroads", "South_Gateway"), "corridor_key": "c_ns_south_out", "profile": "high_speed", "quad_rank": 13},

        # Alpine Transit & Southeast River Valley Trunks
        "Alpine_HighPass": {"endpoints": ("Alpine_Summit", "Alpine_Junction"), "corridor_key": "c_alpine_pass", "profile": "high_speed", "quad_rank": 14},
        "Alpine_Descent_North": {"endpoints": ("Alpine_Junction", "Junction_Alpine_Midland"), "corridor_key": "c_alpine_desc_n", "profile": "high_speed", "quad_rank": 15},
        "Alpine_Descent_South": {"endpoints": ("Junction_Alpine_Midland", "Capital_Ringbahn_9"), "corridor_key": "c_alpine_desc_s", "profile": "high_speed", "quad_rank": 16},
        "River_Valley_Main": {"endpoints": ("Capital_Ringbahn_13", "Southeast_River_City"), "corridor_key": "c_river_valley", "profile": "high_speed", "quad_rank": 17},
        "Suncoast_Line": {"endpoints": ("Southeast_River_City", "Suncoast_Metropolis"), "corridor_key": "c_suncoast", "profile": "high_speed", "quad_rank": 18},

        # Northern Maritime Coast
        "NorthCoast_West": {"endpoints": ("Alpine_Junction", "Bayside_City"), "corridor_key": "c_nc_west", "profile": "regional", "quad_rank": 19},
        "NorthCoast_Mid": {"endpoints": ("Bayside_City", "Northport_Hub"), "corridor_key": "c_nc_mid", "profile": "regional", "quad_rank": 20},
        "NorthCoast_East": {"endpoints": ("Northport_Hub", "Northeast_Junction"), "corridor_key": "c_nc_east", "profile": "regional", "quad_rank": 21},

        # Western Foothills & Southwest Maritime Coast
        "West_Foothill_Trunk": {"endpoints": ("Alpine_Junction", "West_Metropolis"), "corridor_key": "c_wf_trunk", "profile": "regional", "quad_rank": 22},
        "Southwest_Coast_North": {"endpoints": ("West_Metropolis", "Junction_Southwest_Coast"), "corridor_key": "c_sw_coast_n", "profile": "regional", "quad_rank": 23},
        "Southwest_Coast_South": {"endpoints": ("Junction_Southwest_Coast", "South_Gateway"), "corridor_key": "c_sw_coast_s", "profile": "regional", "quad_rank": 24},

        # Eastern Lakes & South Coast
        "East_Lake_Trunk": {"endpoints": ("Northeast_Junction", "East_Lakes_Capital"), "corridor_key": "c_el_trunk", "profile": "regional", "quad_rank": 25},
        "East_Central_Connector": {"endpoints": ("East_Lakes_Capital", "Southeast_River_City"), "corridor_key": "c_ec_conn", "profile": "regional", "quad_rank": 26},
        "South_Maritime_Coast": {"endpoints": ("South_Gateway", "Suncoast_Metropolis"), "corridor_key": "c_sm_coast", "profile": "regional", "quad_rank": 27},

        # Secondary Inter-Regional Diagonals
        "Diagonal_Bay_To_Capital": {"endpoints": ("Bayside_City", "Capital_Ringbahn_5"), "corridor_key": "c_diag_bay", "profile": "regional", "quad_rank": 28},
        "Diagonal_Neustadt_To_Capital": {"endpoints": ("Northeast_Junction", "Capital_Ringbahn_1"), "corridor_key": "c_diag_neu", "profile": "regional", "quad_rank": 29},
        "Diagonal_Capital_To_Suncoast": {"endpoints": ("Capital_Ringbahn_13", "Suncoast_Metropolis"), "corridor_key": "c_diag_sun", "profile": "regional", "quad_rank": 30},

        # Dedicated Freight Outer Bypass (Güteraußenring - GAR) & Trans-Valley Corridors
        "Midland_West": {"endpoints": ("West_Metropolis", "Junction_Alpine_Midland"), "corridor_key": "c_mid_w", "profile": "freight", "quad_rank": 31},
        "Midland_Central": {"endpoints": ("Junction_Alpine_Midland", "Junction_North_Crossroads"), "corridor_key": "c_mid_c", "profile": "freight", "quad_rank": 32},
        "Midland_East": {"endpoints": ("Junction_North_Crossroads", "Northeast_Junction"), "corridor_key": "c_mid_e", "profile": "freight", "quad_rank": 33},

        "Southern_Plains_West": {"endpoints": ("Rivermouth_Port", "Junction_Southwest_Coast"), "corridor_key": "c_sp_w", "profile": "freight", "quad_rank": 34},
        "Southern_Plains_Mid": {"endpoints": ("Junction_Southwest_Coast", "Junction_South_Crossroads"), "corridor_key": "c_sp_m", "profile": "freight", "quad_rank": 35},
        "Southern_Plains_East": {"endpoints": ("Junction_South_Crossroads", "Suncoast_Metropolis"), "corridor_key": "c_sp_e", "profile": "freight", "quad_rank": 36},

        "Eastern_Meridian_North": {"endpoints": ("Northeast_Junction", "Junction_East_Crossroads"), "corridor_key": "c_em_n", "profile": "freight", "quad_rank": 37},
        "Eastern_Meridian_South": {"endpoints": ("Junction_East_Crossroads", "Southeast_River_City"), "corridor_key": "c_em_s", "profile": "freight", "quad_rank": 38},
    }

    # 2. Regional Branch Corridors (Explicit regional profile and 2-track assignment)
    branch_specs = [
        ("Branch_Glacier_Peak", "Alpine_Summit", "Branch_Glacier_Peak_Terminus"),
        ("Branch_Matterhorn_View", "Alpine_Summit", "Branch_Matterhorn_View_Terminus"),
        ("Branch_Lake_Lucerne_Valley", "Alpine_Junction", "Branch_Lake_Lucerne_Valley_Terminus"),
        ("Branch_SilverMine_Gorge", "Alpine_Junction", "Branch_SilverMine_Gorge_Terminus"),
        ("Branch_NorthFjord_Peninsula", "Bayside_City", "Branch_NorthFjord_Peninsula_Terminus"),
        ("Branch_NorthBay_FishHarbor", "Bayside_City", "Branch_NorthBay_FishHarbor_Terminus"),
        ("Branch_DeepSea_Container_Dock", "Northport_Hub", "Branch_DeepSea_Container_Dock_Terminus"),
        ("Branch_Naval_Shipyard", "Northport_Hub", "Branch_Naval_Shipyard_Terminus"),
        ("Branch_AmberCoast_Resort", "Northeast_Junction", "Branch_AmberCoast_Resort_Terminus"),
        ("Branch_Highland_Windmill_Park", "Northeast_Junction", "Branch_Highland_Windmill_Park_Terminus"),
        ("Branch_Ruhr_Mining_Basin", "West_Metropolis", "Branch_Ruhr_Mining_Basin_Terminus"),
        ("Branch_CoalBasin_Branch", "West_Metropolis", "Branch_CoalBasin_Branch_Terminus"),
        ("Branch_Estuary_Oil_Refinery", "Rivermouth_Port", "Branch_Estuary_Oil_Refinery_Terminus"),
        ("Branch_Petrochemical_Dock", "Rivermouth_Port", "Branch_Petrochemical_Dock_Terminus"),
        ("Branch_Rhone_Delta_Wetlands", "South_Gateway", "Branch_Rhone_Delta_Wetlands_Terminus"),
        ("Branch_SaltMarsh_Terminal", "South_Gateway", "Branch_SaltMarsh_Terminal_Terminus"),
        ("Branch_Riviera_Promenade", "Suncoast_Metropolis", "Branch_Riviera_Promenade_Terminus"),
        ("Branch_Cape_Lighthouse", "Suncoast_Metropolis", "Branch_Cape_Lighthouse_Terminus"),
        ("Branch_Southern_Highlands", "Southeast_River_City", "Branch_Southern_Highlands_Terminus"),
        ("Branch_Vineyard_Hills", "Southeast_River_City", "Branch_Vineyard_Hills_Terminus"),
        ("Branch_Eastern_Pine_Forest", "East_Lakes_Capital", "Branch_Eastern_Pine_Forest_Terminus"),
        ("Branch_Crystal_Lake_Resort", "East_Lakes_Capital", "Branch_Crystal_Lake_Resort_Terminus"),
        ("Branch_Continental_Border_Post", "East_Border_Terminal", "Branch_Continental_Border_Post_Terminus"),
        ("Branch_Customs_Logistics_Park", "East_Border_Terminal", "Branch_Customs_Logistics_Park_Terminus"),
    ]
    for b_prefix, u_hub, v_term in branch_specs:
        CORRIDOR_SPECS[b_prefix] = {
            "endpoints": (u_hub, v_term),
            "corridor_key": b_prefix,
            "profile": "regional",
            "tracks": 2,
            "quad_rank": 999
        }

    # Number of corridors upgraded to 4-track according to cfg.quad_track_hs_ratio
    trunk_keys = [k for k, v in CORRIDOR_SPECS.items() if v.get("quad_rank", 999) <= 38]
    max_quad_corridors = int(round(len(trunk_keys) * cfg.quad_track_hs_ratio))

    # Link each defined corridor sequentially
    for prefix, spec in CORRIDOR_SPECS.items():
        start_id, end_id = spec["endpoints"]
        if start_id not in stn_map or end_id not in stn_map:
            continue

        c_key = spec.get("corridor_key", prefix)
        line_stns = [s for s in settlements if (s.corridor_key == c_key or s.id.startswith(f"{prefix}_")) and s.id not in (start_id, end_id)]

        s_start = stn_map[start_id]
        s_end = stn_map[end_id]
        dx = s_end.x - s_start.x
        dy = s_end.y - s_start.y
        mag2 = dx * dx + dy * dy
        if mag2 > 0:
            line_stns.sort(key=lambda stn: ((stn.x - s_start.x) * dx + (stn.y - s_start.y) * dy) / mag2)

        sequence = [start_id] + [s.id for s in line_stns] + [end_id]
        prof = spec["profile"]
        quad_rank = spec.get("quad_rank", 999)
        tracks = 4 if quad_rank <= max_quad_corridors else 2

        for i in range(len(sequence) - 1):
            u_id = sequence[i]
            v_id = sequence[i+1]
            cid = f"corr_{prefix}_{i+1}"
            add_corridor_seg(cid, u_id, v_id, profile=prof, tracks=tracks, has_xov=(i % 2 == 1 and tracks == 4))

    # 2.1 Regional Redundancy Loops (Connecting proximate dead-end branch termini into circular loops)
    REGIONAL_LOOPS: List[Tuple[str, str, str, str]] = [
        ("Loop_Alpine_Peaks", "Branch_Glacier_Peak_Terminus", "Branch_Matterhorn_View_Terminus", "regional"),
        ("Loop_Northport_Harbor", "Branch_DeepSea_Container_Dock_Terminus", "Branch_Naval_Shipyard_Terminus", "freight"),
        ("Loop_Rivermouth_Industrial", "Branch_Estuary_Oil_Refinery_Terminus", "Branch_Petrochemical_Dock_Terminus", "freight"),
        ("Loop_Suncoast_Riviera", "Branch_Riviera_Promenade_Terminus", "Branch_Cape_Lighthouse_Terminus", "regional"),
        ("Loop_Highlands_Vineyards", "Branch_Southern_Highlands_Terminus", "Branch_Vineyard_Hills_Terminus", "regional"),
        ("Loop_Southern_Border_Forest", "Branch_Eastern_Pine_Forest_Terminus", "Branch_Continental_Border_Post_Terminus", "regional"),
        ("Loop_Northern_Lakes_Customs", "Branch_Crystal_Lake_Resort_Terminus", "Branch_Customs_Logistics_Park_Terminus", "regional"),
        ("Loop_Delta_Wetlands", "Branch_Rhone_Delta_Wetlands_Terminus", "Branch_SaltMarsh_Terminal_Terminus", "regional"),
    ]
    for loop_id, u_term, v_term, prof in REGIONAL_LOOPS:
        add_corridor_seg(loop_id, u_term, v_term, profile=prof, tracks=2)

    # 3. Capital Orbital Ringbahn (Cyclic closed loop)
    ring_stns = [s for s in settlements if s.id.startswith("Capital_Ringbahn_")]
    ring_stns.sort(key=lambda s: int(s.id.split('_')[-1]))
    num_ring = len(ring_stns)
    for i in range(num_ring):
        u = ring_stns[i].id
        v = ring_stns[(i + 1) % num_ring].id
        add_corridor_seg(f"corr_Ringbahn_{i+1}", u, v, profile="commuter", tracks=2)

    # 4. Metropolitan S-Bahn Commuter Radial Spokes
    sbahn_groups: Dict[str, List[Settlement]] = {}
    for s in settlements:
        if s.tier == "commuter_halt" and s.parent_hub_id and "_H" in s.id:
            spoke_key = s.id.split("_H")[0]
            sbahn_groups.setdefault(spoke_key, []).append(s)

    for spoke_key, halts in sbahn_groups.items():
        parent_id = halts[0].parent_hub_id
        if not parent_id or parent_id not in stn_map:
            continue
        parent = stn_map[parent_id]
        halts.sort(key=lambda h: math.hypot(h.x - parent.x, h.y - parent.y))
        seq = [parent_id] + [h.id for h in halts]
        for i in range(len(seq) - 1):
            cid = f"sbahn_{spoke_key}_{i+1}"
            add_corridor_seg(cid, seq[i], seq[i+1], profile="commuter", tracks=2)

    # 5. Heavy Freight Logistics Spurs
    for s in settlements:
        if s.tier == "freight_yard" and s.parent_hub_id:
            add_corridor_seg(f"spur_{s.id}", s.parent_hub_id, s.id, profile="freight", tracks=2)

    # 6. Central Hub Bi-Level Grade-Separated Transfer Ramp
    if "Capital_Central_EW" in stn_map and "Capital_Central_NS" in stn_map:
        add_corridor_seg(
            "transfer_Capital", "Capital_Central_EW", "Capital_Central_NS",
            profile="regional", tracks=2,
            v0_ovr=(0.707, 0.707), v1_ovr=(-0.707, -0.707)
        )

    # 7. Connect Any Expansion Towns to Nearest Mainline Station
    ext_stns = [s for s in settlements if "_Ext_" in s.id]
    for ext_s in ext_stns:
        # Connect to closest station
        closest = min(
            (s for s in settlements if s.id != ext_s.id and "_Ext_" not in s.id and s.tier in ("town", "regional_city")),
            key=lambda s: math.hypot(s.x - ext_s.x, s.y - ext_s.y),
            default=None
        )
        if closest:
            add_corridor_seg(f"corr_{ext_s.id}", closest.id, ext_s.id, profile="regional", tracks=2)

    return corridors
