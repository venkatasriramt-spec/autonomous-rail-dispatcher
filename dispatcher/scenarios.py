"""
dispatcher/scenarios.py
Reproducible training, validation, and zero-shot test scenario generator.
Covers:
  - Unperturbed & perturbed regional slices (train / val / test zero-shot splits)
  - Dense mixed-priority overtake & single-track meet episodes (with multi-stop + chained rakes)
  - Master timetable windows (morning peak, midday freight, evening peak, cross-midnight NightJet)
  - Mid-episode stochastic delays & train mechanical breakdowns.
"""

import json
import os
import random
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from tracks.scripts.rail_engine.perturbations import (
    PerturbationConfig,
    PerturbationReport,
    apply_procedural_perturbations,
)
from trains.scripts.generate_master_timetable import generate_episode_timetable
from trains.sim.network_graph import RailGraph

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRACKS_DATA_DIR = os.path.join(ROOT_DIR, "tracks", "network_data")
SLICES_DIR = os.path.join(TRACKS_DATA_DIR, "slices")
TRAINS_DATA_DIR = os.path.join(ROOT_DIR, "trains", "data")


@dataclass
class EpisodeSpec:
    name: str
    net_dict: Dict[str, Any]
    rolling_stock: Dict[str, Dict[str, Any]]
    services: List[Dict[str, Any]]
    rakes: Optional[List[Dict[str, Any]]]
    chain_rakes: bool
    start_sec: float
    horizon_sec: float
    dt_sec: float = 2.0
    deadlock_timeout_sec: float = 900.0
    initial_delays: Dict[str, float] = field(default_factory=dict)
    scheduled_breakdowns: List[Tuple[float, str, float]] = field(default_factory=list)
    perturbation_seed: Optional[int] = None


