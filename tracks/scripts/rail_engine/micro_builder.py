"""
micro_builder.py
100% algorithmic microscopic railway infrastructure compiler.

Transforms a NationalMacroPlan into a complete, physically consistent microscopic graph:
- Station core tracks (parallel, flat 0% grade, express thru + flanking platforms + yards + median pockets)
- Algorithmic Throat Switch Ladders (every turnout has degree 3, C2 quintic S-curves, 0 flat collisions)
- Grade-separated Flying Wye Junctions (automatic +8.5m bridge flyovers wherever chords cross)
- Graduated Signal Blocks with clear fouling-point / overlap distances (signals never sit on switches)
- 4-Track Quad Crossovers (fast<->fast AND fast<->slow) & 2-Track Universal Crossovers
- Single-Track Passing Loops (Ausweichstellen) with clear siding lengths and entry/exit signals
- Atomic Signal-to-Signal Blocks & Conflict Groups + Explicit Directed Transitions (0 sharp kinks!)
"""

import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Tuple, Optional, Any, Sequence

from .standards import (
    TRACK_PROFILES,
    TURNOUT_SPECS,
    REGIONS,
    STANDARD_GAUGE_MM,
    DEFAULT_CLEARANCE_M,
    TrackProfile,
    compute_curve_speed_mps,
)
from .terrain import CountryTerrain, DEFAULT_TERRAIN
from .geometry import (
    Point2D,
    Point3D,
    Vec2D,
    normalize_vec,
    left_normal,
    compute_min_radius,
    compute_polyline_lengths,
    sample_along_polyline,
    slice_polyline,
    clean_sliced_polyline,
    offset_polyline,
    generate_tangent_spline,
    generate_quintic_turnout_offset,
    solve_vertical_profile,
    shared_edge_interior_min_dz,
)
from .national_map import (
    NationalMacroPlan,
    StationSpec,
    JunctionSpec,
    CorridorSpec,
    build_national_macro_plan,
)


@dataclass
class PortalAnchor:
    """Exact microscopic attachment interface exposed by a station or junction."""
    ref_id: str                 # e.g. "West_Metropolis:back" or "Wye_West_East:east"
    region_id: str
    center_xyz: Point3D
    out_vec: Vec2D              # Unit vector pointing AWAY from the station/junction into corridor
    track_nodes: Dict[float, str]  # offset_m (along left_normal(out_vec)) -> node_id
    num_tracks: int


def _graduated_splits(total_len: float, l_min: float, l_max: float, taper_dist: float = 1600.0) -> List[float]:
    if total_len <= l_max and total_len < 2.0 * l_min:
        return [0.0, total_len]

    def target_len(s: float) -> float:
        d_end = min(s, total_len - s)
        w = min(1.0, max(0.0, d_end / taper_dist))
        w_smooth = 0.5 * (1.0 - math.cos(w * math.pi))
        return l_min + w_smooth * (l_max - l_min)

    samples = 160
    ds = total_len / samples
    integ = sum(ds / target_len((i + 0.5) * ds) for i in range(samples))
    n_min = max(1, math.ceil(total_len / l_max))
    n_max = max(1, math.floor(total_len / l_min))
    if n_min <= n_max:
        n_blocks = max(n_min, min(n_max, round(integ)))
    else:
        # Gap where l_max < total_len < 2 * l_min; pick count minimizing max bound violation
        v_lo = max(0.0, (total_len / n_max) - l_max)
        v_hi = max(0.0, l_min - (total_len / n_min))
        n_blocks = n_max if v_lo <= v_hi else n_min

    if n_blocks <= 1:
        return [0.0, total_len]

    avg_len = total_len / n_blocks

    def _build_splits(alpha: float) -> List[float]:
        def blended_len(s: float) -> float:
            return avg_len + alpha * (target_len(s) - avg_len)

        b_integ = sum(ds / blended_len((i + 0.5) * ds) for i in range(samples))
        k = n_blocks / b_integ
        sp = [0.0]
        cum = 0.0
        next_idx = 1
        for i in range(samples):
            s_mid = (i + 0.5) * ds
            step_inc = (ds / blended_len(s_mid)) * k
            cum += step_inc
            while cum >= next_idx and next_idx < n_blocks:
                overshoot = cum - next_idx
                frac = overshoot / max(1e-9, step_inc)
                sp.append(round((i + 1 - frac) * ds, 3))
                next_idx += 1
        sp.append(total_len)
        return sp

    def _valid_block_lengths(sp: List[float]) -> bool:
        if len(sp) != n_blocks + 1:
            return False
        for i in range(n_blocks):
            bl = sp[i + 1] - sp[i]
            if bl < l_min - 1e-3 or bl > l_max + 1e-3:
                return False
        return True

    splits = _build_splits(1.0)
    if n_min <= n_blocks <= n_max and not _valid_block_lengths(splits):
        lo_a, hi_a = 0.0, 1.0
        best_splits = _build_splits(0.0)
        for _ in range(12):
            mid_a = 0.5 * (lo_a + hi_a)
            cand = _build_splits(mid_a)
            if _valid_block_lengths(cand):
                best_splits = cand
                lo_a = mid_a
            else:
                hi_a = mid_a
        splits = best_splits
    return splits


def _portal_offsets(num_tracks: int, profile: TrackProfile) -> List[float]:
    """
    Canonical lateral offsets relative to outward normal n_L(u) where u is forward centerline.
    Negative offsets = RIGHT side along u; positive = LEFT side along u.
    """
    if num_tracks == 1:
        return [0.0]
    if num_tracks == 2:
        h = profile.track_spacing_m * 0.5
        return [-h, +h]
    if num_tracks == 4:
        return [-7.50, -2.35, +2.35, +7.50]
    raise ValueError(f"Unsupported track count: {num_tracks}")


