"""
geography.py
Authentic organic national railway settlement and geography generator.
Synthesizes a realistic, geographically constrained national rail network
(balancing organic topography, natural corridors, asymmetric regions,
and 0-degree collinear throat alignment).
"""

import math
import numpy as np
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Tuple

from .config import GeneratorConfig

@dataclass
class Settlement:
    """Represents a microscopic railway station, terminal hub, commuter halt, or logistics yard."""
    id: str
    name: str
    tier: str  # megacity, regional_city, town, commuter_halt, freight_yard
    x: float
    y: float
    z: float
    angle: float
    platforms: int
    yards: int
    thru_tracks: int = 0
    thru_speed: float = 83.33
    length: float = 600.0
    has_pockets: bool = False
    num_pockets: int = 0
    pocket_length: float = 550.0
    parent_hub_id: Optional[str] = None
    corridor_key: Optional[str] = None
    is_terminal: bool = False

# Authoritative Major Metropolises & Natural Geographic Hubs (Tier 1 Hubs)
# Asymmetrically placed across realistic terrain (coastlines, river basins, alpine massifs)
ORGANIC_MEGACITIES: List[Dict] = [
    # 1. Central Metropolitan Heart (River Basin)
    {"id": "Capital_Central_EW", "name": "Capital Central Station (EW)", "tier": "megacity", "x": -8000.0, "y": -4000.0, "z": 12.0, "angle": 5.0, "platforms": 10, "yards": 8, "thru_tracks": 0, "length": 900.0, "has_pockets": True, "num_pockets": 4},
    {"id": "Capital_Central_NS", "name": "Capital Central Viaduct (NS)", "tier": "megacity", "x": -8000.0, "y": -4000.0, "z": 26.0, "angle": 95.0, "platforms": 10, "yards": 8, "thru_tracks": 0, "length": 900.0, "has_pockets": True, "num_pockets": 4},

    # 2. Northwest Alpine Massif (High Mountain Pass & Junction)
    {"id": "Alpine_Junction", "name": "Altdorf Alpine Junction", "tier": "megacity", "x": -56000.0, "y": 48000.0, "z": 85.0, "angle": 140.0, "platforms": 8, "yards": 8, "thru_tracks": 0, "length": 900.0, "has_pockets": True, "num_pockets": 2},
    {"id": "Alpine_Summit", "name": "Gotthard Alpine Pass Terminus", "tier": "megacity", "x": -75000.0, "y": 68000.0, "z": 145.0, "angle": 130.0, "platforms": 8, "yards": 8, "thru_tracks": 0, "length": 850.0, "has_pockets": True, "num_pockets": 2},

    # 3. Northern Maritime Coast & Harbors
    {"id": "Northport_Hub", "name": "Nordhafen Ocean Terminal", "tier": "megacity", "x": 12000.0, "y": 72000.0, "z": 4.0, "angle": 85.0, "platforms": 10, "yards": 12, "thru_tracks": 0, "length": 900.0, "has_pockets": True, "num_pockets": 4},
    {"id": "Bayside_City", "name": "Bayside Maritime City", "tier": "megacity", "x": -35000.0, "y": 64000.0, "z": 8.0, "angle": 45.0, "platforms": 8, "yards": 8, "thru_tracks": 0, "length": 850.0, "has_pockets": True, "num_pockets": 2},

    # 4. Western Industrial Heartland & River Valley
    {"id": "West_Metropolis", "name": "West Industrial Metropolis", "tier": "megacity", "x": -72000.0, "y": -8000.0, "z": 18.0, "angle": -5.0, "platforms": 10, "yards": 14, "thru_tracks": 0, "length": 900.0, "has_pockets": True, "num_pockets": 4},
    {"id": "Rivermouth_Port", "name": "Rhine-Mouth Container Port", "tier": "megacity", "x": -88000.0, "y": -32000.0, "z": 2.0, "angle": -25.0, "platforms": 8, "yards": 10, "thru_tracks": 0, "length": 850.0, "has_pockets": True, "num_pockets": 2},

    # 5. Southern Delta & Suncoast
    {"id": "South_Gateway", "name": "South Delta Gateway", "tier": "megacity", "x": -12000.0, "y": -74000.0, "z": 3.0, "angle": 85.0, "platforms": 10, "yards": 12, "thru_tracks": 0, "length": 900.0, "has_pockets": True, "num_pockets": 4},
    {"id": "Suncoast_Metropolis", "name": "Suncoast Resort Metropolis", "tier": "megacity", "x": 58000.0, "y": -58000.0, "z": 5.0, "angle": 125.0, "platforms": 10, "yards": 10, "thru_tracks": 0, "length": 900.0, "has_pockets": True, "num_pockets": 4},

    # 6. Eastern Great Lakes & University Valleys
    {"id": "East_Lakes_Capital", "name": "East Lakes Metropolitan Hub", "tier": "megacity", "x": 68000.0, "y": 12000.0, "z": 22.0, "angle": 10.0, "platforms": 10, "yards": 12, "thru_tracks": 0, "length": 900.0, "has_pockets": True, "num_pockets": 4},
    {"id": "Northeast_Junction", "name": "Neustadt Rail Crossroads", "tier": "megacity", "x": 48000.0, "y": 46000.0, "z": 35.0, "angle": 50.0, "platforms": 8, "yards": 8, "thru_tracks": 0, "length": 900.0, "has_pockets": True, "num_pockets": 2},
    {"id": "Southeast_River_City", "name": "Donau River Metropolis", "tier": "megacity", "x": 42000.0, "y": -25000.0, "z": 14.0, "angle": 155.0, "platforms": 8, "yards": 8, "thru_tracks": 0, "length": 900.0, "has_pockets": True, "num_pockets": 2},

    # 7. Far Continental Gateway
    {"id": "East_Border_Terminal", "name": "East Continental Gateway", "tier": "megacity", "x": 92000.0, "y": 22000.0, "z": 12.0, "angle": 15.0, "platforms": 8, "yards": 8, "thru_tracks": 0, "length": 850.0, "has_pockets": True, "num_pockets": 2, "is_terminal": True},
]

