import xml.etree.ElementTree as ET
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.lines import Line2D
import os
import json
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
NETWORK_DATA_DIR = os.path.join(SCRIPT_DIR, '..', 'network_data')
EDG_FILE = os.path.join(NETWORK_DATA_DIR, 'dense_network.edg.xml')
NOD_FILE = os.path.join(NETWORK_DATA_DIR, 'dense_network.nod.xml')
JSON_FILE = os.path.join(NETWORK_DATA_DIR, 'railway_graph.json')
OUTPUT_IMG = os.path.join(SCRIPT_DIR, 'current_network_preview.png')

t0 = time.time()

# 1. Load authoritative graph metadata
if not os.path.exists(JSON_FILE):
    raise FileNotFoundError(f"Authoritative graph metadata not found at {JSON_FILE}")

try:
    with open(JSON_FILE, 'r', encoding='utf-8') as f:
        meta = json.load(f)
except Exception as e:
    raise RuntimeError(f"Failed to read or parse authoritative metadata {JSON_FILE}: {e}")

stations_meta = meta.get('stations', [])
if not stations_meta:
    raise ValueError(f"No station metadata found in {JSON_FILE}; station layer cannot be rendered.")

num_stns = meta.get('num_stations', len(stations_meta))
num_corrs = meta.get('num_corridors', len(meta.get('corridors', [])))

# 2. Parse node coordinates and buffer stops for geometry lookup and rendering
node_coords = {}
buf_xs, buf_ys = [], []
if os.path.exists(NOD_FILE):
    for event, elem in ET.iterparse(NOD_FILE, events=('end',)):
        if elem.tag == 'node':
            nid = elem.get('id', '')
            nx = float(elem.get('x', 0.0))
            ny = float(elem.get('y', 0.0))
            node_coords[nid] = (nx, ny)
            if 'buf' in nid:
                buf_xs.append(nx)
                buf_ys.append(ny)
            elem.clear()

print(f"[*] Starting high-performance render for {num_stns} stations and {num_corrs} corridors...")
fig, ax = plt.subplots(figsize=(24, 24), dpi=220)
ax.set_facecolor('#060913')

# 3. Group polyline segments by track category for batch LineCollection rendering
category_lines = {
    'hs': {'lines': [], 'color': '#00f0ff', 'lw': 1.6, 'alpha': 0.90, 'zorder': 4},
    'thru': {'lines': [], 'color': '#38bdf8', 'lw': 1.8, 'alpha': 0.95, 'zorder': 4},
    'plat': {'lines': [], 'color': '#facc15', 'lw': 1.8, 'alpha': 0.95, 'zorder': 4},
    'crossover': {'lines': [], 'color': '#f59e0b', 'lw': 2.0, 'alpha': 1.0, 'zorder': 5},
    'passing_loop': {'lines': [], 'color': '#a3e635', 'lw': 2.2, 'alpha': 1.0, 'zorder': 5},
    'pocket': {'lines': [], 'color': '#f43f5e', 'lw': 2.2, 'alpha': 1.0, 'zorder': 5},
    'commuter': {'lines': [], 'color': '#e879f9', 'lw': 1.2, 'alpha': 0.85, 'zorder': 3},
    'regional': {'lines': [], 'color': '#4ade80', 'lw': 1.2, 'alpha': 0.80, 'zorder': 3},
    'yard': {'lines': [], 'color': '#fb923c', 'lw': 1.3, 'alpha': 0.85, 'zorder': 2},
    'spur': {'lines': [], 'color': '#a855f7', 'lw': 1.0, 'alpha': 0.75, 'zorder': 2},
}

