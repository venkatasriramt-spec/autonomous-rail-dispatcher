#!/usr/bin/env python3
"""
plot_network.py
High-resolution visual verification renderer for the Curated Dense National Rail Network.
Reads canonical metadata from network_geometry.json (zero XML parsing or substring hacks),
renders tunnels, bridges, rivers, regions, buffer stops, and includes zoomed inset panels
for Capital Metro and Alpine Gotthard Pass.
"""

import json
import os
import time
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.lines import Line2D
from mpl_toolkits.axes_grid1.inset_locator import inset_axes

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
NETWORK_DATA_DIR = os.path.join(SCRIPT_DIR, "..", "network_data")
GEOM_FILE = os.path.join(NETWORK_DATA_DIR, "network_geometry.json")
OUTPUT_IMG = os.path.join(SCRIPT_DIR, "current_network_preview.png")


def _draw_lanes(ax, lanes, lw_scale: float = 1.0, show_details: bool = False) -> None:
    buckets = {
        "tunnel_casing": {"lines": [], "color": "#94a3b8", "lw": 2.6 * lw_scale, "ls": "--", "alpha": 0.55, "z": 1},
        "bridge_casing": {"lines": [], "color": "#f8fafc", "lw": 3.0 * lw_scale, "ls": "-", "alpha": 0.35, "z": 2},
        "yard": {"lines": [], "color": "#a3e635", "lw": 1.2 * lw_scale, "ls": "-", "alpha": 0.85, "z": 3},
        "passing_loop": {"lines": [], "color": "#bef264", "lw": 1.6 * lw_scale, "ls": "-", "alpha": 0.95, "z": 5},
        "branch": {"lines": [], "color": "#fbbf24", "lw": 1.2 * lw_scale, "ls": "-.", "alpha": 0.88, "z": 3},
        "freight": {"lines": [], "color": "#fb923c", "lw": 1.4 * lw_scale, "ls": "-", "alpha": 0.85, "z": 3},
        "commuter": {"lines": [], "color": "#e879f9", "lw": 1.3 * lw_scale, "ls": "-", "alpha": 0.88, "z": 4},
        "regional": {"lines": [], "color": "#4ade80", "lw": 1.3 * lw_scale, "ls": "-", "alpha": 0.85, "z": 4},
        "regional_fast": {"lines": [], "color": "#38bdf8", "lw": 1.3 * lw_scale, "ls": "-", "alpha": 0.85, "z": 4},
        "high_speed": {"lines": [], "color": "#00f0ff", "lw": 1.9 * lw_scale, "ls": "-", "alpha": 0.95, "z": 5},
        "high_speed_25kv": {"lines": [], "color": "#c084fc", "lw": 2.0 * lw_scale, "ls": "-", "alpha": 0.95, "z": 5},
        "platform": {"lines": [], "color": "#facc15", "lw": 2.0 * lw_scale, "ls": "-", "alpha": 0.95, "z": 6},
        "crossover": {"lines": [], "color": "#f59e0b", "lw": 1.7 * lw_scale, "ls": "-", "alpha": 0.95, "z": 6},
        "pocket": {"lines": [], "color": "#f43f5e", "lw": 1.8 * lw_scale, "ls": "-", "alpha": 0.95, "z": 6},
    }

    for lane in lanes:
        pts = [[p[0], p[1]] for p in lane["coordinates"]]
        if len(pts) < 2:
            continue
        role = lane["role"]
        tc = lane["track_class"]
        struct = lane["structure"]

        if struct == "tunnel":
            buckets["tunnel_casing"]["lines"].append(pts)
        elif struct == "bridge":
            buckets["bridge_casing"]["lines"].append(pts)

        if role == "platform":
            cat = "platform"
        elif role == "yard":
            cat = "yard"
        elif role == "pocket":
            cat = "pocket"
        elif role == "crossover":
            cat = "crossover"
        elif role == "passing_loop":
            cat = "passing_loop"
        elif tc in ("branch", "freight_diesel"):
            cat = "branch"
        elif tc in buckets:
            cat = tc
        else:
            cat = "regional"
        buckets[cat]["lines"].append(pts)

    for bname, b in buckets.items():
        if not b["lines"]:
            continue
        if not show_details and bname in ("crossover", "yard", "pocket") and lw_scale < 1.0:
            pass
        lc = LineCollection(
            b["lines"], colors=b["color"], linewidths=b["lw"],
            linestyles=b["ls"], alpha=b["alpha"], zorder=b["z"],
        )
        ax.add_collection(lc)