# Authoritative National Interchange Junction Stations (Resolving Planar Crossings)
NATIONAL_INTERCHANGE_JUNCTIONS: List[Dict] = [
    {
        "id": "Junction_Alpine_Midland",
        "name": "Altdorf-Midland Crossroads Interchange",
        "tier": "regional_city",
        "x": -32000.0, "y": 20000.0, "z": 28.0, "angle": 135.0,
        "platforms": 6, "yards": 2, "thru_tracks": 2, "thru_speed": 83.33, "length": 700.0,
        "has_pockets": True, "num_pockets": 2,
        "corridor_key": "junc_alpine_midland"
    },
    {
        "id": "Junction_North_Crossroads",
        "name": "Nordmark Grand Interchange",
        "tier": "regional_city",
        "x": 2500.0, "y": 28000.0, "z": 20.0, "angle": 80.0,
        "platforms": 8, "yards": 4, "thru_tracks": 2, "thru_speed": 83.33, "length": 750.0,
        "has_pockets": True, "num_pockets": 2,
        "corridor_key": "junc_north_cross"
    },
    {
        "id": "Junction_South_Crossroads",
        "name": "South Delta Plains Interchange",
        "tier": "regional_city",
        "x": -11000.0, "y": -50000.0, "z": 10.0, "angle": 90.0,
        "platforms": 6, "yards": 2, "thru_tracks": 2, "thru_speed": 83.33, "length": 700.0,
        "has_pockets": True, "num_pockets": 2,
        "corridor_key": "junc_south_cross"
    },
    {
        "id": "Junction_East_Crossroads",
        "name": "Donau-Lakes Crossroads Interchange",
        "tier": "regional_city",
        "x": 45000.0, "y": 8000.0, "z": 18.0, "angle": 10.0,
        "platforms": 8, "yards": 4, "thru_tracks": 2, "thru_speed": 83.33, "length": 750.0,
        "has_pockets": True, "num_pockets": 2,
        "corridor_key": "junc_east_cross"
    },
    {
        "id": "Junction_Southwest_Coast",
        "name": "West Coast Estuary Interchange",
        "tier": "regional_city",
        "x": -78000.0, "y": -35000.0, "z": 8.0, "angle": -30.0,
        "platforms": 6, "yards": 2, "thru_tracks": 2, "thru_speed": 44.44, "length": 700.0,
        "has_pockets": True, "num_pockets": 2,
        "corridor_key": "junc_sw_coast"
    },
]

