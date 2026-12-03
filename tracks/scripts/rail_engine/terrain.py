"""
terrain.py
Deterministic 3D country terrain, Alpine massif, river valleys, and coastline hydrology.
Provides ground elevation Z(x, y) and river channel detection so tracks follow realistic
grades and automatically tag bridges/viaducts and tunnels.
"""

import math
from typing import List, Tuple, Optional


class CountryTerrain:
    """Smooth analytic country terrain heightfield and hydrology."""

    def __init__(self) -> None:
        # Major river centerlines as polylines for bridge detection & map visualization
        self.rivers: dict[str, List[Tuple[float, float]]] = {
            "Rhine_West": [
                (-48000.0, 52000.0),
                (-56000.0, 26000.0),
                (-65000.0, 6000.0),
                (-70000.0, -12000.0),
                (-80000.0, -24000.0),
                (-92000.0, -34000.0),
            ],
            "Spree_Capital": [
                (26000.0, 12000.0),
                (10000.0, 4000.0),
                (-4000.0, -2000.0),
                (-18000.0, -6000.0),
                (-38000.0, -14000.0),
                (-65000.0, -10000.0),
            ],
            "Donau_Southeast": [
                (82000.0, -18000.0),
                (58000.0, -22000.0),
                (38000.0, -26000.0),
                (16000.0, -38000.0),
                (-4000.0, -58000.0),
                (-14000.0, -80000.0),
            ],
        }
        self.river_half_width_m: float = 180.0

    def _gaussian(self, x: float, y: float, cx: float, cy: float, sx: float, sy: float, amp: float) -> float:
        dx = (x - cx) / sx
        dy = (y - cy) / sy
        return amp * math.exp(-0.5 * (dx * dx + dy * dy))

    def _dist_to_polyline(self, x: float, y: float, pts: List[Tuple[float, float]]) -> float:
        min_d = float("inf")
        for i in range(len(pts) - 1):
            ax, ay = pts[i]
            bx, by = pts[i + 1]
            abx, aby = bx - ax, by - ay
            ab2 = abx * abx + aby * aby
            if ab2 <= 1e-6:
                d = math.hypot(x - ax, y - ay)
            else:
                t = max(0.0, min(1.0, ((x - ax) * abx + (y - ay) * aby) / ab2))
                px, py = ax + t * abx, ay + t * aby
                d = math.hypot(x - px, y - py)
            if d < min_d:
                min_d = d
        return min_d

    def river_at(self, x: float, y: float) -> Optional[str]:
        """Returns river name if (x, y) lies inside a major river channel."""
        for name, pts in self.rivers.items():
            if self._dist_to_polyline(x, y, pts) <= self.river_half_width_m:
                return name
        return None

    def elevation(self, x: float, y: float) -> float:
        """
        Returns ground elevation in meters at world coordinates (x, y).
        Includes coastal plains, river valleys, central midlands, and northwest Alpine massif.
        """
        # Baseline gentle continental plateau
        z = 16.0 + 4.0 * math.sin(x / 35000.0) * math.cos(y / 32000.0)

        # Alpine Massif in Northwest (-90.. -40 km, +35.. +82 km)
        z += self._gaussian(x, y, -66000.0, 58000.0, 14000.0, 11000.0, 380.0)   # Gotthard Ridge (between Altdorf & Summit!)
        z += self._gaussian(x, y, -78000.0, 74000.0, 13000.0, 10000.0, 440.0)   # Glacier Peaks
        z += self._gaussian(x, y, -54000.0, 48000.0, 16000.0, 14000.0, 72.0)    # Altdorf foothills
        z += self._gaussian(x, y, -42000.0, 34000.0, 15000.0, 12000.0, 32.0)    # Midland piedmont

        # Eastern Highland hills
        z += self._gaussian(x, y, 62000.0, 36000.0, 22000.0, 18000.0, 36.0)
        z += self._gaussian(x, y, 56000.0, -28000.0, 18000.0, 14000.0, 28.0)

        # Coastal attenuation (North coast, SW estuary, South Delta & Suncoast)
        if y > 58000.0:
            coast_factor = max(0.08, 1.0 - (y - 58000.0) / 22000.0)
            # Smooth C1 transition across [-50000, -42000] around x=-46000 (1.0 inland -> coast_factor coastal)
            t_coast = max(0.0, min(1.0, (x - (-50000.0)) / 8000.0))
            blend = t_coast * t_coast * (3.0 - 2.0 * t_coast)
            z *= 1.0 + (coast_factor - 1.0) * blend
        if y < -55000.0:
            south_factor = max(0.10, 1.0 - (-55000.0 - y) / 24000.0)
            z *= south_factor
        if x < -75000.0 and y < -11000.0:
            west_factor = max(0.08, 1.0 - (-75000.0 - x) / 22000.0)
            # Smooth C1 transition across [-19000, -11000] around y=-15000 (west_factor south -> 1.0 north)
            t_west = max(0.0, min(1.0, (y - (-19000.0)) / 8000.0))
            blend_west = t_west * t_west * (3.0 - 2.0 * t_west)
            z *= west_factor + (1.0 - west_factor) * blend_west

        # Carve smooth river valleys so rail approaches stay gentle
        min_r_dist = min(self._dist_to_polyline(x, y, pts) for pts in self.rivers.values())
        if min_r_dist < 4500.0:
            c_cut = math.exp(-(4500.0 / 1800.0) ** 2)
            carve = max(0.0, (math.exp(-(min_r_dist / 1800.0) ** 2) - c_cut) / (1.0 - c_cut))
            z = z * (1.0 - 0.55 * carve) + 4.0 * (0.55 * carve)

        return round(max(1.5, z), 2)

    def station_terrace_z(self, x: float, y: float, override_z: Optional[float] = None) -> float:
        """Returns natural rail grade elevation for a station site."""
        if override_z is not None:
            return round(override_z, 2)
        return round(self.elevation(x, y), 2)


DEFAULT_TERRAIN = CountryTerrain()