class MicroNetworkBuilder:
    """Compiles a NationalMacroPlan into a complete microscopic rail graph dictionary."""

    def __init__(self, plan: NationalMacroPlan, terrain: CountryTerrain = DEFAULT_TERRAIN) -> None:
        self.plan = plan
        self.terrain = terrain
        self._reset_build_state()

    def _refresh_plan_indices(self) -> None:
        self._port_track_counts: Dict[str, int] = {}
        self._port_profiles: Dict[str, str] = {}
        self._corridor_port_links: Dict[str, CorridorSpec] = {}
        for c in self.plan.corridors:
            self._port_track_counts[c.from_node] = c.num_tracks
            self._port_track_counts[c.to_node] = c.num_tracks
            self._port_profiles[c.from_node] = c.profile
            self._port_profiles[c.to_node] = c.profile
            self._corridor_port_links[c.from_node] = c
            self._corridor_port_links[c.to_node] = c

    def _reset_build_state(self) -> None:
        self._refresh_plan_indices()
        self.nodes: Dict[str, Dict[str, Any]] = {}
        self.edges: Dict[str, Dict[str, Any]] = {}
        self.switches: List[Dict[str, Any]] = []
        self.signals: List[Dict[str, Any]] = []
        self.transitions: List[Dict[str, Any]] = []
        self.stations_out: Dict[str, Dict[str, Any]] = {}
        self.junctions_out: Dict[str, Dict[str, Any]] = {}
        self.corridors_out: List[Dict[str, Any]] = []
        self.portals: Dict[str, PortalAnchor] = {}

        self._node_counter: int = 0
        self._transition_keys: set[Tuple[str, str, str]] = set()
        self._transitions_by_node: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        self._edges_from_node: Dict[str, List[str]] = defaultdict(list)
        self._edges_to_node: Dict[str, List[str]] = defaultdict(list)

    def _add_node(
        self,
        nid: str,
        pos: Point3D,
        ntype: str,
        region_id: str,
        station_id: Optional[str] = None,
        junction_id: Optional[str] = None,
        corridor_id: Optional[str] = None,
    ) -> str:
        if nid in self.nodes:
            raise ValueError(f"Duplicate node id: {nid}")
        self.nodes[nid] = {
            "id": nid,
            "x": round(pos[0], 3),
            "y": round(pos[1], 3),
            "z": round(pos[2], 3),
            "type": ntype,  # switch | signal | buffer_stop | portal_anchor
            "region_id": region_id,
            "station_id": station_id,
            "junction_id": junction_id,
            "corridor_id": corridor_id,
        }
        return nid

    def _classify_structure(self, pts: List[Point3D]) -> str:
        min_clear = float("inf")
        max_elev = float("-inf")
        over_river = False
        for i in range(len(pts) - 1):
            mx = 0.5 * (pts[i][0] + pts[i + 1][0])
            my = 0.5 * (pts[i][1] + pts[i + 1][1])
            mz = 0.5 * (pts[i][2] + pts[i + 1][2])
            tz = self.terrain.elevation(mx, my)
            diff = mz - tz
            if diff < min_clear:
                min_clear = diff
            if diff > max_elev:
                max_elev = diff
            if self.terrain.river_at(mx, my) is not None:
                over_river = True
        if min_clear < -9.0:
            return "tunnel"
        if over_river or max_elev > 6.5:
            return "bridge"
        return "at_grade"

    def _add_edge_pair(
        self,
        base_id: str,
        u: str,
        v: str,
        pts: List[Point3D],
        profile: TrackProfile,
        role: str,
        region_id: str,
        nominal_dir: str = "fw",  # fw | bw | bidi
        override_speed: Optional[float] = None,
        override_elec: Optional[str] = None,
        structure_override: Optional[str] = None,
        station_id: Optional[str] = None,
        junction_id: Optional[str] = None,
        corridor_id: Optional[str] = None,
        platform_id: Optional[str] = None,
        is_terminal_platform: bool = False,
        signalled: bool = True,
        is_crossover_bay: bool = False,
        neutral_section: bool = False,
        fw_routable: bool = True,
        bw_routable: bool = True,
    ) -> Tuple[str, str]:
        assert u in self.nodes and v in self.nodes, f"Missing nodes for {base_id}: {u}, {v}"
        # Snap endpoints strictly to node coordinates to eliminate rounding drift
        pu = (self.nodes[u]["x"], self.nodes[u]["y"], self.nodes[u]["z"])
        pv = (self.nodes[v]["x"], self.nodes[v]["y"], self.nodes[v]["z"])
        clean_pts = [pu] + list(pts[1:-1]) + [pv] if len(pts) >= 2 else [pu, pv]

        fw_geom: List[List[float]] = (
            [[pu[0], pu[1], pu[2]]]
            + [[round(p[0], 3), round(p[1], 3), round(p[2], 3)] for p in clean_pts[1:-1]]
            + [[pv[0], pv[1], pv[2]]]
        )
        bw_geom: List[List[float]] = [list(pt) for pt in reversed(fw_geom)]

        dists = compute_polyline_lengths(clean_pts)
        length_m = round(max(1.0, dists[-1]), 3)
        min_r = compute_min_radius(clean_pts)
        curve_spd = compute_curve_speed_mps(min_r, is_freight=profile.is_freight_heavy)
        max_spd = profile.max_speed_mps
        if override_speed is not None:
            max_spd = min(max_spd, override_speed)
        eff_spd = round(min(max_spd, curve_spd), 2)

        dz = pv[2] - pu[2]
        grade_pct = round((dz / length_m) * 100.0, 3)
        max_seg_grade = 0.0
        for i in range(len(fw_geom) - 1):
            ds = math.hypot(fw_geom[i + 1][0] - fw_geom[i][0], fw_geom[i + 1][1] - fw_geom[i][1])
            if ds > 1e-6:
                sg = abs(fw_geom[i + 1][2] - fw_geom[i][2]) / ds * 100.0
                if sg > max_seg_grade:
                    max_seg_grade = sg
        if max_seg_grade > 2.55:
            raise ValueError(
                f"Edge {base_id} (corridor={corridor_id or 'none'}) exceeds 2.55% grade ({max_seg_grade:.2f}%)"
            )

        struct = structure_override if structure_override else self._classify_structure(clean_pts)
        elec = override_elec if override_elec is not None else profile.electrification

        efw_id = f"{base_id}_fw"
        ebw_id = f"{base_id}_bw"
        if efw_id in self.edges or ebw_id in self.edges:
            raise ValueError(f"Duplicate edge id pair: {efw_id}, {ebw_id}")
        common = {
            "track_class": profile.name,
            "role": role,
            "region_id": region_id,
            "length_m": length_m,
            "max_speed_mps": eff_spd,
            "design_speed_mps": profile.max_speed_mps,
            "curve_speed_mps": round(curve_spd, 2),
            "min_radius_m": round(min_r, 1) if math.isfinite(min_r) else None,
            "max_segment_grade_pct": round(max_seg_grade, 3),
            "structure": struct,
            "electrification": elec,
            "axle_load_class": profile.axle_load_class,
            "capacity_tons": profile.capacity_tons,
            "gauge_mm": STANDARD_GAUGE_MM,
            "material": profile.material,
            "signal_system": profile.signal_system,
            "signalled": signalled,
            "station_id": station_id,
            "junction_id": junction_id,
            "corridor_id": corridor_id,
            "platform_id": platform_id,
            "is_terminal_platform": is_terminal_platform,
            "is_crossover_bay": is_crossover_bay,
            "neutral_section": neutral_section,
        }

        self.edges[efw_id] = {
            "id": efw_id,
            "from_node": u,
            "to_node": v,
            "reverse_edge_id": ebw_id,
            "elevation_start_m": pu[2],
            "elevation_end_m": pv[2],
            "grade_pct": grade_pct,
            "nominal_direction": nominal_dir in ("fw", "bidi"),
            "routable": fw_routable,
            "geometry": fw_geom,
            **common,
        }
        self.edges[ebw_id] = {
            "id": ebw_id,
            "from_node": v,
            "to_node": u,
            "reverse_edge_id": efw_id,
            "elevation_start_m": pv[2],
            "elevation_end_m": pu[2],
            "grade_pct": round(-grade_pct, 3),
            "nominal_direction": nominal_dir in ("bw", "bidi"),
            "routable": bw_routable,
            "geometry": bw_geom,
            **common,
        }
        self._edges_from_node[u].append(efw_id)
        self._edges_to_node[v].append(efw_id)
        self._edges_from_node[v].append(ebw_id)
        self._edges_to_node[u].append(ebw_id)
        return efw_id, ebw_id

    def _add_transition(
        self,
        node_id: str,
        from_edge: str,
        to_edge: str,
        ttype: str,
        max_speed_mps: Optional[float] = None,
        conflict_group: Optional[str] = None,
    ) -> None:
        key = (node_id, from_edge, to_edge)
        if key in self._transition_keys:
            return
        ef = self.edges[from_edge]
        et = self.edges[to_edge]
        assert ef["to_node"] == node_id and et["from_node"] == node_id, (
            f"Transition endpoint mismatch at {node_id}: {from_edge}->{to_edge}"
        )
        pf = ef["geometry"]
        pt = et["geometry"]
        v1x, v1y = pf[-1][0] - pf[-2][0], pf[-1][1] - pf[-2][1]
        v2x, v2y = pt[1][0] - pt[0][0], pt[1][1] - pt[0][1]
        m1, m2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y)
        ang = 0.0
        if m1 > 1e-6 and m2 > 1e-6:
            dot = max(-1.0, min(1.0, (v1x * v2x + v1y * v2y) / (m1 * m2)))
            ang = math.degrees(math.acos(dot))

        is_reversal = ttype in ("buffer_reversal", "platform_reversal", "pocket_reversal", "portal_reversal", "shunt_reversal")
        if not is_reversal:
            assert ang <= 20.0, f"Excessive turn angle {ang:.1f} deg at {node_id}: {from_edge} -> {to_edge}"

        if ttype in ("switch_normal", "switch_diverging", "switch_merge"):
            # Scope switch locking to the physical turnout node so parallel throat/corridor moves stay independent
            conflict_group = f"sw_cg:{node_id}"

        edge_limit = min(ef["max_speed_mps"], et["max_speed_mps"])
        if max_speed_mps is None:
            spd = 0.0 if is_reversal else edge_limit
        elif is_reversal and max_speed_mps == 0.0:
            spd = 0.0
        else:
            spd = min(max_speed_mps, edge_limit)

        self._transition_keys.add(key)
        tr_entry = {
            "node_id": node_id,
            "from_edge": from_edge,
            "to_edge": to_edge,
            "type": ttype,
            "max_speed_mps": round(spd, 2),
            "turn_angle_deg": round(ang, 2),
            "conflict_group": conflict_group,
        }
        self.transitions.append(tr_entry)
        self._transitions_by_node[node_id].append(tr_entry)

    def _register_signal(
        self,
        sig_id: str,
        node_id: str,
        approach_edge: str,
        protected_edge: str,
        region_id: str,
        direction_role: str,
        system: str,
        overlap_m: float = DEFAULT_CLEARANCE_M,
    ) -> None:
        self.signals.append({
            "id": sig_id,
            "node_id": node_id,
            "approach_edge_id": approach_edge,
            "protected_edge_id": protected_edge,
            "region_id": region_id,
            "direction_role": direction_role,
            "system": system,
            "overlap_m": overlap_m,
        })

    def _register_switch(
        self,
        sw_id: str,
        node_id: str,
        region_id: str,
        stem_edge: str,
        normal_edge: str,
        diverging_edge: str,
        turnout_type: str,
        station_id: Optional[str] = None,
        junction_id: Optional[str] = None,
        corridor_id: Optional[str] = None,
        diverging_edges: Optional[Sequence[str]] = None,
        stem_edges: Optional[Sequence[str]] = None,
    ) -> None:
        spec = TURNOUT_SPECS[turnout_type]
        sw_entry: Dict[str, Any] = {
            "id": sw_id,
            "node_id": node_id,
            "region_id": region_id,
            "stem_edge_id": stem_edge,
            "normal_edge_id": normal_edge,
            "diverging_edge_id": diverging_edge,
            "turnout_type": turnout_type,
            "normal_speed_mps": spec.straight_max_speed_mps,
            "diverging_speed_mps": spec.diverging_speed_mps,
            "frog_ratio": spec.frog_ratio,
            "station_id": station_id,
            "junction_id": junction_id,
            "corridor_id": corridor_id,
        }
        if diverging_edges is not None and len(diverging_edges) > 1:
            sw_entry["diverging_edge_ids"] = list(diverging_edges)
        if stem_edges is not None and len(stem_edges) > 1:
            sw_entry["stem_edge_ids"] = list(stem_edges)
        self.switches.append(sw_entry)

    def _wire_bidi_chain(
        self,
        edge_pairs: List[Tuple[str, str]],
        conflict_group: Optional[str] = None,
        wire_fw: bool = True,
        wire_bw: bool = True,
    ) -> None:
        """Links consecutive (fw, bw) edge pairs with smooth forward & reverse transitions."""
        for i in range(len(edge_pairs) - 1):
            fw_a, bw_a = edge_pairs[i]
            fw_b, bw_b = edge_pairs[i + 1]
            n_mid = self.edges[fw_a]["to_node"]
            if wire_fw:
                self._add_transition(n_mid, fw_a, fw_b, "through", conflict_group=conflict_group)
            if wire_bw:
                self._add_transition(n_mid, bw_b, bw_a, "through", conflict_group=conflict_group)

    def _emit_block_sliced_track(
        self,
        base_id: str,
        u_node: str,
        v_node: str,
        pts: List[Point3D],
        profile: TrackProfile,
        role: str,
        region_id: str,
        nominal_dir: str,
        override_elec: Optional[str] = None,
        override_speed: Optional[float] = None,
        corridor_id: Optional[str] = None,
        junction_id: Optional[str] = None,
        station_id: Optional[str] = None,
        structure_override: Optional[str] = None,
        emit_signals: bool = True,
        fw_routable: bool = True,
        bw_routable: bool = True,
        wire_fw: bool = True,
        wire_bw: bool = True,
    ) -> List[Tuple[str, str]]:
        """Slices a track polyline into graduated signal blocks and returns [(fw_id, bw_id), ...]."""
        dists = compute_polyline_lengths(pts)
        total_len = dists[-1]
        splits = _graduated_splits(total_len, profile.block_min_m, profile.block_max_m)
        n_blocks = len(splits) - 1

        nodes = [u_node]
        chunks: List[List[Point3D]] = []
        n_pts = len(pts)
        start_v = 0
        p_start = pts[0]
        for b in range(n_blocks):
            d0 = splits[b]
            d1 = splits[b + 1]
            while start_v < n_pts and dists[start_v] <= d0:
                start_v += 1
            end_v = start_v
            while end_v < n_pts and dists[end_v] < d1:
                end_v += 1

            if b == n_blocks - 1 or n_pts < 2:
                p_end = pts[-1]
            else:
                seg_i = max(0, min(n_pts - 2, end_v - 1))
                seg_len = dists[seg_i + 1] - dists[seg_i]
                frac = (d1 - dists[seg_i]) / seg_len if seg_len > 1e-9 else 0.0
                q0, q1 = pts[seg_i], pts[seg_i + 1]
                p_end = (
                    round(q0[0] + frac * (q1[0] - q0[0]), 3),
                    round(q0[1] + frac * (q1[1] - q0[1]), 3),
                    round(q0[2] + frac * (q1[2] - q0[2]), 3),
                )

            raw = [p_start]
            if start_v < end_v:
                raw.extend(pts[start_v:end_v])
            raw.append(p_end)
            chunk = clean_sliced_polyline(raw)
            chunks.append(chunk)
            p_start = p_end

            if b < n_blocks - 1:
                nid = f"{base_id}_sig_{b}"
                self._add_node(
                    nid, chunk[-1], "signal" if emit_signals else "portal_anchor",
                    region_id, station_id=station_id, junction_id=junction_id, corridor_id=corridor_id
                )
                nodes.append(nid)
            else:
                nodes.append(v_node)

        pairs: List[Tuple[str, str]] = []
        for b in range(n_blocks):
            eid_base = f"{base_id}_b{b}" if n_blocks > 1 else base_id
            fw_id, bw_id = self._add_edge_pair(
                eid_base, nodes[b], nodes[b + 1], chunks[b], profile, role, region_id,
                nominal_dir=nominal_dir, override_speed=override_speed, override_elec=override_elec,
                structure_override=structure_override, station_id=station_id,
                junction_id=junction_id, corridor_id=corridor_id, signalled=emit_signals,
                fw_routable=fw_routable, bw_routable=bw_routable,
            )
            pairs.append((fw_id, bw_id))

        self._wire_bidi_chain(pairs, wire_fw=wire_fw, wire_bw=wire_bw)
        if emit_signals and n_blocks > 1:
            for b in range(n_blocks - 1):
                nid = nodes[b + 1]
                if wire_fw:
                    self._register_signal(
                        f"{nid}_fw", nid, pairs[b][0], pairs[b + 1][0],
                        region_id, "block", profile.signal_system
                    )
                if wire_bw:
                    self._register_signal(
                        f"{nid}_bw", nid, pairs[b + 1][1], pairs[b][1],
                        region_id, "block", profile.signal_system
                    )
        return pairs

    # =========================================================================
    # STATION & ALGORITHMIC THROAT LADDER BUILDER
    # =========================================================================

    def build_station(self, stn: StationSpec, back_num_tracks: int, front_num_tracks: int,
                      back_profile_name: str, front_profile_name: str) -> None:
        rad = math.radians(stn.angle_deg)
        u: Vec2D = (math.cos(rad), math.sin(rad))
        nL: Vec2D = left_normal(u)

        def to_world(along: float, lat: float, z: float = stn.z) -> Point3D:
            return (round(stn.x + u[0] * along + nL[0] * lat, 3),
                    round(stn.y + u[1] * along + nL[1] * lat, 3),
                    round(z, 3))

        # Station core track layout (flat 0% grade, truly parallel!)
        # Tuple: (track_id, role, offset_m, profile_name, elec)
        # Keep dual_15_25kV on core platforms/yards/thru at border hubs so 15kV, 25kV, and multi-system trains
        # can operate cleanly under switchable overhead catenary.
        core_specs: List[Tuple[str, str, float, str, str]] = []
        base_elec = stn.electrification

        if stn.tier == "freight_yard" or stn.platforms == 0:
            spread = 4.8
            start_off = -(stn.yards - 1) * spread * 0.5
            for k in range(stn.yards):
                core_specs.append((f"yard_{k+1}", "yard", round(start_off + k * spread, 3), "yard", base_elec))
        elif stn.thru_tracks == 2:
            thru_prof = TRACK_PROFILES[stn.thru_profile]
            thru_elec = base_elec
            core_specs.append(("thru_R", "thru", -2.35, thru_prof.name, thru_elec))
            core_specs.append(("thru_L", "thru", +2.35, thru_prof.name, thru_elec))
            # Flanking platforms alternating Right / Left
            r_off, l_off = -8.0, +8.0
            for p in range(stn.platforms):
                if p % 2 == 0:
                    core_specs.append((f"plat_{p+1}", "platform", r_off, "platform", base_elec))
                    r_off -= 5.5
                else:
                    core_specs.append((f"plat_{p+1}", "platform", l_off, "platform", base_elec))
                    l_off += 5.5
            # Yards outside negative platforms
            y_off = r_off
            for y in range(stn.yards):
                core_specs.append((f"yard_{y+1}", "yard", y_off, "yard", base_elec))
                y_off -= 5.5
        else:
            spread = 5.5
            start_off = -(stn.platforms - 1) * spread * 0.5
            for p in range(stn.platforms):
                core_specs.append((f"plat_{p+1}", "platform", round(start_off + p * spread, 3), "platform", base_elec))
            min_off = min(s[2] for s in core_specs) if core_specs else 0.0
            for y in range(stn.yards):
                core_specs.append((f"yard_{y+1}", "yard", round(min_off - 5.5 * (y + 1), 3), "yard", base_elec))

        core_specs.sort(key=lambda item: item[2])
        half_len = stn.platform_length_m * 0.5

        # Create core tracks + end nodes (signal nodes at through-station ends, buffer_stop at terminal front!)
        core_back_nodes: Dict[float, str] = {}
        core_front_nodes: Dict[float, str] = {}
        core_edges: Dict[str, Tuple[str, str]] = {}
        plat_ids: List[str] = []
        yard_ids: List[str] = []
        thru_ids: List[str] = []
        pocket_ids: List[str] = []

        # If dual-voltage hub (e.g. East_Lakes_Capital), front throat/half transitions cleanly at station!
        for tname, role, off, prof_name, elec in core_specs:
            prof = TRACK_PROFILES[prof_name]
            p_back = to_world(-half_len, off)
            p_front = to_world(+half_len, off)
            n_back = self._add_node(f"{stn.id}_{tname}_nB", p_back, "signal", stn.region_id, station_id=stn.id)
            if stn.is_terminal:
                p_buf = to_world(+half_len + 25.0, off)
                n_front = self._add_node(f"{stn.id}_{tname}_buf", p_buf, "buffer_stop", stn.region_id, station_id=stn.id)
                pts = [p_back, p_front, p_buf]
            else:
                n_front = self._add_node(f"{stn.id}_{tname}_nF", p_front, "signal", stn.region_id, station_id=stn.id)
                pts = [p_back, p_front]

            # Check terminal platform entry speed (40 km/h into buffer stops)
            spd_ovr = 11.11 if (stn.is_terminal and role == "platform") else None
            # Nominal direction: thru tracks follow right-hand side; platforms/yards are bidi
            nom_dir = ("fw" if off < 0 else "bw") if role == "thru" else "bidi"

            fw_id, bw_id = self._add_edge_pair(
                f"{stn.id}_{tname}", n_back, n_front, pts, prof, role, stn.region_id,
                nominal_dir=nom_dir, override_speed=spd_ovr, override_elec=elec,
                structure_override="at_grade", station_id=stn.id,
                platform_id=f"{stn.id}_{tname}" if role == "platform" else None,
                is_terminal_platform=(stn.is_terminal and role == "platform"),
            )
            core_back_nodes[off] = n_back
            core_front_nodes[off] = n_front
            core_edges[tname] = (fw_id, bw_id)

            if role == "platform":
                plat_ids.extend([fw_id, bw_id])
                if stn.is_terminal:
                    self._add_transition(n_front, fw_id, bw_id, "buffer_reversal", max_speed_mps=0.0)
                else:
                    # Cab-swap reversal allowed inside platform tracks at both ends
                    self._add_transition(n_front, fw_id, bw_id, "platform_reversal", max_speed_mps=0.0)
                    self._add_transition(n_back, bw_id, fw_id, "platform_reversal", max_speed_mps=0.0)
            elif role == "yard":
                yard_ids.extend([fw_id, bw_id])
                if stn.is_terminal:
                    self._add_transition(n_front, fw_id, bw_id, "buffer_reversal", max_speed_mps=0.0)
                else:
                    self._add_transition(n_front, fw_id, bw_id, "platform_reversal", max_speed_mps=0.0)
                    self._add_transition(n_back, bw_id, fw_id, "platform_reversal", max_speed_mps=0.0)
            elif role == "thru":
                thru_ids.extend([fw_id, bw_id])

        # Reversing Pockets (Kehrgleise) neatly tucked alongside positive platforms (zero mainline overlap!)
        if stn.num_pockets > 0 and not stn.is_terminal:
            max_pos_off = max(s[2] for s in core_specs)
            pocket_len = min(stn.platform_length_m - 10.0, max(260.0, stn.platform_length_m - 40.0))
            for k in range(stn.num_pockets):
                p_off = round(max_pos_off + 5.5 * (k + 1), 3)
                p_back_pt = to_world(-half_len, p_off)
                p_buf_pt = to_world(-half_len + pocket_len, p_off)
                n_pb = self._add_node(f"{stn.id}_pocket_{k+1}_nB", p_back_pt, "signal", stn.region_id, station_id=stn.id)
                n_buf = self._add_node(f"{stn.id}_pocket_{k+1}_buf", p_buf_pt, "buffer_stop", stn.region_id, station_id=stn.id)
                pfw, pbw = self._add_edge_pair(
                    f"{stn.id}_pocket_{k+1}", n_pb, n_buf, [p_back_pt, p_buf_pt],
                    TRACK_PROFILES["siding"], "pocket", stn.region_id, nominal_dir="bidi",
                    override_speed=11.11, override_elec=base_elec, structure_override="at_grade",
                    station_id=stn.id,
                )
                self._add_transition(n_buf, pfw, pbw, "pocket_reversal", max_speed_mps=0.0)
                core_back_nodes[p_off] = n_pb
                core_edges[f"pocket_{k+1}"] = (pfw, pbw)
                pocket_ids.extend([pfw, pbw])

        # Build Back Throat Switch Ladder (always present!)
        back_elec = TRACK_PROFILES[back_profile_name].electrification
        if stn.electrification == "none":
            back_elec = "none"
        back_portal = self._build_throat_ladder(
            stn, "back", -1.0, u, nL, half_len,
            core_back_nodes, core_edges, back_num_tracks,
            TRACK_PROFILES[back_profile_name], back_elec,
        )
        self.portals[f"{stn.id}:back"] = back_portal

        # Build Front Throat Switch Ladder (for through stations only)
        front_portal = None
        if not stn.is_terminal:
            front_elec = TRACK_PROFILES[front_profile_name].electrification
            if stn.electrification == "25kV_AC":
                front_elec = "25kV_AC"
            elif stn.electrification == "none":
                front_elec = "none"
            front_portal = self._build_throat_ladder(
                stn, "front", +1.0, u, nL, half_len,
                core_front_nodes, core_edges, front_num_tracks,
                TRACK_PROFILES[front_profile_name], front_elec,
            )
            self.portals[f"{stn.id}:front"] = front_portal

        self.stations_out[stn.id] = {
            "id": stn.id,
            "name": stn.name,
            "tier": stn.tier,
            "region_id": stn.region_id,
            "x": stn.x,
            "y": stn.y,
            "z": stn.z,
            "angle_deg": stn.angle_deg,
            "platforms": stn.platforms,
            "yards": stn.yards,
            "thru_tracks": stn.thru_tracks,
            "platform_length_m": stn.platform_length_m,
            "is_terminal": stn.is_terminal,
            "electrification": stn.electrification,
            "turmbahnhof_group": stn.turmbahnhof_group,
            "platform_edge_ids": plat_ids,
            "yard_edge_ids": yard_ids,
            "thru_edge_ids": thru_ids,
            "pocket_edge_ids": pocket_ids,
            "back_portal_nodes": back_portal.track_nodes,
            "front_portal_nodes": front_portal.track_nodes if front_portal else {},
        }

    def _build_throat_ladder(
        self,
        stn: StationSpec,
        end_name: str,
        dir_sign: float,           # -1.0 for back, +1.0 for front
        u: Vec2D,
        nL: Vec2D,
        half_len: float,
        core_nodes: Dict[float, str],
        core_edges: Dict[str, Tuple[str, str]],
        num_portal_tracks: int,
        approach_prof: TrackProfile,
        elec: str,
    ) -> PortalAnchor:
        """
        Builds a conflict-free algorithmic switch ladder connecting `portal_offsets` at the
        station throat to every parallel core track in `core_nodes`.
        Longitudinal `s_out` increases outward from the platform core end (`0`) along
        `dir_sign * u` to the throat home signals and outer portal boundary (`s_portal`).
        """
        def pt_at(s_out: float, lat_off: float) -> Point3D:
            along = dir_sign * (half_len + s_out)
            return (round(stn.x + u[0] * along + nL[0] * lat_off, 3),
                    round(stn.y + u[1] * along + nL[1] * lat_off, 3),
                    round(stn.z, 3))

        # Port offset convention: portal anchor expects offsets relative to left_normal(out_vec)
        # Since out_vec = dir_sign * u, left_normal(out_vec) = dir_sign * nL!
        # Let's work internally in `lat` (along +nL), and map `portal_off = dir_sign * lat` at the end!
        base_offs = _portal_offsets(num_portal_tracks, approach_prof)
        # Sort core offsets negative (right along +u) to positive (left along +u)
        core_offs = sorted(core_nodes.keys())

        # Determine how many fan steps are needed on negative and positive sides
        neg_cores = sorted([o for o in core_offs if o < -0.5], reverse=True)   # closest to 0 -> most negative
        pos_cores = sorted([o for o in core_offs if o > +0.5])                  # closest to 0 -> most positive

        step_len = 75.0
        n_steps = max(len(neg_cores), len(pos_cores), 1)
        s_fan_len = max(step_len * 1.5, (n_steps + 1) * step_len)
        if num_portal_tracks == 2:
            s_xov_len = 300.1
            s_sig_lead = 29.9
        elif num_portal_tracks >= 4:
            s_xov_len = 300.0
            s_sig_lead = 30.0
        else:
            s_xov_len = 45.0
            s_sig_lead = 140.0
        s_portal = s_fan_len + s_xov_len + s_sig_lead

        turnout_prof = TRACK_PROFILES["regional_fast"]
        turnout_spec = TURNOUT_SPECS["throat_turnout"]
        xov_spec = TURNOUT_SPECS["hs_crossover"] if approach_prof.max_speed_mps >= 80.0 else TURNOUT_SPECS["mainline_crossover"]
        cg_throat = f"{stn.id}_{end_name}_throat"

        # Helper to map core node's inward/outward edge at core_off
        core_edge_by_off: Dict[float, Tuple[str, str]] = {}
        for tname, (fw_id, bw_id) in core_edges.items():
            nid_at_end = self.edges[fw_id]["from_node"] if dir_sign < 0 else self.edges[fw_id]["to_node"]
            for off, cnid in core_nodes.items():
                if cnid == nid_at_end:
                    # Return (edge_into_station, edge_out_of_station)
                    if dir_sign < 0:
                        core_edge_by_off[off] = (fw_id, bw_id)
                    else:
                        core_edge_by_off[off] = (bw_id, fw_id)
                    break

        linked_core_offsets: set[float] = set()

        def link_to_core(edge_pair_to_core: Tuple[str, str], core_off: float, ttype: str = "through") -> None:
            if core_off in linked_core_offsets:
                raise ValueError(
                    f"Duplicate link_to_core registration at station {stn.id} ({end_name}) for core_off={core_off}"
                )
            linked_core_offsets.add(core_off)
            fw_to_core, bw_from_core = edge_pair_to_core
            # Note: edge_pair_to_core is oriented (outer -> core)!
            cnid = core_nodes[core_off]
            in_edge, out_edge = core_edge_by_off[core_off]
            self._add_transition(cnid, fw_to_core, in_edge, ttype)
            self._add_transition(cnid, out_edge, bw_from_core, ttype)
            self._register_signal(
                f"{cnid}_starter", cnid, out_edge, bw_from_core,
                stn.region_id, "platform_exit", approach_prof.signal_system
            )

        # Helper: build a smooth S-curve edge pair from (s1, lat1) -> (s2, lat2)
        def s_curve_pts(s1: float, lat1: float, s2: float, lat2: float, samples: int = 12) -> List[Point3D]:
            res: List[Point3D] = []
            for k in range(samples + 1):
                t = k / float(samples)
                s_cur = s1 + (s2 - s1) * t
                blend = 10.0 * t**3 - 15.0 * t**4 + 6.0 * t**5
                lat_cur = lat1 + (lat2 - lat1) * blend
                res.append(pt_at(s_cur, lat_cur))
            return res

        # 1. Portal anchor nodes & Home Signals at s = s_fan_len + s_xov_len
        s_home = s_fan_len + s_xov_len
        portal_nodes: Dict[float, str] = {}
        inner_nodes: Dict[float, str] = {}
        inner_edges: Dict[float, Tuple[str, str]] = {}

        for lat in base_offs:
            portal_off = round(dir_sign * lat, 3)
            p_id = self._add_node(f"{stn.id}_{end_name}_P_{lat:+.2f}".replace(".", "_"),
                                  pt_at(s_portal, lat), "portal_anchor", stn.region_id, station_id=stn.id)
            h_id = self._add_node(f"{stn.id}_{end_name}_H_{lat:+.2f}".replace(".", "_"),
                                  pt_at(s_home, lat), "signal", stn.region_id, station_id=stn.id)
            portal_nodes[portal_off] = p_id
            inner_nodes[lat] = h_id

            nom_dir = "bidi" if num_portal_tracks == 1 else ("fw" if (dir_sign * lat) > 0 else "bw")
            efw, ebw = self._add_edge_pair(
                f"{stn.id}_{end_name}_app_{lat:+.2f}".replace(".", "_"),
                p_id, h_id, [pt_at(s_portal, lat), pt_at(s_home, lat)],
                approach_prof, "approach", stn.region_id, nominal_dir=nom_dir,
                override_elec=elec, structure_override="at_grade", station_id=stn.id,
            )
            inner_edges[lat] = (efw, ebw)  # oriented portal -> home

        # 2. Throat Crossover Zone [s_home -> s_fan_len]
        # Produces fan_entry_nodes[lat] + fan_entry_edges[lat] (oriented inward toward station!)
        s_fan_start = s_fan_len
        fan_entry_nodes: Dict[float, str] = {}
        fan_entry_edges: Dict[float, Tuple[str, str]] = {}

        if num_portal_tracks == 1:
            lat = 0.0
            n_fe = self._add_node(f"{stn.id}_{end_name}_FE_0", pt_at(s_fan_start, lat), "switch", stn.region_id, station_id=stn.id)
            # Single track straight from home signal to fan entry
            efw, ebw = self._add_edge_pair(
                f"{stn.id}_{end_name}_lead_0", inner_nodes[lat], n_fe,
                [pt_at(s_home, lat), pt_at(s_fan_start, lat)],
                approach_prof, "approach", stn.region_id, nominal_dir="bidi",
                override_elec=elec, structure_override="at_grade", station_id=stn.id,
            )
            app_fw, app_bw = inner_edges[lat]
            self._add_transition(inner_nodes[lat], app_fw, efw, "through")
            self._add_transition(inner_nodes[lat], ebw, app_bw, "through")
            self._add_transition(inner_nodes[lat], ebw, efw, "shunt_reversal", max_speed_mps=0.0)
            self._register_signal(
                f"{inner_nodes[lat]}_home", inner_nodes[lat], app_fw, efw,
                stn.region_id, "home_entry", approach_prof.signal_system
            )
            fan_entry_nodes[lat] = n_fe
            fan_entry_edges[lat] = (efw, ebw)

        elif num_portal_tracks == 2:
            l_neg, l_pos = base_offs[0], base_offs[1]
            # Paired universal crossover inside [s_fan_start, s_home] with >=120m home clearance before switch nR_A
            sA = s_home - (DEFAULT_CLEARANCE_M + 0.1)
            sB = sA - 80.0
            sC = sB - 10.0
            sD = sC - 80.0

            nR_A = self._add_node(f"{stn.id}_{end_name}_xovRA", pt_at(sA, l_neg), "switch", stn.region_id, station_id=stn.id)
            nL_B = self._add_node(f"{stn.id}_{end_name}_xovLB", pt_at(sB, l_pos), "switch", stn.region_id, station_id=stn.id)
            nL_C = self._add_node(f"{stn.id}_{end_name}_xovLC", pt_at(sC, l_pos), "switch", stn.region_id, station_id=stn.id)
            nR_D = self._add_node(f"{stn.id}_{end_name}_xovRD", pt_at(sD, l_neg), "switch", stn.region_id, station_id=stn.id)
            nR_FE = self._add_node(f"{stn.id}_{end_name}_FE_R", pt_at(s_fan_start, l_neg), "switch", stn.region_id, station_id=stn.id)
            nL_FE = self._add_node(f"{stn.id}_{end_name}_FE_L", pt_at(s_fan_start, l_pos), "switch", stn.region_id, station_id=stn.id)

            nom_R = "fw" if dir_sign < 0 else "bw"
            nom_L = "bw" if dir_sign < 0 else "fw"

            r1 = self._add_edge_pair(f"{stn.id}_{end_name}_R_hA", inner_nodes[l_neg], nR_A, [pt_at(s_home, l_neg), pt_at(sA, l_neg)], approach_prof, "approach", stn.region_id, nom_R, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            r2 = self._add_edge_pair(f"{stn.id}_{end_name}_R_AD", nR_A, nR_D, [pt_at(sA, l_neg), pt_at(sD, l_neg)], approach_prof, "approach", stn.region_id, nom_R, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            r3 = self._add_edge_pair(f"{stn.id}_{end_name}_R_DF", nR_D, nR_FE, [pt_at(sD, l_neg), pt_at(s_fan_start, l_neg)], approach_prof, "approach", stn.region_id, nom_R, override_elec=elec, structure_override="at_grade", station_id=stn.id)

            l1 = self._add_edge_pair(f"{stn.id}_{end_name}_L_hB", inner_nodes[l_pos], nL_B, [pt_at(s_home, l_pos), pt_at(sB, l_pos)], approach_prof, "approach", stn.region_id, nom_L, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            l2 = self._add_edge_pair(f"{stn.id}_{end_name}_L_BC", nL_B, nL_C, [pt_at(sB, l_pos), pt_at(sC, l_pos)], approach_prof, "approach", stn.region_id, nom_L, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            l3 = self._add_edge_pair(f"{stn.id}_{end_name}_L_CF", nL_C, nL_FE, [pt_at(sC, l_pos), pt_at(s_fan_start, l_pos)], approach_prof, "approach", stn.region_id, nom_L, override_elec=elec, structure_override="at_grade", station_id=stn.id)

            x1 = self._add_edge_pair(f"{stn.id}_{end_name}_txov1", nR_A, nL_B, s_curve_pts(sA, l_neg, sB, l_pos), turnout_prof, "crossover", stn.region_id, "bidi", override_speed=xov_spec.diverging_speed_mps, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            x2 = self._add_edge_pair(f"{stn.id}_{end_name}_txov2", nL_C, nR_D, s_curve_pts(sC, l_pos, sD, l_neg), turnout_prof, "crossover", stn.region_id, "bidi", override_speed=xov_spec.diverging_speed_mps, override_elec=elec, structure_override="at_grade", station_id=stn.id)

            # Home signals
            appR_fw, appR_bw = inner_edges[l_neg]
            appL_fw, appL_bw = inner_edges[l_pos]
            self._add_transition(inner_nodes[l_neg], appR_fw, r1[0], "through")
            self._add_transition(inner_nodes[l_neg], r1[1], appR_bw, "through")
            self._add_transition(inner_nodes[l_neg], r1[1], r1[0], "shunt_reversal", max_speed_mps=0.0)
            self._add_transition(inner_nodes[l_pos], appL_fw, l1[0], "through")
            self._add_transition(inner_nodes[l_pos], l1[1], appL_bw, "through")
            self._add_transition(inner_nodes[l_pos], l1[1], l1[0], "shunt_reversal", max_speed_mps=0.0)
            self._register_signal(f"{inner_nodes[l_neg]}_home", inner_nodes[l_neg], appR_fw, r1[0], stn.region_id, "home_entry", approach_prof.signal_system)
            self._register_signal(f"{inner_nodes[l_pos]}_home", inner_nodes[l_pos], appL_fw, l1[0], stn.region_id, "home_entry", approach_prof.signal_system)

            # Wire switches & register them in switch inventory
            self._add_transition(nR_A, r1[0], r2[0], "switch_normal", conflict_group=cg_throat)
            self._add_transition(nR_A, r1[0], x1[0], "switch_diverging", xov_spec.diverging_speed_mps, cg_throat)
            self._add_transition(nR_A, r2[1], r1[1], "switch_merge", conflict_group=cg_throat)
            self._add_transition(nR_A, x1[1], r1[1], "switch_merge", xov_spec.diverging_speed_mps, cg_throat)
            self._register_switch(f"{nR_A}_sw", nR_A, stn.region_id, r1[0], r2[0], x1[0], xov_spec.name, station_id=stn.id)

            self._add_transition(nL_B, l1[0], l2[0], "switch_normal", conflict_group=cg_throat)
            self._add_transition(nL_B, x1[0], l2[0], "switch_merge", xov_spec.diverging_speed_mps, cg_throat)
            self._add_transition(nL_B, l2[1], l1[1], "switch_normal", conflict_group=cg_throat)
            self._add_transition(nL_B, l2[1], x1[1], "switch_diverging", xov_spec.diverging_speed_mps, cg_throat)
            self._register_switch(f"{nL_B}_sw", nL_B, stn.region_id, l2[1], l1[1], x1[1], xov_spec.name, station_id=stn.id)

            self._add_transition(nL_C, l2[0], l3[0], "switch_normal", conflict_group=cg_throat)
            self._add_transition(nL_C, l2[0], x2[0], "switch_diverging", xov_spec.diverging_speed_mps, cg_throat)
            self._add_transition(nL_C, l3[1], l2[1], "switch_merge", conflict_group=cg_throat)
            self._add_transition(nL_C, x2[1], l2[1], "switch_merge", xov_spec.diverging_speed_mps, cg_throat)
            self._register_switch(f"{nL_C}_sw", nL_C, stn.region_id, l2[0], l3[0], x2[0], xov_spec.name, station_id=stn.id)

            self._add_transition(nR_D, r2[0], r3[0], "switch_normal", conflict_group=cg_throat)
            self._add_transition(nR_D, x2[0], r3[0], "switch_merge", xov_spec.diverging_speed_mps, cg_throat)
            self._add_transition(nR_D, r3[1], r2[1], "switch_normal", conflict_group=cg_throat)
            self._add_transition(nR_D, r3[1], x2[1], "switch_diverging", xov_spec.diverging_speed_mps, cg_throat)
            self._register_switch(f"{nR_D}_sw", nR_D, stn.region_id, r3[1], r2[1], x2[1], xov_spec.name, station_id=stn.id)

            fan_entry_nodes[l_neg] = nR_FE
            fan_entry_nodes[l_pos] = nL_FE
            fan_entry_edges[l_neg] = r3
            fan_entry_edges[l_pos] = l3

        else:  # 4-track portal: [-7.50, -2.35, +2.35, +7.50] with bidirectional universal crossover banks!
            # Bank 1 (inward sR->fR->fL & sL->fL / outward fL->fR & f->s) + Bank 2 (inward fL->fR & f->s / outward s->f & fR->fL)
            s_fs1 = s_home - 10.0
            s_fs1_end = s_fs1 - 65.0
            s_ff1 = s_fs1_end - 10.0
            s_ff1_end = s_ff1 - 60.0
            s_ff2 = s_ff1_end - 10.0
            s_ff2_end = s_ff2 - 60.0
            s_fs2 = s_ff2_end - 10.0
            s_fs2_end = s_fs2 - 65.0
            o_sR, o_fR, o_fL, o_sL = base_offs

            n_sR_0 = self._add_node(f"{stn.id}_{end_name}_sR0", pt_at(s_fs1, o_sR), "switch", stn.region_id, station_id=stn.id)
            n_fR_0 = self._add_node(f"{stn.id}_{end_name}_fR0", pt_at(s_fs1_end, o_fR), "switch", stn.region_id, station_id=stn.id)
            n_fL_0 = self._add_node(f"{stn.id}_{end_name}_fL0", pt_at(s_fs1_end, o_fL), "switch", stn.region_id, station_id=stn.id)
            n_sL_0 = self._add_node(f"{stn.id}_{end_name}_sL0", pt_at(s_fs1, o_sL), "switch", stn.region_id, station_id=stn.id)

            n_fR_1 = self._add_node(f"{stn.id}_{end_name}_fR1", pt_at(s_ff1, o_fR), "switch", stn.region_id, station_id=stn.id)
            n_fL_1 = self._add_node(f"{stn.id}_{end_name}_fL1", pt_at(s_ff1_end, o_fL), "switch", stn.region_id, station_id=stn.id)

            n_fL_3 = self._add_node(f"{stn.id}_{end_name}_fL3", pt_at(s_ff2, o_fL), "switch", stn.region_id, station_id=stn.id)
            n_fR_3 = self._add_node(f"{stn.id}_{end_name}_fR3", pt_at(s_ff2_end, o_fR), "switch", stn.region_id, station_id=stn.id)

            n_fR_2 = self._add_node(f"{stn.id}_{end_name}_fR2", pt_at(s_fs2, o_fR), "switch", stn.region_id, station_id=stn.id)
            n_sR_2 = self._add_node(f"{stn.id}_{end_name}_sR2", pt_at(s_fs2_end, o_sR), "switch", stn.region_id, station_id=stn.id)
            n_fL_2 = self._add_node(f"{stn.id}_{end_name}_fL2", pt_at(s_fs2, o_fL), "switch", stn.region_id, station_id=stn.id)
            n_sL_2 = self._add_node(f"{stn.id}_{end_name}_sL2", pt_at(s_fs2_end, o_sL), "switch", stn.region_id, station_id=stn.id)

            n_sR_FE = self._add_node(f"{stn.id}_{end_name}_FE_sR", pt_at(s_fan_start, o_sR), "switch", stn.region_id, station_id=stn.id)
            n_fR_FE = self._add_node(f"{stn.id}_{end_name}_FE_fR", pt_at(s_fan_start, o_fR), "switch", stn.region_id, station_id=stn.id)
            n_fL_FE = self._add_node(f"{stn.id}_{end_name}_FE_fL", pt_at(s_fan_start, o_fL), "switch", stn.region_id, station_id=stn.id)
            n_sL_FE = self._add_node(f"{stn.id}_{end_name}_FE_sL", pt_at(s_fan_start, o_sL), "switch", stn.region_id, station_id=stn.id)

            nom_R = "fw" if dir_sign < 0 else "bw"
            nom_L = "bw" if dir_sign < 0 else "fw"
            slow_prof = TRACK_PROFILES["regional_fast"]

            # Spines
            e_sR0 = self._add_edge_pair(f"{stn.id}_{end_name}_sR_h0", inner_nodes[o_sR], n_sR_0, [pt_at(s_home, o_sR), pt_at(s_fs1, o_sR)], slow_prof, "approach", stn.region_id, nom_R, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            e_sR1 = self._add_edge_pair(f"{stn.id}_{end_name}_sR_02", n_sR_0, n_sR_2, [pt_at(s_fs1, o_sR), pt_at(s_fs2_end, o_sR)], slow_prof, "approach", stn.region_id, nom_R, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            e_sR2 = self._add_edge_pair(f"{stn.id}_{end_name}_sR_2F", n_sR_2, n_sR_FE, [pt_at(s_fs2_end, o_sR), pt_at(s_fan_start, o_sR)], slow_prof, "approach", stn.region_id, nom_R, override_elec=elec, structure_override="at_grade", station_id=stn.id)

            e_sL0 = self._add_edge_pair(f"{stn.id}_{end_name}_sL_h0", inner_nodes[o_sL], n_sL_0, [pt_at(s_home, o_sL), pt_at(s_fs1, o_sL)], slow_prof, "approach", stn.region_id, nom_L, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            e_sL1 = self._add_edge_pair(f"{stn.id}_{end_name}_sL_02", n_sL_0, n_sL_2, [pt_at(s_fs1, o_sL), pt_at(s_fs2_end, o_sL)], slow_prof, "approach", stn.region_id, nom_L, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            e_sL2 = self._add_edge_pair(f"{stn.id}_{end_name}_sL_2F", n_sL_2, n_sL_FE, [pt_at(s_fs2_end, o_sL), pt_at(s_fan_start, o_sL)], slow_prof, "approach", stn.region_id, nom_L, override_elec=elec, structure_override="at_grade", station_id=stn.id)

            e_fR0 = self._add_edge_pair(f"{stn.id}_{end_name}_fR_h0", inner_nodes[o_fR], n_fR_0, [pt_at(s_home, o_fR), pt_at(s_fs1_end, o_fR)], approach_prof, "approach", stn.region_id, nom_R, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            e_fR1 = self._add_edge_pair(f"{stn.id}_{end_name}_fR_01", n_fR_0, n_fR_1, [pt_at(s_fs1_end, o_fR), pt_at(s_ff1, o_fR)], approach_prof, "approach", stn.region_id, nom_R, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            e_fR2 = self._add_edge_pair(f"{stn.id}_{end_name}_fR_13", n_fR_1, n_fR_3, [pt_at(s_ff1, o_fR), pt_at(s_ff2_end, o_fR)], approach_prof, "approach", stn.region_id, nom_R, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            e_fR3 = self._add_edge_pair(f"{stn.id}_{end_name}_fR_32", n_fR_3, n_fR_2, [pt_at(s_ff2_end, o_fR), pt_at(s_fs2, o_fR)], approach_prof, "approach", stn.region_id, nom_R, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            e_fR4 = self._add_edge_pair(f"{stn.id}_{end_name}_fR_2F", n_fR_2, n_fR_FE, [pt_at(s_fs2, o_fR), pt_at(s_fan_start, o_fR)], approach_prof, "approach", stn.region_id, nom_R, override_elec=elec, structure_override="at_grade", station_id=stn.id)

            e_fL0 = self._add_edge_pair(f"{stn.id}_{end_name}_fL_h0", inner_nodes[o_fL], n_fL_0, [pt_at(s_home, o_fL), pt_at(s_fs1_end, o_fL)], approach_prof, "approach", stn.region_id, nom_L, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            e_fL1 = self._add_edge_pair(f"{stn.id}_{end_name}_fL_01", n_fL_0, n_fL_1, [pt_at(s_fs1_end, o_fL), pt_at(s_ff1_end, o_fL)], approach_prof, "approach", stn.region_id, nom_L, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            e_fL2 = self._add_edge_pair(f"{stn.id}_{end_name}_fL_13", n_fL_1, n_fL_3, [pt_at(s_ff1_end, o_fL), pt_at(s_ff2, o_fL)], approach_prof, "approach", stn.region_id, nom_L, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            e_fL3 = self._add_edge_pair(f"{stn.id}_{end_name}_fL_32", n_fL_3, n_fL_2, [pt_at(s_ff2, o_fL), pt_at(s_fs2, o_fL)], approach_prof, "approach", stn.region_id, nom_L, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            e_fL4 = self._add_edge_pair(f"{stn.id}_{end_name}_fL_2F", n_fL_2, n_fL_FE, [pt_at(s_fs2, o_fL), pt_at(s_fan_start, o_fL)], approach_prof, "approach", stn.region_id, nom_L, override_elec=elec, structure_override="at_grade", station_id=stn.id)

            # Fast<->Slow & Fast<->Fast Crossovers (Bank 1 + Bank 2 opposing)
            x_sf_R = self._add_edge_pair(f"{stn.id}_{end_name}_xsfR", n_sR_0, n_fR_0, s_curve_pts(s_fs1, o_sR, s_fs1_end, o_fR), turnout_prof, "crossover", stn.region_id, "bidi", override_speed=turnout_spec.diverging_speed_mps, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            x_sf_L = self._add_edge_pair(f"{stn.id}_{end_name}_xsfL", n_sL_0, n_fL_0, s_curve_pts(s_fs1, o_sL, s_fs1_end, o_fL), turnout_prof, "crossover", stn.region_id, "bidi", override_speed=turnout_spec.diverging_speed_mps, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            x_ff = self._add_edge_pair(f"{stn.id}_{end_name}_xff", n_fR_1, n_fL_1, s_curve_pts(s_ff1, o_fR, s_ff1_end, o_fL), turnout_prof, "crossover", stn.region_id, "bidi", override_speed=xov_spec.diverging_speed_mps, override_elec=elec, structure_override="at_grade", station_id=stn.id)

            x_ff2 = self._add_edge_pair(f"{stn.id}_{end_name}_xff2", n_fL_3, n_fR_3, s_curve_pts(s_ff2, o_fL, s_ff2_end, o_fR), turnout_prof, "crossover", stn.region_id, "bidi", override_speed=xov_spec.diverging_speed_mps, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            x_fs_R2 = self._add_edge_pair(f"{stn.id}_{end_name}_xsfR2", n_fR_2, n_sR_2, s_curve_pts(s_fs2, o_fR, s_fs2_end, o_sR), turnout_prof, "crossover", stn.region_id, "bidi", override_speed=turnout_spec.diverging_speed_mps, override_elec=elec, structure_override="at_grade", station_id=stn.id)
            x_fs_L2 = self._add_edge_pair(f"{stn.id}_{end_name}_xsfL2", n_fL_2, n_sL_2, s_curve_pts(s_fs2, o_fL, s_fs2_end, o_sL), turnout_prof, "crossover", stn.region_id, "bidi", override_speed=turnout_spec.diverging_speed_mps, override_elec=elec, structure_override="at_grade", station_id=stn.id)

            # Home signals
            for lat_k, first_e in ((o_sR, e_sR0), (o_fR, e_fR0), (o_fL, e_fL0), (o_sL, e_sL0)):
                app_fw, app_bw = inner_edges[lat_k]
                self._add_transition(inner_nodes[lat_k], app_fw, first_e[0], "through")
                self._add_transition(inner_nodes[lat_k], first_e[1], app_bw, "through")
                self._add_transition(inner_nodes[lat_k], first_e[1], first_e[0], "shunt_reversal", max_speed_mps=0.0)
                self._register_signal(f"{inner_nodes[lat_k]}_home", inner_nodes[lat_k], app_fw, first_e[0], stn.region_id, "home_entry", approach_prof.signal_system)

            # Transitions & switch registrations at Bank 1
            self._add_transition(n_sR_0, e_sR0[0], e_sR1[0], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_sR_0, e_sR0[0], x_sf_R[0], "switch_diverging", turnout_spec.diverging_speed_mps, cg_throat)
            self._add_transition(n_sR_0, e_sR1[1], e_sR0[1], "switch_merge", conflict_group=cg_throat)
            self._add_transition(n_sR_0, x_sf_R[1], e_sR0[1], "switch_merge", turnout_spec.diverging_speed_mps, cg_throat)
            self._register_switch(f"{n_sR_0}_sw", n_sR_0, stn.region_id, e_sR0[0], e_sR1[0], x_sf_R[0], turnout_spec.name, station_id=stn.id)

            self._add_transition(n_sL_0, e_sL0[0], e_sL1[0], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_sL_0, e_sL0[0], x_sf_L[0], "switch_diverging", turnout_spec.diverging_speed_mps, cg_throat)
            self._add_transition(n_sL_0, e_sL1[1], e_sL0[1], "switch_merge", conflict_group=cg_throat)
            self._add_transition(n_sL_0, x_sf_L[1], e_sL0[1], "switch_merge", turnout_spec.diverging_speed_mps, cg_throat)
            self._register_switch(f"{n_sL_0}_sw", n_sL_0, stn.region_id, e_sL0[0], e_sL1[0], x_sf_L[0], turnout_spec.name, station_id=stn.id)

            self._add_transition(n_fR_0, e_fR0[0], e_fR1[0], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_fR_0, x_sf_R[0], e_fR1[0], "switch_merge", turnout_spec.diverging_speed_mps, cg_throat)
            self._add_transition(n_fR_0, e_fR1[1], e_fR0[1], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_fR_0, e_fR1[1], x_sf_R[1], "switch_diverging", turnout_spec.diverging_speed_mps, cg_throat)
            self._register_switch(f"{n_fR_0}_sw", n_fR_0, stn.region_id, e_fR1[1], e_fR0[1], x_sf_R[1], turnout_spec.name, station_id=stn.id)

            self._add_transition(n_fL_0, e_fL0[0], e_fL1[0], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_fL_0, x_sf_L[0], e_fL1[0], "switch_merge", turnout_spec.diverging_speed_mps, cg_throat)
            self._add_transition(n_fL_0, e_fL1[1], e_fL0[1], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_fL_0, e_fL1[1], x_sf_L[1], "switch_diverging", turnout_spec.diverging_speed_mps, cg_throat)
            self._register_switch(f"{n_fL_0}_sw", n_fL_0, stn.region_id, e_fL1[1], e_fL0[1], x_sf_L[1], turnout_spec.name, station_id=stn.id)

            self._add_transition(n_fR_1, e_fR1[0], e_fR2[0], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_fR_1, e_fR1[0], x_ff[0], "switch_diverging", xov_spec.diverging_speed_mps, cg_throat)
            self._add_transition(n_fR_1, e_fR2[1], e_fR1[1], "switch_merge", conflict_group=cg_throat)
            self._add_transition(n_fR_1, x_ff[1], e_fR1[1], "switch_merge", xov_spec.diverging_speed_mps, cg_throat)
            self._register_switch(f"{n_fR_1}_sw", n_fR_1, stn.region_id, e_fR1[0], e_fR2[0], x_ff[0], xov_spec.name, station_id=stn.id)

            self._add_transition(n_fL_1, e_fL1[0], e_fL2[0], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_fL_1, x_ff[0], e_fL2[0], "switch_merge", xov_spec.diverging_speed_mps, cg_throat)
            self._add_transition(n_fL_1, e_fL2[1], e_fL1[1], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_fL_1, e_fL2[1], x_ff[1], "switch_diverging", xov_spec.diverging_speed_mps, cg_throat)
            self._register_switch(f"{n_fL_1}_sw", n_fL_1, stn.region_id, e_fL2[1], e_fL1[1], x_ff[1], xov_spec.name, station_id=stn.id)

            # Transitions & switch registrations at Bank 2 (opposing)
            self._add_transition(n_fL_3, e_fL2[0], e_fL3[0], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_fL_3, e_fL2[0], x_ff2[0], "switch_diverging", xov_spec.diverging_speed_mps, cg_throat)
            self._add_transition(n_fL_3, e_fL3[1], e_fL2[1], "switch_merge", conflict_group=cg_throat)
            self._add_transition(n_fL_3, x_ff2[1], e_fL2[1], "switch_merge", xov_spec.diverging_speed_mps, cg_throat)
            self._register_switch(f"{n_fL_3}_sw", n_fL_3, stn.region_id, e_fL2[0], e_fL3[0], x_ff2[0], xov_spec.name, station_id=stn.id)

            self._add_transition(n_fR_3, e_fR2[0], e_fR3[0], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_fR_3, x_ff2[0], e_fR3[0], "switch_merge", xov_spec.diverging_speed_mps, cg_throat)
            self._add_transition(n_fR_3, e_fR3[1], e_fR2[1], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_fR_3, e_fR3[1], x_ff2[1], "switch_diverging", xov_spec.diverging_speed_mps, cg_throat)
            self._register_switch(f"{n_fR_3}_sw", n_fR_3, stn.region_id, e_fR3[1], e_fR2[1], x_ff2[1], xov_spec.name, station_id=stn.id)

            self._add_transition(n_fR_2, e_fR3[0], e_fR4[0], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_fR_2, e_fR3[0], x_fs_R2[0], "switch_diverging", turnout_spec.diverging_speed_mps, cg_throat)
            self._add_transition(n_fR_2, e_fR4[1], e_fR3[1], "switch_merge", conflict_group=cg_throat)
            self._add_transition(n_fR_2, x_fs_R2[1], e_fR3[1], "switch_merge", turnout_spec.diverging_speed_mps, cg_throat)
            self._register_switch(f"{n_fR_2}_sw", n_fR_2, stn.region_id, e_fR3[0], e_fR4[0], x_fs_R2[0], turnout_spec.name, station_id=stn.id)

            self._add_transition(n_sR_2, e_sR1[0], e_sR2[0], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_sR_2, x_fs_R2[0], e_sR2[0], "switch_merge", turnout_spec.diverging_speed_mps, cg_throat)
            self._add_transition(n_sR_2, e_sR2[1], e_sR1[1], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_sR_2, e_sR2[1], x_fs_R2[1], "switch_diverging", turnout_spec.diverging_speed_mps, cg_throat)
            self._register_switch(f"{n_sR_2}_sw", n_sR_2, stn.region_id, e_sR2[1], e_sR1[1], x_fs_R2[1], turnout_spec.name, station_id=stn.id)

            self._add_transition(n_fL_2, e_fL3[0], e_fL4[0], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_fL_2, e_fL3[0], x_fs_L2[0], "switch_diverging", turnout_spec.diverging_speed_mps, cg_throat)
            self._add_transition(n_fL_2, e_fL4[1], e_fL3[1], "switch_merge", conflict_group=cg_throat)
            self._add_transition(n_fL_2, x_fs_L2[1], e_fL3[1], "switch_merge", turnout_spec.diverging_speed_mps, cg_throat)
            self._register_switch(f"{n_fL_2}_sw", n_fL_2, stn.region_id, e_fL3[0], e_fL4[0], x_fs_L2[0], turnout_spec.name, station_id=stn.id)

            self._add_transition(n_sL_2, e_sL1[0], e_sL2[0], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_sL_2, x_fs_L2[0], e_sL2[0], "switch_merge", turnout_spec.diverging_speed_mps, cg_throat)
            self._add_transition(n_sL_2, e_sL2[1], e_sL1[1], "switch_normal", conflict_group=cg_throat)
            self._add_transition(n_sL_2, e_sL2[1], x_fs_L2[1], "switch_diverging", turnout_spec.diverging_speed_mps, cg_throat)
            self._register_switch(f"{n_sL_2}_sw", n_sL_2, stn.region_id, e_sL2[1], e_sL1[1], x_fs_L2[1], turnout_spec.name, station_id=stn.id)

            fan_entry_nodes[o_sR] = n_sR_FE
            fan_entry_nodes[o_fR] = n_fR_FE
            fan_entry_nodes[o_fL] = n_fL_FE
            fan_entry_nodes[o_sL] = n_sL_FE
            fan_entry_edges[o_sR] = e_sR2
            fan_entry_edges[o_fR] = e_fR4
            fan_entry_edges[o_fL] = e_fL4
            fan_entry_edges[o_sL] = e_sL2

        # 3. Algorithmic Sequential Ladder Fan [s_fan_start -> 0.0]
        # Helper that recursively/iteratively fans a single spine (node, edge, lat_start) to a sorted list of target core offsets
        def build_side_ladder(side_tag: str, start_node: str, start_edge: Tuple[str, str],
                              start_s: float, start_lat: float, targets: List[float], nom_dir: str) -> None:
            if not targets:
                return
            # Sort targets in order of increasing |lat - start_lat| (closest first!)
            ordered = sorted(targets, key=lambda o: abs(o - start_lat))
            cur_node = start_node
            cur_edge = start_edge
            cur_lat = start_lat
            cur_s = start_s

            for idx, tgt_off in enumerate(ordered):
                is_last = (idx == len(ordered) - 1)
                if is_last:
                    # Direct S-curve into final target core node
                    e_pair = self._add_edge_pair(
                        f"{stn.id}_{end_name}_{side_tag}_fin_{idx}", cur_node, core_nodes[tgt_off],
                        s_curve_pts(cur_s, cur_lat, 0.0, tgt_off),
                        turnout_prof, "turnout_lead", stn.region_id, nom_dir,
                        override_speed=turnout_spec.diverging_speed_mps if abs(tgt_off - cur_lat) > 1.0 else None,
                        override_elec=elec, structure_override="at_grade", station_id=stn.id,
                    )
                    self._add_transition(cur_node, cur_edge[0], e_pair[0], "switch_normal", conflict_group=cg_throat)
                    self._add_transition(cur_node, e_pair[1], cur_edge[1], "switch_merge", conflict_group=cg_throat)
                    link_to_core(e_pair, tgt_off)
                else:
                    next_s = max(step_len * 0.5, cur_s - step_len)
                    next_lat = ordered[idx + 1]
                    # Branch 1 (straight/closest): cur_node -> core_nodes[tgt_off]
                    e_to_core = self._add_edge_pair(
                        f"{stn.id}_{end_name}_{side_tag}_core_{idx}", cur_node, core_nodes[tgt_off],
                        s_curve_pts(cur_s, cur_lat, 0.0, tgt_off),
                        turnout_prof, "turnout_lead", stn.region_id, nom_dir,
                        override_speed=turnout_spec.diverging_speed_mps if abs(tgt_off - cur_lat) > 1.0 else None,
                        override_elec=elec, structure_override="at_grade", station_id=stn.id,
                    )
                    # Branch 2 (peel outward to next_lat at next_s)
                    n_next = self._add_node(
                        f"{stn.id}_{end_name}_{side_tag}_sw_{idx}", pt_at(next_s, next_lat),
                        "switch", stn.region_id, station_id=stn.id
                    )
                    e_peel = self._add_edge_pair(
                        f"{stn.id}_{end_name}_{side_tag}_peel_{idx}", cur_node, n_next,
                        s_curve_pts(cur_s, cur_lat, next_s, next_lat),
                        turnout_prof, "turnout_lead", stn.region_id, nom_dir,
                        override_speed=turnout_spec.diverging_speed_mps,
                        override_elec=elec, structure_override="at_grade", station_id=stn.id,
                    )
                    self._add_transition(cur_node, cur_edge[0], e_to_core[0], "switch_normal", conflict_group=cg_throat)
                    self._add_transition(cur_node, cur_edge[0], e_peel[0], "switch_diverging", turnout_spec.diverging_speed_mps, cg_throat)
                    self._add_transition(cur_node, e_to_core[1], cur_edge[1], "switch_merge", conflict_group=cg_throat)
                    self._add_transition(cur_node, e_peel[1], cur_edge[1], "switch_merge", turnout_spec.diverging_speed_mps, cg_throat)

                    self._register_switch(
                        f"{cur_node}_sw", cur_node, stn.region_id,
                        cur_edge[0], e_to_core[0], e_peel[0], "throat_turnout", station_id=stn.id
                    )
                    link_to_core(e_to_core, tgt_off)

                    cur_node = n_next
                    cur_edge = e_peel
                    cur_lat = next_lat
                    cur_s = next_s

        # Route each portal spine cleanly to its assigned core tracks!
        if num_portal_tracks == 1:
            # Split single spine [0.0] into negative/zero and positive cores
            # If 0.0 is in core_offs, treat <=0 on one side or split symmetrically
            if len(core_offs) == 1:
                off0 = core_offs[0]
                ep = self._add_edge_pair(
                    f"{stn.id}_{end_name}_1to1", fan_entry_nodes[0.0], core_nodes[off0],
                    s_curve_pts(s_fan_start, 0.0, 0.0, off0), approach_prof, "turnout_lead",
                    stn.region_id, "bidi", override_elec=elec, structure_override="at_grade", station_id=stn.id,
                )
                self._add_transition(fan_entry_nodes[0.0], fan_entry_edges[0.0][0], ep[0], "through")
                self._add_transition(fan_entry_nodes[0.0], ep[1], fan_entry_edges[0.0][1], "through")
                link_to_core(ep, off0)
            else:
                # Split 0.0 at FE into R-side and L-side ladders
                right_targets = [o for o in core_offs if o <= 0.0]
                left_targets = [o for o in core_offs if o > 0.0]
                if not right_targets:
                    right_targets = [core_offs[0]]
                    left_targets = core_offs[1:]
                if not left_targets:
                    left_targets = [core_offs[-1]]
                    right_targets = core_offs[:-1]

                # Step to intermediate R & L ladder roots
                r_root_lat = right_targets[-1]
                l_root_lat = left_targets[0]
                s_split = max(30.0, s_fan_start - step_len * 0.6)
                n_r = self._add_node(f"{stn.id}_{end_name}_R_root", pt_at(s_split, r_root_lat), "switch", stn.region_id, station_id=stn.id)
                n_l = self._add_node(f"{stn.id}_{end_name}_L_root", pt_at(s_split, l_root_lat), "switch", stn.region_id, station_id=stn.id)
                e_r = self._add_edge_pair(f"{stn.id}_{end_name}_splitR", fan_entry_nodes[0.0], n_r, s_curve_pts(s_fan_start, 0.0, s_split, r_root_lat), turnout_prof, "turnout_lead", stn.region_id, "bidi", override_speed=turnout_spec.diverging_speed_mps, override_elec=elec, structure_override="at_grade", station_id=stn.id)
                e_l = self._add_edge_pair(f"{stn.id}_{end_name}_splitL", fan_entry_nodes[0.0], n_l, s_curve_pts(s_fan_start, 0.0, s_split, l_root_lat), turnout_prof, "turnout_lead", stn.region_id, "bidi", override_speed=turnout_spec.diverging_speed_mps, override_elec=elec, structure_override="at_grade", station_id=stn.id)
                fe_e = fan_entry_edges[0.0]
                self._add_transition(fan_entry_nodes[0.0], fe_e[0], e_r[0], "switch_normal", turnout_spec.diverging_speed_mps, cg_throat)
                self._add_transition(fan_entry_nodes[0.0], fe_e[0], e_l[0], "switch_diverging", turnout_spec.diverging_speed_mps, cg_throat)
                self._add_transition(fan_entry_nodes[0.0], e_r[1], fe_e[1], "switch_merge", turnout_spec.diverging_speed_mps, cg_throat)
                self._add_transition(fan_entry_nodes[0.0], e_l[1], fe_e[1], "switch_merge", turnout_spec.diverging_speed_mps, cg_throat)
                self._register_switch(
                    f"{fan_entry_nodes[0.0]}_sw", fan_entry_nodes[0.0], stn.region_id,
                    fe_e[0], e_r[0], e_l[0], turnout_spec.name, station_id=stn.id,
                )
                build_side_ladder("R", n_r, e_r, s_split, r_root_lat, right_targets, "bidi")
                build_side_ladder("L", n_l, e_l, s_split, l_root_lat, left_targets, "bidi")

        elif num_portal_tracks == 2:
            if len(core_offs) < 2:
                raise ValueError(
                    f"Station {stn.id} ({end_name}) requires at least 2 core tracks for a 2-track portal, "
                    f"got {len(core_offs)}"
                )
            l_neg, l_pos = base_offs[0], base_offs[1]
            right_targets = [o for o in core_offs if o <= 0.0]
            left_targets = [o for o in core_offs if o > 0.0]
            if not right_targets:
                right_targets = [left_targets.pop(0)]
            elif not left_targets:
                left_targets = [right_targets.pop()]
            nom_R = "fw" if dir_sign < 0 else "bw"
            nom_L = "bw" if dir_sign < 0 else "fw"
            build_side_ladder("R", fan_entry_nodes[l_neg], fan_entry_edges[l_neg], s_fan_start, l_neg, right_targets, nom_R)
            build_side_ladder("L", fan_entry_nodes[l_pos], fan_entry_edges[l_pos], s_fan_start, l_pos, left_targets, nom_L)

        else:  # 4-track portal: fast (-2.35, +2.35) feed thru_R / thru_L directly (or inner plats); slow (-7.50, +7.50) feed outer plats/yards!
            o_sR, o_fR, o_fL, o_sL = base_offs
            nom_R = "fw" if dir_sign < 0 else "bw"
            nom_L = "bw" if dir_sign < 0 else "fw"
            if stn.thru_tracks == 2:
                # Connect fast tracks straight into thru_R (-2.35) and thru_L (+2.35) at full speed!
                e_thru_R = self._add_edge_pair(f"{stn.id}_{end_name}_thruR", fan_entry_nodes[o_fR], core_nodes[-2.35], [pt_at(s_fan_start, o_fR), pt_at(0.0, -2.35)], approach_prof, "approach", stn.region_id, nom_R, override_elec=elec, structure_override="at_grade", station_id=stn.id)
                self._add_transition(fan_entry_nodes[o_fR], fan_entry_edges[o_fR][0], e_thru_R[0], "through")
                self._add_transition(fan_entry_nodes[o_fR], e_thru_R[1], fan_entry_edges[o_fR][1], "through")
                link_to_core(e_thru_R, -2.35)

                e_thru_L = self._add_edge_pair(f"{stn.id}_{end_name}_thruL", fan_entry_nodes[o_fL], core_nodes[+2.35], [pt_at(s_fan_start, o_fL), pt_at(0.0, +2.35)], approach_prof, "approach", stn.region_id, nom_L, override_elec=elec, structure_override="at_grade", station_id=stn.id)
                self._add_transition(fan_entry_nodes[o_fL], fan_entry_edges[o_fL][0], e_thru_L[0], "through")
                self._add_transition(fan_entry_nodes[o_fL], e_thru_L[1], fan_entry_edges[o_fL][1], "through")
                link_to_core(e_thru_L, +2.35)

                outer_R = [o for o in core_offs if o < -3.0]
                outer_L = [o for o in core_offs if o > +3.0]
                build_side_ladder("sR", fan_entry_nodes[o_sR], fan_entry_edges[o_sR], s_fan_start, o_sR, outer_R, nom_R)
                build_side_ladder("sL", fan_entry_nodes[o_sL], fan_entry_edges[o_sL], s_fan_start, o_sL, outer_L, nom_L)
            else:
                # 4-track portal entering station without express thru tracks (e.g. Capital Central!)
                # Inner pair (-2.35, +2.35) feeds inner platforms [-2.75, +2.75]; outer pair (-7.5, +7.5) feeds outer ladders!
                neg_all = sorted([o for o in core_offs if o <= 0.0], reverse=True)
                pos_all = sorted([o for o in core_offs if o > 0.0])
                if len(neg_all) < 2 or len(pos_all) < 2:
                    raise ValueError(
                        f"Station {stn.id} ({end_name}) requires at least 2 core tracks per side for a 4-track portal "
                        f"(got neg={len(neg_all)}, pos={len(pos_all)})"
                    )
                build_side_ladder("fR", fan_entry_nodes[o_fR], fan_entry_edges[o_fR], s_fan_start, o_fR, neg_all[:1], nom_R)
                build_side_ladder("sR", fan_entry_nodes[o_sR], fan_entry_edges[o_sR], s_fan_start, o_sR, neg_all[1:], nom_R)
                build_side_ladder("fL", fan_entry_nodes[o_fL], fan_entry_edges[o_fL], s_fan_start, o_fL, pos_all[:1], nom_L)
                build_side_ladder("sL", fan_entry_nodes[o_sL], fan_entry_edges[o_sL], s_fan_start, o_sL, pos_all[1:], nom_L)

        return PortalAnchor(
            ref_id=f"{stn.id}:{end_name}",
            region_id=stn.region_id,
            center_xyz=pt_at(s_portal, 0.0),
            out_vec=normalize_vec(dir_sign * u[0], dir_sign * u[1]),
            track_nodes=portal_nodes,
            num_tracks=num_portal_tracks,
        )

    # =========================================================================
    # FLYING WYE / GRADE-SEPARATED JUNCTION BUILDER
    # =========================================================================

    def build_junction(self, junc: JunctionSpec) -> None:
        """
        Builds a grade-separated Flying Wye Junction (Abzweigstelle / Gleisdreieck).
        Every leg terminates at a clean PortalAnchor at distance leg_radius_m from center.
        Connected pairs of legs link smoothly via tangent-matched chords; whenever a chord
        track crosses another track inside the wye, it is elevated onto a +8.5m flyover bridge!
        """
        leg_map = {lg.leg_name: lg for lg in junc.legs}
        # Track inner switch attachment points per (leg_name, partner_leg, track_side)
        leg_out_vecs: Dict[str, Vec2D] = {}
        leg_normals: Dict[str, Vec2D] = {}
        leg_port_centers: Dict[str, Point3D] = {}
        leg_stem_in_nodes: Dict[Tuple[str, float], str] = {}
        leg_stem_in_edges: Dict[Tuple[str, float], Tuple[str, str]] = {}

        # Count how many partners each leg connects to
        partners_of: Dict[str, List[str]] = {lg.leg_name: [] for lg in junc.legs}
        for a, b in junc.connected_pairs:
            if b not in partners_of[a]:
                partners_of[a].append(b)
            if a not in partners_of[b]:
                partners_of[b].append(a)

        for lg in junc.legs:
            rad = math.radians(lg.out_angle_deg)
            u_out = (math.cos(rad), math.sin(rad))
            n_out = left_normal(u_out)
            leg_out_vecs[lg.leg_name] = u_out
            leg_normals[lg.leg_name] = n_out
            p_center = (
                round(junc.x + u_out[0] * lg.leg_radius_m, 3),
                round(junc.y + u_out[1] * lg.leg_radius_m, 3),
                round(junc.z, 3),
            )
            leg_port_centers[lg.leg_name] = p_center

            prof = TRACK_PROFILES[lg.profile]
            offs = _portal_offsets(lg.num_tracks, prof)
            portal_nodes: Dict[float, str] = {}

            # Place outer portal anchors and inner signal + fly-stem node (180m inward; 290m for 4-track)
            inward_d = 180.0
            for off in offs:
                p_xyz = (round(p_center[0] + n_out[0] * off, 3),
                         round(p_center[1] + n_out[1] * off, 3),
                         round(junc.z, 3))
                s_xyz = (round(p_xyz[0] - u_out[0] * 90.0, 3),
                         round(p_xyz[1] - u_out[1] * 90.0, 3),
                         round(junc.z, 3))
                m_xyz = (round(p_xyz[0] - u_out[0] * inward_d, 3),
                         round(p_xyz[1] - u_out[1] * inward_d, 3),
                         round(junc.z, 3))

                pn = self._add_node(f"{junc.id}_{lg.leg_name}_P_{off:+.2f}".replace(".", "_"), p_xyz, "portal_anchor", junc.region_id, junction_id=junc.id)
                sn = self._add_node(f"{junc.id}_{lg.leg_name}_S_{off:+.2f}".replace(".", "_"), s_xyz, "signal", junc.region_id, junction_id=junc.id)
                mn = self._add_node(f"{junc.id}_{lg.leg_name}_M_{off:+.2f}".replace(".", "_"), m_xyz, "switch", junc.region_id, junction_id=junc.id)

                portal_nodes[off] = pn
                nom_dir = "bidi" if lg.num_tracks == 1 else ("fw" if off > 0 else "bw")
                # Use regional_fast for outer 4-track slow rails
                p_use = TRACK_PROFILES["regional_fast"] if (lg.num_tracks == 4 and abs(off) > 4.0) else prof

                e1 = self._add_edge_pair(f"{junc.id}_{lg.leg_name}_st1_{off:+.2f}".replace(".", "_"), pn, sn, [p_xyz, s_xyz], p_use, "approach", junc.region_id, nom_dir, override_elec=prof.electrification, structure_override="at_grade", junction_id=junc.id)
                e2 = self._add_edge_pair(f"{junc.id}_{lg.leg_name}_st2_{off:+.2f}".replace(".", "_"), sn, mn, [s_xyz, m_xyz], p_use, "approach", junc.region_id, nom_dir, override_elec=prof.electrification, structure_override="at_grade", junction_id=junc.id)

                self._add_transition(sn, e1[0], e2[0], "through")
                self._add_transition(sn, e2[1], e1[1], "through")
                self._register_signal(f"{sn}_in", sn, e1[0], e2[0], junc.region_id, "home_entry", p_use.signal_system)
                self._register_signal(f"{sn}_out", sn, e2[1], e1[1], junc.region_id, "block", p_use.signal_system)

                leg_stem_in_nodes[(lg.leg_name, off)] = mn
                leg_stem_in_edges[(lg.leg_name, off)] = e2

            # If 4-track leg, add fast<->slow crossover inside stem & unify onto inner pair [-2.35, +2.35]
            if lg.num_tracks == 4:
                s_merge = inward_d + 110.0
                for s_off, f_off, side in ((-7.50, -2.35, "R"), (+7.50, +2.35, "L")):
                    n_s = leg_stem_in_nodes[(lg.leg_name, s_off)]
                    n_f = leg_stem_in_nodes[(lg.leg_name, f_off)]
                    p_f2 = (round(p_center[0] - u_out[0] * s_merge + n_out[0] * f_off, 3),
                            round(p_center[1] - u_out[1] * s_merge + n_out[1] * f_off, 3),
                            round(junc.z, 3))
                    n_f2 = self._add_node(f"{junc.id}_{lg.leg_name}_M2_{side}", p_f2, "switch", junc.region_id, junction_id=junc.id)
                    p_f_start = (self.nodes[n_f]["x"], self.nodes[n_f]["y"], self.nodes[n_f]["z"])

                    nom_d = "fw" if f_off > 0 else "bw"
                    ef = self._add_edge_pair(f"{junc.id}_{lg.leg_name}_fcont_{side}", n_f, n_f2, [p_f_start, p_f2], prof, "approach", junc.region_id, nom_d, structure_override="at_grade", junction_id=junc.id)
                    # Smooth C2 quintic S-curve from slow stem to inner node
                    s_curve = []
                    for sk in range(17):
                        tu = sk / 16.0
                        blend = 10.0 * tu**3 - 15.0 * tu**4 + 6.0 * tu**5
                        along_s = inward_d + tu * (s_merge - inward_d)
                        lat_s = s_off + (f_off - s_off) * blend
                        s_curve.append((round(p_center[0] - u_out[0] * along_s + n_out[0] * lat_s, 3),
                                        round(p_center[1] - u_out[1] * along_s + n_out[1] * lat_s, 3),
                                        round(junc.z, 3)))
                    es = self._add_edge_pair(f"{junc.id}_{lg.leg_name}_s2f_{side}", n_s, n_f2, s_curve, TRACK_PROFILES["regional_fast"], "turnout_lead", junc.region_id, nom_d, override_speed=22.22, override_elec=prof.electrification, structure_override="at_grade", junction_id=junc.id)

                    ef_prev = leg_stem_in_edges[(lg.leg_name, f_off)]
                    es_prev = leg_stem_in_edges[(lg.leg_name, s_off)]
                    self._add_transition(n_f, ef_prev[0], ef[0], "through")
                    self._add_transition(n_f, ef[1], ef_prev[1], "through")
                    self._add_transition(n_s, es_prev[0], es[0], "through")
                    self._add_transition(n_s, es[1], es_prev[1], "through")

                    leg_stem_in_nodes[(lg.leg_name, f_off)] = n_f2
                    leg_stem_in_edges[(lg.leg_name, f_off)] = (ef[0], ef[1], es[0], es[1])

            self.portals[f"{junc.id}:{lg.leg_name}"] = PortalAnchor(
                ref_id=f"{junc.id}:{lg.leg_name}",
                region_id=junc.region_id,
                center_xyz=p_center,
                out_vec=u_out,
                track_nodes=portal_nodes,
                num_tracks=lg.num_tracks,
            )

        trunk_stagger_m = 340.0
        leg_trunk_nodes: Dict[Tuple[str, float], str] = {}
        leg_trunk_edges: Dict[Tuple[str, float], Tuple[str, str]] = {}
        placed_chords: List[Tuple[str, str, List[Point3D]]] = []

        # Helper to retrieve active stem node & feeding edges at (leg_name, "R" | "L", tier="fly"|"trunk")
        # Staggering trunk switches 340m inward past flyover switches ensures flyover ramps reach full
        # >=6.3m clearance BEFORE any at-grade chord curves across the opposite leg rail.
        def get_leg_side(leg_name: str, side: str, tier: str = "fly", materialize: bool = True) -> Tuple[str, List[str], List[str], float, int]:
            lg = leg_map[leg_name]
            prof = TRACK_PROFILES[lg.profile]
            offs = _portal_offsets(lg.num_tracks, prof)
            if lg.num_tracks == 1:
                off = 0.0
            elif lg.num_tracks == 2:
                off = offs[0] if side == "R" else offs[1]
            else:
                off = -2.35 if side == "R" else +2.35

            nid_fly = leg_stem_in_nodes[(leg_name, off)]
            ed = leg_stem_in_edges[(leg_name, off)]
            in_fly = [ed[0]] if len(ed) == 2 else [ed[0], ed[2]]
            out_fly = [ed[1]] if len(ed) == 2 else [ed[1], ed[3]]

            if tier == "fly" or not junc.grade_separated or not materialize:
                return nid_fly, in_fly, out_fly, off, lg.num_tracks

            key = (leg_name, off)
            if key not in leg_trunk_nodes:
                u_out = leg_out_vecs[leg_name]
                p_fly = (self.nodes[nid_fly]["x"], self.nodes[nid_fly]["y"], self.nodes[nid_fly]["z"])
                p_trunk = (
                    round(p_fly[0] - u_out[0] * trunk_stagger_m, 3),
                    round(p_fly[1] - u_out[1] * trunk_stagger_m, 3),
                    round(junc.z, 3),
                )
                nid_tr = self._add_node(f"{junc.id}_{lg.leg_name}_T_{off:+.2f}".replace(".", "_"), p_trunk, "switch", junc.region_id, junction_id=junc.id)
                nom_dir = "bidi" if lg.num_tracks == 1 else ("fw" if off > 0 else "bw")
                ext_fw, ext_bw = self._add_edge_pair(
                    f"{junc.id}_{lg.leg_name}_ext_{off:+.2f}".replace(".", "_"),
                    nid_fly, nid_tr, [p_fly, p_trunk], prof, "approach",
                    junc.region_id, nom_dir, override_elec=prof.electrification,
                    structure_override="at_grade", junction_id=junc.id,
                )
                for ie in in_fly:
                    self._add_transition(nid_fly, ie, ext_fw, "through")
                for oe in out_fly:
                    self._add_transition(nid_fly, ext_bw, oe, "through")
                leg_trunk_nodes[key] = nid_tr
                leg_trunk_edges[key] = (ext_fw, ext_bw)
                placed_chords.append((nid_fly, nid_tr, [p_fly, p_trunk]))

            ext_fw, ext_bw = leg_trunk_edges[key]
            return leg_trunk_nodes[key], [ext_fw], [ext_bw], off, lg.num_tracks

        def preview_trunk_point(leg_name: str, side: str) -> Tuple[str, Point2D]:
            lg = leg_map[leg_name]
            offs = _portal_offsets(lg.num_tracks, TRACK_PROFILES[lg.profile])
            off = 0.0 if lg.num_tracks == 1 else (offs[0] if side == "R" else offs[1]) if lg.num_tracks == 2 else (-2.35 if side == "R" else +2.35)
            nid_fly = leg_stem_in_nodes[(leg_name, off)]
            if not junc.grade_separated:
                return nid_fly, (self.nodes[nid_fly]["x"], self.nodes[nid_fly]["y"])
            nid_tr = leg_trunk_nodes.get((leg_name, off), f"{junc.id}_{leg_name}_T_{off:+.2f}".replace(".", "_"))
            u_out = leg_out_vecs[leg_name]
            return nid_tr, (self.nodes[nid_fly]["x"] - u_out[0] * trunk_stagger_m, self.nodes[nid_fly]["y"] - u_out[1] * trunk_stagger_m)

        # Register virtual throat extensions for all legs upfront so later flyovers never cross an unbuilt throat
        if junc.grade_separated:
            for lg in junc.legs:
                for side in (("R",) if lg.num_tracks == 1 else ("R", "L")):
                    nid_f, _, _, _, _ = get_leg_side(lg.leg_name, side, tier="fly", materialize=False)
                    nid_t, pt_t = preview_trunk_point(lg.leg_name, side)
                    p_f = (self.nodes[nid_f]["x"], self.nodes[nid_f]["y"], self.nodes[nid_f]["z"])
                    placed_chords.append((nid_f, nid_t, [p_f, (round(pt_t[0], 3), round(pt_t[1], 3), round(junc.z, 3))]))

        # Order connected_pairs so highest-capacity, fastest, straightest trunk goes first (stays at_grade!)
        def pair_priority(ab: Tuple[str, str]) -> Tuple[int, float, float]:
            pa, pb = leg_map[ab[0]], leg_map[ab[1]]
            ua, ub = leg_out_vecs[ab[0]], leg_out_vecs[ab[1]]
            straight_dot = ua[0] * ub[0] + ua[1] * ub[1]  # -1.0 = 180 deg straightest!
            min_tr = min(pa.num_tracks, pb.num_tracks)
            min_spd = min(TRACK_PROFILES[pa.profile].max_speed_mps, TRACK_PROFILES[pb.profile].max_speed_mps)
            return (-min_tr, -min_spd, straight_dot)

        ordered_pairs = sorted(junc.connected_pairs, key=pair_priority)

        def has_3d_conflict(src_id: str, dst_id: str, cand: List[Point3D], min_dz: float = 6.0) -> bool:
            xs1 = [p[0] for p in cand]
            ys1 = [p[1] for p in cand]
            x1a, x1b = min(xs1), max(xs1)
            y1a, y1b = min(ys1), max(ys1)
            end_pts_1 = {(round(cand[0][0], 3), round(cand[0][1], 3)), (round(cand[-1][0], 3), round(cand[-1][1], 3))}
            for prev_src, prev_dst, prev_pts in placed_chords:
                xs2 = [p[0] for p in prev_pts]
                ys2 = [p[1] for p in prev_pts]
                if max(xs2) < x1a - 0.5 or min(xs2) > x1b + 0.5 or max(ys2) < y1a - 0.5 or min(ys2) > y1b + 0.5:
                    continue
                shared_pts: List[Point2D] = []
                if src_id in (prev_src, prev_dst) or dst_id in (prev_src, prev_dst):
                    end_pts_2 = {
                        (round(prev_pts[0][0], 3), round(prev_pts[0][1], 3)),
                        (round(prev_pts[-1][0], 3), round(prev_pts[-1][1], 3)),
                    }
                    shared_pts = list(end_pts_1 & end_pts_2)
                    if not shared_pts:
                        if src_id in (prev_src, prev_dst) and src_id in self.nodes:
                            shared_pts.append((self.nodes[src_id]["x"], self.nodes[src_id]["y"]))
                        if dst_id in (prev_src, prev_dst) and dst_id in self.nodes:
                            shared_pts.append((self.nodes[dst_id]["x"], self.nodes[dst_id]["y"]))
                dz = shared_edge_interior_min_dz(cand, prev_pts, shared_pts)
                if dz is not None and dz < min_dz:
                    return True
            return False

        def _arc_lead(p0: Point2D, v0: Vec2D, length_m: float, turn_deg: float, samples: int = 8) -> Tuple[List[Point2D], Vec2D]:
            alpha = math.radians(turn_deg)
            if abs(alpha) < 1e-6 or length_m < 1e-3:
                p_end = (p0[0] + v0[0] * length_m, p0[1] + v0[1] * length_m)
                pts = [(p0[0] + v0[0] * length_m * (k / float(samples)), p0[1] + v0[1] * length_m * (k / float(samples))) for k in range(samples + 1)]
                return pts, v0
            r_abs = length_m / abs(alpha)
            sign = 1.0 if alpha > 0 else -1.0
            cx = p0[0] + (-sign * v0[1]) * r_abs
            cy = p0[1] + (sign * v0[0]) * r_abs
            ang0 = math.atan2(p0[1] - cy, p0[0] - cx)
            pts = [
                (
                    cx + r_abs * math.cos(ang0 + sign * abs(alpha) * (k / float(samples))),
                    cy + r_abs * math.sin(ang0 + sign * abs(alpha) * (k / float(samples))),
                )
                for k in range(samples + 1)
            ]
            ca, sa = math.cos(alpha), math.sin(alpha)
            v_end = normalize_vec(v0[0] * ca - v0[1] * sa, v0[0] * sa + v0[1] * ca)
            return pts, v_end

        def make_chord_3d(
            pt_src: Point2D, v_src_in: Vec2D, pt_dst: Point2D, v_dst_out: Vec2D,
            base_z: float, h_peak: float, ramp_m: float, straight_lead_m: float = 300.0,
            src_flare_deg: float = 0.0, dst_flare_deg: float = 0.0,
        ) -> Optional[List[Point3D]]:
            """Builds an at-grade or flyover/dive-under chord with diverging turnout lead and <=2.45% ramp."""
            if abs(h_peak) < 0.01:
                c2d = generate_tangent_spline(pt_src, v_src_in, pt_dst, v_dst_out, step_m=35.0)
                return [(round(x, 3), round(y, 3), round(base_z, 3)) for x, y in c2d]

            def ramp_ease(u: float) -> float:
                if u <= 0.1:
                    return (u * u) / 0.18
                if u >= 0.9:
                    v = 1.0 - u
                    return 1.0 - (v * v) / 0.18
                return (u - 0.05) / 0.9

            chord_d = math.hypot(pt_dst[0] - pt_src[0], pt_dst[1] - pt_src[1])
            flare_len = min(max(120.0, straight_lead_m * 0.45), chord_d * 0.22)
            start_pts, v_a = _arc_lead(pt_src, v_src_in, flare_len, src_flare_deg, samples=8)
            p_a = start_pts[-1]
            # Landing arc ending at pt_dst along v_dst_out traced backward from (pt_dst, -v_dst_out)
            rev_end_pts, rev_vb = _arc_lead(pt_dst, (-v_dst_out[0], -v_dst_out[1]), flare_len, -dst_flare_deg, samples=8)
            end_pts = list(reversed(rev_end_pts))
            p_b = end_pts[0]
            v_b = (-rev_vb[0], -rev_vb[1])
            mid_2d = generate_tangent_spline(p_a, v_a, p_b, v_b, step_m=30.0)

            raw_2d: List[Point2D] = list(start_pts[:-1]) + list(mid_2d) + list(end_pts[1:])
            full_2d: List[Point2D] = [raw_2d[0]]
            for p in raw_2d[1:-1]:
                if math.hypot(p[0] - full_2d[-1][0], p[1] - full_2d[-1][1]) >= 2.0:
                    full_2d.append(p)
            while len(full_2d) >= 2 and math.hypot(raw_2d[-1][0] - full_2d[-1][0], raw_2d[-1][1] - full_2d[-1][1]) < 2.0:
                full_2d.pop()
            full_2d.append(raw_2d[-1])

            cum = [0.0]
            for idx in range(len(full_2d) - 1):
                cum.append(cum[-1] + math.hypot(full_2d[idx + 1][0] - full_2d[idx][0], full_2d[idx + 1][1] - full_2d[idx][1]))
            tot = cum[-1]
            eff_ramp = min(ramp_m, tot * 0.45)
            if eff_ramp < 1.12 * abs(h_peak) / 0.0245:
                return None

            pts_3d: List[Point3D] = []
            for idx, (x, y) in enumerate(full_2d):
                s = cum[idx]
                if s < eff_ramp:
                    z = base_z + h_peak * ramp_ease(s / eff_ramp)
                elif s > tot - eff_ramp:
                    z = base_z + h_peak * ramp_ease((tot - s) / eff_ramp)
                else:
                    z = base_z + h_peak
                pts_3d.append((round(x, 3), round(y, 3), round(z, 3)))
            for idx in range(len(pts_3d) - 1):
                ds_r = math.hypot(pts_3d[idx + 1][0] - pts_3d[idx][0], pts_3d[idx + 1][1] - pts_3d[idx][1])
                if ds_r > 1e-6 and abs(pts_3d[idx + 1][2] - pts_3d[idx][2]) / ds_r * 100.0 > 2.50:
                    return None
            return pts_3d

        def select_chord_tier_and_geom(
            src_leg: str, src_side: str, dst_leg: str, dst_side: str,
            v_src_in: Vec2D, v_dst_out: Vec2D,
        ) -> Tuple[str, List[Point3D], float]:
            # First test at_grade on the staggered trunk switches
            tr_src, pt_tr_src = preview_trunk_point(src_leg, src_side)
            tr_dst, pt_tr_dst = preview_trunk_point(dst_leg, dst_side)
            flat = make_chord_3d(pt_tr_src, v_src_in, pt_tr_dst, v_dst_out, junc.z, 0.0, 0.0)
            assert flat is not None
            if not junc.grade_separated or not has_3d_conflict(tr_src, tr_dst, flat):
                return "trunk", flat, 0.0

            # Test grade-separated flyover / dive-under levels attached at outer fly switches
            fly_src, _, _, _, _ = get_leg_side(src_leg, src_side, tier="fly", materialize=False)
            fly_dst, _, _, _, _ = get_leg_side(dst_leg, dst_side, tier="fly", materialize=False)
            pt_f_src = (self.nodes[fly_src]["x"], self.nodes[fly_src]["y"])
            pt_f_dst = (self.nodes[fly_dst]["x"], self.nodes[fly_dst]["y"])

            dx_f, dy_f = pt_f_dst[0] - pt_f_src[0], pt_f_dst[1] - pt_f_src[1]
            side_src = 1.0 if (v_src_in[0] * dy_f - v_src_in[1] * dx_f) >= 0.0 else -1.0
            side_dst = 1.0 if (v_dst_out[0] * dy_f - v_dst_out[1] * dx_f) >= 0.0 else -1.0
            flare_candidates = [
                (2.5 * side_src, -2.5 * side_dst),
                (-2.5 * side_src, 2.5 * side_dst),
                (5.0 * side_src, -5.0 * side_dst),
                (-5.0 * side_src, 5.0 * side_dst),
                (5.0 * side_src, 2.5 * side_dst),
                (-5.0 * side_src, -2.5 * side_dst),
                (8.5 * side_src, -8.5 * side_dst),
                (-8.5 * side_src, 8.5 * side_dst),
            ]

            levels: List[Tuple[float, float, float]] = [
                (+6.3, 295.0, trunk_stagger_m),
                (-6.3, 295.0, trunk_stagger_m),
                (+12.7, 595.0, trunk_stagger_m),
                (-12.7, 595.0, trunk_stagger_m),
                (+12.7, 595.0, 480.0),
                (-12.7, 595.0, 480.0),
                (+12.7, 595.0, 595.0),
                (-12.7, 595.0, 595.0),
                (+19.1, 895.0, trunk_stagger_m),
                (-19.1, 895.0, trunk_stagger_m),
                (+19.1, 895.0, 480.0),
                (-19.1, 895.0, 480.0),
                (+19.1, 895.0, 595.0),
                (-19.1, 895.0, 595.0),
            ]
            for h_pk, r_len, s_lead in levels:
                for src_deg, dst_deg in flare_candidates:
                    cand = make_chord_3d(
                        pt_f_src, v_src_in, pt_f_dst, v_dst_out, junc.z, h_pk, r_len,
                        straight_lead_m=s_lead, src_flare_deg=src_deg, dst_flare_deg=dst_deg,
                    )
                    if cand is None:
                        continue
                    if not has_3d_conflict(fly_src, fly_dst, cand):
                        return "fly", cand, h_pk
            raise ValueError(
                f"Junction {junc.id} chord ({src_leg} -> {dst_leg}) failed 3D separation across all candidate levels"
            )

        # Connect each pair (legA, legB) with 2 directional tracks (or 1 if both single-track)
        for legA, legB in ordered_pairs:
            pA = leg_map[legA]
            pB = leg_map[legB]
            profA = TRACK_PROFILES[pA.profile]
            profB = TRACK_PROFILES[pB.profile]
            chord_prof = profA if profA.max_speed_mps <= profB.max_speed_mps else profB
            elec = "none" if ("none" in (profA.electrification, profB.electrification)) else chord_prof.electrification

            if pA.num_tracks == 1 and pB.num_tracks == 1:
                vA_in = (-leg_out_vecs[legA][0], -leg_out_vecs[legA][1])
                vB_out = leg_out_vecs[legB]
                tier, c3d, h_pk = select_chord_tier_and_geom(legA, "R", legB, "R", vA_in, vB_out)
                nidA, inA, outA, _, _ = get_leg_side(legA, "R", tier=tier, materialize=True)
                nidB, inB, outB, _, _ = get_leg_side(legB, "R", tier=tier, materialize=True)
                placed_chords.append((nidA, nidB, c3d))
                is_sep = abs(h_pk) > 1.0
                s_ov = "bridge" if h_pk > 1.0 else ("tunnel" if h_pk < -1.0 else "at_grade")
                efw, ebw = self._add_edge_pair(
                    f"{junc.id}_ch_{legA}_{legB}", nidA, nidB, c3d, chord_prof,
                    "flyover_chord" if is_sep else "turnout_lead",
                    junc.region_id, "bidi", override_elec=elec, structure_override=s_ov,
                    junction_id=junc.id,
                )
                for ie in inA:
                    self._add_transition(nidA, ie, efw, "switch_diverging", efw_spd := self.edges[efw]["max_speed_mps"], f"{junc.id}_{legA}")
                for oe in outA:
                    self._add_transition(nidA, ebw, oe, "switch_merge", efw_spd, f"{junc.id}_{legA}")
                for oe in outB:
                    self._add_transition(nidB, efw, oe, "switch_merge", efw_spd, f"{junc.id}_{legB}")
                for ie in inB:
                    self._add_transition(nidB, ie, ebw, "switch_diverging", efw_spd, f"{junc.id}_{legB}")
            else:
                for src_leg, dst_leg, tag in ((legA, legB, "AB"), (legB, legA, "BA")):
                    v_src_in = (-leg_out_vecs[src_leg][0], -leg_out_vecs[src_leg][1])
                    v_dst_out = leg_out_vecs[dst_leg]
                    tier, c3d, h_pk = select_chord_tier_and_geom(src_leg, "L", dst_leg, "R", v_src_in, v_dst_out)
                    nid_src, in_src, out_src, _, _ = get_leg_side(src_leg, "L", tier=tier, materialize=True)
                    nid_dst, in_dst, out_dst, _, _ = get_leg_side(dst_leg, "R", tier=tier, materialize=True)
                    placed_chords.append((nid_src, nid_dst, c3d))
                    is_sep = abs(h_pk) > 1.0
                    s_ov = "bridge" if h_pk > 1.0 else ("tunnel" if h_pk < -1.0 else "at_grade")
                    efw, ebw = self._add_edge_pair(
                        f"{junc.id}_ch_{src_leg}_to_{dst_leg}_{tag}", nid_src, nid_dst, c3d,
                        chord_prof, "flyover_chord" if is_sep else "turnout_lead",
                        junc.region_id, "fw", override_elec=elec,
                        structure_override=s_ov,
                        junction_id=junc.id,
                    )
                    spd = self.edges[efw]["max_speed_mps"]
                    for ie in in_src:
                        self._add_transition(nid_src, ie, efw, "switch_diverging", spd, f"{junc.id}_{src_leg}")
                    for oe in out_src:
                        self._add_transition(nid_src, ebw, oe, "switch_merge", spd, f"{junc.id}_{src_leg}")
                    for oe in out_dst:
                        self._add_transition(nid_dst, efw, oe, "switch_merge", spd, f"{junc.id}_{dst_leg}")
                    for ie in in_dst:
                        self._add_transition(nid_dst, ie, ebw, "switch_diverging", spd, f"{junc.id}_{dst_leg}")

        for nid in sorted(
            node_id
            for node_id, node in self.nodes.items()
            if node.get("junction_id") == junc.id and node.get("type") == "switch"
        ):
            trs = [tr for tr in self._transitions_by_node[nid] if "reversal" not in tr["type"]]
            out_by_from: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            in_by_to: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for tr in trs:
                out_by_from[tr["from_edge"]].append(tr)
                in_by_to[tr["to_edge"]].append(tr)

            if not any(len(v) > 1 for v in out_by_from.values()) and not any(len(v) > 1 for v in in_by_to.values()):
                continue

            cands = [f for f, v in out_by_from.items() if len(v) >= 2]
            if not cands:
                raise ValueError(
                    f"Junction {junc.id} switch node {nid} has merge-only branching without a facing-point stem"
                )

            cands_ranked = sorted(
                cands,
                key=lambda f: (
                    -len(out_by_from[f]),
                    0 if ("_ext_" in f or "_fcont_" in f or "_st2_" in f) else 1,
                    -self.edges[f]["max_speed_mps"],
                    f,
                ),
            )
            stem_edge = cands_ranked[0]
            stem_targets = {tr["to_edge"] for tr in out_by_from[stem_edge]}
            stem_edges = [
                f2 for f2 in cands_ranked
                if {tr["to_edge"] for tr in out_by_from[f2]} == stem_targets
            ]

            outs_ranked = sorted(
                out_by_from[stem_edge],
                key=lambda tr: (
                    0 if ("_ext_" in tr["to_edge"] or self.edges[tr["to_edge"]]["role"] == "approach" or tr["type"] == "through") else 1,
                    -self.edges[tr["to_edge"]]["max_speed_mps"],
                    tr["turn_angle_deg"],
                    tr["to_edge"],
                ),
            )
            normal_edge = outs_ranked[0]["to_edge"]
            diverging_edges = [tr["to_edge"] for tr in outs_ranked[1:]]
            diverging_edge = diverging_edges[0]

            if "_s2f_" in normal_edge or "_s2f_" in diverging_edge:
                turnout_type = "mainline_crossover"
            elif (
                max(self.edges[stem_edge]["max_speed_mps"], self.edges[normal_edge]["max_speed_mps"]) >= 80.0
                and self.edges[diverging_edge]["max_speed_mps"] >= 36.0
            ):
                turnout_type = "hs_crossover"
            elif (
                self.edges[diverging_edge]["max_speed_mps"] >= 22.0
                or max(self.edges[stem_edge]["max_speed_mps"], self.edges[normal_edge]["max_speed_mps"]) >= 40.0
            ):
                turnout_type = "mainline_crossover"
            else:
                turnout_type = "passing_loop"

            self._register_switch(
                f"{nid}_sw",
                nid,
                junc.region_id,
                stem_edge,
                normal_edge,
                diverging_edge,
                turnout_type,
                junction_id=junc.id,
                diverging_edges=diverging_edges if len(diverging_edges) > 1 else None,
                stem_edges=stem_edges if len(stem_edges) > 1 else None,
            )

        self.junctions_out[junc.id] = {
            "id": junc.id,
            "name": junc.name,
            "region_id": junc.region_id,
            "x": junc.x,
            "y": junc.y,
            "z": junc.z,
            "grade_separated": junc.grade_separated,
            "legs": [
                {
                    "leg_name": lg.leg_name,
                    "num_tracks": lg.num_tracks,
                    "profile": lg.profile,
                    "portal_nodes": self.portals[f"{junc.id}:{lg.leg_name}"].track_nodes,
                }
                for lg in junc.legs
            ],
        }

    # =========================================================================
    # CORRIDOR & INTERMEDIATE STATION & CROSSOVER & PASSING LOOP BUILDER
    # =========================================================================

    def build_corridor(self, corr: CorridorSpec) -> None:
        if corr.num_tracks not in (1, 2, 4):
            raise ValueError(f"Corridor {corr.id} has unsupported num_tracks={corr.num_tracks}")
        pA = self.portals[corr.from_node]
        pB = self.portals[corr.to_node]
        if pA.num_tracks != corr.num_tracks or pB.num_tracks != corr.num_tracks:
            raise ValueError(
                f"Track count mismatch on corridor {corr.id}: "
                f"{corr.from_node} ({pA.num_tracks}) -> {corr.to_node} ({pB.num_tracks}) "
                f"vs corr.num_tracks={corr.num_tracks}"
            )
        prof = TRACK_PROFILES[corr.profile]

        # 1. Generate smooth centerline from pA.center_xyz (out_vec) to pB.center_xyz (-pB.out_vec)
        v0 = pA.out_vec
        v1 = (-pB.out_vec[0], -pB.out_vec[1])
        c2d = generate_tangent_spline(
            (pA.center_xyz[0], pA.center_xyz[1]), v0,
            (pB.center_xyz[0], pB.center_xyz[1]), v1,
            waypoints=corr.waypoints if corr.waypoints else None,
            step_m=45.0,
        )
        c3d, _ = solve_vertical_profile(
            c2d, pA.center_xyz[2], pB.center_xyz[2],
            self.terrain, prof.max_grade_pct,
            flat_apron_m=90.0, prefer_tunnel=corr.prefer_tunnel,
            elevated_offset_m=corr.elevated_viaduct_offset_m,
            corridor_id=corr.id, span_id=f"{corr.id}_macro",
        )
        dists = compute_polyline_lengths(c3d)
        total_len = dists[-1]

        # 2. Instantiate Intermediate Stations directly along the exact centerline tangent!
        # Chain of portals to wire sequentially: [pA, stop1_back, stop1_front, ..., pB]
        span_chain: List[Tuple[PortalAnchor, PortalAnchor]] = []
        stop_d_bounds: List[Tuple[float, float]] = []

        # First determine each stop's exact footprint along the corridor and validate clearances
        prev_portal = pA
        prev_s = 0.0
        prev_label = corr.from_node
        for st_spec in sorted(corr.stops, key=lambda st: st.frac):
            s_mid = st_spec.frac * total_len
            pos_mid, tan_mid = sample_along_polyline(c3d, dists, s_mid)
            angle_deg = math.degrees(math.atan2(tan_mid[1], tan_mid[0]))
            # Flat valley/ground grade at station
            st_z = round(pos_mid[2], 2)
            st_obj = StationSpec(
                id=st_spec.id,
                name=st_spec.name,
                tier=st_spec.tier,
                region_id=corr.region_id,
                x=round(pos_mid[0], 3),
                y=round(pos_mid[1], 3),
                z=st_z,
                angle_deg=round(angle_deg, 2),
                platforms=st_spec.platforms,
                yards=st_spec.yards,
                thru_tracks=st_spec.thru_tracks if corr.num_tracks >= 2 else 0,
                thru_profile=corr.profile,
                platform_length_m=st_spec.platform_length_m,
                is_terminal=False,
                num_pockets=st_spec.num_pockets,
                electrification=prof.electrification,
                corridor_id=corr.id,
            )
            self.build_station(st_obj, corr.num_tracks, corr.num_tracks, corr.profile, corr.profile)
            st_back = self.portals[f"{st_obj.id}:back"]
            st_front = self.portals[f"{st_obj.id}:front"]

            # Validate actual stop footprints against preceding portal and corridor end before building spans
            d_back = math.hypot(st_back.center_xyz[0] - pos_mid[0], st_back.center_xyz[1] - pos_mid[1])
            d_front = math.hypot(st_front.center_xyz[0] - pos_mid[0], st_front.center_xyz[1] - pos_mid[1])
            stop_back_s = s_mid - d_back
            stop_front_s = s_mid + d_front
            if stop_back_s <= prev_s + 1.0:
                raise ValueError(
                    f"Stop footprint overlap on corridor {corr.id}: "
                    f"{prev_label} end (s={prev_s:.1f}m) overlaps {st_spec.id} back (s={stop_back_s:.1f}m)"
                )
            if stop_front_s >= total_len - 1.0:
                raise ValueError(
                    f"Stop footprint overlap on corridor {corr.id}: "
                    f"{st_spec.id} front (s={stop_front_s:.1f}m) overlaps corridor end {corr.to_node} (s={total_len:.1f}m)"
                )
            span_chain.append((prev_portal, st_back))
            stop_d_bounds.append((prev_s, stop_back_s))
            prev_portal = st_front
            prev_s = stop_front_s
            prev_label = st_spec.id

        span_chain.append((prev_portal, pB))
        stop_d_bounds.append((prev_s, total_len))

        # 3. Precompute all running spans so corridor-level passing loops are allocated once across spans
        span_specs = []
        for sp_idx, ((port_u, port_v), (s0, s1)) in enumerate(zip(span_chain, stop_d_bounds)):
            span_id = f"{corr.id}_s{sp_idx+1}" if len(span_chain) > 1 else corr.id
            # Re-solve smooth span polyline directly between port_u and port_v so elevation & tangents match 100%
            mid_waypoints = []
            if s1 - s0 > 600.0:
                # Sample 2-3 interior points from c3d strictly inside [s0+15%, s1-15%] to preserve macro curve!
                for wf in (0.28, 0.50, 0.72):
                    sw = s0 + wf * (s1 - s0)
                    mp, _ = sample_along_polyline(c3d, dists, sw)
                    mid_waypoints.append((mp[0], mp[1]))
            sp_2d = generate_tangent_spline(
                (port_u.center_xyz[0], port_u.center_xyz[1]), port_u.out_vec,
                (port_v.center_xyz[0], port_v.center_xyz[1]), (-port_v.out_vec[0], -port_v.out_vec[1]),
                waypoints=mid_waypoints if mid_waypoints else None,
                step_m=45.0,
            )
            sp_3d, _ = solve_vertical_profile(
                sp_2d, port_u.center_xyz[2], port_v.center_xyz[2],
                self.terrain, prof.max_grade_pct,
                flat_apron_m=60.0, prefer_tunnel=corr.prefer_tunnel,
                elevated_offset_m=corr.elevated_viaduct_offset_m,
                corridor_id=corr.id, span_id=span_id,
            )
            sp_dists = compute_polyline_lengths(sp_3d)
            sp_len = sp_dists[-1]
            nL_start = left_normal(port_u.out_vec)
            nL_end = left_normal((-port_v.out_vec[0], -port_v.out_vec[1]))
            span_specs.append((span_id, port_u, port_v, sp_3d, sp_dists, sp_len, nL_start, nL_end))

        loop_alloc = [0] * len(span_specs)
        if corr.num_tracks == 1 and corr.passing_loops > 0:
            L_turn = TURNOUT_SPECS["passing_loop"].length_m
            min_loop_span = 250.0 + 2.0 * L_turn + 100.0 + 250.0
            eligible = [i for i, spec in enumerate(span_specs) if spec[5] >= 2400.0]
            for _ in range(corr.passing_loops):
                best_idx = max(
                    (
                        i for i in eligible
                        if span_specs[i][5] >= (loop_alloc[i] + 1) * (2.0 * L_turn + 100.0) + (loop_alloc[i] + 2) * 250.0
                        and span_specs[i][5] >= min_loop_span
                    ),
                    key=lambda i: (span_specs[i][5] / (loop_alloc[i] + 1), -i),
                    default=None,
                )
                if best_idx is None:
                    raise ValueError(
                        f"Corridor {corr.id} cannot fit {corr.passing_loops} passing loops across its spans"
                    )
                loop_alloc[best_idx] += 1

        corr_edge_ids: List[str] = []
        for idx_sp, (span_id, port_u, port_v, sp_3d, sp_dists, sp_len, nL_start, nL_end) in enumerate(span_specs):
            # Build track configuration by corr.num_tracks
            if corr.num_tracks == 1:
                edges_made = self._build_single_track_span(
                    span_id, corr, port_u, port_v, sp_3d, sp_dists, sp_len, prof,
                    num_passing_loops=loop_alloc[idx_sp],
                )
            elif corr.num_tracks == 2:
                edges_made = self._build_double_track_span(
                    span_id, corr, port_u, port_v, sp_3d, sp_dists, sp_len, nL_start, nL_end, prof
                )
            else:
                edges_made = self._build_quad_track_span(
                    span_id, corr, port_u, port_v, sp_3d, sp_dists, sp_len, nL_start, nL_end, prof
                )
            corr_edge_ids.extend(edges_made)

        self.corridors_out.append({
            "id": corr.id,
            "name": corr.name,
            "region_id": corr.region_id,
            "from_node": corr.from_node,
            "to_node": corr.to_node,
            "profile": corr.profile,
            "num_tracks": corr.num_tracks,
            "bidirectional": corr.bidirectional,
            "line_group": corr.line_group,
            "stops": [s.id for s in corr.stops],
            "length_m": round(total_len, 1),
            "edge_ids": corr_edge_ids,
        })

    def _wire_span_portals(
        self,
        port_u: PortalAnchor,
        port_v: PortalAnchor,
        off_u: float,
        off_v: float,
        first_pair: Tuple[str, str],
        last_pair: Tuple[str, str],
        wire_fw: bool = True,
        wire_bw: bool = True,
    ) -> None:
        nu = port_u.track_nodes[off_u]
        nv = port_v.track_nodes[off_v]
        # Inside station/junction at nu: edges ending at nu connect -> first_pair[0]; first_pair[1] connects -> edges starting at nu
        excluded = {first_pair[0], first_pair[1], last_pair[0], last_pair[1]}
        if wire_fw:
            for eid in self._edges_to_node.get(nu, ()):
                if eid not in excluded and self.edges[eid].get("routable", True):
                    self._add_transition(nu, eid, first_pair[0], "through")
            for eid in self._edges_from_node.get(nv, ()):
                if eid not in excluded and self.edges[eid].get("routable", True):
                    self._add_transition(nv, last_pair[0], eid, "through")
        if wire_bw:
            for eid in self._edges_from_node.get(nu, ()):
                if eid not in excluded and self.edges[eid].get("routable", True):
                    self._add_transition(nu, first_pair[1], eid, "through")
            for eid in self._edges_to_node.get(nv, ()):
                if eid not in excluded and self.edges[eid].get("routable", True):
                    self._add_transition(nv, eid, last_pair[1], "through")

    def _build_single_track_span(
        self,
        span_id: str,
        corr: CorridorSpec,
        port_u: PortalAnchor,
        port_v: PortalAnchor,
        sp_3d: List[Point3D],
        sp_dists: List[float],
        sp_len: float,
        prof: TrackProfile,
        num_passing_loops: Optional[int] = None,
    ) -> List[str]:
        nu = port_u.track_nodes[0.0]
        nv = port_v.track_nodes[0.0]
        created: List[str] = []
        bidi = corr.bidirectional
        nom = "bidi" if bidi else "fw"
        k = corr.passing_loops if num_passing_loops is None else num_passing_loops

        if k <= 0 or sp_len < 2400.0:
            pairs = self._emit_block_sliced_track(
                f"{span_id}_T1", nu, nv, sp_3d, prof, "mainline", corr.region_id,
                nominal_dir=nom, corridor_id=corr.id,
                fw_routable=True, bw_routable=bidi, wire_fw=True, wire_bw=bidi,
            )
            self._wire_span_portals(port_u, port_v, 0.0, 0.0, pairs[0], pairs[-1], wire_fw=True, wire_bw=bidi)
            for fw, bw in pairs:
                created.extend([fw, bw])
            return created

        # Build k evenly spaced double-ended passing loops (up to 1,000m clear siding length)
        L_turn = TURNOUT_SPECS["passing_loop"].length_m
        L_clear_budget = (sp_len - (k + 1) * 250.0) / k - 2.0 * L_turn
        if L_clear_budget < 100.0:
            raise ValueError(f"Single-track span {span_id} (len={sp_len:.1f}m) cannot fit {k} passing loops")
        L_clear = min(1000.0, sp_len * 0.25, L_clear_budget)
        loop_len = 2.0 * L_turn + L_clear
        sid_prof = TRACK_PROFILES["siding"]
        cur_node = nu
        cur_s = 0.0
        first_pair = None
        last_pair = None
        pending_merge: Optional[Tuple[str, str, str, Tuple[str, str], str]] = None

        def _poly_max_grade_pct(pts: List[Point3D]) -> float:
            mx = 0.0
            for gi in range(len(pts) - 1):
                q0, q1 = pts[gi], pts[gi + 1]
                ds = math.hypot(round(q1[0], 3) - round(q0[0], 3), round(q1[1], 3) - round(q0[1], 3))
                if ds > 1e-6:
                    sg = abs(round(q1[2], 3) - round(q0[2], 3)) / ds * 100.0
                    if sg > mx:
                        mx = sg
            return mx

        def _linearize_loop_z(
            p_swA: Point3D, p_swB: Point3D, p_sidA_off: Point3D, p_sidB_off: Point3D,
            lead_in: List[Point3D], sid_mid: List[Point3D], lead_out: List[Point3D],
        ) -> Tuple[Point3D, Point3D, List[Point3D], List[Point3D], List[Point3D]]:
            z0 = round(p_swA[2], 3)
            z1 = round(p_swB[2], 3)
            d_lin = compute_polyline_lengths([p_swA] + lead_in[1:])
            d_mid = compute_polyline_lengths([p_sidA_off] + sid_mid[1:])
            d_lout = compute_polyline_lengths([p_sidB_off] + lead_out[1:])
            tot = d_lin[-1] + d_mid[-1] + d_lout[-1]
            if tot <= 1e-6:
                return p_sidA_off, p_sidB_off, lead_in, sid_mid, lead_out
            def _z_at(s_val: float) -> float:
                return round(z0 + (z1 - z0) * (s_val / tot), 3)
            new_lin = [p_swA] + [(p[0], p[1], _z_at(d_lin[i])) for i, p in enumerate(lead_in[1:], start=1)]
            zA_off = _z_at(d_lin[-1])
            new_sidA_off = (p_sidA_off[0], p_sidA_off[1], zA_off)
            new_lin[-1] = new_sidA_off
            new_mid = [new_sidA_off] + [(p[0], p[1], _z_at(d_lin[-1] + d_mid[i])) for i, p in enumerate(sid_mid[1:], start=1)]
            zB_off = _z_at(d_lin[-1] + d_mid[-1])
            new_sidB_off = (p_sidB_off[0], p_sidB_off[1], zB_off)
            new_mid[-1] = new_sidB_off
            new_lout = [new_sidB_off] + [(p[0], p[1], _z_at(d_lin[-1] + d_mid[-1] + d_lout[i])) for i, p in enumerate(lead_out[1:], start=1)]
            new_lout[-1] = p_swB
            return new_sidA_off, new_sidB_off, new_lin, new_mid, new_lout

        def _build_loop_geom(s_swA_val: float) -> Tuple[float, float, float, float, Point3D, Point3D, Point3D, Point3D, List[Point3D], List[Point3D], List[Point3D], float]:
            s_sidA = s_swA_val + L_turn
            s_sidB = s_sidA + L_clear
            s_swB = s_sidB + L_turn
            p_swA, t_swA = sample_along_polyline(sp_3d, sp_dists, s_swA_val)
            p_swB, t_swB = sample_along_polyline(sp_3d, sp_dists, s_swB)
            p_sidA, tanA = sample_along_polyline(sp_3d, sp_dists, s_sidA)
            p_sidB, tanB = sample_along_polyline(sp_3d, sp_dists, s_sidB)
            n_swA_l = left_normal(t_swA)
            n_swB_l = left_normal(t_swB)
            nA = left_normal(tanA)
            nB = left_normal(tanB)
            p_sidA_off = (round(p_sidA[0] - nA[0] * 4.8, 3), round(p_sidA[1] - nA[1] * 4.8, 3), round(p_sidA[2], 3))
            p_sidB_off = (round(p_sidB[0] - nB[0] * 4.8, 3), round(p_sidB[1] - nB[1] * 4.8, 3), round(p_sidB[2], 3))
            lin = generate_quintic_turnout_offset(sp_3d, sp_dists, s_swA_val, s_sidA, 0.0, -4.8, start_normal=n_swA_l, end_normal=nA)
            smid = offset_polyline(slice_polyline(sp_3d, sp_dists, s_sidA, s_sidB), -4.8, start_normal=nA, end_normal=nB)
            lout = generate_quintic_turnout_offset(sp_3d, sp_dists, s_sidB, s_swB, -4.8, 0.0, start_normal=nB, end_normal=n_swB_l)
            lin_s = [(round(p_swA[0], 3), round(p_swA[1], 3), round(p_swA[2], 3))] + lin[1:-1] + [p_sidA_off]
            smid_s = [p_sidA_off] + smid[1:-1] + [p_sidB_off]
            lout_s = [p_sidB_off] + lout[1:-1] + [(round(p_swB[0], 3), round(p_swB[1], 3), round(p_swB[2], 3))]
            mx_g = max(_poly_max_grade_pct(lin_s), _poly_max_grade_pct(smid_s), _poly_max_grade_pct(lout_s))
            return s_swA_val, s_sidA, s_sidB, s_swB, p_swA, p_swB, p_sidA_off, p_sidB_off, lin, smid, lout, mx_g

        for idx in range(k):
            s_center = (idx + 1) / (k + 1) * sp_len
            min_swA = cur_s + 250.0
            max_swA = sp_len - (k - idx) * (loop_len + 250.0)
            s_swA_pref = min(max_swA, max(min_swA, s_center - L_clear * 0.5 - L_turn))

            cand_offsets = [0.0]
            if max_swA > min_swA + 1.0:
                step_sw = max(25.0, (max_swA - min_swA) / 40.0)
                k_max = int(math.ceil((max_swA - min_swA) / step_sw)) + 1
                for m in range(1, k_max):
                    cand_offsets.extend([m * step_sw, -m * step_sw])
            seen_s: set[float] = set()
            chosen_geom = None
            best_chord_geom = None
            best_chord_grade = float("inf")
            for off_s in cand_offsets:
                s_cand = round(min(max_swA, max(min_swA, s_swA_pref + off_s)), 3)
                if s_cand in seen_s:
                    continue
                seen_s.add(s_cand)
                geom = _build_loop_geom(s_cand)
                if geom[-1] <= sid_prof.max_grade_pct + 1e-6:
                    chosen_geom = geom
                    break
                chord_g = abs(geom[5][2] - geom[4][2]) / max(1.0, loop_len) * 100.0
                if chord_g < best_chord_grade:
                    best_chord_grade = chord_g
                    best_chord_geom = geom

            if chosen_geom is None and best_chord_geom is not None and best_chord_grade <= sid_prof.max_grade_pct - 0.01:
                s_swA, s_sidA, s_sidB, s_swB, p_swA, p_swB, p_sidA_off, p_sidB_off, lead_in_pts, sid_mid_pts, lead_out_pts, _ = best_chord_geom
                p_sidA_off, p_sidB_off, lead_in_pts, sid_mid_pts, lead_out_pts = _linearize_loop_z(
                    (round(p_swA[0], 3), round(p_swA[1], 3), round(p_swA[2], 3)),
                    (round(p_swB[0], 3), round(p_swB[1], 3), round(p_swB[2], 3)),
                    p_sidA_off, p_sidB_off, lead_in_pts, sid_mid_pts, lead_out_pts,
                )
                lin_g = _poly_max_grade_pct(lead_in_pts)
                mid_g = _poly_max_grade_pct(sid_mid_pts)
                out_g = _poly_max_grade_pct(lead_out_pts)
                if max(lin_g, mid_g, out_g) <= sid_prof.max_grade_pct + 1e-6:
                    chosen_geom = (s_swA, s_sidA, s_sidB, s_swB, p_swA, p_swB, p_sidA_off, p_sidB_off, lead_in_pts, sid_mid_pts, lead_out_pts, max(lin_g, mid_g, out_g))

            if chosen_geom is None:
                raise ValueError(
                    f"Passing loop {span_id}_lp{idx} cannot satisfy siding max_grade_pct={sid_prof.max_grade_pct:.2f}% "
                    f"(min chord grade {best_chord_grade:.3f}% in [{min_swA:.1f}, {max_swA:.1f}]m)"
                )

            s_swA, s_sidA, s_sidB, s_swB, p_swA, p_swB, p_sidA_off, p_sidB_off, lead_in_pts, sid_mid_pts, lead_out_pts, _ = chosen_geom

            n_swA = self._add_node(f"{span_id}_lp{idx}_swA", p_swA, "switch", corr.region_id, corridor_id=corr.id)
            n_swB = self._add_node(f"{span_id}_lp{idx}_swB", p_swB, "switch", corr.region_id, corridor_id=corr.id)
            n_sidA = self._add_node(f"{span_id}_lp{idx}_sidA", p_sidA_off, "signal", corr.region_id, corridor_id=corr.id)
            n_sidB = self._add_node(f"{span_id}_lp{idx}_sidB", p_sidB_off, "signal", corr.region_id, corridor_id=corr.id)

            pre_pts = slice_polyline(sp_3d, sp_dists, cur_s, s_swA)
            pre_pairs = self._emit_block_sliced_track(
                f"{span_id}_pre{idx}", cur_node, n_swA, pre_pts, prof, "mainline",
                corr.region_id, nom, corridor_id=corr.id,
                fw_routable=True, bw_routable=bidi, wire_fw=True, wire_bw=bidi,
            )
            if first_pair is None:
                first_pair = pre_pairs[0]
            if pending_merge is not None:
                p_swB_prev, p_main_fw, p_main_bw, p_lout, p_cg = pending_merge
                self._add_transition(p_swB_prev, p_main_fw, pre_pairs[0][0], "switch_merge", conflict_group=p_cg)
                self._add_transition(p_swB_prev, p_lout[0], pre_pairs[0][0], "switch_merge", TURNOUT_SPECS["passing_loop"].diverging_speed_mps, p_cg)
                if bidi:
                    self._add_transition(p_swB_prev, pre_pairs[0][1], p_main_bw, "switch_normal", conflict_group=p_cg)
                    self._add_transition(p_swB_prev, pre_pairs[0][1], p_lout[1], "switch_diverging", TURNOUT_SPECS["passing_loop"].diverging_speed_mps, p_cg)
                self._register_switch(f"{p_swB_prev}_sw", p_swB_prev, corr.region_id, pre_pairs[0][1], p_main_bw, p_lout[1], "passing_loop", corridor_id=corr.id)

            # Main straight leg inside loop
            main_pts = slice_polyline(sp_3d, sp_dists, s_swA, s_swB)
            main_fw, main_bw = self._add_edge_pair(
                f"{span_id}_lp{idx}_main", n_swA, n_swB, main_pts, prof, "mainline",
                corr.region_id, nom, corridor_id=corr.id, fw_routable=True, bw_routable=bidi,
            )
            l_in = self._add_edge_pair(f"{span_id}_lp{idx}_lin", n_swA, n_sidA, lead_in_pts, sid_prof, "passing_loop", corr.region_id, nom, override_speed=TURNOUT_SPECS["passing_loop"].diverging_speed_mps, override_elec=prof.electrification, corridor_id=corr.id, fw_routable=True, bw_routable=bidi)
            s_mid = self._add_edge_pair(f"{span_id}_lp{idx}_sid", n_sidA, n_sidB, sid_mid_pts, sid_prof, "passing_loop", corr.region_id, nom, override_elec=prof.electrification, corridor_id=corr.id, fw_routable=True, bw_routable=bidi)
            l_out = self._add_edge_pair(f"{span_id}_lp{idx}_lout", n_sidB, n_swB, lead_out_pts, sid_prof, "passing_loop", corr.region_id, nom, override_speed=TURNOUT_SPECS["passing_loop"].diverging_speed_mps, override_elec=prof.electrification, corridor_id=corr.id, fw_routable=True, bw_routable=bidi)
            for eid in (l_in[0], l_in[1], s_mid[0], s_mid[1], l_out[0], l_out[1]):
                if self.edges[eid]["max_segment_grade_pct"] > sid_prof.max_grade_pct + 1e-6:
                    raise ValueError(
                        f"Emitted passing loop edge {eid} grade {self.edges[eid]['max_segment_grade_pct']:.3f}% exceeds {sid_prof.max_grade_pct:.2f}%"
                    )

            # Transitions, switches & signals
            cg_lp = f"{span_id}_lp{idx}"
            self._add_transition(n_swA, pre_pairs[-1][0], main_fw, "switch_normal", conflict_group=cg_lp)
            self._add_transition(n_swA, pre_pairs[-1][0], l_in[0], "switch_diverging", TURNOUT_SPECS["passing_loop"].diverging_speed_mps, cg_lp)
            if bidi:
                self._add_transition(n_swA, main_bw, pre_pairs[-1][1], "switch_merge", conflict_group=cg_lp)
                self._add_transition(n_swA, l_in[1], pre_pairs[-1][1], "switch_merge", TURNOUT_SPECS["passing_loop"].diverging_speed_mps, cg_lp)
            self._register_switch(f"{n_swA}_sw", n_swA, corr.region_id, pre_pairs[-1][0], main_fw, l_in[0], "passing_loop", corridor_id=corr.id)

            self._add_transition(n_sidA, l_in[0], s_mid[0], "through")
            self._add_transition(n_sidB, s_mid[0], l_out[0], "through")
            self._register_signal(f"{n_sidB}_exit", n_sidB, s_mid[0], l_out[0], corr.region_id, "platform_exit", prof.signal_system)
            if bidi:
                self._add_transition(n_sidA, s_mid[1], l_in[1], "through")
                self._add_transition(n_sidB, l_out[1], s_mid[1], "through")
                self._register_signal(f"{n_sidA}_exit", n_sidA, s_mid[1], l_in[1], corr.region_id, "platform_exit", prof.signal_system)

            for fw, bw in pre_pairs + [(main_fw, main_bw), l_in, s_mid, l_out]:
                created.extend([fw, bw])

            # Wire final tail or stash pending merge into next loop
            if idx == k - 1:
                post_pts = slice_polyline(sp_3d, sp_dists, s_swB, sp_len)
                post_pairs = self._emit_block_sliced_track(
                    f"{span_id}_post", n_swB, nv, post_pts, prof, "mainline",
                    corr.region_id, nom, corridor_id=corr.id,
                    fw_routable=True, bw_routable=bidi, wire_fw=True, wire_bw=bidi,
                )
                self._add_transition(n_swB, main_fw, post_pairs[0][0], "switch_merge", conflict_group=cg_lp)
                self._add_transition(n_swB, l_out[0], post_pairs[0][0], "switch_merge", TURNOUT_SPECS["passing_loop"].diverging_speed_mps, cg_lp)
                if bidi:
                    self._add_transition(n_swB, post_pairs[0][1], main_bw, "switch_normal", conflict_group=cg_lp)
                    self._add_transition(n_swB, post_pairs[0][1], l_out[1], "switch_diverging", TURNOUT_SPECS["passing_loop"].diverging_speed_mps, cg_lp)
                self._register_switch(f"{n_swB}_sw", n_swB, corr.region_id, post_pairs[0][1], main_bw, l_out[1], "passing_loop", corridor_id=corr.id)
                last_pair = post_pairs[-1]
                for fw, bw in post_pairs:
                    created.extend([fw, bw])
            else:
                pending_merge = (n_swB, main_fw, main_bw, l_out, cg_lp)
            cur_node = n_swB
            cur_s = s_swB

        if first_pair and last_pair:
            self._wire_span_portals(port_u, port_v, 0.0, 0.0, first_pair, last_pair, wire_fw=True, wire_bw=bidi)
        return created

    def _slice_offset(
        self,
        sp_3d: List[Point3D],
        sp_dists: List[float],
        s0: float,
        s1: float,
        off: float,
        nL_start: Optional[Vec2D] = None,
        nL_end: Optional[Vec2D] = None,
        start_off: Optional[float] = None,
        end_off: Optional[float] = None,
        total_len: Optional[float] = None,
    ) -> List[Point3D]:
        """Slices centerline [s0, s1] and offsets laterally using exact endpoint normals."""
        sub = slice_polyline(sp_3d, sp_dists, s0, s1)
        _, t0 = sample_along_polyline(sp_3d, sp_dists, s0)
        _, t1 = sample_along_polyline(sp_3d, sp_dists, s1)
        n0 = nL_start if (s0 <= 1e-3 and nL_start is not None) else left_normal(t0)
        n1 = nL_end if (s1 >= sp_dists[-1] - 1e-3 and nL_end is not None) else left_normal(t1)
        s_off = off if start_off is None else start_off
        e_off = off if end_off is None else end_off
        if abs(s_off - off) <= 1e-6 and abs(e_off - off) <= 1e-6:
            return offset_polyline(sub, off, start_normal=n0, end_normal=n1)

        L_full = sp_dists[-1] if total_len is None else total_len
        taper = min(200.0, L_full * 0.25)
        unit_pts = offset_polyline(sub, 1.0, start_normal=n0, end_normal=n1)
        sub_d = compute_polyline_lengths(sub)
        out: List[Point3D] = []
        last_i = len(sub) - 1
        for idx_p, (p, up) in enumerate(zip(sub, unit_pts)):
            sg = s0 + sub_d[idx_p]
            if sg < taper and abs(s_off - off) > 1e-6 and taper > 1e-6:
                u = sg / taper
                w = u * u * (3.0 - 2.0 * u)
                cur_off = s_off + (off - s_off) * w
            elif sg > L_full - taper and abs(e_off - off) > 1e-6 and taper > 1e-6:
                u = (L_full - sg) / taper
                w = u * u * (3.0 - 2.0 * u)
                cur_off = e_off + (off - e_off) * w
            else:
                cur_off = off
            if idx_p == 0:
                nx, ny = n0
            elif idx_p == last_i:
                nx, ny = n1
            else:
                nx, ny = up[0] - p[0], up[1] - p[1]
            out.append((round(p[0] + nx * cur_off, 3), round(p[1] + ny * cur_off, 3), round(p[2], 3)))
        return out

    def _point_offset(
        self,
        sp_3d: List[Point3D],
        sp_dists: List[float],
        s: float,
        off: float,
    ) -> Point3D:
        p, tan = sample_along_polyline(sp_3d, sp_dists, s)
        nL = left_normal(tan)
        return (round(p[0] + nL[0] * off, 3), round(p[1] + nL[1] * off, 3), round(p[2], 3))

    def _build_double_track_span(
        self,
        span_id: str,
        corr: CorridorSpec,
        port_u: PortalAnchor,
        port_v: PortalAnchor,
        sp_3d: List[Point3D],
        sp_dists: List[float],
        sp_len: float,
        nL_start: Vec2D,
        nL_end: Vec2D,
        prof: TrackProfile,
    ) -> List[str]:
        h = prof.track_spacing_m * 0.5
        bidi = corr.bidirectional
        # Ordered portal lookup handles differing 2-track spacings (e.g. regional 4.0m <-> freight 4.2m)
        u_keys = sorted(port_u.track_nodes.keys())
        v_keys = sorted(port_v.track_nodes.keys())
        if len(u_keys) != 2 or len(v_keys) != 2:
            raise ValueError(
                f"Double-track span {span_id} requires 2-track portals, got {len(u_keys)} and {len(v_keys)}"
            )
        u_R, u_L = u_keys[0], u_keys[1]
        v_L, v_R = v_keys[0], v_keys[1]  # port_v.out_vec opposes span tangent: +off at port_v == -off along nL_end
        off_R_u, off_L_u = u_R, u_L
        off_R_v, off_L_v = -v_R, -v_L

        r_kw = dict(fw_routable=True, bw_routable=bidi, wire_fw=True, wire_bw=bidi)
        l_kw = dict(fw_routable=bidi, bw_routable=True, wire_fw=bidi, wire_bw=True)

        created: List[str] = []
        n_xov = max(0, int(sp_len // max(3000.0, corr.crossover_spacing_m))) if (bidi and sp_len >= 3200.0) else 0

        if n_xov == 0:
            r_3d = self._slice_offset(
                sp_3d, sp_dists, 0.0, sp_len, -h, nL_start, nL_end,
                start_off=off_R_u, end_off=off_R_v, total_len=sp_len,
            )
            l_3d = self._slice_offset(
                sp_3d, sp_dists, 0.0, sp_len, +h, nL_start, nL_end,
                start_off=off_L_u, end_off=off_L_v, total_len=sp_len,
            )
            r_pairs = self._emit_block_sliced_track(
                f"{span_id}_TR", port_u.track_nodes[u_R], port_v.track_nodes[v_R],
                r_3d, prof, "mainline", corr.region_id, "fw", corridor_id=corr.id, **r_kw,
            )
            l_pairs = self._emit_block_sliced_track(
                f"{span_id}_TL", port_u.track_nodes[u_L], port_v.track_nodes[v_L],
                l_3d, prof, "mainline", corr.region_id, "bw", corridor_id=corr.id, **l_kw,
            )
            self._wire_span_portals(port_u, port_v, u_R, v_R, r_pairs[0], r_pairs[-1], wire_fw=True, wire_bw=bidi)
            self._wire_span_portals(port_u, port_v, u_L, v_L, l_pairs[0], l_pairs[-1], wire_fw=bidi, wire_bw=True)
            for fw, bw in r_pairs + l_pairs:
                created.extend([fw, bw])
            return created

        # Place n_xov paired universal crossovers along the span!
        x_spec = TURNOUT_SPECS["hs_crossover"] if prof.max_speed_mps >= 80.0 else TURNOUT_SPECS["mainline_crossover"]
        Lx = x_spec.length_m
        Lgap = 80.0
        W_xov = 2 * Lx + Lgap
        t_prof = TRACK_PROFILES["regional_fast"] if prof.max_speed_mps >= 44.0 else prof

        cur_R_node = port_u.track_nodes[u_R]
        cur_L_node = port_u.track_nodes[u_L]
        cur_R_s = 0.0
        cur_L_s = 0.0
        first_R = None
        first_L = None

        for xi in range(n_xov):
            s_mid = (xi + 1) / (n_xov + 1) * sp_len
            sA = s_mid - W_xov * 0.5
            sB = sA + Lx
            sC = sB + Lgap
            sD = sC + Lx

            p1A = self._point_offset(sp_3d, sp_dists, sA, -h)
            p2B = self._point_offset(sp_3d, sp_dists, sB, +h)
            p2C = self._point_offset(sp_3d, sp_dists, sC, +h)
            p1D = self._point_offset(sp_3d, sp_dists, sD, -h)
            nA = left_normal(sample_along_polyline(sp_3d, sp_dists, sA)[1])
            nB = left_normal(sample_along_polyline(sp_3d, sp_dists, sB)[1])
            nC = left_normal(sample_along_polyline(sp_3d, sp_dists, sC)[1])
            nD = left_normal(sample_along_polyline(sp_3d, sp_dists, sD)[1])

            n1A = self._add_node(f"{span_id}_x{xi}_1A", p1A, "switch", corr.region_id, corridor_id=corr.id)
            n2B = self._add_node(f"{span_id}_x{xi}_2B", p2B, "switch", corr.region_id, corridor_id=corr.id)
            n2C = self._add_node(f"{span_id}_x{xi}_2C", p2C, "switch", corr.region_id, corridor_id=corr.id)
            n1D = self._add_node(f"{span_id}_x{xi}_1D", p1D, "switch", corr.region_id, corridor_id=corr.id)

            r_pre_pts = self._slice_offset(
                sp_3d, sp_dists, cur_R_s, sA, -h, nL_start, nL_end,
                start_off=off_R_u if xi == 0 else -h, end_off=-h, total_len=sp_len,
            )
            l_pre_pts = self._slice_offset(
                sp_3d, sp_dists, cur_L_s, sB, +h, nL_start, nL_end,
                start_off=off_L_u if xi == 0 else +h, end_off=+h, total_len=sp_len,
            )
            r_pre = self._emit_block_sliced_track(f"{span_id}_x{xi}_Rpre", cur_R_node, n1A, r_pre_pts, prof, "mainline", corr.region_id, "fw", corridor_id=corr.id)
            l_pre = self._emit_block_sliced_track(f"{span_id}_x{xi}_Lpre", cur_L_node, n2B, l_pre_pts, prof, "mainline", corr.region_id, "bw", corridor_id=corr.id)
            if first_R is None:
                first_R = r_pre[0]
                first_L = l_pre[0]

            r_mid = self._add_edge_pair(f"{span_id}_x{xi}_Rmid", n1A, n1D, self._slice_offset(sp_3d, sp_dists, sA, sD, -h, nL_start, nL_end), prof, "mainline", corr.region_id, "fw", corridor_id=corr.id, is_crossover_bay=True)
            l_mid = self._add_edge_pair(f"{span_id}_x{xi}_Lmid", n2B, n2C, self._slice_offset(sp_3d, sp_dists, sB, sC, +h, nL_start, nL_end), prof, "mainline", corr.region_id, "bw", corridor_id=corr.id, is_crossover_bay=True)
            x1 = self._add_edge_pair(
                f"{span_id}_x{xi}_xov1", n1A, n2B,
                generate_quintic_turnout_offset(sp_3d, sp_dists, sA, sB, -h, +h, start_normal=nA, end_normal=nB),
                t_prof, "crossover", corr.region_id, "bidi",
                override_speed=x_spec.diverging_speed_mps, override_elec=prof.electrification, corridor_id=corr.id,
            )
            x2 = self._add_edge_pair(
                f"{span_id}_x{xi}_xov2", n2C, n1D,
                generate_quintic_turnout_offset(sp_3d, sp_dists, sC, sD, +h, -h, start_normal=nC, end_normal=nD),
                t_prof, "crossover", corr.region_id, "bidi",
                override_speed=x_spec.diverging_speed_mps, override_elec=prof.electrification, corridor_id=corr.id,
            )

            cg = f"{span_id}_x{xi}"
            # Connect previous crossover exit to current pre-block
            if xi > 0:
                self._add_transition(cur_R_node, prev_r_mid[0], r_pre[0][0], "switch_merge", conflict_group=prev_cg)
                self._add_transition(cur_R_node, prev_x2[0], r_pre[0][0], "switch_merge", x_spec.diverging_speed_mps, prev_cg)
                self._add_transition(cur_R_node, r_pre[0][1], prev_r_mid[1], "switch_normal", conflict_group=prev_cg)
                self._add_transition(cur_R_node, r_pre[0][1], prev_x2[1], "switch_diverging", x_spec.diverging_speed_mps, prev_cg)
                self._register_switch(f"{cur_R_node}_sw", cur_R_node, corr.region_id, r_pre[0][1], prev_r_mid[1], prev_x2[1], x_spec.name, corridor_id=corr.id)

                self._add_transition(cur_L_node, prev_l_mid[0], l_pre[0][0], "switch_normal", conflict_group=prev_cg)
                self._add_transition(cur_L_node, prev_l_mid[0], prev_x2[0], "switch_diverging", x_spec.diverging_speed_mps, prev_cg)
                self._add_transition(cur_L_node, l_pre[0][1], prev_l_mid[1], "switch_merge", conflict_group=prev_cg)
                self._add_transition(cur_L_node, prev_x2[1], prev_l_mid[1], "switch_merge", x_spec.diverging_speed_mps, prev_cg)
                self._register_switch(f"{cur_L_node}_sw", cur_L_node, corr.region_id, prev_l_mid[0], l_pre[0][0], prev_x2[0], x_spec.name, corridor_id=corr.id)

            # Switch transitions at n1A, n2B
            self._add_transition(n1A, r_pre[-1][0], r_mid[0], "switch_normal", conflict_group=cg)
            self._add_transition(n1A, r_pre[-1][0], x1[0], "switch_diverging", x_spec.diverging_speed_mps, cg)
            self._add_transition(n1A, r_mid[1], r_pre[-1][1], "switch_merge", conflict_group=cg)
            self._add_transition(n1A, x1[1], r_pre[-1][1], "switch_merge", x_spec.diverging_speed_mps, cg)
            self._register_switch(f"{n1A}_sw", n1A, corr.region_id, r_pre[-1][0], r_mid[0], x1[0], x_spec.name, corridor_id=corr.id)

            self._add_transition(n2B, l_pre[-1][0], l_mid[0], "switch_normal", conflict_group=cg)
            self._add_transition(n2B, x1[0], l_mid[0], "switch_merge", x_spec.diverging_speed_mps, cg)
            self._add_transition(n2B, l_mid[1], l_pre[-1][1], "switch_normal", conflict_group=cg)
            self._add_transition(n2B, l_mid[1], x1[1], "switch_diverging", x_spec.diverging_speed_mps, cg)
            self._register_switch(f"{n2B}_sw", n2B, corr.region_id, l_mid[1], l_pre[-1][1], x1[1], x_spec.name, corridor_id=corr.id)

            for fw, bw in r_pre + l_pre + [r_mid, l_mid, x1, x2]:
                created.extend([fw, bw])

            prev_r_mid, prev_l_mid, prev_x2, prev_cg = r_mid, l_mid, x2, cg
            cur_R_node, cur_L_node = n1D, n2C
            cur_R_s, cur_L_s = sD, sC

        # Final post segments from n1D (at sD) and n2C (at sC) to port_v
        r_post_pts = self._slice_offset(
            sp_3d, sp_dists, cur_R_s, sp_len, -h, nL_start, nL_end,
            start_off=-h, end_off=off_R_v, total_len=sp_len,
        )
        l_post_pts = self._slice_offset(
            sp_3d, sp_dists, cur_L_s, sp_len, +h, nL_start, nL_end,
            start_off=+h, end_off=off_L_v, total_len=sp_len,
        )
        r_post = self._emit_block_sliced_track(f"{span_id}_Rpost", n1D, port_v.track_nodes[v_R], r_post_pts, prof, "mainline", corr.region_id, "fw", corridor_id=corr.id)
        l_post = self._emit_block_sliced_track(f"{span_id}_Lpost", n2C, port_v.track_nodes[v_L], l_post_pts, prof, "mainline", corr.region_id, "bw", corridor_id=corr.id)

        self._add_transition(n1D, prev_r_mid[0], r_post[0][0], "switch_merge", conflict_group=prev_cg)
        self._add_transition(n1D, prev_x2[0], r_post[0][0], "switch_merge", x_spec.diverging_speed_mps, prev_cg)
        self._add_transition(n1D, r_post[0][1], prev_r_mid[1], "switch_normal", conflict_group=prev_cg)
        self._add_transition(n1D, r_post[0][1], prev_x2[1], "switch_diverging", x_spec.diverging_speed_mps, prev_cg)
        self._register_switch(f"{n1D}_sw", n1D, corr.region_id, r_post[0][1], prev_r_mid[1], prev_x2[1], x_spec.name, corridor_id=corr.id)

        self._add_transition(n2C, prev_l_mid[0], l_post[0][0], "switch_normal", conflict_group=prev_cg)
        self._add_transition(n2C, prev_l_mid[0], prev_x2[0], "switch_diverging", x_spec.diverging_speed_mps, prev_cg)
        self._add_transition(n2C, l_post[0][1], prev_l_mid[1], "switch_merge", conflict_group=prev_cg)
        self._add_transition(n2C, prev_x2[1], prev_l_mid[1], "switch_merge", x_spec.diverging_speed_mps, prev_cg)
        self._register_switch(f"{n2C}_sw", n2C, corr.region_id, prev_l_mid[0], l_post[0][0], prev_x2[0], x_spec.name, corridor_id=corr.id)

        self._wire_span_portals(port_u, port_v, u_R, v_R, first_R, r_post[-1])
        self._wire_span_portals(port_u, port_v, u_L, v_L, first_L, l_post[-1])
        for fw, bw in r_post + l_post:
            created.extend([fw, bw])
        return created

    def _build_quad_track_span(
        self,
        span_id: str,
        corr: CorridorSpec,
        port_u: PortalAnchor,
        port_v: PortalAnchor,
        sp_3d: List[Point3D],
        sp_dists: List[float],
        sp_len: float,
        nL_start: Vec2D,
        nL_end: Vec2D,
        prof_fast: TrackProfile,
    ) -> List[str]:
        """
        Builds a continuous 4-track quad mainline:
          - Fast pair at ±2.35m (prof_fast, e.g. 300 km/h ETCS L2)
          - Slow pair at ±7.50m (regional_fast, 160 km/h KS 4-aspect)
        With paired 4-track ladder crossovers (slow_R<->fast_R<->fast_L<->slow_L) on spans >= 3600m!
        """
        prof_slow = TRACK_PROFILES["regional_fast"]
        elec = prof_fast.electrification
        bidi = corr.bidirectional
        offs_u = (-7.50, -2.35, +2.35, +7.50)
        offs_v = (+7.50, +2.35, -2.35, -7.50)  # reversed at port_v

        tracks_3d = [offset_polyline(sp_3d, off, start_normal=nL_start, end_normal=nL_end) for off in offs_u]
        profs = (prof_slow, prof_fast, prof_fast, prof_slow)
        roles = ("slow", "fast", "fast", "slow")
        noms = ("fw", "fw", "bw", "bw")
        track_wire = [
            (True, bidi),
            (True, bidi),
            (bidi, True),
            (bidi, True),
        ]

        created: List[str] = []
        n_xov = max(0, int(sp_len // max(4000.0, corr.crossover_spacing_m))) if sp_len >= 3800.0 else 0

        if n_xov == 0:
            for ti in range(4):
                w_fw, w_bw = track_wire[ti]
                pairs = self._emit_block_sliced_track(
                    f"{span_id}_T{ti+1}", port_u.track_nodes[offs_u[ti]], port_v.track_nodes[offs_v[ti]],
                    tracks_3d[ti], profs[ti], roles[ti], corr.region_id, noms[ti],
                    override_elec=elec, corridor_id=corr.id,
                    fw_routable=w_fw, bw_routable=w_bw, wire_fw=w_fw, wire_bw=w_bw,
                )
                self._wire_span_portals(port_u, port_v, offs_u[ti], offs_v[ti], pairs[0], pairs[-1], wire_fw=w_fw, wire_bw=w_bw)
                for fw, bw in pairs:
                    created.extend([fw, bw])
            return created

        # Build n_xov 4-track trapezoidal crossovers (sR<->fR<->fL<->sL and reverse when bidi, or sR<->fR / sL<->fL when unidi)
        x_spec = TURNOUT_SPECS["hs_crossover"]
        cur_nodes = [port_u.track_nodes[off] for off in offs_u]
        cur_s = [0.0, 0.0, 0.0, 0.0]
        first_pairs: List[Optional[Tuple[str, str]]] = [None] * 4
        # Keep track of pending transitions from previous crossover exit:
        # (node, main_pair, div_pair, div_incoming, div_spd, turnout_type, stem_is_fw_else_bw)
        pending_exits: List[Optional[Tuple[str, Tuple[str, str], Tuple[str, str], bool, float, str, bool]]] = [None] * 4

        for xi in range(n_xov):
            s_mid = (xi + 1) / (n_xov + 1) * sp_len
            s0 = s_mid - 360.0
            s1 = s0 + 140.0
            s2 = s1 + 50.0
            s3 = s2 + 160.0
            s4 = s3 + 50.0
            s5 = s4 + 160.0
            s6 = s5 + 50.0
            s7 = s6 + 140.0

            n_pts = {sv: left_normal(sample_along_polyline(sp_3d, sp_dists, sv)[1]) for sv in (s0, s1, s2, s3, s4, s5, s6, s7)}

            def mk(ti: int, s_val: float, tag: str) -> str:
                p = self._point_offset(sp_3d, sp_dists, s_val, offs_u[ti])
                return self._add_node(f"{span_id}_qx{xi}_T{ti}_{tag}", p, "switch", corr.region_id, corridor_id=corr.id)

            n0_A, n0_H = mk(0, s0, "A"), mk(0, s7, "H")
            n1_B, n1_G = mk(1, s1, "B"), mk(1, s6, "G")
            n2_B, n2_G = mk(2, s1, "B"), mk(2, s6, "G")
            n3_A, n3_H = mk(3, s0, "A"), mk(3, s7, "H")

            entry_targets = [(n0_A, s0), (n1_B, s1), (n2_B, s1), (n3_A, s0)]
            pre_lists = []
            cg = f"{span_id}_qx{xi}"

            def wire_sw(
                nid: str, m_in: Tuple[str, str], m_out: Tuple[str, str], div_e: Tuple[str, str],
                div_from_in: bool, d_spd: float, t_type: str, allow_fw: bool, allow_bw: bool,
                cg_name: str = cg,
            ) -> None:
                if div_from_in:
                    if allow_fw:
                        self._add_transition(nid, m_in[0], m_out[0], "switch_normal", conflict_group=cg_name)
                        self._add_transition(nid, m_in[0], div_e[0], "switch_diverging", d_spd, cg_name)
                    if allow_bw:
                        self._add_transition(nid, m_out[1], m_in[1], "switch_merge", conflict_group=cg_name)
                        self._add_transition(nid, div_e[1], m_in[1], "switch_merge", d_spd, cg_name)
                    self._register_switch(f"{nid}_sw", nid, corr.region_id, m_in[0], m_out[0], div_e[0], t_type, corridor_id=corr.id)
                else:
                    if allow_fw:
                        self._add_transition(nid, m_in[0], m_out[0], "switch_merge", conflict_group=cg_name)
                        self._add_transition(nid, div_e[0], m_out[0], "switch_merge", d_spd, cg_name)
                    if allow_bw:
                        self._add_transition(nid, m_out[1], m_in[1], "switch_normal", conflict_group=cg_name)
                        self._add_transition(nid, m_out[1], div_e[1], "switch_diverging", d_spd, cg_name)
                    self._register_switch(f"{nid}_sw", nid, corr.region_id, m_out[1], m_in[1], div_e[1], t_type, corridor_id=corr.id)

            for ti, (tgt_n, tgt_s) in enumerate(entry_targets):
                w_fw, w_bw = track_wire[ti]
                prs = self._emit_block_sliced_track(
                    f"{span_id}_qx{xi}_T{ti+1}_pre", cur_nodes[ti], tgt_n,
                    self._slice_offset(sp_3d, sp_dists, cur_s[ti], tgt_s, offs_u[ti], nL_start, nL_end),
                    profs[ti], roles[ti], corr.region_id, noms[ti], override_elec=elec, corridor_id=corr.id,
                    fw_routable=w_fw, bw_routable=w_bw, wire_fw=w_fw, wire_bw=w_bw,
                )
                pre_lists.append(prs)
                if first_pairs[ti] is None:
                    first_pairs[ti] = prs[0]
                if pending_exits[ti] is not None:
                    prev_node, prev_main, prev_div, div_incoming, div_spd, prev_ttype, _ = pending_exits[ti]
                    cg_prev = f"{span_id}_qx{xi-1}"
                    wire_sw(prev_node, prev_main, prs[0], prev_div, not div_incoming, div_spd, prev_ttype, w_fw, w_bw, cg_name=cg_prev)

            # Internal straight & crossover links
            e0_mid = self._add_edge_pair(f"{span_id}_qx{xi}_0AH", n0_A, n0_H, self._slice_offset(sp_3d, sp_dists, s0, s7, offs_u[0], nL_start, nL_end), prof_slow, "slow", corr.region_id, "fw", override_elec=elec, corridor_id=corr.id, is_crossover_bay=True, fw_routable=True, bw_routable=bidi)
            e3_mid = self._add_edge_pair(f"{span_id}_qx{xi}_3AH", n3_A, n3_H, self._slice_offset(sp_3d, sp_dists, s0, s7, offs_u[3], nL_start, nL_end), prof_slow, "slow", corr.region_id, "bw", override_elec=elec, corridor_id=corr.id, is_crossover_bay=True, fw_routable=bidi, bw_routable=True)

            x_sf_R1 = self._add_edge_pair(f"{span_id}_qx{xi}_sfR1", n0_A, n1_B, generate_quintic_turnout_offset(sp_3d, sp_dists, s0, s1, -7.50, -2.35, start_normal=n_pts[s0], end_normal=n_pts[s1]), prof_slow, "crossover", corr.region_id, "bidi" if bidi else "fw", override_speed=22.22, override_elec=elec, corridor_id=corr.id, fw_routable=True, bw_routable=bidi)
            x_sf_L1 = self._add_edge_pair(f"{span_id}_qx{xi}_sfL1", n3_A, n2_B, generate_quintic_turnout_offset(sp_3d, sp_dists, s0, s1, +7.50, +2.35, start_normal=n_pts[s0], end_normal=n_pts[s1]), prof_slow, "crossover", corr.region_id, "bidi" if bidi else "bw", override_speed=22.22, override_elec=elec, corridor_id=corr.id, fw_routable=bidi, bw_routable=True)
            x_sf_R2 = self._add_edge_pair(f"{span_id}_qx{xi}_sfR2", n1_G, n0_H, generate_quintic_turnout_offset(sp_3d, sp_dists, s6, s7, -2.35, -7.50, start_normal=n_pts[s6], end_normal=n_pts[s7]), prof_slow, "crossover", corr.region_id, "bidi" if bidi else "fw", override_speed=22.22, override_elec=elec, corridor_id=corr.id, fw_routable=True, bw_routable=bidi)
            x_sf_L2 = self._add_edge_pair(f"{span_id}_qx{xi}_sfL2", n2_G, n3_H, generate_quintic_turnout_offset(sp_3d, sp_dists, s6, s7, +2.35, +7.50, start_normal=n_pts[s6], end_normal=n_pts[s7]), prof_slow, "crossover", corr.region_id, "bidi" if bidi else "bw", override_speed=22.22, override_elec=elec, corridor_id=corr.id, fw_routable=bidi, bw_routable=True)

            zone_edges: List[Tuple[str, str]] = [e0_mid, e3_mid, x_sf_R1, x_sf_L1, x_sf_R2, x_sf_L2]
            if bidi:
                n1_C, n1_F = mk(1, s2, "C"), mk(1, s5, "F")
                n2_D, n2_E = mk(2, s3, "D"), mk(2, s4, "E")

                e1_BC = self._add_edge_pair(f"{span_id}_qx{xi}_1BC", n1_B, n1_C, self._slice_offset(sp_3d, sp_dists, s1, s2, offs_u[1], nL_start, nL_end), prof_fast, "fast", corr.region_id, "fw", override_elec=elec, corridor_id=corr.id, is_crossover_bay=True)
                e1_CF = self._add_edge_pair(f"{span_id}_qx{xi}_1CF", n1_C, n1_F, self._slice_offset(sp_3d, sp_dists, s2, s5, offs_u[1], nL_start, nL_end), prof_fast, "fast", corr.region_id, "fw", override_elec=elec, corridor_id=corr.id, is_crossover_bay=True)
                e1_FG = self._add_edge_pair(f"{span_id}_qx{xi}_1FG", n1_F, n1_G, self._slice_offset(sp_3d, sp_dists, s5, s6, offs_u[1], nL_start, nL_end), prof_fast, "fast", corr.region_id, "fw", override_elec=elec, corridor_id=corr.id, is_crossover_bay=True)

                e2_BD = self._add_edge_pair(f"{span_id}_qx{xi}_2BD", n2_B, n2_D, self._slice_offset(sp_3d, sp_dists, s1, s3, offs_u[2], nL_start, nL_end), prof_fast, "fast", corr.region_id, "bw", override_elec=elec, corridor_id=corr.id, is_crossover_bay=True)
                e2_DE = self._add_edge_pair(f"{span_id}_qx{xi}_2DE", n2_D, n2_E, self._slice_offset(sp_3d, sp_dists, s3, s4, offs_u[2], nL_start, nL_end), prof_fast, "fast", corr.region_id, "bw", override_elec=elec, corridor_id=corr.id, is_crossover_bay=True)
                e2_EG = self._add_edge_pair(f"{span_id}_qx{xi}_2EG", n2_E, n2_G, self._slice_offset(sp_3d, sp_dists, s4, s6, offs_u[2], nL_start, nL_end), prof_fast, "fast", corr.region_id, "bw", override_elec=elec, corridor_id=corr.id, is_crossover_bay=True)

                x_ff_1 = self._add_edge_pair(f"{span_id}_qx{xi}_ff1", n1_C, n2_D, generate_quintic_turnout_offset(sp_3d, sp_dists, s2, s3, -2.35, +2.35, start_normal=n_pts[s2], end_normal=n_pts[s3]), prof_slow, "crossover", corr.region_id, "bidi", override_speed=x_spec.diverging_speed_mps, override_elec=elec, corridor_id=corr.id)
                x_ff_2 = self._add_edge_pair(f"{span_id}_qx{xi}_ff2", n2_E, n1_F, generate_quintic_turnout_offset(sp_3d, sp_dists, s4, s5, +2.35, -2.35, start_normal=n_pts[s4], end_normal=n_pts[s5]), prof_slow, "crossover", corr.region_id, "bidi", override_speed=x_spec.diverging_speed_mps, override_elec=elec, corridor_id=corr.id)

                zone_edges.extend([e1_BC, e1_CF, e1_FG, e2_BD, e2_DE, e2_EG, x_ff_1, x_ff_2])
                e1_in, e1_out = e1_BC, e1_FG
                e2_in, e2_out = e2_BD, e2_EG

                wire_sw(n1_C, e1_BC, e1_CF, x_ff_1, True, x_spec.diverging_speed_mps, x_spec.name, True, True)
                wire_sw(n2_D, e2_BD, e2_DE, x_ff_1, False, x_spec.diverging_speed_mps, x_spec.name, True, True)
                wire_sw(n2_E, e2_DE, e2_EG, x_ff_2, True, x_spec.diverging_speed_mps, x_spec.name, True, True)
                wire_sw(n1_F, e1_CF, e1_FG, x_ff_2, False, x_spec.diverging_speed_mps, x_spec.name, True, True)
            else:
                e1_BG = self._add_edge_pair(f"{span_id}_qx{xi}_1BG", n1_B, n1_G, self._slice_offset(sp_3d, sp_dists, s1, s6, offs_u[1], nL_start, nL_end), prof_fast, "fast", corr.region_id, "fw", override_elec=elec, corridor_id=corr.id, is_crossover_bay=True, fw_routable=True, bw_routable=False)
                e2_BG = self._add_edge_pair(f"{span_id}_qx{xi}_2BG", n2_B, n2_G, self._slice_offset(sp_3d, sp_dists, s1, s6, offs_u[2], nL_start, nL_end), prof_fast, "fast", corr.region_id, "bw", override_elec=elec, corridor_id=corr.id, is_crossover_bay=True, fw_routable=False, bw_routable=True)
                zone_edges.extend([e1_BG, e2_BG])
                e1_in = e1_out = e1_BG
                e2_in = e2_out = e2_BG

            wire_sw(n0_A, pre_lists[0][-1], e0_mid, x_sf_R1, True, 22.22, "mainline_crossover", *track_wire[0])
            wire_sw(n3_A, pre_lists[3][-1], e3_mid, x_sf_L1, True, 22.22, "mainline_crossover", *track_wire[3])
            wire_sw(n1_B, pre_lists[1][-1], e1_in, x_sf_R1, False, 22.22, "mainline_crossover", *track_wire[1])
            wire_sw(n2_B, pre_lists[2][-1], e2_in, x_sf_L1, False, 22.22, "mainline_crossover", *track_wire[2])

            cur_nodes = [n0_H, n1_G, n2_G, n3_H]
            cur_s = [s7, s6, s6, s7]
            pending_exits = [
                (n0_H, e0_mid, x_sf_R2, True, 22.22, "mainline_crossover", True),
                (n1_G, e1_out, x_sf_R2, False, 22.22, "mainline_crossover", True),
                (n2_G, e2_out, x_sf_L2, False, 22.22, "mainline_crossover", False),
                (n3_H, e3_mid, x_sf_L2, True, 22.22, "mainline_crossover", False),
            ]

            for plist in pre_lists:
                for fw, bw in plist:
                    created.extend([fw, bw])
            for ep in zone_edges:
                created.extend([ep[0], ep[1]])

        # Final post segments to port_v
        for ti in range(4):
            w_fw, w_bw = track_wire[ti]
            posts = self._emit_block_sliced_track(
                f"{span_id}_T{ti+1}_post", cur_nodes[ti], port_v.track_nodes[offs_v[ti]],
                self._slice_offset(sp_3d, sp_dists, cur_s[ti], sp_len, offs_u[ti], nL_start, nL_end),
                profs[ti], roles[ti], corr.region_id, noms[ti], override_elec=elec, corridor_id=corr.id,
                fw_routable=w_fw, bw_routable=w_bw, wire_fw=w_fw, wire_bw=w_bw,
            )
            prev_node, prev_main, prev_div, div_is_incoming_to_node, div_spd, prev_ttype, _ = pending_exits[ti]
            cg_last = f"{span_id}_qx{n_xov-1}"
            if div_is_incoming_to_node:
                if w_fw:
                    self._add_transition(prev_node, prev_main[0], posts[0][0], "switch_merge", conflict_group=cg_last)
                    self._add_transition(prev_node, prev_div[0], posts[0][0], "switch_merge", div_spd, cg_last)
                if w_bw:
                    self._add_transition(prev_node, posts[0][1], prev_main[1], "switch_normal", conflict_group=cg_last)
                    self._add_transition(prev_node, posts[0][1], prev_div[1], "switch_diverging", div_spd, cg_last)
                self._register_switch(f"{prev_node}_sw", prev_node, corr.region_id, posts[0][1], prev_main[1], prev_div[1], prev_ttype, corridor_id=corr.id)
            else:
                if w_fw:
                    self._add_transition(prev_node, prev_main[0], posts[0][0], "switch_normal", conflict_group=cg_last)
                    self._add_transition(prev_node, prev_main[0], prev_div[0], "switch_diverging", div_spd, cg_last)
                if w_bw:
                    self._add_transition(prev_node, posts[0][1], prev_main[1], "switch_merge", conflict_group=cg_last)
                    self._add_transition(prev_node, prev_div[1], prev_main[1], "switch_merge", div_spd, cg_last)
                self._register_switch(f"{prev_node}_sw", prev_node, corr.region_id, prev_main[0], posts[0][0], prev_div[0], prev_ttype, corridor_id=corr.id)

            self._wire_span_portals(port_u, port_v, offs_u[ti], offs_v[ti], first_pairs[ti], posts[-1], wire_fw=w_fw, wire_bw=w_bw)
            for fw, bw in posts:
                created.extend([fw, bw])

        return created

    # =========================================================================
    # BLOCK SECTION & INTERLOCKING COMPILER
    # =========================================================================

    def _compile_signal_blocks(self) -> List[Dict[str, Any]]:
        """
        Groups signal-to-signal chains into atomic railway block sections for dispatcher reservations.
        Any corridor/station stretch bounded by signal nodes (or buffer_stop/switch) forms a block.
        """
        sig_nodes = {nid for nid, n in self.nodes.items() if n["type"] in ("signal", "buffer_stop")}
        blocks: List[Dict[str, Any]] = []
        # Create one block per non-trivial track edge or consecutive switch-free edge chain
        # For maximum dispatcher clarity & fast reservation, emit 1 atomic block per edge pair (plus shared conflict_group on switches/throats!)
        # Actually, grouping switch-free linear signal-to-signal spans cleanly avoids tiny switch-node micro-blocks:
        adj_through: Dict[str, List[str]] = {}
        portal_in_edges: set[str] = set()
        for tr in self.transitions:
            if tr["type"] == "through" and self.nodes[tr["node_id"]]["type"] == "portal_anchor":
                adj_through.setdefault(tr["from_edge"], []).append(tr["to_edge"])
                portal_in_edges.add(tr["to_edge"])

        visited = set()
        b_idx = 0
        for eid, e in self.edges.items():
            if eid in visited:
                continue
            # Start only at chain roots (edges not entered via a portal_anchor 'through' transition)
            if eid in portal_in_edges:
                continue

            chain = [eid]
            visited.add(eid)
            cur = eid
            while len(adj_through.get(cur, [])) == 1:
                nxt = adj_through[cur][0]
                if nxt in visited:
                    break
                visited.add(nxt)
                chain.append(nxt)
                cur = nxt

            total_len = sum(self.edges[x]["length_m"] for x in chain)
            blocks.append({
                "id": f"blk_{b_idx}",
                "edge_ids": chain,
                "from_node": self.edges[chain[0]]["from_node"],
                "to_node": self.edges[chain[-1]]["to_node"],
                "reverse_block_edges": [self.edges[x]["reverse_edge_id"] for x in reversed(chain)],
                "length_m": round(total_len, 2),
                "region_id": e["region_id"],
                "role": e["role"],
                "max_speed_mps": min(self.edges[x]["max_speed_mps"] for x in chain),
                "signal_system": e["signal_system"],
            })
            b_idx += 1

        # Catch any remaining edges (e.g. Ringbahn cycle anchors)
        for eid, e in self.edges.items():
            if eid not in visited:
                visited.add(eid)
                blocks.append({
                    "id": f"blk_{b_idx}",
                    "edge_ids": [eid],
                    "from_node": e["from_node"],
                    "to_node": e["to_node"],
                    "reverse_block_edges": [e["reverse_edge_id"]],
                    "length_m": e["length_m"],
                    "region_id": e["region_id"],
                    "role": e["role"],
                    "max_speed_mps": e["max_speed_mps"],
                    "signal_system": e["signal_system"],
                })
                b_idx += 1

        # Pair opposite-direction blocks over the same physical track under a shared interlocking resource_id
        edge_tuple_to_block = {tuple(b["edge_ids"]): (i, b) for i, b in enumerate(blocks)}
        for i, b in enumerate(blocks):
            rev_entry = edge_tuple_to_block.get(tuple(b["reverse_block_edges"]))
            if rev_entry is not None:
                rev_i, rev_b = rev_entry
                b["reverse_block_id"] = rev_b["id"]
                b["resource_id"] = f"res_{min(i, rev_i)}"
            else:
                b["reverse_block_id"] = None
                b["resource_id"] = f"res_{i}"
        return blocks

    def _annotate_traction_boundaries(self) -> None:
        """Marks neutral gates across energized AC voltage boundaries and catenary ends separately."""
        for tr in self.transitions:
            ef = self.edges[tr["from_edge"]]
            et = self.edges[tr["to_edge"]]
            e1, e2 = ef["electrification"], et["electrification"]
            if e1 != e2:
                tr["traction_transition"] = f"{e1}->{e2}"
                if e1 != "none" and e2 != "none":
                    tr["neutral_section"] = True
                    for edge in (ef, et):
                        if edge["role"] not in ("platform", "yard", "pocket") and edge["electrification"] != "dual_15_25kV":
                            edge["neutral_section"] = True
                            rev = edge.get("reverse_edge_id")
                            if rev and rev in self.edges:
                                self.edges[rev]["neutral_section"] = True
                else:
                    tr["catenary_boundary"] = True

    def _prune_unidirectional_dead_ends(self) -> None:
        """Marks orphaned throat stubs non-routable and rejects corridor edges outside directed cycles."""
        if not all(e.get("routable", True) for e in self.edges.values()):
            while True:
                in_deg: Dict[str, int] = defaultdict(int)
                out_deg: Dict[str, int] = defaultdict(int)
                kept_transitions = []
                changed = False
                for tr in self.transitions:
                    fe, te = tr["from_edge"], tr["to_edge"]
                    if self.edges[fe].get("routable", True) and self.edges[te].get("routable", True):
                        kept_transitions.append(tr)
                        out_deg[fe] += 1
                        in_deg[te] += 1
                    else:
                        changed = True
                self.transitions = kept_transitions
                for eid, e in self.edges.items():
                    if e.get("routable", True) and (in_deg[eid] == 0 or out_deg[eid] == 0):
                        if e.get("corridor_id") is not None:
                            raise ValueError(
                                f"Unidirectional corridor {e['corridor_id']} (edge {eid}) is not part of a closed directed cycle "
                                f"and cannot support round-trip routing"
                            )
                        e["routable"] = False
                        changed = True
                if not changed:
                    break
            self._transition_keys = {(tr["node_id"], tr["from_edge"], tr["to_edge"]) for tr in self.transitions}
            self._transitions_by_node = defaultdict(list)
            for tr in self.transitions:
                self._transitions_by_node[tr["node_id"]].append(tr)

        # Verify every remaining routable corridor edge belongs to a directed cycle via iterative Tarjan SCC
        routable_edges = [eid for eid, e in self.edges.items() if e.get("routable", True)]
        adj: Dict[str, List[str]] = defaultdict(list)
        self_loops: set[str] = set()
        for tr in self.transitions:
            fe, te = tr["from_edge"], tr["to_edge"]
            if self.edges[fe].get("routable", True) and self.edges[te].get("routable", True):
                adj[fe].append(te)
                if fe == te:
                    self_loops.add(fe)

        idx_ctr = 0
        indices: Dict[str, int] = {}
        lowlink: Dict[str, int] = {}
        on_stack: set[str] = set()
        t_stack: List[str] = []
        scc_size: Dict[str, int] = {}

        for root in routable_edges:
            if root in indices:
                continue
            call_stack: List[Tuple[str, int]] = [(root, 0)]
            indices[root] = lowlink[root] = idx_ctr
            idx_ctr += 1
            t_stack.append(root)
            on_stack.add(root)
            while call_stack:
                v, ni = call_stack[-1]
                nbrs = adj.get(v, ())
                if ni < len(nbrs):
                    call_stack[-1] = (v, ni + 1)
                    w = nbrs[ni]
                    if w not in indices:
                        indices[w] = lowlink[w] = idx_ctr
                        idx_ctr += 1
                        t_stack.append(w)
                        on_stack.add(w)
                        call_stack.append((w, 0))
                    elif w in on_stack and indices[w] < lowlink[v]:
                        lowlink[v] = indices[w]
                else:
                    call_stack.pop()
                    if call_stack:
                        parent = call_stack[-1][0]
                        if lowlink[v] < lowlink[parent]:
                            lowlink[parent] = lowlink[v]
                    if lowlink[v] == indices[v]:
                        comp: List[str] = []
                        while True:
                            w = t_stack.pop()
                            on_stack.remove(w)
                            comp.append(w)
                            if w == v:
                                break
                        sz = len(comp)
                        for w in comp:
                            scc_size[w] = sz

        for eid in routable_edges:
            e = self.edges[eid]
            if e.get("corridor_id") is not None and scc_size.get(eid, 0) < 2 and eid not in self_loops:
                raise ValueError(
                    f"Unidirectional corridor {e['corridor_id']} (edge {eid}) is not part of a closed directed cycle "
                    f"and cannot support round-trip routing"
                )

    def build(self) -> Dict[str, Any]:
        self._reset_build_state()
        # 1. Build all macro stations (knowing track counts & profiles of attached corridors)
        for stn in self.plan.stations.values():
            b_ref = f"{stn.id}:back"
            f_ref = f"{stn.id}:front"
            b_tracks = self._port_track_counts.get(b_ref, 2)
            f_tracks = 0 if stn.is_terminal else self._port_track_counts.get(f_ref, 2)
            b_prof = self._port_profiles.get(b_ref, stn.thru_profile if stn.thru_tracks else "regional")
            f_prof = self._port_profiles.get(f_ref, stn.thru_profile if stn.thru_tracks else "regional")
            self.build_station(stn, b_tracks, f_tracks, b_prof, f_prof)

        # 2. Build all Flying Wye Junctions
        for junc in self.plan.junctions.values():
            self.build_junction(junc)

        # 3. Build all Corridors (and instantiate intermediate stops inline!)
        for corr in self.plan.corridors:
            self.build_corridor(corr)

        # 4. Clean orphaned stubs on any unidirectional corridor attachment, annotate traction & compile blocks
        self._prune_unidirectional_dead_ends()
        self._annotate_traction_boundaries()
        blocks = self._compile_signal_blocks()

        # Compute bounding box
        xs = [n["x"] for n in self.nodes.values()]
        ys = [n["y"] for n in self.nodes.values()]
        bounds = [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)]

        return {
            "schema_version": "2.0.0",
            "standards": {
                "running_convention": "right_hand",
                "gauge_mm": STANDARD_GAUGE_MM,
                "bidirectional_signalling": True,
                "max_station_grade_pct": 0.0,
            },
            "bounds": bounds,
            "regions": REGIONS,
            "rivers": self.terrain.rivers,
            "turmbahnhof_transfers": self.plan.turmbahnhof_transfers,
            "stations": list(self.stations_out.values()),
            "junctions": list(self.junctions_out.values()),
            "corridors": self.corridors_out,
            "nodes": self.nodes,
            "edges": self.edges,
            "switches": self.switches,
            "signals": self.signals,
            "transitions": self.transitions,
            "blocks": blocks,
        }


def build_full_micro_network(terrain: CountryTerrain = DEFAULT_TERRAIN) -> Dict[str, Any]:
    """Builds and returns the complete canonical custom-physics rail network dictionary."""
    plan = build_national_macro_plan(terrain=terrain)
    builder = MicroNetworkBuilder(plan=plan, terrain=terrain)
    return builder.build()
