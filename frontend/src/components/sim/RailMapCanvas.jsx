import React, { useEffect, useImperativeHandle, useRef, useState } from 'react';

const CLASS_COLORS = {
  high_speed: '#00f0ff',
  high_speed_25kv: '#c084fc',
  regional_fast: '#38bdf8',
  regional: '#4ade80',
  commuter: '#e879f9',
  freight: '#fb923c',
  branch: '#fbbf24',
  freight_diesel: '#f59e0b',
  platform: '#facc15',
  crossover: '#f59e0b',
  passing_loop: '#bef264',
  yard: '#a3e635',
  pocket: '#f43f5e',
};

const ELEC_COLORS = {
  '15kV_AC': '#00f0ff',
  '25kV_AC': '#c084fc',
  dual_15_25kV: '#22d3ee',
  none: '#f59e0b',
};

const STRUCT_COLORS = {
  at_grade: '#38bdf8',
  bridge: '#facc15',
  tunnel: '#f43f5e',
};

const TRAIN_CLASS_COLORS = {
  HighSpeed: '#00f0ff',
  NightExpress: '#c084fc',
  Regional: '#4ade80',
  Commuter: '#e879f9',
  Freight: '#fb923c',
};

const TURM_LOWER_STATIONS = [
  'Capital_Central_EW',
  'Ringbahn_1',
  'Ringbahn_5',
  'Ringbahn_9',
  'Ringbahn_13',
];
const TURM_UPPER_STATIONS = [
  'Capital_Central_NS',
  'Ostkreuz_Radial',
  'Nordkreuz_Radial',
  'Westkreuz_Radial',
  'Südkreuz_Radial',
];
const TURM_LOWER_SET = new Set(TURM_LOWER_STATIONS);
const TURM_UPPER_SET = new Set(TURM_UPPER_STATIONS);

function hasPrefix(edgeId, prefixes) {
  for (let i = 0; i < prefixes.length; i++) {
    if (edgeId.startsWith(`${prefixes[i]}_`)) return true;
  }
  return false;
}

function matchesLevelFilter(lane, levelFilter) {
  if (levelFilter === 'all') return true;
  if (levelFilter === 'at_grade') return lane.structure === 'at_grade';
  if (levelFilter === 'bridge') {
    return lane.structure === 'bridge' || hasPrefix(lane.edge_id, TURM_UPPER_STATIONS);
  }
  if (levelFilter === 'tunnel') {
    return lane.structure === 'tunnel' || hasPrefix(lane.edge_id, TURM_LOWER_STATIONS);
  }
  return true;
}

function laneColor(lane, mode) {
  if (mode === 'electrification') return ELEC_COLORS[lane.electrification] || '#94a3b8';
  if (mode === 'structure') return STRUCT_COLORS[lane.structure] || '#38bdf8';
  if (lane.role === 'platform') return CLASS_COLORS.platform;
  if (lane.role === 'yard') return CLASS_COLORS.yard;
  if (lane.role === 'pocket') return CLASS_COLORS.pocket;
  if (lane.role === 'crossover') return CLASS_COLORS.crossover;
  if (lane.role === 'passing_loop') return CLASS_COLORS.passing_loop;
  return CLASS_COLORS[lane.track_class] || '#4ade80';
}

function distToSegmentSq(px, py, x1, y1, x2, y2) {
  const dx = x2 - x1;
  const dy = y2 - y1;
  const lenSq = dx * dx + dy * dy;
  if (lenSq < 1e-9) return (px - x1) * (px - x1) + (py - y1) * (py - y1);
  let t = ((px - x1) * dx + (py - y1) * dy) / lenSq;
  t = Math.max(0, Math.min(1, t));
  const cx = x1 + t * dx;
  const cy = y1 + t * dy;
  return (px - cx) * (px - cx) + (py - cy) * (py - cy);
}

function formatScaleBar(scale) {
  // Choose a clean metric length whose pixel width sits between 70px and 150px
  const targetPx = 110;
  const rawMeters = targetPx / Math.max(1e-6, scale);
  const steps = [5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000];
  let best = steps[0];
  for (const s of steps) {
    if (s <= rawMeters * 1.35) best = s;
  }
  const px = best * scale;
  const label = best >= 1000 ? `${best / 1000} km` : `${best} m`;
  return { px, label };
}

function offsetPolylineScreen(coords, halfGaugeWorld, toSX, toSY, scale) {
  const left = [];
  const right = [];
  const offPx = halfGaugeWorld * scale;
  const n = coords.length;
  for (let i = 0; i < n; i++) {
    const pPrev = coords[Math.max(0, i - 1)];
    const pNext = coords[Math.min(n - 1, i + 1)];
    const dx = pNext[0] - pPrev[0];
    const dy = -(pNext[1] - pPrev[1]); // screen Y inverted
    const len = Math.hypot(dx, dy) || 1;
    const nx = -dy / len;
    const ny = dx / len;
    const sx = toSX(coords[i][0]);
    const sy = toSY(coords[i][1]);
    left.push([sx + nx * offPx, sy + ny * offPx]);
    right.push([sx - nx * offPx, sy - ny * offPx]);
  }
  return { left, right };
}

