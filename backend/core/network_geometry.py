"""
backend/core/network_geometry.py
Cached loader and spatial polyline indexer for the 149-station / 23,654-edge v2 rail network.
Provides O(log segments) 2D coordinate + heading interpolation for any (edge_id, pos_m).
"""

import json
import math
import re
import threading
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from dispatcher.scenarios import ScenarioBank
from backend.config import GEOMETRY_PATH

_DAY_PREFIX_RE = re.compile(r"^D\d+_")


@dataclass(frozen=True)
class EdgePolyline:
    pts: Tuple[Tuple[float, float], ...]
    cum_len_m: Tuple[float, ...]
    total_len_m: float


class NetworkRepository:
    """Thread-safe singleton holding shared immutable network JSON, geometry, and ScenarioBank."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._bank: Optional[ScenarioBank] = None
        self._geometry: Optional[Dict[str, Any]] = None
        self._edge_polylines: Dict[str, EdgePolyline] = {}
        self._stations_by_id: Dict[str, Dict[str, Any]] = {}
        self._service_meta: Dict[str, Dict[str, str]] = {}

    def get_bank(self) -> ScenarioBank:
        with self._lock:
            if self._bank is None:
                self._bank = ScenarioBank(preload_full=True)
                self._build_indices_locked()
            return self._bank

    def get_geometry(self) -> Dict[str, Any]:
        with self._lock:
            if self._geometry is None:
                with open(GEOMETRY_PATH, "r", encoding="utf-8") as f:
                    self._geometry = json.load(f)
            return self._geometry

    def _build_indices_locked(self) -> None:
        assert self._bank is not None
        net = self._bank.get_network("full")
        self._stations_by_id = {s["id"]: s for s in net.get("stations", [])}

        # Precompute polyline index for all 23,654 directed edges (including _bw)
        polylines: Dict[str, EdgePolyline] = {}
        for eid, ed in net.get("edges", {}).items():
            raw_geom = ed.get("geometry") or []
            if len(raw_geom) < 2:
                fn = net["nodes"].get(ed.get("from_node", ""), {})
                tn = net["nodes"].get(ed.get("to_node", ""), {})
                pts = ((float(fn.get("x", 0.0)), float(fn.get("y", 0.0))), (float(tn.get("x", 0.0)), float(tn.get("y", 0.0))))
            else:
                pts = tuple((float(p[0]), float(p[1])) for p in raw_geom)
            cum: List[float] = [0.0]
            acc = 0.0
            for i in range(1, len(pts)):
                dx = pts[i][0] - pts[i - 1][0]
                dy = pts[i][1] - pts[i - 1][1]
                acc += math.hypot(dx, dy)
                cum.append(acc)
            polylines[eid] = EdgePolyline(pts=pts, cum_len_m=tuple(cum), total_len_m=max(1e-3, acc))
        self._edge_polylines = polylines

        # Cache static commercial metadata per service for telemetry enrichment
        tt, _ = self._bank.get_master_timetable()
        meta: Dict[str, Dict[str, str]] = {}
        for svc in tt:
            tn = str(svc["train_number"])
            meta[tn] = {
                "train_name": str(svc.get("train_name", tn)),
                "corridor": str(svc.get("corridor", "")),
                "service_type": str(svc.get("service_type", "revenue")),
            }
        self._service_meta = meta

    def get_service_meta(self, train_number: str) -> Dict[str, str]:
        if not self._service_meta:
            self.get_bank()
        base_tn = _DAY_PREFIX_RE.sub("", str(train_number))
        meta = self._service_meta.get(
            base_tn,
            {"train_name": base_tn, "corridor": "", "service_type": "revenue"},
        )
        return {**meta, "commercial_number": base_tn}

    def get_station(self, station_id: str) -> Optional[Dict[str, Any]]:
        if not self._stations_by_id:
            self.get_bank()
        return self._stations_by_id.get(station_id)

    def get_edge_info(self, edge_id: str) -> Optional[Dict[str, Any]]:
        bank = self.get_bank()
        net = bank.get_network("full")
        ed = net.get("edges", {}).get(edge_id)
        if ed is None:
            return None
        return {
            "edge_id": edge_id,
            "reverse_edge_id": ed.get("reverse_edge_id"),
            "from_node": ed.get("from_node"),
            "to_node": ed.get("to_node"),
            "track_class": ed.get("track_class"),
            "role": ed.get("role"),
            "region_id": ed.get("region_id"),
            "corridor_id": ed.get("corridor_id"),
            "station_id": ed.get("station_id"),
            "platform_id": ed.get("platform_id"),
            "junction_id": ed.get("junction_id"),
            "length_m": round(float(ed.get("length_m", 0.0)), 2),
            "speed_kmh": round(float(ed.get("max_speed_mps", 0.0)) * 3.6, 1),
            "electrification": ed.get("electrification", "none"),
            "structure": ed.get("structure", "at_grade"),
            "signal_system": ed.get("signal_system"),
            "nominal_direction": bool(ed.get("nominal_direction", True)),
            "is_terminal_platform": bool(ed.get("is_terminal_platform", False)),
            "geometry": ed.get("geometry", []),
        }

    def interpolate_edge_pose(self, edge_id: str, dist_on_edge_m: float, edge_length_m: float) -> Tuple[float, float, float]:
        """Returns (x, y, heading_deg) in world coordinates along `edge_id`."""
        if not self._edge_polylines:
            self.get_bank()
        poly = self._edge_polylines.get(edge_id)
        if poly is None or len(poly.pts) < 2:
            return 0.0, 0.0, 0.0

        frac = max(0.0, min(1.0, dist_on_edge_m / max(1e-3, edge_length_m)))
        target_s = frac * poly.total_len_m
        cum = poly.cum_len_m
        pts = poly.pts

        # Linear scan is faster than bisect for short polylines (typically 2-8 points)
        seg_idx = 0
        n_segs = len(pts) - 1
        while seg_idx < n_segs - 1 and cum[seg_idx + 1] < target_s:
            seg_idx += 1

        s0 = cum[seg_idx]
        s1 = cum[seg_idx + 1]
        seg_len = max(1e-6, s1 - s0)
        alpha = max(0.0, min(1.0, (target_s - s0) / seg_len))
        x0, y0 = pts[seg_idx]
        x1, y1 = pts[seg_idx + 1]
        x = x0 + (x1 - x0) * alpha
        y = y0 + (y1 - y0) * alpha
        angle_deg = math.degrees(math.atan2(y1 - y0, x1 - x0))
        return x, y, angle_deg


network_repo = NetworkRepository()


def parse_network_geometry() -> Dict[str, Any]:
    """Pre-loads both network geometry and full rail graph into shared memory."""
    network_repo.get_bank()
    return network_repo.get_geometry()