def render_preview(geom_path: str = GEOM_FILE, out_img: str = OUTPUT_IMG) -> None:
    t0 = time.time()
    with open(geom_path, "r", encoding="utf-8") as f:
        data = json.load(f)

def _populate_preview_figure(ax, data: Dict[str, Any]) -> None:
    stations = data["stations"]
    lanes = data["lanes"]
    bufs = data.get("buffer_stops", [])
    rivers = data.get("rivers", {})

    ax.set_facecolor("#060913")

    # Rivers background
    for rname, rpts in rivers.items():
        rxs = [p[0] for p in rpts]
        rys = [p[1] for p in rpts]
        ax.plot(rxs, rys, color="#0ea5e9", linewidth=4.5, alpha=0.22, zorder=0)

    _draw_lanes(ax, lanes, lw_scale=1.0, show_details=True)

    # Buffer stops
    if bufs:
        ax.scatter(
            [b["x"] for b in bufs], [b["y"] for b in bufs],
            color="#e11d48", s=16, marker="s", edgecolor="#ffffff", linewidth=0.4, zorder=7,
        )

    # Stations by tier
    by_tier = {"megacity": [], "regional_city": [], "town": [], "commuter_halt": [], "freight_yard": []}
    for s in stations:
        by_tier.setdefault(s["tier"], []).append(s)

    if by_tier["commuter_halt"]:
        ax.scatter([s["x"] for s in by_tier["commuter_halt"]], [s["y"] for s in by_tier["commuter_halt"]],
                   color="#e879f9", s=18, alpha=0.9, zorder=7)
    if by_tier["town"]:
        ax.scatter([s["x"] for s in by_tier["town"]], [s["y"] for s in by_tier["town"]],
                   color="#facc15", s=24, alpha=0.92, zorder=7)
    if by_tier["freight_yard"]:
        ax.scatter([s["x"] for s in by_tier["freight_yard"]], [s["y"] for s in by_tier["freight_yard"]],
                   color="#fb923c", s=65, marker="D", edgecolor="#ffffff", linewidth=0.8, zorder=8)
        for s in by_tier["freight_yard"]:
            ax.text(s["x"], s["y"] - 1800, s["id"], color="#fed7aa", fontsize=6.5, fontweight="bold",
                    ha="center", va="top", zorder=9)
    if by_tier["regional_city"]:
        ax.scatter([s["x"] for s in by_tier["regional_city"]], [s["y"] for s in by_tier["regional_city"]],
                   color="#38bdf8", s=70, edgecolor="#ffffff", linewidth=1.0, zorder=8)
    if by_tier["megacity"]:
        ax.scatter([s["x"] for s in by_tier["megacity"]], [s["y"] for s in by_tier["megacity"]],
                   color="#f43f5e", s=150, edgecolor="#ffffff", linewidth=1.6, zorder=9)
        for s in by_tier["megacity"]:
            ax.text(s["x"], s["y"] + 2300, s["name"], color="#ffffff", fontsize=8.0, fontweight="bold",
                    ha="center", va="bottom", zorder=10,
                    bbox=dict(boxstyle="round,pad=0.2", facecolor="#9f1239", edgecolor="#fda4af", alpha=0.9))

    # Region labels (positioned clear of upper-left legend & zoom insets)
    region_anchors = {
        "ALPINE HIGHLANDS\n(Held-Out Test)": (-44000, 86000),
        "NORTH MARITIME": (5000, 84000),
        "WEST INDUSTRIAL": (-82000, 5000),
        "CAPITAL METRO": (-8000, 14500),
        "SOUTH-EAST DELTA\n(25kV Border East)": (72000, 34000),
    }
    for label, (rx, ry) in region_anchors.items():
        ax.text(rx, ry, label, color="#64748b", fontsize=11, fontweight="bold", ha="center", alpha=0.7, zorder=2)

    # Zoom Inset 1: Capital Central & Ringbahn
    ax_cap = inset_axes(ax, width="24%", height="24%", loc="lower left", borderpad=2.2)
    ax_cap.set_facecolor("#090f1e")
    _draw_lanes(ax_cap, lanes, lw_scale=0.85, show_details=True)
    ax_cap.set_xlim(-34000, 22000)
    ax_cap.set_ylim(-27000, 20000)
    ax_cap.set_aspect("equal")
    ax_cap.set_title("Zoom: Capital Metro Turmbahnhöfe & Ringbahn", color="#f8fafc", fontsize=9, fontweight="bold")
    ax_cap.tick_params(colors="#475569", labelsize=6)
    for sp in ax_cap.spines.values():
        sp.set_color("#38bdf8")

    # Zoom Inset 2: Alpine Gotthard Base Tunnel vs Single-Track Panorama Pass
    ax_alp = inset_axes(ax, width="24%", height="24%", loc="upper right", borderpad=2.2)
    ax_alp.set_facecolor("#090f1e")
    _draw_lanes(ax_alp, lanes, lw_scale=0.95, show_details=True)
    ax_alp.set_xlim(-82000, -48000)
    ax_alp.set_ylim(38000, 76000)
    ax_alp.set_aspect("equal")
    ax_alp.set_title("Zoom: Gotthard Base Tunnel & Panorama Passing Loops", color="#f8fafc", fontsize=9, fontweight="bold")
    ax_alp.tick_params(colors="#475569", labelsize=6)
    for sp in ax_alp.spines.values():
        sp.set_color("#00f0ff")

    legend_elements = [
        Line2D([0], [0], color="#00f0ff", lw=2.5, label="High-Speed Trunk (300 km/h, 15kV AC, ETCS L2)"),
        Line2D([0], [0], color="#c084fc", lw=2.5, label="International High-Speed Border (300 km/h, 25kV AC)"),
        Line2D([0], [0], color="#38bdf8", lw=2.0, label="Regional Fast / Quad Slow Lines (160 km/h)"),
        Line2D([0], [0], color="#4ade80", lw=2.0, label="Regional Mainlines & Alpine Panorama Pass (120 km/h)"),
        Line2D([0], [0], color="#e879f9", lw=2.0, label="S-Bahn & Ringbahn Commuter Lines (100 km/h)"),
        Line2D([0], [0], color="#fb923c", lw=2.0, label="GAR Heavy Freight Corridors (100 km/h, 12,000 t)"),
        Line2D([0], [0], color="#fbbf24", lw=2.0, ls="-.", label="Non-Electrified Diesel Branches & Ore Spurs"),
        Line2D([0], [0], color="#bef264", lw=2.5, label="Single-Track Passing Loops (Ausweichstellen)"),
        Line2D([0], [0], color="#facc15", lw=2.5, label="Flat Station Platforms (0% grade)"),
        Line2D([0], [0], color="#94a3b8", lw=2.5, ls="--", label="Tunnels (Gotthard Base Tunnel / Subsurface)"),
        Line2D([0], [0], color="#f8fafc", lw=3.0, alpha=0.5, label="Flyover Bridges & River Viaducts"),
    ]
    ax.legend(handles=legend_elements, loc="upper left", facecolor="#0b1120", edgecolor="#334155",
              labelcolor="#f1f5f9", fontsize=8.5, framealpha=0.94)

    ax.set_title(
        f"Curated Dense National Rail Infrastructure [{data['num_stations']} Stations | {data['num_junctions']} Flying Wyes | {data['num_edges']:,} Directed Edges]\n"
        f"[5-Region Subgraph Slicing | Grade-Separated Flyovers | Single-Track Passing Loops | 15kV/25kV/Diesel]",
        color="#f8fafc", fontsize=15, fontweight="bold", pad=16,
    )
    ax.set_aspect("equal", "box")
    ax.autoscale()
    ax.grid(True, color="#1e293b", linestyle="--", alpha=0.4)
    ax.tick_params(colors="#64748b", labelsize=8)
    for sp in ax.spines.values():
        sp.set_color("#334155")


def render_preview(geom_file: str = GEOM_FILE, out_img: str = OUTPUT_IMG) -> None:
    t0 = time.time()
    with open(geom_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    fig, ax = plt.subplots(figsize=(24, 22), dpi=220)
    try:
        _populate_preview_figure(ax, data)
        fig.subplots_adjust(left=0.04, right=0.98, top=0.92, bottom=0.05)
        fig.savefig(out_img, facecolor="#060913", edgecolor="none")
    finally:
        plt.close(fig)
    print(f"[+] Rendered preview in {time.time() - t0:.2f}s to {out_img}")


if __name__ == "__main__":
    render_preview()
