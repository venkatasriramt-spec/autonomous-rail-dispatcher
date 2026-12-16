"""
trains/sim/network_graph.py
Consumes tracks/network_data/rail_network.json (or any slices/*.json) and provides
consist-aware physical compatibility checks and multi-stop Dijkstra pathfinding.
"""

import heapq
import json
import re
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .physics import compute_minimum_runtime_sec

_TWO_TRACK_SPAN_RE = re.compile(
    r"^(?P<span>.+?)(?:_x\d+)?_(?P<side>TR|TL|Rpre|Lpre|Rmid|Lmid|Rpost|Lpost)(?:_b\d+)?_(?:fw|bw)$"
)


@dataclass
class RoutePlan:
    edge_ids: List[str]
    block_ids: List[str]
    stop_edge_indices: List[int]
    stop_stations: List[str]
    total_length_m: float
    min_runtime_sec: float


class RailGraph:
    """Indexed physical railway graph for routing, interlocking, and simulation."""

    def __init__(self, net_dict: Dict[str, Any]) -> None:
        self.net = net_dict
        self.nodes: Dict[str, Dict[str, Any]] = net_dict["nodes"]
        self.edges: Dict[str, Dict[str, Any]] = net_dict["edges"]
        self.stations: List[Dict[str, Any]] = net_dict["stations"]
        self.stations_by_id: Dict[str, Dict[str, Any]] = {s["id"]: s for s in self.stations}
        self.blocks: List[Dict[str, Any]] = net_dict.get("blocks", [])
        self.blocks_by_id: Dict[str, Dict[str, Any]] = {b["id"]: b for b in self.blocks}
        self.switches: List[Dict[str, Any]] = net_dict.get("switches", [])
        self.signals: List[Dict[str, Any]] = net_dict.get("signals", [])
        self.corridors: List[Dict[str, Any]] = net_dict.get("corridors", [])
        self.single_track_corridors: Set[str] = {
            c["id"] for c in self.corridors if int(c.get("num_tracks", 2)) == 1
        }

        self.block_of_edge: Dict[str, str] = {}
        for b in self.blocks:
            bid = b["id"]
            for eid in b["edge_ids"]:
                self.block_of_edge[eid] = bid

        self.transitions_from: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        self.transition_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.transition_conflict_groups: Dict[Tuple[str, str], str] = {}
        for tr in net_dict.get("transitions", []):
            fe, te = tr["from_edge"], tr["to_edge"]
            self.transitions_from[fe].append(tr)
            self.transition_map[(fe, te)] = tr
            cg = tr.get("conflict_group")
            if cg:
                self.transition_conflict_groups[(fe, te)] = str(cg)

        (
            self.single_track_edge_span,
            self.corridor_rail_span,
            self.forced_single_track_edges,
        ) = self._index_corridor_spans(net_dict)

    @classmethod
    def from_file(cls, path: str) -> "RailGraph":
        with open(path, "r", encoding="utf-8") as f:
            return cls(json.load(f))

    def _index_corridor_spans(
        self, net_dict: Dict[str, Any]
    ) -> Tuple[Dict[str, str], Dict[str, str], Set[str]]:
        """
        Builds:
          1) `single_track_edge_span`: native single-track corridors & forced single-track outage spans
          2) `corridor_rail_span`: exact topological switch-free physical rail spans across 1/2/4-track corridors
          3) `forced_single_track_edges`: edges belonging to forced single-track outage spans
        """
        forced_spans: Set[str] = set(
            (net_dict.get("perturbation_report") or {}).get("forced_single_track_spans", ())
        )
        double_corrs: Set[str] = {
            c["id"] for c in self.corridors if int(c.get("num_tracks", 2)) == 2
        }
        span_active_rails: Dict[Tuple[str, str], Set[str]] = defaultdict(set)
        span_inactive_rails: Dict[Tuple[str, str], Set[str]] = defaultdict(set)
        span_edges: Dict[Tuple[str, str], List[str]] = defaultdict(list)

        edge_span: Dict[str, str] = {}
        forced_edges: Set[str] = set()
        elig_corridor_edges: Set[str] = set()
        for eid, e in self.edges.items():
            cid = e.get("corridor_id")
            if not cid or e.get("station_id") or e.get("junction_id") or "_lp" in eid:
                continue
            if e.get("role") in ("mainline", "fast", "slow") and e.get("active", True) and e.get("routable", True):
                elig_corridor_edges.add(eid)
            if cid in self.single_track_corridors and e.get("active", True):
                edge_span[eid] = f"corr:{cid}"
                continue
            if cid in double_corrs and e.get("role") in ("mainline", "fast", "slow"):
                m = _TWO_TRACK_SPAN_RE.match(eid)
                if m:
                    span_key = m.group("span")
                    rail = "R" if "R" in m.group("side") else "L"
                    key = (cid, span_key)
                    if e.get("active", True):
                        span_active_rails[key].add(rail)
                        span_edges[key].append(eid)
                    else:
                        span_inactive_rails[key].add(rail)

        for key, eids in span_edges.items():
            cid, span_key = key
            if span_key in forced_spans or (
                len(span_active_rails[key]) == 1 and bool(span_inactive_rails[key])
            ):
                token = f"span:{cid}:{span_key}"
                for eid in eids:
                    edge_span[eid] = token
                    forced_edges.add(eid)

        # Topological switch-free rail spans across all active 1-track, 2-track, and 4-track corridors
        def _canon_edge(eid: str) -> Tuple[str, str]:
            rev = self.edges[eid].get("reverse_edge_id") or eid
            return (eid, rev) if eid <= rev else (rev, eid)

        canon_edges_by_key: Dict[Tuple[str, str], List[str]] = defaultdict(list)
        for eid in sorted(elig_corridor_edges):
            canon_edges_by_key[_canon_edge(eid)].append(eid)

        rail_adj: Dict[Tuple[str, str], Set[Tuple[str, str]]] = defaultdict(set)
        for u in elig_corridor_edges:
            cu = _canon_edge(u)
            u_cid = self.edges[u].get("corridor_id")
            for tr in self.transitions_from.get(u, ()):
                if tr.get("type") != "through":
                    continue
                nid = tr.get("node_id")
                if not nid or self.nodes.get(nid, {}).get("type") == "switch":
                    continue
                v = tr["to_edge"]
                if v in elig_corridor_edges and self.edges[v].get("corridor_id") == u_cid:
                    cv = _canon_edge(v)
                    if cv != cu:
                        rail_adj[cu].add(cv)
                        rail_adj[cv].add(cu)

        corridor_rail_span: Dict[str, str] = {}
        visited_canon: Set[Tuple[str, str]] = set()
        sec_idx = 0
        for cu in sorted(canon_edges_by_key.keys()):
            if cu in visited_canon:
                continue
            comp: List[Tuple[str, str]] = []
            q = deque([cu])
            visited_canon.add(cu)
            while q:
                cur = q.popleft()
                comp.append(cur)
                for nb in sorted(rail_adj.get(cur, ())):
                    if nb not in visited_canon:
                        visited_canon.add(nb)
                        q.append(nb)
            cid = str(self.edges[canon_edges_by_key[cu][0]].get("corridor_id", ""))
            tok = f"rail:{cid}:{sec_idx}"
            sec_idx += 1
            for c_item in comp:
                for eid in canon_edges_by_key[c_item]:
                    corridor_rail_span[eid] = tok

        return edge_span, corridor_rail_span, forced_edges

    def is_edge_compatible(self, eid: str, consist: Dict[str, Any]) -> bool:
        e = self.edges.get(eid)
        if e is None:
            return False
        if not e.get("routable", True) or not e.get("active", True):
            return False
        if e.get("gauge_mm", 1435) != consist.get("track_gauge_mm", 1435):
            return False
        if float(e.get("capacity_tons", 0.0)) < float(consist.get("gross_weight_tons", 0.0)):
            return False
        supported = consist.get("supported_voltages", ("15kV_AC",))
        if e.get("electrification", "none") not in supported:
            return False
        return True

    def station_candidate_edges(
        self,
        station_id: str,
        consist: Dict[str, Any],
        allow_platform: bool = True,
        allow_yard: bool = False,
        allow_thru: bool = False,
        allow_pocket: bool = False,
    ) -> List[str]:
        st = self.stations_by_id.get(station_id)
        if st is None:
            return []
        train_len = float(consist.get("total_length_m", 0.0))
        plat_len = float(st.get("platform_length_m", 0.0))
        cands: List[str] = []

        if allow_platform and plat_len >= train_len:
            for eid in st.get("platform_edge_ids", []):
                if self.is_edge_compatible(eid, consist):
                    cands.append(eid)
        if allow_yard:
            for eid in st.get("yard_edge_ids", []):
                e = self.edges.get(eid)
                if e is not None and float(e.get("length_m", 0.0)) >= train_len and self.is_edge_compatible(eid, consist):
                    cands.append(eid)
        if allow_pocket:
            for eid in st.get("pocket_edge_ids", []):
                e = self.edges.get(eid)
                if e is not None and float(e.get("length_m", 0.0)) >= train_len and self.is_edge_compatible(eid, consist):
                    cands.append(eid)
        if allow_thru:
            for eid in st.get("thru_edge_ids", []):
                if self.is_edge_compatible(eid, consist):
                    cands.append(eid)
        return cands

    def find_leg_route(
        self,
        start_edges: Sequence[str],
        goal_edges: Set[str],
        consist: Dict[str, Any],
        allow_reversal_stations: Optional[Set[str]] = None,
        prefer_thru: bool = True,
        allow_yard_transit: bool = False,
        edge_penalties: Optional[Dict[str, float]] = None,
        allow_pocket_transit: bool = False,
        max_cost: Optional[float] = None,
        allow_shunt_reversals: bool = False,
    ) -> Optional[List[str]]:
        """Finds minimum-travel-time edge sequence from any edge in `start_edges` to `goal_edges`."""
        if not start_edges or not goal_edges:
            return None

        c_vmax = float(consist["max_speed_mps"])
        rev_stns = allow_reversal_stations or set()
        penalties = edge_penalties or {}
        pq: List[Tuple[float, str]] = []
        dist: Dict[str, float] = {}
        parent: Dict[str, Optional[str]] = {}

        for se in start_edges:
            if self.is_edge_compatible(se, consist):
                c0 = 0.0 if self.edges[se].get("nominal_direction", True) else 500.0
                c0 += float(penalties.get(se, 0.0))
                dist[se] = c0
                parent[se] = None
                heapq.heappush(pq, (c0, se))

        best_goal: Optional[str] = None
        while pq:
            cost, u = heapq.heappop(pq)
            if max_cost is not None and cost > max_cost:
                break
            if cost > dist.get(u, float("inf")):
                continue
            if u in goal_edges:
                best_goal = u
                break

            for tr in self.transitions_from.get(u, ()):
                v = tr["to_edge"]
                if not self.is_edge_compatible(v, consist):
                    continue
                tr_type = tr.get("type", "")
                if "reversal" in tr_type:
                    if tr_type == "shunt_reversal" and not allow_shunt_reversals:
                        continue
                    st_id = self.edges[u].get("station_id")
                    if st_id not in rev_stns:
                        continue
                    step_cost = 180.0  # Penalize reversals vs through running
                else:
                    ve = self.edges[v]
                    v_lim = min(c_vmax, float(ve["max_speed_mps"]))
                    tr_lim = float(tr.get("max_speed_mps", v_lim))
                    if tr_lim > 0.0:
                        v_lim = min(v_lim, tr_lim)
                    step_cost = float(ve["length_m"]) / max(1.0, v_lim)
                    if tr_type == "switch_diverging":
                        step_cost += 6.0
                    if ve.get("nominal_direction") is False:
                        if allow_shunt_reversals and ve.get("station_id") in rev_stns:
                            pass  # Intra-station shunting moves operate bi-directionally under shunt aspect
                        elif ve.get("role") in ("fast", "slow", "mainline"):
                            step_cost += 2500.0
                        else:
                            step_cost += 500.0
                    if ve.get("role") == "yard":
                        st_id = ve.get("station_id")
                        if not allow_yard_transit:
                            continue
                        if v not in goal_edges:
                            if allow_shunt_reversals and st_id in rev_stns:
                                continue
                            if st_id in rev_stns:
                                step_cost += 4000.0
                            elif "_yard_1_" not in v:
                                step_cost += 800.0
                    elif not allow_yard_transit:
                        st_id = ve.get("station_id")
                        if st_id and self.stations_by_id.get(st_id, {}).get("tier") == "freight_yard" and st_id not in rev_stns:
                            continue
                    if ve.get("role") == "pocket" and v not in goal_edges:
                        if not allow_pocket_transit or allow_shunt_reversals:
                            continue
                    if not prefer_thru and ve.get("role") == "thru":
                        step_cost += 40.0
                    elif prefer_thru and ve.get("role") == "platform" and ve.get("station_id") not in rev_stns:
                        step_cost += 12.0
                    step_cost += float(penalties.get(v, 0.0))

                nc = cost + step_cost
                if nc < dist.get(v, float("inf")):
                    dist[v] = nc
                    parent[v] = u
                    heapq.heappush(pq, (nc, v))

        if best_goal is None:
            return None
        path: List[str] = []
        cur: Optional[str] = best_goal
        while cur is not None:
            path.append(cur)
            cur = parent[cur]
        path.reverse()
        return path

    def find_route(
        self,
        stop_station_ids: Sequence[str],
        consist: Dict[str, Any],
        dwells_sec: Optional[Sequence[float]] = None,
        allow_yard_endpoints: bool = False,
        prefer_thru: bool = True,
        start_edge_override: Optional[Sequence[str]] = None,
        goal_edge_override: Optional[Sequence[str]] = None,
        allow_pocket_endpoints: bool = False,
        edge_penalties: Optional[Dict[str, float]] = None,
        max_leg_cost: Optional[float] = None,
        extra_reversal_stations: Optional[Set[str]] = None,
        allow_shunt_reversals: bool = False,
        allow_platform_endpoints: bool = True,
    ) -> Optional[RoutePlan]:
        """
        Finds a complete physically compatible multi-stop route across `stop_station_ids`.
        Allows cab-swap / buffer reversals at origin, intermediate stops, and destination.
        """
        if len(stop_station_ids) < 2:
            return None

        n_stops = len(stop_station_ids)
        prefer_freight_yard = allow_yard_endpoints and consist.get("service_class") == "Freight"

        def _endpoint_cands(stn_id: str) -> List[str]:
            if prefer_freight_yard:
                yard_only = self.station_candidate_edges(
                    stn_id,
                    consist,
                    allow_platform=False,
                    allow_yard=True,
                    allow_pocket=allow_pocket_endpoints,
                )
                if yard_only:
                    return yard_only
            return self.station_candidate_edges(
                stn_id,
                consist,
                allow_platform=allow_platform_endpoints,
                allow_yard=allow_yard_endpoints,
                allow_pocket=allow_pocket_endpoints,
            )

        if start_edge_override:
            first_cands = [eid for eid in start_edge_override if self.is_edge_compatible(eid, consist)]
        else:
            first_cands = _endpoint_cands(stop_station_ids[0])
        if not first_cands:
            return None

        full_edges: List[str] = []
        stop_indices: List[int] = []
        cur_starts = first_cands

        for idx in range(n_stops - 1):
            s_from = stop_station_ids[idx]
            s_to = stop_station_ids[idx + 1]
            is_last = (idx == n_stops - 2)
            if is_last and goal_edge_override:
                target_cands = {eid for eid in goal_edge_override if self.is_edge_compatible(eid, consist)}
            else:
                target_cands = set(_endpoint_cands(s_to))
            if not target_cands:
                return None
            rev_set = {s_from, s_to}
            if extra_reversal_stations:
                rev_set |= extra_reversal_stations
            leg = self.find_leg_route(
                cur_starts,
                target_cands,
                consist,
                allow_reversal_stations=rev_set,
                prefer_thru=prefer_thru,
                allow_yard_transit=allow_yard_endpoints,
                edge_penalties=edge_penalties,
                allow_pocket_transit=allow_pocket_endpoints,
                max_cost=max_leg_cost,
                allow_shunt_reversals=allow_shunt_reversals,
            )
            if not leg and prefer_freight_yard and not (is_last and goal_edge_override):
                fallback_cands = set(
                    self.station_candidate_edges(
                        s_to,
                        consist,
                        allow_platform=allow_platform_endpoints,
                        allow_yard=allow_yard_endpoints,
                        allow_pocket=allow_pocket_endpoints,
                    )
                ) - target_cands
                if fallback_cands:
                    leg = self.find_leg_route(
                        cur_starts,
                        fallback_cands,
                        consist,
                        allow_reversal_stations=rev_set,
                        prefer_thru=prefer_thru,
                        allow_yard_transit=allow_yard_endpoints,
                        edge_penalties=edge_penalties,
                        allow_pocket_transit=allow_pocket_endpoints,
                        max_cost=max_leg_cost,
                        allow_shunt_reversals=allow_shunt_reversals,
                    )
            if not leg:
                return None

            if not full_edges:
                full_edges.extend(leg)
                stop_indices.append(0)
            else:
                # Stitch at shared boundary edge (leg[0] == full_edges[-1])
                full_edges.extend(leg[1:])
            stop_indices.append(len(full_edges) - 1)
            cur_starts = [full_edges[-1]]

        # Collapse blocks in order of traversal
        block_ids: List[str] = []
        for eid in full_edges:
            bid = self.block_of_edge.get(eid)
            if bid and (not block_ids or block_ids[-1] != bid):
                block_ids.append(bid)

        tr_speeds: List[float] = []
        rev_dwells: Dict[int, float] = {}
        cab_rev_sec = float(consist.get("cab_reversal_sec", 0.0))
        for i in range(len(full_edges) - 1):
            tr = self.transition_map.get((full_edges[i], full_edges[i + 1]))
            if tr and "reversal" in tr.get("type", ""):
                tr_speeds.append(0.0)
                if cab_rev_sec > 0.0:
                    rev_dwells[i] = cab_rev_sec
            else:
                tr_speeds.append(float(tr["max_speed_mps"]) if tr else float(self.edges[full_edges[i + 1]]["max_speed_mps"]))

        dwell_map: Dict[int, float] = {}
        if dwells_sec:
            for k, s_idx in enumerate(stop_indices):
                if k < len(dwells_sec) and 0 < k < len(stop_indices) - 1:
                    dwell_map[s_idx] = float(dwells_sec[k])
        for r_idx, r_dwell in rev_dwells.items():
            if 0 <= r_idx < len(full_edges) - 1:
                dwell_map[r_idx] = max(dwell_map.get(r_idx, 0.0), r_dwell)

        edge_dicts = [self.edges[eid] for eid in full_edges]
        total_len = sum(float(e["length_m"]) for e in edge_dicts)
        all_stops = set(stop_indices) | set(rev_dwells.keys())
        min_t = compute_minimum_runtime_sec(
            edge_dicts,
            consist,
            transition_speeds=tr_speeds,
            stop_edge_indices=all_stops,
            dwell_by_index=dwell_map,
        )
        return RoutePlan(
            edge_ids=full_edges,
            block_ids=block_ids,
            stop_edge_indices=stop_indices,
            stop_stations=list(stop_station_ids),
            total_length_m=round(total_len, 2),
            min_runtime_sec=min_t,
        )