print(f"[*] Stream parsing {os.path.basename(EDG_FILE)} ({os.path.getsize(EDG_FILE):,} bytes)...")
edge_count = 0
for event, elem in ET.iterparse(EDG_FILE, events=('end',)):
    if elem.tag == 'edge':
        eid = elem.get('id', '')
        shape = elem.get('shape', '')
        if shape:
            pts = [list(map(float, p.split(',')[:2])) for p in shape.split()]
        else:
            frm = elem.get('from', '')
            to = elem.get('to', '')
            if frm in node_coords and to in node_coords:
                pts = [list(node_coords[frm]), list(node_coords[to])]
            else:
                pts = []

        if len(pts) >= 2:
            if 'pocket' in eid:
                cat = 'pocket'
            elif 'siding' in eid or 'lead' in eid:
                cat = 'passing_loop'
            elif 'xov' in eid:
                cat = 'crossover'
            elif 'fast' in eid or 'c1_' in eid or 'bypass' in eid:
                cat = 'hs'
            elif 'thru' in eid:
                cat = 'thru'
            elif 'plat' in eid:
                cat = 'plat'
            elif 'yard' in eid:
                cat = 'yard'
            elif 'commuter' in eid:
                cat = 'commuter'
            elif 'slow' in eid or any(k in eid for k in ['c2_', 'c3_', 'c4_', 'corridor_', 'mesh_']):
                cat = 'regional'
            else:
                cat = 'spur'

            category_lines[cat]['lines'].append(pts)
            edge_count += 1
        elem.clear()

print(f"[*] Parsed {edge_count:,} track segments in {time.time() - t0:.1f}s. Adding hardware-accelerated LineCollections...")
for cat_name, cat_data in category_lines.items():
    if cat_data['lines']:
        lc = LineCollection(
            cat_data['lines'],
            colors=cat_data['color'],
            linewidths=cat_data['lw'],
            alpha=cat_data['alpha'],
            zorder=cat_data['zorder']
        )
        ax.add_collection(lc)

# 4. Render buffer stops
if buf_xs:
    ax.scatter(buf_xs, buf_ys, color='#e11d48', s=14, marker='s', edgecolor='#ffffff', linewidth=0.4, zorder=6)

# 4. Plot hierarchical settlements from metadata
megacity_xs, megacity_ys, megacity_labels = [], [], []
regcity_xs, regcity_ys, regcity_labels = [], [], []
town_xs, town_ys = [], []
commuter_xs, commuter_ys = [], []
yard_xs, yard_ys = [], []

for s in stations_meta:
    tier = s.get('tier', 'town')
    x, y, name = s['x'], s['y'], s['name']

    if tier == 'megacity':
        megacity_xs.append(x); megacity_ys.append(y); megacity_labels.append((x, y, name))
    elif tier == 'regional_city':
        regcity_xs.append(x); regcity_ys.append(y); regcity_labels.append((x, y, name))
    elif tier == 'commuter_halt':
        commuter_xs.append(x); commuter_ys.append(y)
    elif tier == 'freight_yard':
        yard_xs.append(x); yard_ys.append(y)
    else:
        town_xs.append(x); town_ys.append(y)

if commuter_xs:
    ax.scatter(commuter_xs, commuter_ys, color='#e879f9', s=12, alpha=0.85, zorder=5)
if town_xs:
    ax.scatter(town_xs, town_ys, color='#facc15', s=16, alpha=0.90, zorder=5)
if yard_xs:
    ax.scatter(yard_xs, yard_ys, color='#fb923c', s=35, marker='D', edgecolor='#ffffff', linewidth=0.7, zorder=6)

if regcity_xs:
    ax.scatter(regcity_xs, regcity_ys, color='#38bdf8', s=65, edgecolor='#ffffff', linewidth=1.1, zorder=6)
    # Label top regional cities, prioritizing major interchanges and Ringkreuz hubs
    priority_labels = [l for l in regcity_labels if any(k in l[2] for k in ["Ringkreuz", "Interchange", "Crossroads", "Gateway", "Grand"])]
    other_labels = [l for l in regcity_labels if l not in priority_labels]
    for x, y, name in (priority_labels + other_labels)[:40]:
        ax.text(x, y + 2000, name, color='#e0f2fe', fontsize=7.0, fontweight='bold', ha='center', va='bottom', zorder=7,
                bbox=dict(boxstyle='round,pad=0.2', facecolor='#0369a1', edgecolor='#38bdf8', alpha=0.85))

