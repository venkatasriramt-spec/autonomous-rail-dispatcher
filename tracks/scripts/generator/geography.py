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
    {"id": "East_Border_Terminal", "name": "East Continental Gateway", "tier": "megacity", "x": 92000.0, "y": 22000.0, "z": 12.0, "angle": 15.0, "platforms": 8, "yards": 8, "thru_tracks": 0, "length": 850.0, "has_pockets": True, "num_pockets": 2},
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
            corridor_key=m["id"]
        ))

    # Helper to add intermediate towns along an organic curving spline with smooth vertical gradient
    def populate_curved_line(
        control_pts: List[Tuple[float, float]],
        count: int,
        prefix: str,
        corridor_key: str,
        is_hs: bool = False,
        z_start: Optional[float] = None,
        z_end: Optional[float] = None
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
            if z_start is not None and z_end is not None:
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

    # 2. Trans-National 4-Track Quad Mainlines
    populate_curved_line([(-88000.0, -32000.0), (-72000.0, -8000.0)], n_main_short, "EW_Port_To_WestMetro", "c_ew_port", is_hs=True, z_start=2.0, z_end=18.0)
    populate_curved_line([(-72000.0, -8000.0), (-40000.0, -6000.0), (-8000.0, -4000.0)], n_main_long, "EW_WestMain", "c_ew_west", is_hs=True, z_start=18.0, z_end=12.0)
    populate_curved_line([(-8000.0, -4000.0), (30000.0, 4000.0), (68000.0, 12000.0)], n_main_long, "EW_EastMain", "c_ew_east", is_hs=True, z_start=12.0, z_end=22.0)
    populate_curved_line([(68000.0, 12000.0), (92000.0, 22000.0)], n_main_short, "EW_EastBorder", "c_ew_border", is_hs=True, z_start=22.0, z_end=12.0)

    # North-South Grand Spine
    populate_curved_line([(12000.0, 72000.0), (4000.0, 35000.0), (-8000.0, -4000.0)], n_main_long, "NS_NorthMain", "c_ns_north", is_hs=True, z_start=4.0, z_end=26.0)
    populate_curved_line([(-8000.0, -4000.0), (-10000.0, -40000.0), (-12000.0, -74000.0)], n_main_long, "NS_SouthMain", "c_ns_south", is_hs=True, z_start=26.0, z_end=3.0)

    # 3. Alpine Transit & Southeast River Valley Trunks
    populate_curved_line([(-75000.0, 68000.0), (-56000.0, 48000.0)], n_main_short, "Alpine_HighPass", "c_alpine_pass", is_hs=True, z_start=145.0, z_end=85.0)
    populate_curved_line([(-56000.0, 48000.0), (-32000.0, 20000.0), (-8000.0, -4000.0)], n_main_mid, "Alpine_Descent", "c_alpine_descent", is_hs=True, z_start=85.0, z_end=12.0)
    populate_curved_line([(-8000.0, -4000.0), (18000.0, -14000.0), (42000.0, -25000.0)], n_main_mid, "River_Valley_Main", "c_river_valley", is_hs=True, z_start=12.0, z_end=14.0)
    populate_curved_line([(42000.0, -25000.0), (52000.0, -42000.0), (58000.0, -58000.0)], n_main_mid, "Suncoast_Line", "c_suncoast", is_hs=True, z_start=14.0, z_end=5.0)

    # 4. Northern Maritime Coastal Trunk
    populate_curved_line([(-56000.0, 48000.0), (-46000.0, 58000.0), (-35000.0, 64000.0)], n_main_short, "NorthCoast_West", "c_nc_west", z_start=85.0, z_end=8.0)
    populate_curved_line([(-35000.0, 64000.0), (-10000.0, 70000.0), (12000.0, 72000.0)], n_main_mid, "NorthCoast_Mid", "c_nc_mid", z_start=8.0, z_end=4.0)
    populate_curved_line([(12000.0, 72000.0), (32000.0, 62000.0), (48000.0, 46000.0)], n_main_mid, "NorthCoast_East", "c_nc_east", z_start=4.0, z_end=35.0)

    # 5. Western Foothills & Southwest Maritime Coast
    populate_curved_line([(-56000.0, 48000.0), (-66000.0, 20000.0), (-72000.0, -8000.0)], n_main_mid, "West_Foothill_Trunk", "c_wf_trunk", z_start=85.0, z_end=18.0)
    populate_curved_line([(-72000.0, -8000.0), (-78000.0, -40000.0), (-50000.0, -62000.0), (-12000.0, -74000.0)], n_main_long, "Southwest_Coast_Arc", "c_sw_arc", z_start=18.0, z_end=3.0)

    # 6. Eastern Lakes & South Coast
    populate_curved_line([(48000.0, 46000.0), (60000.0, 30000.0), (68000.0, 12000.0)], n_main_mid, "East_Lake_Trunk", "c_el_trunk", z_start=35.0, z_end=22.0)
    populate_curved_line([(68000.0, 12000.0), (56000.0, -8000.0), (42000.0, -25000.0)], n_main_mid, "East_Central_Connector", "c_ec_conn", z_start=22.0, z_end=14.0)
    populate_curved_line([(-12000.0, -74000.0), (22000.0, -68000.0), (58000.0, -58000.0)], n_main_mid, "South_Maritime_Coast", "c_sm_coast", z_start=3.0, z_end=5.0)

    # 7. Secondary Inter-Regional Diagonal Cross-Links
    populate_curved_line([(-35000.0, 64000.0), (-22000.0, 30000.0), (-8000.0, -4000.0)], n_main_mid, "Diagonal_Bay_To_Capital", "c_diag_bay", z_start=8.0, z_end=26.0)
    populate_curved_line([(48000.0, 46000.0), (22000.0, 20000.0), (-8000.0, -4000.0)], n_main_mid, "Diagonal_Neustadt_To_Capital", "c_diag_neu", z_start=35.0, z_end=12.0)
    populate_curved_line([(-8000.0, -4000.0), (22000.0, -32000.0), (58000.0, -58000.0)], n_main_mid, "Diagonal_Capital_To_Suncoast", "c_diag_sun", z_start=26.0, z_end=5.0)

    # 8. Trans-Valley Midland & Southern Plains Corridors
    populate_curved_line([(-72000.0, -8000.0), (-40000.0, 16000.0), (-12000.0, 24000.0), (18000.0, 32000.0), (48000.0, 46000.0)], n_main_long, "Midland_Trans_Valley", "c_mid_val", z_start=18.0, z_end=35.0)
    populate_curved_line([(-88000.0, -32000.0), (-50000.0, -42000.0), (-12000.0, -50000.0), (22000.0, -48000.0), (58000.0, -58000.0)], n_main_long, "Southern_Plains_Trunk", "c_sp_trunk", z_start=2.0, z_end=5.0)
    populate_curved_line([(48000.0, 46000.0), (45000.0, 10000.0), (42000.0, -25000.0)], n_main_mid, "Eastern_Meridian_Main", "c_em_main", z_start=35.0, z_end=14.0)

    # 9. Capital Metropolitan Orbital Ringbahn (Always generated completely without truncation)
    cx, cy = -8000.0, -4000.0
    r_orbit_x, r_orbit_y = 17000.0, 15000.0
    NUM_ORBIT = 16
    for i in range(NUM_ORBIT):
        theta = i * (2.0 * math.pi / NUM_ORBIT)
        ox = round(cx + r_orbit_x * math.cos(theta), 1)
        oy = round(cy + r_orbit_y * math.sin(theta), 1)
        dx = -r_orbit_x * math.sin(theta)
        dy = r_orbit_y * math.cos(theta)
        o_angle = round(math.degrees(math.atan2(dy, dx)), 1)
        sid = f"Capital_Ringbahn_{i+1}"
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
                corridor_key=prefix
            ))

    # Capital Commuter Lines
    build_commuter_corridor("Capital_Central_EW", [(-8000.0, -4000.0), (-2000.0, 6000.0), (3000.0, 18000.0)], halts_cap, "CapSBahn_NorthAirport")
    build_commuter_corridor("Capital_Central_EW", [(-8000.0, -4000.0), (4000.0, -1000.0), (16000.0, 2000.0)], halts_cap, "CapSBahn_EastSuburbs")
    build_commuter_corridor("Capital_Central_NS", [(-8000.0, -4000.0), (-7000.0, -16000.0), (-5000.0, -25000.0)], halts_cap, "CapSBahn_SouthValley")
    build_commuter_corridor("Capital_Central_EW", [(-8000.0, -4000.0), (-18000.0, -7000.0), (-28000.0, -10000.0)], halts_cap, "CapSBahn_WestForest")
    build_commuter_corridor("Capital_Central_NS", [(-8000.0, -4000.0), (-14000.0, 8000.0), (-20000.0, 20000.0)], halts_cap, "CapSBahn_NorthwestLakes")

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
        ("Bayside_City", [(-35000.0, 64000.0), (-24000.0, 68000.0), (-16000.0, 68000.0)], n_branch, "Branch_NorthBay_FishHarbor"),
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
        ("Southeast_River_City", [(42000.0, -25000.0), (32000.0, -35000.0), (22000.0, -44000.0)], n_branch, "Branch_Southern_Highlands"),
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
            corridor_key="Freight"
        ))

    # Top up or trim intermediate mainline stations to reach EXACT target_stations
    # preserving all groups (Ringbahn, Commuter, Branch Terminals, Freight Yards) intact
    if len(settlements) < target_stations:
        diff = target_stations - len(settlements)
        expansion_routes = [
            ([(-72000.0, -8000.0), (-40000.0, -6000.0), (-8000.0, -4000.0)], "EW_WestMain_Ext", 18.0, 12.0),
            ([(-8000.0, -4000.0), (30000.0, 4000.0), (68000.0, 12000.0)], "EW_EastMain_Ext", 12.0, 22.0),
            ([(12000.0, 72000.0), (4000.0, 35000.0), (-8000.0, -4000.0)], "NS_NorthMain_Ext", 4.0, 26.0),
            ([(-8000.0, -4000.0), (-10000.0, -40000.0), (-12000.0, -74000.0)], "NS_SouthMain_Ext", 26.0, 3.0),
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
