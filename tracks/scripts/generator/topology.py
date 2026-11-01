"""
topology.py
Authentic organic national railway topology generator.
Constructs natural, smoothly curving, collinear running tracks along
designated organic national corridors, maritime coasts, alpine valleys,
and commuter networks. Ensures zero S-bends or corkscrews.
"""

import math
from typing import List, Dict, Tuple, Optional, Set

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

    # 1. Defined Primary Corridors & Their Endpoints
    corridor_endpoints = {
        # Trans-National 4-Track Quad Mainlines
        "EW_Port_To_WestMetro": ("Rivermouth_Port", "West_Metropolis"),
        "EW_WestMain": ("West_Metropolis", "Capital_Central_EW"),
        "EW_EastMain": ("Capital_Central_EW", "East_Lakes_Capital"),
        "EW_EastBorder": ("East_Lakes_Capital", "East_Border_Terminal"),
        "NS_NorthMain": ("Northport_Hub", "Capital_Central_NS"),
        "NS_SouthMain": ("Capital_Central_NS", "South_Gateway"),

        # Alpine Transit & Southeast River Valley Trunks
        "Alpine_HighPass": ("Alpine_Summit", "Alpine_Junction"),
        "Alpine_Descent": ("Alpine_Junction", "Capital_Central_EW"),
        "River_Valley_Main": ("Capital_Central_EW", "Southeast_River_City"),
        "Suncoast_Line": ("Southeast_River_City", "Suncoast_Metropolis"),

        # Northern Maritime Coast
        "NorthCoast_West": ("Alpine_Junction", "Bayside_City"),
        "NorthCoast_Mid": ("Bayside_City", "Northport_Hub"),
        "NorthCoast_East": ("Northport_Hub", "Northeast_Junction"),

        # Western Foothills & Southwest Maritime Coast
        "West_Foothill_Trunk": ("Alpine_Junction", "West_Metropolis"),
        "Southwest_Coast_Arc": ("West_Metropolis", "South_Gateway"),

        # Eastern Lakes & South Coast
        "East_Lake_Trunk": ("Northeast_Junction", "East_Lakes_Capital"),
        "East_Central_Connector": ("East_Lakes_Capital", "Southeast_River_City"),
        "South_Maritime_Coast": ("South_Gateway", "Suncoast_Metropolis"),

        # Secondary Inter-Regional Diagonals
        "Diagonal_Bay_To_Capital": ("Bayside_City", "Capital_Central_NS"),
        "Diagonal_Neustadt_To_Capital": ("Northeast_Junction", "Capital_Central_EW"),
        "Diagonal_Capital_To_Suncoast": ("Capital_Central_NS", "Suncoast_Metropolis"),

        # Trans-Valley Midland & Southern Plains
        "Midland_Trans_Valley": ("West_Metropolis", "Northeast_Junction"),
        "Southern_Plains_Trunk": ("Rivermouth_Port", "Suncoast_Metropolis"),
        "Eastern_Meridian_Main": ("Northeast_Junction", "Southeast_River_City"),
    }

    # 2. Branch Corridors (24 branches)
    branch_endpoints = [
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
    for b_prefix, u_hub, v_term in branch_endpoints:
        corridor_endpoints[b_prefix] = (u_hub, v_term)

    # Link each defined corridor sequentially
    for prefix, (start_id, end_id) in corridor_endpoints.items():
        if start_id not in stn_map or end_id not in stn_map:
            continue

        line_stns = [s for s in settlements if s.id.startswith(prefix) and s.id not in (start_id, end_id)]

        s_start = stn_map[start_id]
        s_end = stn_map[end_id]
        dx = s_end.x - s_start.x
        dy = s_end.y - s_start.y
        mag2 = dx * dx + dy * dy
        if mag2 > 0:
            line_stns.sort(key=lambda stn: ((stn.x - s_start.x) * dx + (stn.y - s_start.y) * dy) / mag2)

        sequence = [start_id] + [s.id for s in line_stns] + [end_id]
        is_hs = "Main" in prefix or "Pass" in prefix or "Valley" in prefix or "Descent" in prefix or "Port" in prefix or "Border" in prefix
        is_quad = "EW_" in prefix or "NS_" in prefix
        prof = "high_speed" if is_hs else "regional"
        tracks = 4 if is_quad else 2

        for i in range(len(sequence) - 1):
            u_id = sequence[i]
            v_id = sequence[i+1]
            cid = f"corr_{prefix}_{i+1}"
            add_corridor_seg(cid, u_id, v_id, profile=prof, tracks=tracks, has_xov=(i % 2 == 1 and tracks == 4))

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