if megacity_xs:
    ax.scatter(megacity_xs, megacity_ys, color='#f43f5e', s=140, edgecolor='#ffffff', linewidth=1.6, zorder=7)
    for x, y, name in megacity_labels:
        ax.text(x, y + 2800, name, color='#ffffff', fontsize=8.5, fontweight='bold', ha='center', va='bottom', zorder=8,
                bbox=dict(boxstyle='round,pad=0.25', facecolor='#be123c', edgecolor='#ffffff', alpha=0.92))

print(f"[*] Visualized: {len(megacity_xs)} Megacities, {len(regcity_xs)} Regional Cities, {len(town_xs)} Towns, {len(commuter_xs)} S-Bahn Halts, {len(yard_xs)} Freight Yards.")

# 5. Legend
legend_elements = [
    Line2D([0], [0], color='#00f0ff', lw=2.5, label='High-Speed Express Trunk (300 km/h, Continuous 4-Track)'),
    Line2D([0], [0], color='#4ade80', lw=2, label='Regional Mainlines & Country Mesh (120-160 km/h)'),
    Line2D([0], [0], color='#e879f9', lw=2, label='Metropolitan S-Bahn Commuter Radial Rings (100 km/h)'),
    Line2D([0], [0], color='#38bdf8', lw=2.5, label='Station Express Through-Tracks (300/120 km/h)'),
    Line2D([0], [0], color='#facc15', lw=2.5, label='Station Passenger Platforms & Stopping Loops (50 km/h)'),
    Line2D([0], [0], color='#fb923c', lw=2, label='Classification Yards, Stabling & Logistics Bowls (20 km/h)'),
    Line2D([0], [0], color='#f59e0b', lw=3, label='Universal Crossover Interlockings (160/80 km/h)'),
    Line2D([0], [0], color='#a3e635', lw=3, label='Freight Passing Loops (Überholgleis, 60 km/h)'),
    Line2D([0], [0], color='#f43f5e', lw=3, label='Terminal Turn-Around Pocket Tracks (50 km/h)'),
    Line2D([0], [0], marker='s', color='w', markerfacecolor='#e11d48', markersize=7, label='Dead-End Buffer Stops (Kopfmachen)', linestyle='None'),
    Line2D([0], [0], marker='o', color='w', markerfacecolor='#f43f5e', markersize=10, label=f'Tier 1: Megacity Hubs ({len(megacity_xs)} stations)', linestyle='None'),
    Line2D([0], [0], marker='o', color='w', markerfacecolor='#38bdf8', markersize=7, label=f'Tier 2: Regional Cities ({len(regcity_xs)} stations)', linestyle='None'),
    Line2D([0], [0], marker='o', color='w', markerfacecolor='#facc15', markersize=5, label=f'Tier 3: Regional Towns ({len(town_xs)} stations)', linestyle='None'),
    Line2D([0], [0], marker='o', color='w', markerfacecolor='#e879f9', markersize=4, label=f'Tier 4: S-Bahn Halts ({len(commuter_xs)} stations)', linestyle='None'),
    Line2D([0], [0], marker='D', color='w', markerfacecolor='#fb923c', markersize=6, label=f'Tier 5: Freight Hump Yards ({len(yard_xs)} yards)', linestyle='None'),
]

ax.legend(handles=legend_elements, loc='upper left', facecolor='#0b1120', edgecolor='#334155',
          labelcolor='#f1f5f9', fontsize=8.5, framealpha=0.94)

title_text = f'Procedural Country-Scale Railway Infrastructure [{num_stns} Stations | {num_corrs} Corridors]\n' \
             f'[Continuous 4-Track Mainlines | S-Bahn Radial Mesh | Universal Crossovers | Dead-End Reversal Pockets]'
ax.set_title(title_text, color='#f8fafc', fontsize=16, fontweight='bold', pad=18)
ax.set_aspect('equal', 'box')
ax.autoscale()
ax.grid(True, color='#1e293b', linestyle='--', alpha=0.45)
ax.tick_params(colors='#64748b', labelsize=8)
for spine in ax.spines.values():
    spine.set_color('#334155')

plt.tight_layout()
plt.savefig(OUTPUT_IMG, facecolor='#060913', edgecolor='none')
print(f'[+] Successfully rendered national 500-station network in {time.time() - t0:.1f}s to: {OUTPUT_IMG}')