class ScenarioBank:
    """Loads networks/timetables once and caches perturbed graphs for fast RL resets."""

    def __init__(self, preload_full: bool = False) -> None:
        with open(os.path.join(TRAINS_DATA_DIR, "rolling_stock_types.json"), "r", encoding="utf-8") as f:
            self.rolling_stock: Dict[str, Dict[str, Any]] = json.load(f)

        self._nets: Dict[str, Dict[str, Any]] = {}
        self._perturbed_cache: Dict[Tuple[str, int, str], Dict[str, Any]] = {}
        self._master_tt: Optional[List[Dict[str, Any]]] = None
        self._master_rakes: Optional[List[Dict[str, Any]]] = None

        if preload_full:
            self.get_network("full")
            self.get_master_timetable()

    def get_network(self, key: str) -> Dict[str, Any]:
        if key not in self._nets:
            if key == "full":
                path = os.path.join(TRACKS_DATA_DIR, "rail_network.json")
            else:
                path = os.path.join(SLICES_DIR, f"{key}.json")
            with open(path, "r", encoding="utf-8") as f:
                self._nets[key] = json.load(f)
        return self._nets[key]

    def get_master_timetable(self) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        if self._master_tt is None or self._master_rakes is None:
            with open(os.path.join(TRAINS_DATA_DIR, "timetable.json"), "r", encoding="utf-8") as f:
                self._master_tt = json.load(f)
            with open(os.path.join(TRAINS_DATA_DIR, "rakes_roster.json"), "r", encoding="utf-8") as f:
                self._master_rakes = json.load(f)
        return self._master_tt, self._master_rakes

    def get_perturbed_network(
        self,
        net_key: str,
        seed: int,
        severity: str = "medium",
    ) -> Dict[str, Any]:
        ckey = (net_key, int(seed), severity)
        if ckey in self._perturbed_cache:
            return self._perturbed_cache[ckey]

        base = self.get_network(net_key)
        if severity == "none":
            self._perturbed_cache[ckey] = base
            return base
        elif severity == "light":
            cfg = PerturbationConfig(
                seed=seed,
                single_track_outage_prob=0.06,
                quad_downgrade_prob=0.08,
                tsr_prob=0.10,
                platform_outage_prob=0.05,
                ensure_station_connectivity=True,
            )
        elif severity == "heavy":
            cfg = PerturbationConfig(
                seed=seed,
                single_track_outage_prob=0.18,
                quad_downgrade_prob=0.22,
                tsr_prob=0.25,
                platform_outage_prob=0.12,
                ensure_station_connectivity=True,
            )
        else:  # medium
            cfg = PerturbationConfig(
                seed=seed,
                single_track_outage_prob=0.12,
                quad_downgrade_prob=0.15,
                tsr_prob=0.18,
                platform_outage_prob=0.08,
                ensure_station_connectivity=True,
            )

        pnet, _ = apply_procedural_perturbations(base, cfg)
        self._perturbed_cache[ckey] = pnet
        return pnet

    def build_slice_episode(
        self,
        slice_name: str,
        seed: int,
        severity: str = "medium",
        num_passenger: int = 20,
        num_freight: int = 8,
        window_hours: float = 2.5,
        horizon_hours: float = 4.0,
        inject_disruptions: bool = True,
        dt_sec: float = 2.0,
    ) -> EpisodeSpec:
        """
        Generates nominal episode services on the UNPERTURBED slice graph, then applies
        perturbations + delays + breakdowns so the AI dispatcher must resolve conflicts,
        reroute around outages, reassign platforms, and pace speeds dynamically.
        """
        base_net = self.get_network(slice_name)
        start_sec = 25200.0  # 07:00
        services = generate_episode_timetable(
            base_net,
            self.rolling_stock,
            seed=seed,
            window_start_sec=start_sec,
            window_hours=window_hours,
            num_passenger_services=num_passenger,
            num_adhoc_freight=num_freight,
        )
        pnet = self.get_perturbed_network(slice_name, seed=seed, severity=severity)

        rng = random.Random(seed + 1009)
        initial_delays: Dict[str, float] = {}
        breakdowns: List[Tuple[float, str, float]] = []
        if inject_disruptions and services:
            for svc in services:
                if rng.random() < 0.25:
                    initial_delays[svc["train_number"]] = round(rng.uniform(60.0, 360.0), 1)
            cand_bd = [s for s in services if s["service_class"] != "HighSpeed"] or services
            n_bd = 1 if len(cand_bd) >= 6 else 0
            if severity == "heavy" and len(cand_bd) >= 12:
                n_bd = 2
            for svc in rng.sample(cand_bd, min(n_bd, len(cand_bd))):
                dep = svc["departure_day_offset"] * 86400.0 + svc["departure_sec"]
                bd_time = dep + rng.uniform(120.0, 480.0)
                bd_dur = rng.uniform(180.0, 420.0)
                breakdowns.append((bd_time, svc["train_number"], bd_dur))

        max_arr = start_sec + horizon_hours * 3600.0
        for s in services:
            arr = s.get("arrival_day_offset", 0) * 86400.0 + float(s.get("arrival_sec", start_sec))
            if arr + 3600.0 > max_arr:
                max_arr = arr + 3600.0
        eff_start = start_sec - 120.0
        eff_horizon = max(horizon_hours * 3600.0, max_arr - eff_start)

        return EpisodeSpec(
            name=f"{slice_name}_s{seed}_{severity}",
            net_dict=pnet,
            rolling_stock=self.rolling_stock,
            services=services,
            rakes=None,
            chain_rakes=False,
            start_sec=eff_start,
            horizon_sec=eff_horizon,
            dt_sec=dt_sec,
            initial_delays=initial_delays,
            scheduled_breakdowns=breakdowns,
            perturbation_seed=seed if severity != "none" else None,
        )

    def build_master_window_episode(
        self,
        window_name: str = "morning_peak",
        seed: int = 42,
        severity: str = "medium",
        inject_disruptions: bool = True,
        dt_sec: float = 2.0,
        max_rakes: Optional[int] = None,
    ) -> EpisodeSpec:
        """
        Extracts a realistic persistent-rake operational window from the master 1,060-service
        national timetable (including ECS pullouts, revenue runs, pocket shunts, and ECS returns).
        """
        tt, rakes = self.get_master_timetable()
        windows = {
            "morning_peak": (21600.0, 32400.0, 5.5),   # 06:00 - 09:00 departures, 5.5h horizon
            "midday_freight": (39600.0, 50400.0, 5.5), # 11:00 - 14:00 departures
            "evening_peak": (59400.0, 70200.0, 5.5),   # 16:30 - 19:30 departures
            "night_owl": (79200.0, 97200.0, 7.0),      # 22:00 - 03:00 cross-midnight NightJet & Owl S-Bahn
            "full_24h": (0.0, 86400.0, 28.0),          # Full 24h day-0 cycle + tail recovery
        }
        w_start, w_end, horizon_h = windows[window_name]

        # Include complete rake chains whose first leg or active legs overlap [w_start, w_end]
        svc_by_num = {s["train_number"]: s for s in tt}
        selected_svcs: List[Dict[str, Any]] = []
        selected_rakes: List[Dict[str, Any]] = []
        for rk in rakes:
            chain = [svc_by_num[tn] for tn in rk["service_numbers"] if tn in svc_by_num]
            in_win = [
                s for s in chain
                if w_start <= (s["departure_day_offset"] * 86400.0 + s["departure_sec"]) <= w_end
            ]
            if not in_win:
                continue
            if window_name == "full_24h":
                sub_chain = [
                    s for s in chain
                    if (s["departure_day_offset"] * 86400.0 + s["departure_sec"]) <= 90000.0
                ]
            else:
                # Take contiguous legs starting from first leg in window (so pullout/turnaround stay consistent)
                first_idx = chain.index(in_win[0])
                sub_chain = [
                    s for s in chain[first_idx:]
                    if (s["departure_day_offset"] * 86400.0 + s["departure_sec"]) <= w_end + 3600.0
                ]
            if sub_chain:
                selected_svcs.extend(sub_chain)
                rk_copy = dict(rk)
                rk_copy["service_numbers"] = [s["train_number"] for s in sub_chain]
                selected_rakes.append(rk_copy)

        if max_rakes is not None and len(selected_rakes) > max_rakes:
            rng_rk = random.Random(seed + 55)
            chosen_rks = rng_rk.sample(selected_rakes, max_rakes)
            chosen_ids = {tn for rk in chosen_rks for tn in rk["service_numbers"]}
            selected_rakes = chosen_rks
            selected_svcs = [s for s in selected_svcs if s["train_number"] in chosen_ids]

        pnet = self.get_perturbed_network("full", seed=seed, severity=severity)
        rng = random.Random(seed + 2027)
        initial_delays: Dict[str, float] = {}
        breakdowns: List[Tuple[float, str, float]] = []
        if inject_disruptions and selected_svcs:
            rev_svcs = [s for s in selected_svcs if s.get("service_type") == "revenue"]
            for s in rev_svcs:
                if rng.random() < 0.15:
                    initial_delays[s["train_number"]] = round(rng.uniform(60.0, 300.0), 1)
            for s in rng.sample(rev_svcs, min(2, len(rev_svcs))):
                dep = s["departure_day_offset"] * 86400.0 + s["departure_sec"]
                breakdowns.append((dep + rng.uniform(180.0, 600.0), s["train_number"], rng.uniform(180.0, 360.0)))

        return EpisodeSpec(
            name=f"master_{window_name}_s{seed}_{severity}",
            net_dict=pnet,
            rolling_stock=self.rolling_stock,
            services=selected_svcs,
            rakes=selected_rakes,
            chain_rakes=True,
            start_sec=max(0.0, w_start - 120.0),
            horizon_sec=horizon_h * 3600.0,
            dt_sec=dt_sec,
            initial_delays=initial_delays,
            scheduled_breakdowns=breakdowns,
            perturbation_seed=seed if severity != "none" else None,
        )

    def build_full_timetable_day(
        self,
        day_name: str = "mon",
        seed: Optional[int] = None,
        severity: Optional[str] = None,
        dt_sec: float = 4.0,
    ) -> EpisodeSpec:
        """
        Builds a full 60-hour multi-day whole-timetable simulation for a given day of week
        ('mon'..'sun'), filtering weekday-only ('Mon-Fri') services on weekends and covering
        all 149 stations, 1,060/1,032 services, and 122/116 chained physical rakes.
        """
        day_defaults: Dict[str, Tuple[str, str, int, float, int]] = {
            "mon": ("Monday Nominal Full", "none", 1001, 0.0, 0),
            "tue": ("Tuesday Light Ops", "light", 1002, 0.10, 3),
            "wed": ("Wednesday Medium Disruption", "medium", 1003, 0.15, 5),
            "thu": ("Thursday Corridor Stress", "medium", 1004, 0.15, 5),
            "fri": ("Friday Heavy Rush", "heavy", 1005, 0.20, 7),
            "sat": ("Saturday Daily Schedule", "light", 1006, 0.10, 3),
            "sun": ("Sunday Engineering Works", "medium", 1007, 0.15, 4),
        }
        key = day_name.strip().lower()[:3]
        if key not in day_defaults:
            raise ValueError(f"Unknown day_name '{day_name}'; expected mon..sun")

        label, def_sev, def_seed, delay_prob, n_bd = day_defaults[key]
        eff_sev = severity if severity is not None else def_sev
        eff_seed = int(seed if seed is not None else def_seed)
        is_weekend = key in ("sat", "sun")

        tt, rakes = self.get_master_timetable()
        if is_weekend:
            selected_svcs = [s for s in tt if "Mon-Fri" not in s.get("service_days", [])]
            kept_nums = {s["train_number"] for s in selected_svcs}
            selected_rakes = []
            for rk in rakes:
                sub_nums = [tn for tn in rk["service_numbers"] if tn in kept_nums]
                if sub_nums:
                    rk_copy = dict(rk)
                    rk_copy["service_numbers"] = sub_nums
                    selected_rakes.append(rk_copy)
        else:
            selected_svcs = tt
            selected_rakes = rakes

        pnet = self.get_perturbed_network("full", seed=eff_seed, severity=eff_sev)
        initial_delays: Dict[str, float] = {}
        breakdowns: List[Tuple[float, str, float]] = []
        if eff_sev != "none" and selected_svcs:
            rng = random.Random(eff_seed + 3137)
            rev_svcs = [s for s in selected_svcs if s.get("service_type") == "revenue"]
            for s in rev_svcs:
                if rng.random() < delay_prob:
                    initial_delays[s["train_number"]] = round(rng.uniform(60.0, 360.0), 1)
            for s in rng.sample(rev_svcs, min(n_bd, len(rev_svcs))):
                dep = s["departure_day_offset"] * 86400.0 + s["departure_sec"]
                breakdowns.append((dep + rng.uniform(180.0, 600.0), s["train_number"], rng.uniform(180.0, 420.0)))

        return EpisodeSpec(
            name=f"{key}_{eff_sev}_s{eff_seed}",
            net_dict=pnet,
            rolling_stock=self.rolling_stock,
            services=selected_svcs,
            rakes=selected_rakes,
            chain_rakes=True,
            start_sec=0.0,
            horizon_sec=60.0 * 3600.0,
            dt_sec=dt_sec,
            deadlock_timeout_sec=1800.0,
            initial_delays=initial_delays,
            scheduled_breakdowns=breakdowns,
            perturbation_seed=eff_seed if eff_sev != "none" else None,
        )

    def build_multi_day_window(
        self,
        start_day: str = "mon",
        start_time_sec: float = 21600.0,
        end_day: str = "tue",
        end_time_sec: float = 21600.0,
        pure_timetable: bool = True,
        seed: Optional[int] = None,
        dt_sec: float = 2.0,
    ) -> Tuple[EpisodeSpec, float, float, int]:
        """
        Builds a continuous multi-day schedule spanning [start_day start_time_sec, end_day end_time_sec],
        supporting week wrap-around (e.g., Sat 18:00 -> Mon 10:00) and chaining all 122 physical rakes
        cleanly across consecutive days.
        Returns (EpisodeSpec, window_start_sec, window_end_sec, day_span).
        """
        days_order = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
        s_key = start_day.strip().lower()[:3]
        e_key = end_day.strip().lower()[:3]
        if s_key not in days_order or e_key not in days_order:
            raise ValueError(f"Expected start_day/end_day in {days_order}; got {start_day} -> {end_day}")

        s_idx = days_order.index(s_key)
        e_idx = days_order.index(e_key)
        s_time = max(0.0, min(86399.0, float(start_time_sec)))
        e_time = max(0.0, min(86399.0, float(end_time_sec)))

        if e_idx > s_idx:
            day_span = e_idx - s_idx
        elif e_idx < s_idx:
            day_span = (7 - s_idx) + e_idx
        else:
            day_span = 0 if e_time > s_time else 7

        window_start_sec = s_time
        window_end_sec = day_span * 86400.0 + e_time

        day_defaults: Dict[str, Tuple[str, int, float, int]] = {
            "mon": ("none", 1001, 0.0, 0),
            "tue": ("light", 1002, 0.10, 3),
            "wed": ("medium", 1003, 0.15, 5),
            "thu": ("medium", 1004, 0.15, 5),
            "fri": ("heavy", 1005, 0.20, 7),
            "sat": ("light", 1006, 0.10, 3),
            "sun": ("medium", 1007, 0.15, 4),
        }
        def_sev, def_seed, delay_prob, n_bd = day_defaults[s_key]
        eff_sev = "none" if pure_timetable else def_sev
        eff_seed = int(seed if seed is not None else def_seed)

        tt, rakes = self.get_master_timetable()
        svc_by_num = {s["train_number"]: s for s in tt}

        tiled_services: List[Dict[str, Any]] = []
        tiled_rakes: List[Dict[str, Any]] = []

        for rk in rakes:
            cycle_days = int(rk.get("cycle_days", 1))
            stride = 2 if cycle_days >= 3 else 1
            base_chain = [svc_by_num[tn] for tn in rk["service_numbers"] if tn in svc_by_num]
            if not base_chain:
                continue

            rk_service_nums: List[str] = []
            for d in range(0, day_span + 1, stride):
                wd_idx = (s_idx + d) % 7
                is_weekend = wd_idx >= 5
                day_legs = [
                    s for s in base_chain
                    if not (is_weekend and "Mon-Fri" in s.get("service_days", []))
                ]
                if not day_legs:
                    continue

                first_dep = (int(day_legs[0].get("departure_day_offset", 0)) + d) * 86400.0 + float(
                    day_legs[0]["departure_sec"]
                )
                if first_dep > window_end_sec + 60.0:
                    continue

                for s in day_legs:
                    orig_tn = str(s["train_number"])
                    new_tn = f"D{d}_{orig_tn}"
                    s_copy = dict(s)
                    s_copy["train_number"] = new_tn
                    s_copy["commercial_number"] = orig_tn
                    s_copy["departure_day_offset"] = int(s.get("departure_day_offset", 0)) + d
                    s_copy["arrival_day_offset"] = int(s.get("arrival_day_offset", 0)) + d
                    s_copy["stops"] = [
                        {
                            **st,
                            "arrival_day_offset": int(st.get("arrival_day_offset", 0)) + d,
                            "departure_day_offset": int(st.get("departure_day_offset", 0)) + d,
                        }
                        for st in s.get("stops", [])
                    ]
                    tiled_services.append(s_copy)
                    rk_service_nums.append(new_tn)

            if rk_service_nums:
                rk_copy = dict(rk)
                rk_copy["service_numbers"] = rk_service_nums
                tiled_rakes.append(rk_copy)

        pnet = self.get_perturbed_network("full", seed=eff_seed, severity=eff_sev)
        initial_delays: Dict[str, float] = {}
        breakdowns: List[Tuple[float, str, float]] = []
        if eff_sev != "none" and tiled_services:
            rng = random.Random(eff_seed + 3137)
            rev_svcs = [s for s in tiled_services if s.get("service_type") == "revenue"]
            for s in rev_svcs:
                if rng.random() < delay_prob:
                    initial_delays[s["train_number"]] = round(rng.uniform(60.0, 360.0), 1)
            for s in rng.sample(rev_svcs, min(n_bd * max(1, day_span), len(rev_svcs))):
                dep = s["departure_day_offset"] * 86400.0 + s["departure_sec"]
                if dep <= window_end_sec:
                    breakdowns.append((dep + rng.uniform(180.0, 600.0), s["train_number"], rng.uniform(180.0, 420.0)))

        spec = EpisodeSpec(
            name=f"{s_key}_{e_key}_{eff_sev}",
            net_dict=pnet,
            rolling_stock=self.rolling_stock,
            services=tiled_services,
            rakes=tiled_rakes,
            chain_rakes=True,
            start_sec=0.0,
            horizon_sec=max(window_end_sec + 7200.0, 60.0 * 3600.0),
            dt_sec=dt_sec,
            deadlock_timeout_sec=1800.0,
            initial_delays=initial_delays,
            scheduled_breakdowns=breakdowns,
            perturbation_seed=eff_seed if eff_sev != "none" else None,
        )
        return spec, window_start_sec, window_end_sec, day_span
