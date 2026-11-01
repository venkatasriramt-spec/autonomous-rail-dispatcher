"""
config.py
Configuration models and physics track profiles for procedural railway world generation.
"""

from dataclasses import dataclass, field
from typing import Dict, Any

TRACK_PROFILES: Dict[str, Dict[str, str]] = {
    "high_speed": {
        "speed": "83.33",
        "allow": "rail_electric",
        "capacity_tons": "2500",
        "voltage": "25000",
        "gauge": "1435",
        "material": "concrete",
        "wear_rate": "0.01"
    },
    "regional_fast": {
        "speed": "44.44",
        "allow": "rail rail_electric",
        "capacity_tons": "4000",
        "voltage": "25000",
        "gauge": "1435",
        "material": "concrete",
        "wear_rate": "0.03"
    },
    "regional": {
        "speed": "33.33",
        "allow": "rail rail_electric",
        "capacity_tons": "5000",
        "voltage": "15000",
        "gauge": "1435",
        "material": "ballast",
        "wear_rate": "0.05"
    },
    "commuter": {
        "speed": "27.78",
        "allow": "rail rail_electric",
        "capacity_tons": "3000",
        "voltage": "15000",
        "gauge": "1435",
        "material": "ballast",
        "wear_rate": "0.04"
    },
    "freight": {
        "speed": "22.22",
        "allow": "rail rail_electric",
        "capacity_tons": "12000",
        "voltage": "25000",
        "gauge": "1435",
        "material": "ballast",
        "wear_rate": "0.10"
    },
    "platform": {
        "speed": "13.89",
        "allow": "rail rail_electric",
        "capacity_tons": "5000",
        "voltage": "25000",
        "gauge": "1435",
        "material": "concrete",
        "wear_rate": "0.02"
    },
    "yard": {
        "speed": "5.55",
        "allow": "rail rail_electric",
        "capacity_tons": "12000",
        "voltage": "25000",
        "gauge": "1435",
        "material": "ballast",
        "wear_rate": "0.08"
    }
}

@dataclass
class GeneratorConfig:
    """Master procedural network generation configuration."""
    num_stations: int = 50
    seed: int = 42
    preserve_historic_core: bool = True
    
    # World bounding extents (meters). Dynamically scales with station count if auto_scale=True.
    auto_scale_bounds: bool = True
    world_width: float = 60000.0   # e.g., 60 km
    world_height: float = 50000.0  # e.g., 50 km
    
    # Terrain generation
    min_elevation: float = 2.0
    max_elevation: float = 180.0
    max_track_grade: float = 0.020  # 2.0% maximum gradient
    
    # Settlement tier proportions (must sum to ~1.0)
    tier_proportions: Dict[str, float] = field(default_factory=lambda: {
        "megacity": 0.08,      # Tier 1: 10-14 platforms, massive stabling yards
        "regional_city": 0.16, # Tier 2: 6-8 platforms, express throughs + loops
        "town": 0.38,          # Tier 3: 4 tracks (2 express thru + 2 loops)
        "commuter_halt": 0.30, # Tier 4: 2 platform loops (S-Bahn suburb halts)
        "freight_yard": 0.08   # Tier 5: 6-12 track classification yards
    })
    
    # Network topology properties
    quad_track_hs_ratio: float = 0.30     # Fraction of top trunk lines upgraded to 4-track
    crossover_interval: float = 6000.0    # Crossover spacing along trunk corridors (~6 km)
    enable_passing_loops: bool = True     # Alpine and single-line freight passing loops
    enable_terminal_pockets: bool = True  # Reversing buffer stops at end terminals
    
    # Headway and signaling
    taper_headway_dist: float = 1800.0    # Distance over which block lengths expand from station throats
    min_block_length: float = 500.0       # Tapered block minimum near switches
    max_block_length_hs: float = 1400.0   # Open high-speed block length
    max_block_length_reg: float = 1000.0  # Open regional block length
    
    def calculate_bounds(self) -> None:
        """Dynamically scales world bounding box to maintain authentic station spacing."""
        if self.auto_scale_bounds:
            # Scale footprint with sqrt(N) to preserve natural average distance (~4-7 km)
            scale_factor = (self.num_stations / 25.0) ** 0.5
            self.world_width = round(45000.0 * scale_factor, -2)
            self.world_height = round(38000.0 * scale_factor, -2)