def build_catmull_rom_spline(pts: List[Tuple[float, float]], num_samples: int = 300) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Generates a smooth, natural spline through a list of 2D waypoints."""
    n = len(pts)
    if n == 2:
        xs = np.linspace(pts[0][0], pts[1][0], num_samples)
        ys = np.linspace(pts[0][1], pts[1][1], num_samples)
        dx = pts[1][0] - pts[0][0]
        dy = pts[1][1] - pts[0][1]
        angles = np.full(num_samples, math.degrees(math.atan2(dy, dx)))
        return xs, ys, angles

    dists = [0.0]
    for i in range(1, n):
        dists.append(dists[-1] + math.hypot(pts[i][0] - pts[i-1][0], pts[i][1] - pts[i-1][1]))
    total_d = dists[-1]

    all_x, all_y = [], []
    for s_idx in range(num_samples):
        target_d = s_idx / (num_samples - 1) * total_d
        idx = 0
        while idx < n - 2 and dists[idx + 1] < target_d:
            idx += 1
        seg_d = dists[idx + 1] - dists[idx]
        t = (target_d - dists[idx]) / seg_d if seg_d > 0 else 0.0

        p0 = pts[max(0, idx - 1)]
        p1 = pts[idx]
        p2 = pts[idx + 1]
        p3 = pts[min(n - 1, idx + 2)]

        tt = t * t
        ttt = tt * t
        q0 = -ttt + 2*tt - t
        q1 = 3*ttt - 5*tt + 2
        q2 = -3*ttt + 4*tt + t
        q3 = ttt - tt

        rx = 0.5 * (p0[0]*q0 + p1[0]*q1 + p2[0]*q2 + p3[0]*q3)
        ry = 0.5 * (p0[1]*q0 + p1[1]*q1 + p2[1]*q2 + p3[1]*q3)
        all_x.append(rx)
        all_y.append(ry)

    all_x = np.array(all_x)
    all_y = np.array(all_y)
    dx = np.gradient(all_x)
    dy = np.gradient(all_y)
    angles = np.degrees(np.arctan2(dy, dx))
    return all_x, all_y, angles

def generate_procedural_geography(cfg: GeneratorConfig, preserve_historic_core: bool = True) -> List[Settlement]:
    """
    Generates an authentic organic national railway settlement hierarchy.
    Combines realistic geography, asymmetric regions, smooth curving splines,
    and 0-degree collinear throat alignment.
    """
    import random
    random.seed(cfg.seed)
    np.random.seed(cfg.seed)

    settlements: List[Settlement] = []
    settlement_ids = set()

    def register_settlement(s: Settlement):
        if s.id in settlement_ids:
            return
        settlement_ids.add(s.id)
        settlements.append(s)

    # 1. Register Major Metropolises
    for m in ORGANIC_MEGACITIES:
        mx = m["x"] if preserve_historic_core else m["x"] + float(np.random.uniform(-1500, 1500))
        my = m["y"] if preserve_historic_core else m["y"] + float(np.random.uniform(-1500, 1500))
        register_settlement(Settlement(
            id=m["id"], name=m["name"], tier=m["tier"],
            x=round(mx, 1), y=round(my, 1), z=m["z"], angle=m["angle"],
            platforms=m["platforms"], yards=m["yards"],
            thru_tracks=m["thru_tracks"], length=m["length"],
            has_pockets=m["has_pockets"], num_pockets=m["num_pockets"],
            corridor_key=m["id"],
            is_terminal=m.get("is_terminal", False)
        ))

    # 2. Register National Interchange Junction Stations (Resolving Planar Crossings)
    for junc in NATIONAL_INTERCHANGE_JUNCTIONS:
        jx = junc["x"] if preserve_historic_core else junc["x"] + float(np.random.uniform(-800, 800))
        jy = junc["y"] if preserve_historic_core else junc["y"] + float(np.random.uniform(-800, 800))
        register_settlement(Settlement(
            id=junc["id"], name=junc["name"], tier=junc["tier"],
            x=round(jx, 1), y=round(jy, 1), z=junc["z"], angle=junc["angle"],
            platforms=junc["platforms"], yards=junc["yards"],
            thru_tracks=junc["thru_tracks"], thru_speed=junc.get("thru_speed", 83.33),
            length=junc["length"], has_pockets=junc["has_pockets"],
            num_pockets=junc["num_pockets"], corridor_key=junc["corridor_key"]
        ))

    # Helper to add intermediate towns along an organic curving spline with smooth vertical gradient
    def populate_curved_line(
        control_pts: List[Tuple[float, float]],
        count: int,
        prefix: str,
        corridor_key: str,
        is_hs: bool = False,
        z_start: Optional[float] = None,
        z_end: Optional[float] = None,
        z_waypoints: Optional[List[float]] = None
    ):
        xs, ys, angles = build_catmull_rom_spline(control_pts, num_samples=300)
        total_samples = len(xs)
        for i in range(1, count + 1):
            idx = int(round(i / (count + 1) * (total_samples - 1)))
            x = float(xs[idx])
            y = float(ys[idx])
            angle = float(angles[idx])
            sid = f"{prefix}_{i}"
            is_reg = (i == count // 2 and count >= 5)
            tier = "regional_city" if is_reg else "town"
            if z_waypoints is not None and len(z_waypoints) >= 2:
                # Piecewise linear interpolation across z_waypoints matching control_pts spacing
                t = i / (count + 1) * (len(z_waypoints) - 1)
                seg_idx = min(int(t), len(z_waypoints) - 2)
                seg_t = t - seg_idx
                z = z_waypoints[seg_idx] + seg_t * (z_waypoints[seg_idx + 1] - z_waypoints[seg_idx])
            elif z_start is not None and z_end is not None:
                t = i / (count + 1)
                z = z_start + t * (z_end - z_start)
            else:
                z = 10.0 + (abs(x) + abs(y)) * 0.00025
            register_settlement(Settlement(
                id=sid,
                name=f"{prefix} Station {i}",
                tier=tier,
                x=round(x, 1), y=round(y, 1), z=round(z, 1),
                angle=round(angle, 1),
                platforms=4 if is_reg else 2,
                yards=2 if is_reg else 1,
                thru_tracks=2,
                thru_speed=83.33 if is_hs else 44.44,
                length=550.0 if is_reg else 420.0,
                corridor_key=corridor_key
            ))

    target_stations = cfg.num_stations
    props = cfg.tier_proportions
    target_commuter = max(16, int(round(target_stations * props.get("commuter_halt", 0.30))))

    # Dynamic line scaling based on station budget
    scale = target_stations / 500.0
    n_main_long = max(4, int(round(12 * scale)))
    n_main_mid = max(3, int(round(9 * scale)))
    n_main_short = max(2, int(round(5 * scale)))
    n_branch = max(2, int(round(5 * scale)))
    rem_commuter = max(0, target_commuter - 16)
    halts_cap = max(2, int(round(rem_commuter * 0.35 / 5)))
    halts_other = max(1, int(round(rem_commuter * 0.65 / 15)))

    # 3. Trans-National 4-Track Quad Super-Trunk Mainlines
    populate_curved_line([(-88000.0, -32000.0), (-72000.0, -8000.0)], n_main_short, "EW_Port_To_WestMetro", "c_ew_port", is_hs=True, z_start=2.0, z_end=18.0)
    populate_curved_line([(-72000.0, -8000.0), (-48000.0, -6000.0), (-25000.0, -4000.0)], n_main_mid, "EW_WestMain", "c_ew_west", is_hs=True, z_start=18.0, z_end=14.0)
    populate_curved_line([(-25000.0, -4000.0), (-8000.0, -4000.0)], n_main_short, "Stadtbahn_West", "c_stadtbahn_w", is_hs=True, z_start=14.0, z_end=12.0)
    populate_curved_line([(-8000.0, -4000.0), (9000.0, -4000.0)], n_main_short, "Stadtbahn_East", "c_stadtbahn_e", is_hs=True, z_start=12.0, z_end=14.0)
    populate_curved_line([(9000.0, -4000.0), (28000.0, 2000.0), (45000.0, 8000.0)], n_main_mid, "EW_East_Outer", "c_ew_east_out", is_hs=True, z_start=14.0, z_end=18.0)
    populate_curved_line([(45000.0, 8000.0), (58000.0, 10000.0), (68000.0, 12000.0)], n_main_short, "EW_East_Border", "c_ew_east_border", is_hs=True, z_start=18.0, z_end=22.0)
    populate_curved_line([(68000.0, 12000.0), (92000.0, 22000.0)], n_main_short, "EW_EastBorder", "c_ew_border", is_hs=True, z_start=22.0, z_end=12.0)

    # North-South Grand Spine
    populate_curved_line([(12000.0, 72000.0), (6000.0, 48000.0), (2500.0, 28000.0)], n_main_mid, "NS_North_Outer", "c_ns_north_out", is_hs=True, z_start=4.0, z_end=20.0)
    populate_curved_line([(2500.0, 28000.0), (-3000.0, 19000.0), (-8000.0, 11000.0)], n_main_mid, "NS_North_Mid", "c_ns_north_mid", is_hs=True, z_start=20.0, z_end=20.0)
    populate_curved_line([(-8000.0, 11000.0), (-8000.0, -4000.0)], n_main_short, "NS_Spine_North", "c_ns_spine_n", is_hs=True, z_start=20.0, z_end=26.0)
    populate_curved_line([(-8000.0, -4000.0), (-8000.0, -19000.0)], n_main_short, "NS_Spine_South", "c_ns_spine_s", is_hs=True, z_start=26.0, z_end=20.0)
    populate_curved_line([(-8000.0, -19000.0), (-9500.0, -34000.0), (-11000.0, -50000.0)], n_main_mid, "NS_South_Mid", "c_ns_south_mid", is_hs=True, z_start=20.0, z_end=10.0)
    populate_curved_line([(-11000.0, -50000.0), (-11500.0, -62000.0), (-12000.0, -74000.0)], n_main_short, "NS_South_Outer", "c_ns_south_out", is_hs=True, z_start=10.0, z_end=3.0)

    # 4. Alpine Transit & Southeast River Valley Trunks
    populate_curved_line([(-75000.0, 68000.0), (-56000.0, 48000.0)], n_main_short, "Alpine_HighPass", "c_alpine_pass", is_hs=True, z_start=145.0, z_end=85.0)
    populate_curved_line([(-56000.0, 48000.0), (-44000.0, 34000.0), (-32000.0, 20000.0)], n_main_mid, "Alpine_Descent_North", "c_alpine_desc_n", is_hs=True, z_start=85.0, z_end=28.0)
    populate_curved_line([(-32000.0, 20000.0), (-28000.0, 8000.0), (-25000.0, -4000.0)], n_main_mid, "Alpine_Descent_South", "c_alpine_desc_s", is_hs=True, z_start=28.0, z_end=14.0)
    populate_curved_line([(-8000.0, -19000.0), (18000.0, -22000.0), (42000.0, -25000.0)], n_main_mid, "River_Valley_Main", "c_river_valley", is_hs=True, z_start=20.0, z_end=14.0)
    populate_curved_line([(42000.0, -25000.0), (52000.0, -42000.0), (58000.0, -58000.0)], n_main_mid, "Suncoast_Line", "c_suncoast", is_hs=True, z_start=14.0, z_end=5.0)

    # 5. Northern Maritime Coastal Trunk
    populate_curved_line([(-56000.0, 48000.0), (-46000.0, 58000.0), (-35000.0, 64000.0)], n_main_short, "NorthCoast_West", "c_nc_west", z_start=85.0, z_end=8.0)
    populate_curved_line([(-35000.0, 64000.0), (-10000.0, 70000.0), (12000.0, 72000.0)], n_main_mid, "NorthCoast_Mid", "c_nc_mid", z_start=8.0, z_end=4.0)
    populate_curved_line([(12000.0, 72000.0), (32000.0, 62000.0), (48000.0, 46000.0)], n_main_mid, "NorthCoast_East", "c_nc_east", z_start=4.0, z_end=35.0)

    # 6. Western Foothills & Southwest Maritime Coast
    populate_curved_line([(-56000.0, 48000.0), (-66000.0, 20000.0), (-72000.0, -8000.0)], n_main_mid, "West_Foothill_Trunk", "c_wf_trunk", z_start=85.0, z_end=18.0)
    populate_curved_line([(-72000.0, -8000.0), (-76000.0, -22000.0), (-78000.0, -35000.0)], n_main_short, "Southwest_Coast_North", "c_sw_coast_n", z_start=18.0, z_end=8.0)
    populate_curved_line([(-78000.0, -35000.0), (-60000.0, -58000.0), (-12000.0, -74000.0)], n_main_long, "Southwest_Coast_South", "c_sw_coast_s", z_start=8.0, z_end=3.0)

    # 7. Eastern Lakes & South Coast
    populate_curved_line([(48000.0, 46000.0), (60000.0, 30000.0), (68000.0, 12000.0)], n_main_mid, "East_Lake_Trunk", "c_el_trunk", z_start=35.0, z_end=22.0)
    populate_curved_line([(68000.0, 12000.0), (56000.0, -8000.0), (42000.0, -25000.0)], n_main_mid, "East_Central_Connector", "c_ec_conn", z_start=22.0, z_end=14.0)
    populate_curved_line([(-12000.0, -74000.0), (22000.0, -68000.0), (58000.0, -58000.0)], n_main_mid, "South_Maritime_Coast", "c_sm_coast", z_start=3.0, z_end=5.0)

    # 8. Secondary Inter-Regional Diagonal Cross-Links
    populate_curved_line([(-35000.0, 64000.0), (-20000.0, 32000.0), (-8000.0, 11000.0)], n_main_mid, "Diagonal_Bay_To_Capital", "c_diag_bay", z_waypoints=[8.0, 36.0, 20.0])
    populate_curved_line([(48000.0, 46000.0), (28000.0, 16000.0), (9000.0, -4000.0)], n_main_mid, "Diagonal_Neustadt_To_Capital", "c_diag_neu", z_start=35.0, z_end=14.0)
    populate_curved_line([(-8000.0, -19000.0), (22000.0, -38000.0), (58000.0, -58000.0)], n_main_mid, "Diagonal_Capital_To_Suncoast", "c_diag_sun", z_start=20.0, z_end=5.0)

    # 9. Trans-Valley Midland & Southern Plains Corridors
    populate_curved_line([(-72000.0, -8000.0), (-52000.0, 6000.0), (-32000.0, 20000.0)], n_main_mid, "Midland_West", "c_mid_w", z_start=18.0, z_end=28.0)
    populate_curved_line([(-32000.0, 20000.0), (-14000.0, 24000.0), (2500.0, 28000.0)], n_main_mid, "Midland_Central", "c_mid_c", z_waypoints=[28.0, 14.0, 20.0])
    populate_curved_line([(2500.0, 28000.0), (26000.0, 37000.0), (48000.0, 46000.0)], n_main_mid, "Midland_East", "c_mid_e", z_start=20.0, z_end=35.0)

    populate_curved_line([(-88000.0, -32000.0), (-78000.0, -35000.0)], n_main_short, "Southern_Plains_West", "c_sp_w", z_start=2.0, z_end=8.0)
    populate_curved_line([(-78000.0, -35000.0), (-45000.0, -42000.0), (-11000.0, -50000.0)], n_main_long, "Southern_Plains_Mid", "c_sp_m", z_start=8.0, z_end=10.0)
    populate_curved_line([(-11000.0, -50000.0), (22000.0, -48000.0), (58000.0, -58000.0)], n_main_long, "Southern_Plains_East", "c_sp_e", z_start=10.0, z_end=5.0)

    populate_curved_line([(48000.0, 46000.0), (46000.0, 27000.0), (45000.0, 8000.0)], n_main_mid, "Eastern_Meridian_North", "c_em_n", z_start=35.0, z_end=18.0)
    populate_curved_line([(45000.0, 8000.0), (43500.0, -8000.0), (42000.0, -25000.0)], n_main_mid, "Eastern_Meridian_South", "c_em_s", z_start=18.0, z_end=14.0)

    # 9. Capital Metropolitan Orbital Ringbahn (Integrated with 4-Way Kreuz Interchange Hubs)
    cx, cy = -8000.0, -4000.0
    r_orbit_x, r_orbit_y = 17000.0, 15000.0
    NUM_ORBIT = 16
    KREUZ_HUBS = {
        0: ("Ringkreuz Ost (Ostkreuz Grand Interchange)", 90.0),
        4: ("Ringkreuz Nord (Gesundbrunnen Grand Interchange)", 180.0),
        8: ("Ringkreuz West (Westkreuz Grand Interchange)", 270.0),
        12: ("Ringkreuz Süd (Südkreuz Grand Interchange)", 0.0),
    }
    for i in range(NUM_ORBIT):
        theta = i * (2.0 * math.pi / NUM_ORBIT)
        ox = round(cx + r_orbit_x * math.cos(theta), 1)
        oy = round(cy + r_orbit_y * math.sin(theta), 1)
        dx = -r_orbit_x * math.sin(theta)
        dy = r_orbit_y * math.cos(theta)
        o_angle = round(math.degrees(math.atan2(dy, dx)), 1)
        sid = f"Capital_Ringbahn_{i+1}"
        if i in KREUZ_HUBS:
            k_name, _ = KREUZ_HUBS[i]
            register_settlement(Settlement(
                id=sid,
                name=k_name,
                tier="regional_city",
                x=ox, y=oy, z=14.0,
                angle=o_angle,
                platforms=8, yards=4, thru_tracks=4, thru_speed=83.33,
                length=750.0, has_pockets=True, num_pockets=2,
                corridor_key="c_capital_ringbahn"
            ))
        else:
            register_settlement(Settlement(
                id=sid,
                name=f"Capital Ringbahn Stn {i+1}",
                tier="commuter_halt",
                x=ox, y=oy, z=14.0,
                angle=o_angle,
                platforms=2, yards=0, thru_tracks=0, length=280.0,
                corridor_key="c_capital_ringbahn"
            ))

    # 10. Asymmetric Metropolitan Suburban Commuter Networks (S-Bahn)
    def build_commuter_corridor(hub_id: str, waypoints: List[Tuple[float, float]], halts_count: int, prefix: str):
        xs, ys, angles = build_catmull_rom_spline(waypoints, num_samples=100)
        total_samples = len(xs)
        for h in range(1, halts_count + 1):
            idx = int(round(h / halts_count * (total_samples - 1)))
            hx = float(xs[idx])
            hy = float(ys[idx])
            angle = float(angles[idx])
            hid = f"{prefix}_H{h}"
            register_settlement(Settlement(
                id=hid,
                name=f"{prefix} Halt {h}",
                tier="commuter_halt",
                x=round(hx, 1), y=round(hy, 1), z=12.0,
                angle=round(angle, 1),
                platforms=2, yards=0, thru_tracks=0, length=240.0,
                parent_hub_id=hub_id,
                corridor_key=prefix,
                is_terminal=(h == halts_count)
            ))

    # Capital Commuter Lines radiating outward from the 4 Kreuz hubs
    build_commuter_corridor("Capital_Ringbahn_5", [(-8000.0, 11000.0), (-3000.0, 19000.0), (2000.0, 27000.0)], halts_cap, "CapSBahn_NorthAirport")
    build_commuter_corridor("Capital_Ringbahn_1", [(9000.0, -4000.0), (16000.0, -3000.0), (24000.0, -1000.0)], halts_cap, "CapSBahn_EastSuburbs")
    build_commuter_corridor("Capital_Ringbahn_13", [(-8000.0, -19000.0), (-7000.0, -28000.0), (-5000.0, -37000.0)], halts_cap, "CapSBahn_SouthValley")
    build_commuter_corridor("Capital_Ringbahn_9", [(-25000.0, -4000.0), (-33000.0, -6000.0), (-42000.0, -8000.0)], halts_cap, "CapSBahn_WestForest")
    build_commuter_corridor("Capital_Ringbahn_7", [(-20020.8, 6606.6), (-26000.0, 14000.0), (-29000.0, 17500.0)], halts_cap, "CapSBahn_NorthwestLakes")

    # West Metropolis Commuter Lines
    build_commuter_corridor("West_Metropolis", [(-72000.0, -8000.0), (-74000.0, 4000.0), (-75000.0, 16000.0)], halts_other, "WestS_NorthIndustrial")
    build_commuter_corridor("West_Metropolis", [(-72000.0, -8000.0), (-64000.0, -15000.0), (-56000.0, -22000.0)], halts_other, "WestS_EastHills")
    build_commuter_corridor("West_Metropolis", [(-72000.0, -8000.0), (-82000.0, -6000.0), (-90000.0, -5000.0)], halts_other, "WestS_ValleyRiver")

    # Northport Commuter Lines
    build_commuter_corridor("Northport_Hub", [(12000.0, 72000.0), (22000.0, 75000.0), (32000.0, 76000.0)], halts_other, "NorthS_EastCoast")
    build_commuter_corridor("Northport_Hub", [(12000.0, 72000.0), (2000.0, 75000.0), (-8000.0, 74000.0)], halts_other, "NorthS_WestBluffs")
    build_commuter_corridor("Northport_Hub", [(12000.0, 72000.0), (14000.0, 60000.0), (15000.0, 50000.0)], halts_other, "NorthS_InlandPlain")

    # Alpine Junction Commuter Lines
    build_commuter_corridor("Alpine_Junction", [(-56000.0, 48000.0), (-46000.0, 42000.0), (-36000.0, 36000.0)], halts_other, "AlpineS_EastPass")
    build_commuter_corridor("Alpine_Junction", [(-56000.0, 48000.0), (-64000.0, 55000.0), (-70000.0, 62000.0)], halts_other, "AlpineS_HighGorge")
    build_commuter_corridor("Alpine_Junction", [(-56000.0, 48000.0), (-62000.0, 38000.0), (-68000.0, 28000.0)], halts_other, "AlpineS_ValleySouth")

    # Suncoast Commuter Lines
    build_commuter_corridor("Suncoast_Metropolis", [(58000.0, -58000.0), (68000.0, -50000.0), (76000.0, -42000.0)], halts_other, "SunS_EastBeaches")
    build_commuter_corridor("Suncoast_Metropolis", [(58000.0, -58000.0), (48000.0, -66000.0), (38000.0, -72000.0)], halts_other, "SunS_WestCove")
    build_commuter_corridor("Suncoast_Metropolis", [(58000.0, -58000.0), (64000.0, -68000.0), (70000.0, -76000.0)], halts_other, "SunS_CapePeninsula")

    # East Lakes Commuter Lines
    build_commuter_corridor("East_Lakes_Capital", [(68000.0, 12000.0), (74000.0, 2000.0), (80000.0, -8000.0)], halts_other, "LakesS_SouthShore")
    build_commuter_corridor("East_Lakes_Capital", [(68000.0, 12000.0), (76000.0, 22000.0), (84000.0, 30000.0)], halts_other, "LakesS_NorthShore")
    build_commuter_corridor("East_Lakes_Capital", [(68000.0, 12000.0), (58000.0, 18000.0), (48000.0, 22000.0)], halts_other, "LakesS_TechCorridor")

    # 11. Scenic & Industrial Regional Branch Corridors (Nebenbahnen)
    branch_specs = [
        ("Alpine_Summit", [(-75000.0, 68000.0), (-84000.0, 75000.0), (-92000.0, 80000.0)], n_branch, "Branch_Glacier_Peak"),
        ("Alpine_Summit", [(-75000.0, 68000.0), (-68000.0, 78000.0), (-62000.0, 84000.0)], n_branch, "Branch_Matterhorn_View"),
        ("Alpine_Junction", [(-56000.0, 48000.0), (-45000.0, 48000.0), (-35000.0, 46000.0)], n_branch, "Branch_Lake_Lucerne_Valley"),
        ("Alpine_Junction", [(-56000.0, 48000.0), (-68000.0, 48000.0), (-78000.0, 44000.0)], n_branch, "Branch_SilverMine_Gorge"),
        ("Bayside_City", [(-35000.0, 64000.0), (-45000.0, 72000.0), (-55000.0, 78000.0)], n_branch, "Branch_NorthFjord_Peninsula"),
        ("Bayside_City", [(-35000.0, 64000.0), (-28000.0, 61000.0), (-20000.0, 60000.0)], n_branch, "Branch_NorthBay_FishHarbor"),
        ("Northport_Hub", [(12000.0, 72000.0), (14000.0, 82000.0), (15000.0, 90000.0)], n_branch, "Branch_DeepSea_Container_Dock"),
        ("Northport_Hub", [(12000.0, 72000.0), (4000.0, 82000.0), (-2000.0, 88000.0)], n_branch, "Branch_Naval_Shipyard"),
        ("Northeast_Junction", [(48000.0, 46000.0), (58000.0, 55000.0), (68000.0, 62000.0)], n_branch, "Branch_AmberCoast_Resort"),
        ("Northeast_Junction", [(48000.0, 46000.0), (36000.0, 48000.0), (26000.0, 52000.0)], n_branch, "Branch_Highland_Windmill_Park"),
        ("West_Metropolis", [(-72000.0, -8000.0), (-68000.0, 2000.0), (-62000.0, 10000.0)], n_branch, "Branch_Ruhr_Mining_Basin"),
        ("West_Metropolis", [(-72000.0, -8000.0), (-82000.0, -18000.0), (-88000.0, -24000.0)], n_branch, "Branch_CoalBasin_Branch"),
        ("Rivermouth_Port", [(-88000.0, -32000.0), (-94000.0, -42000.0), (-98000.0, -50000.0)], n_branch, "Branch_Estuary_Oil_Refinery"),
        ("Rivermouth_Port", [(-88000.0, -32000.0), (-82000.0, -42000.0), (-76000.0, -50000.0)], n_branch, "Branch_Petrochemical_Dock"),
        ("South_Gateway", [(-12000.0, -74000.0), (-4000.0, -82000.0), (4000.0, -88000.0)], n_branch, "Branch_Rhone_Delta_Wetlands"),
        ("South_Gateway", [(-12000.0, -74000.0), (-22000.0, -78000.0), (-32000.0, -80000.0)], n_branch, "Branch_SaltMarsh_Terminal"),
        ("Suncoast_Metropolis", [(58000.0, -58000.0), (70000.0, -58000.0), (82000.0, -56000.0)], n_branch, "Branch_Riviera_Promenade"),
        ("Suncoast_Metropolis", [(58000.0, -58000.0), (70000.0, -68000.0), (80000.0, -74000.0)], n_branch, "Branch_Cape_Lighthouse"),
        ("Southeast_River_City", [(42000.0, -25000.0), (52000.0, -32000.0), (58000.0, -28000.0)], n_branch, "Branch_Southern_Highlands"),
        ("Southeast_River_City", [(42000.0, -25000.0), (52000.0, -22000.0), (62000.0, -18000.0)], n_branch, "Branch_Vineyard_Hills"),
        ("East_Lakes_Capital", [(68000.0, 12000.0), (78000.0, 8000.0), (88000.0, 4000.0)], n_branch, "Branch_Eastern_Pine_Forest"),
        ("East_Lakes_Capital", [(68000.0, 12000.0), (80000.0, 20000.0), (88000.0, 25000.0)], n_branch, "Branch_Crystal_Lake_Resort"),
        ("East_Border_Terminal", [(92000.0, 22000.0), (96000.0, 12000.0), (98000.0, 2000.0)], n_branch, "Branch_Continental_Border_Post"),
        ("East_Border_Terminal", [(92000.0, 22000.0), (95000.0, 32000.0), (98000.0, 40000.0)], n_branch, "Branch_Customs_Logistics_Park"),
    ]

    for start_id, wpts, bcount, bprefix in branch_specs:
        hub_z = next((s.z for s in settlements if s.id == start_id), 12.0)
        if bprefix == "Branch_Glacier_Peak":
            term_z = 160.0  # Smooth alpine ascent from Alpine_Summit (145.0m)
        elif bprefix == "Branch_Matterhorn_View":
            term_z = 155.0  # Smooth alpine ascent from Alpine_Summit (145.0m)
        elif bprefix in ("Branch_Lake_Lucerne_Valley", "Branch_SilverMine_Gorge"):
            term_z = 75.0   # Gentle alpine valley descent from Alpine_Junction (85.0m)
        elif any(c in start_id for c in ["Port", "Bayside", "Coast", "Gateway"]):
            term_z = 4.0
        else:
            term_z = max(5.0, round(hub_z + 4.0, 1))

        term_p = wpts[-1]
        term_id = f"{bprefix}_Terminus"
        dx = term_p[0] - wpts[-2][0]
        dy = term_p[1] - wpts[-2][1]
        b_angle = math.degrees(math.atan2(dy, dx))
        register_settlement(Settlement(
            id=term_id,
            name=f"{bprefix} Terminal",
            tier="town",
            x=round(term_p[0], 1), y=round(term_p[1], 1), z=term_z,
            angle=round(b_angle, 1),
            platforms=2, yards=2, thru_tracks=0, length=400.0,
            has_pockets=True, num_pockets=2,
            corridor_key=bprefix
        ))
        populate_curved_line(wpts, bcount, bprefix, bprefix, z_start=hub_z, z_end=term_z)

    # 12. Heavy Freight Marshalling Yards & Harbors (Matching local elevation)
    freight_specs = [
        ("Depot_1", "Altdorf Mountain Ore Marshalling Yard", -59000.0, 50000.0, 140.0, "Alpine_Junction", 80.0),
        ("Depot_2", "Nordhafen Deepwater Container Terminal", 14000.0, 74000.0, 85.0, "Northport_Hub", 4.0),
        ("Depot_3", "West Industrial Heavy Steel Yard", -74000.0, -6000.0, -5.0, "West_Metropolis", 18.0),
        ("Depot_4", "Rhine-Mouth Intermodal Freight Port", -86000.0, -34000.0, -25.0, "Rivermouth_Port", 2.0),
        ("Depot_5", "Capital Central Marshalling Bowl & Workshop", -6000.0, -1000.0, 5.0, "Capital_Central_EW", 12.0),
        ("Depot_6", "South Delta Chemical & Bulk Yard", -10000.0, -76000.0, 85.0, "South_Gateway", 3.0),
        ("Depot_7", "Suncoast Maritime Marine Logistics", 60000.0, -56000.0, 125.0, "Suncoast_Metropolis", 5.0),
        ("Depot_8", "East Lakes Automotive & Grain Yard", 70000.0, 14000.0, 10.0, "East_Lakes_Capital", 22.0),
    ]
    for did, dname, dx, dy, dangle, parent_id, dz in freight_specs:
        register_settlement(Settlement(
            id=did, name=dname, tier="freight_yard",
            x=dx, y=dy, z=dz, angle=dangle,
            platforms=0, yards=8, length=600.0,
            has_pockets=True, num_pockets=4,
            parent_hub_id=parent_id,
            corridor_key="Freight",
            is_terminal=True
        ))

    # Top up or trim intermediate mainline stations to reach EXACT target_stations
    # preserving all groups (Ringbahn, Commuter, Branch Terminals, Freight Yards) intact
    if len(settlements) < target_stations:
        diff = target_stations - len(settlements)
        expansion_routes = [
            ([(-72000.0, -8000.0), (-48000.0, -6000.0), (-25000.0, -4000.0)], "EW_WestMain_Ext", 18.0, 14.0),
            ([(9000.0, -4000.0), (28000.0, 2000.0), (45000.0, 8000.0)], "EW_EastMain_Ext", 14.0, 18.0),
            ([(12000.0, 72000.0), (6000.0, 48000.0), (2500.0, 28000.0)], "NS_NorthMain_Ext", 4.0, 20.0),
            ([(-8000.0, -19000.0), (-9500.0, -34000.0), (-11000.0, -50000.0)], "NS_SouthMain_Ext", 20.0, 10.0),
        ]
        for i in range(diff):
            route_pts, r_prefix, z0, z1 = expansion_routes[i % len(expansion_routes)]
            xs, ys, angles = build_catmull_rom_spline(route_pts, num_samples=200)
            t_idx = int(round((0.15 + (i * 0.17) % 0.70) * (len(xs) - 1)))
            x = float(xs[t_idx]) + (i % 3 - 1) * 350.0
            y = float(ys[t_idx]) + ((i + 1) % 3 - 1) * 350.0
            angle = float(angles[t_idx])
            z = z0 + (t_idx / (len(xs) - 1)) * (z1 - z0)
            sid = f"{r_prefix}_{i+1}"
            register_settlement(Settlement(
                id=sid,
                name=f"{r_prefix} Station {i+1}",
                tier="town",
                x=round(x, 1), y=round(y, 1), z=round(z, 1),
                angle=round(angle, 1),
                platforms=2, yards=1, thru_tracks=2, length=400.0,
                corridor_key=r_prefix
            ))
    elif len(settlements) > target_stations:
        excess = len(settlements) - target_stations
        # Trim only from intermediate mainline towns, preserving Ringbahn, Freight, Megacities, and Branches
        removable = [s.id for s in settlements if s.tier == "town" and s.corridor_key and s.corridor_key.startswith("c_") and not s.id.endswith("_1")]
        to_remove = set(removable[:excess])
        settlements = [s for s in settlements if s.id not in to_remove]

    return settlements