const RailMapCanvas = React.forwardRef(function RailMapCanvas(
  {
    network,
    trains,
    disruptions,
    colorMode,
    regionFilter,
    levelFilter = 'all',
    showLabels,
    selectedStationId,
    selectedTrainId,
    selectedEdgeIds,
    onSelectStation,
    onSelectTrain,
    onSelectTrack,
    onClearSelection,
    onZoomChange,
  },
  ref
) {
  const canvasRef = useRef(null);
  const containerRef = useRef(null);
  const transformRef = useRef({ scale: 0.005, offsetX: 0, offsetY: 0 });
  const fitScaleRef = useRef(0.005);
  const animTokenRef = useRef(0);
  const dragRef = useRef({ active: false, didDrag: false, sx: 0, sy: 0, lx: 0, ly: 0 });
  const hoverRef = useRef({ world: null, lane: null });
  const edgeRegionMapRef = useRef(new Map());
  const [scaleBar, setScaleBar] = useState({ px: 90, label: '20 km' });
  const [hoverText, setHoverText] = useState('');

  const stateRef = useRef({
    network,
    trains,
    disruptions,
    colorMode,
    regionFilter,
    levelFilter,
    showLabels,
    selectedStationId,
    selectedTrainId,
    selectedEdgeIds,
  });
  stateRef.current = {
    network,
    trains,
    disruptions,
    colorMode,
    regionFilter,
    levelFilter,
    showLabels,
    selectedStationId,
    selectedTrainId,
    selectedEdgeIds,
  };

  const syncZoomCallbacks = (scale) => {
    setScaleBar(formatScaleBar(scale));
    if (onZoomChange) {
      onZoomChange(scale / Math.max(1e-6, fitScaleRef.current));
    }
  };

  const resetView = () => {
    const net = stateRef.current.network;
    const container = containerRef.current;
    if (!net || !net.bounds || !container) return;
    animTokenRef.current += 1;
    const rect = container.getBoundingClientRect();
    const w = Math.max(200, rect.width);
    const h = Math.max(200, rect.height);
    const [minX, minY, maxX, maxY] = net.bounds;
    const dataW = Math.max(1, maxX - minX);
    const dataH = Math.max(1, maxY - minY);
    const topPad = 94;
    const pad = 42;
    const viewW = Math.max(60, w - pad * 2);
    const viewH = Math.max(60, h - topPad - pad);
    const scale = Math.min(viewW / dataW, viewH / dataH);
    fitScaleRef.current = scale;
    transformRef.current = {
      scale,
      offsetX: pad + (viewW - dataW * scale) / 2 - minX * scale,
      offsetY: topPad + (viewH - dataH * scale) / 2 + maxY * scale,
    };
    syncZoomCallbacks(scale);
  };

  const animateToTransform = (targetScale, x1, y1) => {
    const token = ++animTokenRef.current;
    const s0 = transformRef.current.scale;
    const x0 = transformRef.current.offsetX;
    const y0 = transformRef.current.offsetY;
    const t0 = performance.now();
    const dur = 440;

    const step = (now) => {
      if (token !== animTokenRef.current) return;
      const p = Math.min(1, (now - t0) / dur);
      const e = 0.5 - Math.cos(p * Math.PI) / 2;
      const nextScale = s0 + (targetScale - s0) * e;
      transformRef.current = {
        scale: nextScale,
        offsetX: x0 + (x1 - x0) * e,
        offsetY: y0 + (y1 - y0) * e,
      };
      syncZoomCallbacks(nextScale);
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  };

  const flyTo = (wx, wy, targetScale = 0.65) => {
    const container = containerRef.current;
    if (!container) return;
    const rect = container.getBoundingClientRect();
    const w = rect.width;
    const h = rect.height;
    animateToTransform(targetScale, w / 2 - wx * targetScale, h / 2 + wy * targetScale);
  };

  const fitBounds = (minX, minY, maxX, maxY) => {
    const container = containerRef.current;
    if (!container) return;
    const rect = container.getBoundingClientRect();
    const w = Math.max(200, rect.width);
    const h = Math.max(200, rect.height);
    const dataW = Math.max(1, maxX - minX);
    const dataH = Math.max(1, maxY - minY);
    const topPad = 88;
    const pad = 44;
    const viewW = Math.max(60, w - pad * 2);
    const viewH = Math.max(60, h - topPad - pad);
    const targetScale = Math.min(14.0, Math.min(viewW / dataW, viewH / dataH));
    const x1 = pad + (viewW - dataW * targetScale) / 2 - minX * targetScale;
    const y1 = topPad + (viewH - dataH * targetScale) / 2 + maxY * targetScale;
    animateToTransform(targetScale, x1, y1);
  };

  const zoomAt = (sx, sy, factor) => {
    animTokenRef.current += 1;
    const tr = transformRef.current;
    const wx = (sx - tr.offsetX) / tr.scale;
    const wy = -(sy - tr.offsetY) / tr.scale;
    const minS = Math.min(0.001, fitScaleRef.current * 0.5);
    const nextScale = Math.min(Math.max(tr.scale * factor, minS), 14.0);
    tr.scale = nextScale;
    tr.offsetX = sx - wx * nextScale;
    tr.offsetY = sy + wy * nextScale;
    syncZoomCallbacks(nextScale);
  };

  useImperativeHandle(ref, () => ({
    resetView,
    flyTo,
    fitBounds,
    zoomIn: () => {
      const rect = containerRef.current?.getBoundingClientRect();
      if (rect) zoomAt(rect.width / 2, rect.height / 2, 1.6);
    },
    zoomOut: () => {
      const rect = containerRef.current?.getBoundingClientRect();
      if (rect) zoomAt(rect.width / 2, rect.height / 2, 1 / 1.6);
    },
    zoomToTrackLevel: () => {
      const rect = containerRef.current?.getBoundingClientRect();
      if (!rect) return;
      const tr = transformRef.current;
      const cx = rect.width / 2;
      const cy = rect.height / 2;
      const wx = (cx - tr.offsetX) / tr.scale;
      const wy = -(cy - tr.offsetY) / tr.scale;
      flyTo(wx, wy, 2.2);
    },
  }));

  useEffect(() => {
    if (network) {
      const m = new Map();
      for (const lane of network.lanes || []) {
        m.set(lane.edge_id, lane.region_id);
      }
      edgeRegionMapRef.current = m;
      resetView();
    }
  }, [network]);

  useEffect(() => {
    let rafId = 0;

    const renderFrame = () => {
      const canvas = canvasRef.current;
      const container = containerRef.current;
      const st = stateRef.current;
      if (canvas && container) {
        const rect = container.getBoundingClientRect();
        const w = Math.max(1, Math.floor(rect.width));
        const h = Math.max(1, Math.floor(rect.height));
        const dpr = window.devicePixelRatio || 1;
        const cw = Math.floor(w * dpr);
        const ch = Math.floor(h * dpr);
        if (canvas.width !== cw || canvas.height !== ch) {
          canvas.width = cw;
          canvas.height = ch;
        }

        const ctx = canvas.getContext('2d');
        ctx.save();
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.fillStyle = '#070b16';
        ctx.fillRect(0, 0, w, h);

        const net = st.network;
        if (net) {
          const { scale, offsetX, offsetY } = transformRef.current;
          const relZoom = scale / Math.max(1e-6, fitScaleRef.current);
          const toSX = (wx) => wx * scale + offsetX;
          const toSY = (wy) => -wy * scale + offsetY;
          const minX = Math.min((0 - offsetX) / scale, (w - offsetX) / scale) - 300;
          const maxX = Math.max((0 - offsetX) / scale, (w - offsetX) / scale) + 300;
          const minY = Math.min(-(0 - offsetY) / scale, -(h - offsetY) / scale) - 300;
          const maxY = Math.max(-(0 - offsetY) / scale, -(h - offsetY) / scale) + 300;

          // 0. Adaptive Cartographic Coordinate Grid (Google Maps feel)
          const rawGrid = 140 / Math.max(1e-6, scale);
          const gridSteps = [25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 25000, 50000];
          let gridStep = gridSteps[gridSteps.length - 1];
          for (const gs of gridSteps) {
            if (gs >= rawGrid * 0.7) {
              gridStep = gs;
              break;
            }
          }
          ctx.strokeStyle = 'rgba(148, 163, 184, 0.06)';
          ctx.lineWidth = 1;
          ctx.beginPath();
          const gxStart = Math.floor(minX / gridStep) * gridStep;
          for (let gx = gxStart; gx <= maxX; gx += gridStep) {
            const sx = toSX(gx);
            ctx.moveTo(sx, 0);
            ctx.lineTo(sx, h);
          }
          const gyStart = Math.floor(minY / gridStep) * gridStep;
          for (let gy = gyStart; gy <= maxY; gy += gridStep) {
            const sy = toSY(gy);
            ctx.moveTo(0, sy);
            ctx.lineTo(w, sy);
          }
          ctx.stroke();

          // 1. Rivers (smoothed waterways)
          const rivers = net.rivers || {};
          ctx.strokeStyle = 'rgba(14, 165, 233, 0.18)';
          ctx.lineWidth = Math.max(2.0, 220 * scale);
          ctx.lineCap = 'round';
          ctx.lineJoin = 'round';
          ctx.beginPath();
          for (const rpts of Object.values(rivers)) {
            if (!rpts || rpts.length < 2) continue;
            ctx.moveTo(toSX(rpts[0][0]), toSY(rpts[0][1]));
            for (let k = 1; k < rpts.length; k++) {
              ctx.lineTo(toSX(rpts[k][0]), toSY(rpts[k][1]));
            }
          }
          ctx.stroke();

          // Disruption & selection sets
          const closedEdges = new Set();
          const tsrEdges = new Set();
          for (const d of st.disruptions || []) {
            if (d.kind === 'track_closure' || d.kind === 'platform_closure') {
              for (const eid of d.affected_edge_ids || []) closedEdges.add(eid);
            } else if (d.kind === 'tsr') {
              for (const eid of d.affected_edge_ids || []) tsrEdges.add(eid);
            }
          }
          const selEdges = new Set(st.selectedEdgeIds || []);
          const hovEdgeId = hoverRef.current.lane?.edge_id || null;

          // Collect visible lanes
          const lanes = net.lanes || [];
          const visibleLanes = [];
          const dimPaths = [];
          const closedPaths = [];
          const tsrPaths = [];
          const selPaths = [];
          const hovPaths = [];

          for (let i = 0; i < lanes.length; i++) {
            const lane = lanes[i];
            const [bx0, by0, bx1, by1] = lane._bbox;
            if (bx1 < minX || bx0 > maxX || by1 < minY || by0 > maxY) continue;

            if (selEdges.has(lane.edge_id)) selPaths.push(lane.coordinates);
            if (hovEdgeId && lane.edge_id === hovEdgeId) hovPaths.push(lane.coordinates);
            if (closedEdges.has(lane.edge_id)) {
              closedPaths.push(lane.coordinates);
              continue;
            }
            if (tsrEdges.has(lane.edge_id)) {
              tsrPaths.push(lane.coordinates);
              continue;
            }
            if (
              (st.regionFilter !== 'all' && lane.region_id !== st.regionFilter) ||
              !matchesLevelFilter(lane, st.levelFilter)
            ) {
              dimPaths.push(lane.coordinates);
              continue;
            }
            visibleLanes.push(lane);
          }

          // Dimmed out-of-region lanes
          if (dimPaths.length > 0) {
            ctx.strokeStyle = 'rgba(71, 85, 105, 0.22)';
            ctx.lineWidth = Math.max(0.8, Math.min(2.0, 1.4 * scale));
            ctx.beginPath();
            for (const coords of dimPaths) {
              ctx.moveTo(toSX(coords[0][0]), toSY(coords[0][1]));
              for (let j = 1; j < coords.length; j++) {
                ctx.lineTo(toSX(coords[j][0]), toSY(coords[j][1]));
              }
            }
            ctx.stroke();
          }

          // LOD TIER DECISION:
          // - Macro/City (< 0.85 px/m): Physical width clamped <= 2.2m so parallel 5.5m tracks NEVER merge!
          // - Track Detail (>= 0.85 px/m): Ballast bed + Concrete platforms + Sleepers + UIC Dual Rails!
          const isDetailMode = scale >= 0.85;

          if (!isDetailMode) {
            const batches = new Map();
            for (let i = 0; i < visibleLanes.length; i++) {
              const lane = visibleLanes[i];
              const col = laneColor(lane, st.colorMode);
              const dashed = lane.structure === 'tunnel';
              const isBridge = lane.structure === 'bridge';
              const baseW = lane.track_class.startsWith('high_speed')
                ? 2.2
                : lane.role === 'platform'
                  ? 2.0
                  : 1.5;
              // Never wider than ~45% of track spacing once zoomed into parallel tracks
              const pxW =
                scale < 0.08
                  ? Math.max(1.0, baseW * Math.min(1.6, scale * 100))
                  : Math.max(1.1, Math.min(2.6, 2.2 * scale));
              const key = `${col}|${dashed ? 1 : 0}|${isBridge ? 1 : 0}|${pxW.toFixed(2)}`;
              let batch = batches.get(key);
              if (!batch) {
                batch = { col, dashed, isBridge, pxW, paths: [] };
                batches.set(key, batch);
              }
              batch.paths.push(lane.coordinates);
            }

            // Bridge casings when zoomed in past 6x
            if (relZoom > 6) {
              for (const batch of batches.values()) {
                if (!batch.isBridge) continue;
                ctx.strokeStyle = 'rgba(250, 204, 21, 0.25)';
                ctx.lineWidth = batch.pxW + 2.4;
                ctx.beginPath();
                for (const coords of batch.paths) {
                  ctx.moveTo(toSX(coords[0][0]), toSY(coords[0][1]));
                  for (let j = 1; j < coords.length; j++) {
                    ctx.lineTo(toSX(coords[j][0]), toSY(coords[j][1]));
                  }
                }
                ctx.stroke();
              }
            }

            for (const batch of batches.values()) {
              ctx.strokeStyle = batch.col;
              ctx.lineWidth = batch.pxW;
              ctx.setLineDash(batch.dashed ? [6, 5] : []);
              ctx.beginPath();
              for (const coords of batch.paths) {
                ctx.moveTo(toSX(coords[0][0]), toSY(coords[0][1]));
                for (let j = 1; j < coords.length; j++) {
                  ctx.lineTo(toSX(coords[j][0]), toSY(coords[j][1]));
                }
              }
              ctx.stroke();
            }
            ctx.setLineDash([]);
          } else {
            // TRACK DETAIL MODE (scale >= 0.85 px/m): Google Maps street-level track inspection!
            // 2a. Platform concrete slabs + Gravel ballast bed (3.4m wide)
            const platPaths = [];
            const ballastPaths = [];
            const sleeperPaths = [];
            for (let i = 0; i < visibleLanes.length; i++) {
              const lane = visibleLanes[i];
              if (lane.role === 'platform') {
                platPaths.push(lane.coordinates);
              } else {
                ballastPaths.push(lane.coordinates);
              }
              if (scale >= 1.8 && lane.role !== 'crossover') {
                sleeperPaths.push(lane.coordinates);
              }
            }

            if (ballastPaths.length > 0) {
              ctx.strokeStyle = 'rgba(30, 41, 59, 0.82)';
              ctx.lineWidth = Math.max(2.0, 3.2 * scale);
              ctx.lineCap = 'butt';
              ctx.beginPath();
              for (const coords of ballastPaths) {
                ctx.moveTo(toSX(coords[0][0]), toSY(coords[0][1]));
                for (let j = 1; j < coords.length; j++) {
                  ctx.lineTo(toSX(coords[j][0]), toSY(coords[j][1]));
                }
              }
              ctx.stroke();
            }

            if (platPaths.length > 0) {
              // Platform concrete deck
              ctx.strokeStyle = 'rgba(51, 65, 85, 0.9)';
              ctx.lineWidth = Math.max(2.4, 3.8 * scale);
              ctx.beginPath();
              for (const coords of platPaths) {
                ctx.moveTo(toSX(coords[0][0]), toSY(coords[0][1]));
                for (let j = 1; j < coords.length; j++) {
                  ctx.lineTo(toSX(coords[j][0]), toSY(coords[j][1]));
                }
              }
              ctx.stroke();

              // Yellow safety line along platform edges
              ctx.strokeStyle = 'rgba(250, 204, 21, 0.55)';
              ctx.lineWidth = Math.max(1.0, 3.4 * scale);
              ctx.setLineDash([4, 4]);
              ctx.beginPath();
              for (const coords of platPaths) {
                ctx.moveTo(toSX(coords[0][0]), toSY(coords[0][1]));
                for (let j = 1; j < coords.length; j++) {
                  ctx.lineTo(toSX(coords[j][0]), toSY(coords[j][1]));
                }
              }
              ctx.stroke();
              ctx.setLineDash([]);
            }

            // 2b. Cross-ties / sleepers (2.4m wide perpendicular ticks every ~1.2m)
            if (sleeperPaths.length > 0) {
              ctx.strokeStyle = 'rgba(71, 85, 105, 0.85)';
              ctx.lineWidth = Math.max(1.5, 2.3 * scale);
              ctx.setLineDash([Math.max(1.2, 0.32 * scale), Math.max(2.5, 0.92 * scale)]);
              ctx.beginPath();
              for (const coords of sleeperPaths) {
                ctx.moveTo(toSX(coords[0][0]), toSY(coords[0][1]));
                for (let j = 1; j < coords.length; j++) {
                  ctx.lineTo(toSX(coords[j][0]), toSY(coords[j][1]));
                }
              }
              ctx.stroke();
              ctx.setLineDash([]);
            }

            // 2c. UIC Dual Parallel Steel Rails (1.435m standard gauge apart)
            const railBatches = new Map();
            for (let i = 0; i < visibleLanes.length; i++) {
              const lane = visibleLanes[i];
              const col = laneColor(lane, st.colorMode);
              let rb = railBatches.get(col);
              if (!rb) {
                rb = [];
                railBatches.set(col, rb);
              }
              const { left, right } = offsetPolylineScreen(
                lane.coordinates,
                0.7175,
                toSX,
                toSY,
                scale
              );
              rb.push(left, right);
            }

            const railPx = Math.max(1.0, Math.min(3.5, 0.22 * scale));
            for (const [col, railLines] of railBatches.entries()) {
              // Colored railglow underneath
              ctx.strokeStyle = col;
              ctx.globalAlpha = 0.55;
              ctx.lineWidth = railPx + 1.1;
              ctx.beginPath();
              for (const pts of railLines) {
                ctx.moveTo(pts[0][0], pts[0][1]);
                for (let j = 1; j < pts.length; j++) {
                  ctx.lineTo(pts[j][0], pts[j][1]);
                }
              }
              ctx.stroke();

              // Bright steel railhead
              ctx.globalAlpha = 1.0;
              ctx.strokeStyle = '#e2e8f0';
              ctx.lineWidth = railPx;
              ctx.beginPath();
              for (const pts of railLines) {
                ctx.moveTo(pts[0][0], pts[0][1]);
                for (let j = 1; j < pts.length; j++) {
                  ctx.lineTo(pts[j][0], pts[j][1]);
                }
              }
              ctx.stroke();
            }

            // Platform ID labels at deep zoom
            if (st.showLabels && scale >= 1.4) {
              ctx.font = 'bold 10px monospace';
              ctx.textAlign = 'center';
              for (let i = 0; i < visibleLanes.length; i++) {
                const lane = visibleLanes[i];
                if (lane.role !== 'platform' || !lane.edge_id.endsWith('_fw')) continue;
                const coords = lane.coordinates;
                const mid = coords[Math.floor(coords.length / 2)];
                const sx = toSX(mid[0]);
                const sy = toSY(mid[1]);
                const shortPlat = lane.edge_id
                  .replace(/^.*_(plat_\d+).*$/, '$1')
                  .replace('plat_', 'Platform ');
                ctx.fillStyle = 'rgba(15, 23, 42, 0.85)';
                ctx.fillRect(sx - 34, sy - 9, 68, 15);
                ctx.fillStyle = '#fde047';
                ctx.fillText(shortPlat, sx, sy + 2);
              }
            }
          }

          // Hover track highlight
          if (hovPaths.length > 0) {
            ctx.strokeStyle = 'rgba(255, 255, 255, 0.55)';
            ctx.lineWidth = Math.max(3.0, 2.8 * scale);
            ctx.beginPath();
            for (const coords of hovPaths) {
              ctx.moveTo(toSX(coords[0][0]), toSY(coords[0][1]));
              for (let j = 1; j < coords.length; j++) {
                ctx.lineTo(toSX(coords[j][0]), toSY(coords[j][1]));
              }
            }
            ctx.stroke();
          }

          // Disrupted TSR lanes (Amber dashed)
          if (tsrPaths.length > 0) {
            ctx.strokeStyle = '#f59e0b';
            ctx.lineWidth = Math.max(3.0, Math.min(6.0, 2.6 * scale));
            ctx.setLineDash([8, 6]);
            ctx.beginPath();
            for (const coords of tsrPaths) {
              ctx.moveTo(toSX(coords[0][0]), toSY(coords[0][1]));
              for (let j = 1; j < coords.length; j++) {
                ctx.lineTo(toSX(coords[j][0]), toSY(coords[j][1]));
              }
            }
            ctx.stroke();
            ctx.setLineDash([]);
          }

          // Disrupted Closed lanes (Pulsing Crimson)
          if (closedPaths.length > 0) {
            const pulse = 0.65 + 0.35 * Math.sin(performance.now() * 0.006);
            ctx.strokeStyle = `rgba(244, 63, 94, ${pulse.toFixed(2)})`;
            ctx.lineWidth = Math.max(3.6, Math.min(7.0, 3.0 * scale));
            ctx.beginPath();
            for (const coords of closedPaths) {
              ctx.moveTo(toSX(coords[0][0]), toSY(coords[0][1]));
              for (let j = 1; j < coords.length; j++) {
                ctx.lineTo(toSX(coords[j][0]), toSY(coords[j][1]));
              }
            }
            ctx.stroke();
          }

          // Selected track section halo
          if (selPaths.length > 0) {
            ctx.strokeStyle = '#ffffff';
            ctx.lineWidth = Math.max(4.5, Math.min(8.0, 3.6 * scale));
            ctx.beginPath();
            for (const coords of selPaths) {
              ctx.moveTo(toSX(coords[0][0]), toSY(coords[0][1]));
              for (let j = 1; j < coords.length; j++) {
                ctx.lineTo(toSX(coords[j][0]), toSY(coords[j][1]));
              }
            }
            ctx.stroke();
          }

          // 3. Signals at zoom
          if ((relZoom > 5.0 || scale >= 0.35) && Array.isArray(net.signals)) {
            const sigR = scale >= 1.2 ? 3.5 : 1.8;
            for (let i = 0; i < net.signals.length; i++) {
              const sg = net.signals[i];
              if (sg.x < minX || sg.x > maxX || sg.y < minY || sg.y > maxY) continue;
              const sx = toSX(sg.x);
              const sy = toSY(sg.y);
              if (scale >= 1.2) {
                ctx.fillStyle = '#0f172a';
                ctx.strokeStyle = '#94a3b8';
                ctx.lineWidth = 1;
                ctx.beginPath();
                ctx.arc(sx, sy, sigR + 1.5, 0, Math.PI * 2);
                ctx.fill();
                ctx.stroke();
              }
              ctx.fillStyle = '#22c55e';
              ctx.beginPath();
              ctx.arc(sx, sy, sigR, 0, Math.PI * 2);
              ctx.fill();
            }
          }

          // 4. Buffer stops
          if (Array.isArray(net.buffer_stops)) {
            const bw = scale >= 1.2 ? 7 : 4;
            for (let i = 0; i < net.buffer_stops.length; i++) {
              const b = net.buffer_stops[i];
              if (b.x < minX || b.x > maxX || b.y < minY || b.y > maxY) continue;
              const sx = toSX(b.x);
              const sy = toSY(b.y);
              ctx.fillStyle = '#f43f5e';
              ctx.fillRect(sx - bw / 2, sy - bw / 2, bw, bw);
              if (scale >= 1.2) {
                ctx.strokeStyle = '#ffffff';
                ctx.lineWidth = 1.2;
                ctx.strokeRect(sx - bw / 2, sy - bw / 2, bw, bw);
              }
            }
          }

          // 5. Stations (hide huge center dot once zoomed right onto individual platforms so tracks stay unobstructed!)
          const stations = net.stations || [];
          for (let i = 0; i < stations.length; i++) {
            const stn = stations[i];
            if (stn.x < minX || stn.x > maxX || stn.y < minY || stn.y > maxY) continue;
            if (st.levelFilter === 'bridge' && TURM_LOWER_SET.has(stn.id)) continue;
            if (st.levelFilter === 'tunnel' && TURM_UPPER_SET.has(stn.id)) continue;

            const dimmed = st.regionFilter !== 'all' && stn.region_id !== st.regionFilter;
            const sx = toSX(stn.x);
            const sy = toSY(stn.y);
            const isMega = stn.tier === 'megacity' || stn.tier === 'regional_city';
            const isSel = st.selectedStationId === stn.id;

            if (scale < 0.65) {
              let r = isMega ? 5.2 : stn.tier === 'freight_yard' ? 4.2 : 2.8;
              if (isSel) r += 3.2;
              ctx.beginPath();
              ctx.arc(sx, sy, r, 0, Math.PI * 2);
              ctx.fillStyle = dimmed
                ? '#334155'
                : isSel
                  ? '#38bdf8'
                  : stn.is_terminal
                    ? '#f43f5e'
                    : stn.tier === 'megacity'
                      ? '#00f0ff'
                      : stn.tier === 'freight_yard'
                        ? '#fb923c'
                        : '#facc15';
              ctx.fill();
              ctx.strokeStyle = dimmed ? '#475569' : '#ffffff';
              ctx.lineWidth = isSel ? 2.2 : 1.0;
              ctx.stroke();
            }

            if (
              st.showLabels &&
              !dimmed &&
              (stn.tier === 'megacity' || isSel || (isMega && relZoom > 1.8) || relZoom > 3.5)
            ) {
              // De-conflict two-level Turmbahnhof labels vertically
              let yOff = -10;
              if (stn.turmbahnhof_group && stn.z > 15) yOff = -24;
              else if (stn.turmbahnhof_group && stn.z <= 15) yOff = 18;
              // At macro overview zoom, only draw the primary Turmbahnhof label once
              if (relZoom < 4.0 && stn.turmbahnhof_group && stn.z > 15) continue;

              const dispName =
                relZoom < 4.0 && stn.turmbahnhof_group
                  ? stn.name.replace(/\s*\(.*?\)\s*/g, '')
                  : stn.name;

              ctx.font = stn.tier === 'megacity' ? 'bold 11px sans-serif' : '10px sans-serif';
              ctx.textAlign = 'center';
              const tw = ctx.measureText(dispName).width;
              ctx.fillStyle = 'rgba(7, 11, 22, 0.78)';
              ctx.fillRect(sx - tw / 2 - 4, sy + yOff - 10, tw + 8, 14);
              ctx.fillStyle = isSel ? '#38bdf8' : '#f1f5f9';
              ctx.fillText(dispName, sx, sy + yOff);
            }
          }

          // 6. Live Trains (physical-length consist rendering at track zoom!)
          const trainsList = st.trains || [];
          const regionMap = edgeRegionMapRef.current;
          for (let i = 0; i < trainsList.length; i++) {
            const tr = trainsList[i];
            if (tr.x < minX || tr.x > maxX || tr.y < minY || tr.y > maxY) continue;
            const trDimmed =
              st.regionFilter !== 'all' &&
              regionMap.get(tr.edge_id) &&
              regionMap.get(tr.edge_id) !== st.regionFilter;
            const sx = toSX(tr.x);
            const sy = toSY(tr.y);
            const isSel = st.selectedTrainId === tr.train_number;
            const col = tr.is_broken_down
              ? '#f43f5e'
              : tr.is_held
                ? '#f59e0b'
                : TRAIN_CLASS_COLORS[tr.service_class] || '#38bdf8';

            if (trDimmed) ctx.globalAlpha = 0.22;

            if (isSel) {
              ctx.beginPath();
              ctx.arc(sx, sy, 14, 0, Math.PI * 2);
              ctx.strokeStyle = '#ffffff';
              ctx.lineWidth = 2;
              ctx.stroke();
            }

            ctx.save();
            ctx.translate(sx, sy);
            ctx.rotate((-tr.angle * Math.PI) / 180);

            if (scale >= 0.9 && tr.length_m > 0) {
              // Real physical train body scaled to meters on the track!
              const bodyLen = Math.max(16, tr.length_m * scale);
              const bodyW = Math.max(5, Math.min(18, 2.9 * scale));
              ctx.fillStyle = col;
              ctx.strokeStyle = '#060913';
              ctx.lineWidth = 1.4;
              ctx.beginPath();
              ctx.roundRect(-bodyLen * 0.8, -bodyW / 2, bodyLen, bodyW, 3);
              ctx.fill();
              ctx.stroke();

              // Bright cab nose headlight indicator
              ctx.fillStyle = '#ffffff';
              ctx.fillRect(bodyLen * 0.2 - 3, -bodyW * 0.3, 3, bodyW * 0.6);
            } else {
              const len = isSel ? 15 : relZoom > 2.2 ? 13 : 10;
              const halfW = isSel ? 4.8 : 3.8;
              ctx.fillStyle = col;
              ctx.strokeStyle = '#060913';
              ctx.lineWidth = 1.4;
              ctx.beginPath();
              ctx.moveTo(len * 0.65, 0);
              ctx.lineTo(-len * 0.45, -halfW);
              ctx.lineTo(-len * 0.45, halfW);
              ctx.closePath();
              ctx.fill();
              ctx.stroke();
            }
            ctx.restore();

            if (st.showLabels && !trDimmed && (isSel || tr.is_broken_down || relZoom > 2.6)) {
              ctx.font = isSel ? 'bold 11px monospace' : '10px monospace';
              ctx.fillStyle = tr.is_broken_down ? '#fda4af' : tr.is_held ? '#fde68a' : '#f8fafc';
              ctx.textAlign = 'left';
              ctx.fillText(tr.commercial_number || tr.train_number, sx + 10, sy + 3);
            }
            if (trDimmed) ctx.globalAlpha = 1.0;
          }
        }

        ctx.restore();
      }
      rafId = requestAnimationFrame(renderFrame);
    };

    rafId = requestAnimationFrame(renderFrame);
    return () => cancelAnimationFrame(rafId);
  }, []);

  const findNearestLane = (wx, wy, scale) => {
    const st = stateRef.current;
    if (!st.network) return null;
    const tolW = 14 / scale;
    const tolSq = tolW * tolW;
    let bestLane = null;
    let bestSq = tolSq;
    const lanes = st.network.lanes || [];
    for (let i = 0; i < lanes.length; i++) {
      const lane = lanes[i];
      if (!matchesLevelFilter(lane, st.levelFilter)) continue;
      if (st.regionFilter !== 'all' && lane.region_id !== st.regionFilter) continue;
      const [bx0, by0, bx1, by1] = lane._bbox;
      if (wx < bx0 - tolW || wx > bx1 + tolW || wy < by0 - tolW || wy > by1 + tolW) continue;
      const coords = lane.coordinates;
      for (let j = 0; j < coords.length - 1; j++) {
        const sq = distToSegmentSq(
          wx,
          wy,
          coords[j][0],
          coords[j][1],
          coords[j + 1][0],
          coords[j + 1][1]
        );
        if (sq < bestSq) {
          bestSq = sq;
          bestLane = lane;
        }
      }
    }
    return bestLane;
  };

  const handleWheel = (e) => {
    e.preventDefault();
    const rect = canvasRef.current.getBoundingClientRect();
    zoomAt(e.clientX - rect.left, e.clientY - rect.top, e.deltaY < 0 ? 1.28 : 1 / 1.28);
  };

  const handleDoubleClick = (e) => {
    const rect = canvasRef.current?.getBoundingClientRect();
    if (!rect) return;
    zoomAt(e.clientX - rect.left, e.clientY - rect.top, 2.5);
  };

  const handleMouseDown = (e) => {
    animTokenRef.current += 1;
    dragRef.current = {
      active: true,
      didDrag: false,
      sx: e.clientX,
      sy: e.clientY,
      lx: e.clientX,
      ly: e.clientY,
    };
  };

  const handleMouseMove = (e) => {
    const rect = canvasRef.current?.getBoundingClientRect();
    if (rect) {
      const { scale, offsetX, offsetY } = transformRef.current;
      const wx = (e.clientX - rect.left - offsetX) / scale;
      const wy = -(e.clientY - rect.top - offsetY) / scale;
      hoverRef.current.world = { x: wx, y: wy };

      if (!dragRef.current.active) {
        const lane = scale >= 0.06 ? findNearestLane(wx, wy, scale) : null;
        hoverRef.current.lane = lane;
        if (lane) {
          setHoverText(
            `${lane.edge_id} • ${lane.role} • ${lane.speed_kmh} km/h • ${lane.electrification}`
          );
        } else {
          setHoverText(`X: ${wx.toFixed(0)} m | Y: ${wy.toFixed(0)} m`);
        }
      }
    }
    const d = dragRef.current;
    if (!d.active) return;
    const dx = e.clientX - d.lx;
    const dy = e.clientY - d.ly;
    if (Math.abs(e.clientX - d.sx) > 4 || Math.abs(e.clientY - d.sy) > 4) {
      d.didDrag = true;
    }
    transformRef.current.offsetX += dx;
    transformRef.current.offsetY += dy;
    d.lx = e.clientX;
    d.ly = e.clientY;
  };

  const handleMouseUp = (e) => {
    const d = dragRef.current;
    if (!d.active) return;
    d.active = false;
    if (d.didDrag) return;

    const rect = canvasRef.current?.getBoundingClientRect();
    const st = stateRef.current;
    if (!rect || !st.network) return;

    const sx = e.clientX - rect.left;
    const sy = e.clientY - rect.top;
    const { scale, offsetX, offsetY } = transformRef.current;
    const wx = (sx - offsetX) / scale;
    const wy = -(sy - offsetY) / scale;

    const trainTol = 14 / scale;
    let bestTrain = null;
    let minTrD = trainTol;
    for (const tr of st.trains || []) {
      const dist = Math.hypot(tr.x - wx, tr.y - wy);
      if (dist < minTrD) {
        minTrD = dist;
        bestTrain = tr;
      }
    }
    if (bestTrain && onSelectTrain) {
      onSelectTrain(bestTrain);
      return;
    }

    const stnTol = 16 / scale;
    let bestStn = null;
    let minStD = stnTol;
    for (const s of st.network.stations || []) {
      const dist = Math.hypot(s.x - wx, s.y - wy);
      if (dist < minStD) {
        minStD = dist;
        bestStn = s;
      }
    }
    if (bestStn && onSelectStation) {
      onSelectStation(bestStn);
      return;
    }

    const lane = findNearestLane(wx, wy, scale);
    if (lane && onSelectTrack) {
      onSelectTrack(lane);
      return;
    }
    if (onClearSelection) onClearSelection();
  };

  return (
    <div ref={containerRef} className="rail-canvas-container">
      <canvas
        ref={canvasRef}
        className="rail-canvas"
        tabIndex={0}
        onWheel={handleWheel}
        onDoubleClick={handleDoubleClick}
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUp}
        onMouseLeave={() => {
          dragRef.current.active = false;
          hoverRef.current.lane = null;
        }}
      />

      {/* Google Maps-style Coordinate / Hover Track Pill */}
      {hoverText && <div className="canvas-hover-pill mono">{hoverText}</div>}

      {/* Google Maps-style Metric Scale Bar */}
      <div className="canvas-scale-bar">
        <span className="mono">{scaleBar.label}</span>
        <div className="scale-bar-line" style={{ width: scaleBar.px }} />
      </div>
    </div>
  );
});

export default RailMapCanvas;
