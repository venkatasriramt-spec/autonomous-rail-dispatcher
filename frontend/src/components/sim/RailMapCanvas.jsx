import React, { useEffect, useImperativeHandle, useRef } from 'react';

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

const RailMapCanvas = React.forwardRef(function RailMapCanvas(
  {
    network,
    trains,
    disruptions,
    colorMode,
    regionFilter,
    showLabels,
    selectMode,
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
  const hoverCoordRef = useRef(null);

  // Latest props ref for smooth animation loop without re-binding listeners
  const stateRef = useRef({
    network,
    trains,
    disruptions,
    colorMode,
    regionFilter,
    showLabels,
    selectMode,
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
    showLabels,
    selectMode,
    selectedStationId,
    selectedTrainId,
    selectedEdgeIds,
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
    const topPad = 76;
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
    if (onZoomChange) onZoomChange(1.0);
  };

  const flyTo = (wx, wy, targetScale = 0.045) => {
    const container = containerRef.current;
    if (!container) return;
    const rect = container.getBoundingClientRect();
    const w = rect.width;
    const h = rect.height;
    const token = ++animTokenRef.current;
    const s0 = transformRef.current.scale;
    const x0 = transformRef.current.offsetX;
    const y0 = transformRef.current.offsetY;
    const x1 = w / 2 - wx * targetScale;
    const y1 = h / 2 + wy * targetScale;
    const t0 = performance.now();
    const dur = 420;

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
      if (onZoomChange) {
        onZoomChange(nextScale / Math.max(1e-6, fitScaleRef.current));
      }
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  };

  const zoomAt = (sx, sy, factor) => {
    animTokenRef.current += 1;
    const tr = transformRef.current;
    const wx = (sx - tr.offsetX) / tr.scale;
    const wy = -(sy - tr.offsetY) / tr.scale;
    const minS = Math.min(0.001, fitScaleRef.current * 0.5);
    const nextScale = Math.min(Math.max(tr.scale * factor, minS), 3.0);
    tr.scale = nextScale;
    tr.offsetX = sx - wx * nextScale;
    tr.offsetY = sy + wy * nextScale;
    if (onZoomChange) {
      onZoomChange(nextScale / Math.max(1e-6, fitScaleRef.current));
    }
  };

  useImperativeHandle(ref, () => ({
    resetView,
    flyTo,
    zoomIn: () => {
      const rect = containerRef.current?.getBoundingClientRect();
      if (rect) zoomAt(rect.width / 2, rect.height / 2, 1.45);
    },
    zoomOut: () => {
      const rect = containerRef.current?.getBoundingClientRect();
      if (rect) zoomAt(rect.width / 2, rect.height / 2, 1 / 1.45);
    },
  }));

  // Reset view when network first loads
  useEffect(() => {
    if (network) resetView();
  }, [network]);

  // Resize observer + 60 FPS render loop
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
        ctx.fillStyle = '#060913';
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

          // 1. Rivers
          const rivers = net.rivers || {};
          ctx.strokeStyle = 'rgba(14, 165, 233, 0.22)';
          ctx.lineWidth = Math.max(2.0, 240 * scale);
          ctx.beginPath();
          for (const rpts of Object.values(rivers)) {
            if (!rpts || rpts.length < 2) continue;
            ctx.moveTo(toSX(rpts[0][0]), toSY(rpts[0][1]));
            for (let k = 1; k < rpts.length; k++) {
              ctx.lineTo(toSX(rpts[k][0]), toSY(rpts[k][1]));
            }
          }
          ctx.stroke();

          // Build disrupted edge lookup sets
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

          // 2. Track lanes batched by style
          const lanes = net.lanes || [];
          const batches = new Map();
          const dimPaths = [];
          const closedPaths = [];
          const tsrPaths = [];
          const selPaths = [];

          for (let i = 0; i < lanes.length; i++) {
            const lane = lanes[i];
            const [bx0, by0, bx1, by1] = lane._bbox;
            if (bx1 < minX || bx0 > maxX || by1 < minY || by0 > maxY) continue;

            if (selEdges.has(lane.edge_id)) {
              selPaths.push(lane.coordinates);
            }
            if (closedEdges.has(lane.edge_id)) {
              closedPaths.push(lane.coordinates);
              continue;
            }
            if (tsrEdges.has(lane.edge_id)) {
              tsrPaths.push(lane.coordinates);
              continue;
            }

            if (st.regionFilter !== 'all' && lane.region_id !== st.regionFilter) {
              dimPaths.push(lane.coordinates);
              continue;
            }

            const col = laneColor(lane, st.colorMode);
            const dashed = lane.structure === 'tunnel';
            const lw = lane.track_class.startsWith('high_speed')
              ? 2.5
              : lane.role === 'platform'
                ? 2.2
                : 1.7;
            const key = `${col}|${dashed ? 1 : 0}|${lw}`;
            let batch = batches.get(key);
            if (!batch) {
              batch = { col, dashed, lw, paths: [] };
              batches.set(key, batch);
            }
            batch.paths.push(lane.coordinates);
          }

          if (dimPaths.length > 0) {
            ctx.strokeStyle = 'rgba(71, 85, 105, 0.22)';
            ctx.lineWidth = Math.max(0.8, 1.5 * scale);
            ctx.beginPath();
            for (let i = 0; i < dimPaths.length; i++) {
              const coords = dimPaths[i];
              ctx.moveTo(toSX(coords[0][0]), toSY(coords[0][1]));
              for (let j = 1; j < coords.length; j++) {
                ctx.lineTo(toSX(coords[j][0]), toSY(coords[j][1]));
              }
            }
            ctx.stroke();
          }

          for (const batch of batches.values()) {
            ctx.strokeStyle = batch.col;
            ctx.lineWidth = Math.max(1.1, batch.lw * Math.min(2.5, scale * 120));
            ctx.setLineDash(batch.dashed ? [6, 5] : []);
            ctx.beginPath();
            for (let i = 0; i < batch.paths.length; i++) {
              const coords = batch.paths[i];
              ctx.moveTo(toSX(coords[0][0]), toSY(coords[0][1]));
              for (let j = 1; j < coords.length; j++) {
                ctx.lineTo(toSX(coords[j][0]), toSY(coords[j][1]));
              }
            }
            ctx.stroke();
          }
          ctx.setLineDash([]);

          // Disrupted TSR lanes (Amber dashed)
          if (tsrPaths.length > 0) {
            ctx.strokeStyle = '#f59e0b';
            ctx.lineWidth = Math.max(3.0, 3.2 * Math.min(2.6, scale * 120));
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
            ctx.lineWidth = Math.max(3.6, 3.8 * Math.min(2.8, scale * 120));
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
            ctx.lineWidth = 6.5;
            ctx.beginPath();
            for (const coords of selPaths) {
              ctx.moveTo(toSX(coords[0][0]), toSY(coords[0][1]));
              for (let j = 1; j < coords.length; j++) {
                ctx.lineTo(toSX(coords[j][0]), toSY(coords[j][1]));
              }
            }
            ctx.stroke();
          }

          // 3. Signals at deep zoom
          if (relZoom > 5.5 && Array.isArray(net.signals)) {
            ctx.fillStyle = '#22c55e';
            for (let i = 0; i < net.signals.length; i++) {
              const sg = net.signals[i];
              if (sg.x < minX || sg.x > maxX || sg.y < minY || sg.y > maxY) continue;
              ctx.fillRect(toSX(sg.x) - 1.5, toSY(sg.y) - 1.5, 3, 3);
            }
          }

          // 4. Buffer stops
          if (Array.isArray(net.buffer_stops)) {
            ctx.fillStyle = '#e11d48';
            for (let i = 0; i < net.buffer_stops.length; i++) {
              const b = net.buffer_stops[i];
              if (b.x < minX || b.x > maxX || b.y < minY || b.y > maxY) continue;
              ctx.fillRect(toSX(b.x) - 2, toSY(b.y) - 2, 4, 4);
            }
          }

          // 5. Stations
          const stations = net.stations || [];
          for (let i = 0; i < stations.length; i++) {
            const stn = stations[i];
            if (stn.x < minX || stn.x > maxX || stn.y < minY || stn.y > maxY) continue;
            const dimmed = st.regionFilter !== 'all' && stn.region_id !== st.regionFilter;
            const sx = toSX(stn.x);
            const sy = toSY(stn.y);
            const isMega = stn.tier === 'megacity' || stn.tier === 'regional_city';
            const isSel = st.selectedStationId === stn.id;

            let r = isMega ? 5.5 : stn.tier === 'freight_yard' ? 4.5 : 3.0;
            if (isSel) r += 3.5;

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

            if (
              st.showLabels &&
              !dimmed &&
              (stn.tier === 'megacity' || isSel || (isMega && relZoom > 1.8) || relZoom > 3.5)
            ) {
              ctx.font = stn.tier === 'megacity' ? 'bold 11px sans-serif' : '10px sans-serif';
              ctx.fillStyle = isSel ? '#38bdf8' : '#e2e8f0';
              ctx.textAlign = 'center';
              ctx.fillText(stn.name, sx, sy - r - 5);
            }
          }

          // 6. Live Trains
          const trainsList = st.trains || [];
          for (let i = 0; i < trainsList.length; i++) {
            const tr = trainsList[i];
            if (tr.x < minX || tr.x > maxX || tr.y < minY || tr.y > maxY) continue;
            const sx = toSX(tr.x);
            const sy = toSY(tr.y);
            const isSel = st.selectedTrainId === tr.train_number;
            const col = tr.is_broken_down
              ? '#f43f5e'
              : tr.is_held
                ? '#f59e0b'
                : TRAIN_CLASS_COLORS[tr.service_class] || '#38bdf8';

            if (isSel) {
              ctx.beginPath();
              ctx.arc(sx, sy, 12, 0, Math.PI * 2);
              ctx.strokeStyle = '#ffffff';
              ctx.lineWidth = 2;
              ctx.stroke();
            }

            ctx.save();
            ctx.translate(sx, sy);
            // Canvas Y is inverted relative to world Y
            ctx.rotate((-tr.angle * Math.PI) / 180);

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
            ctx.restore();

            if (st.showLabels && (isSel || tr.is_broken_down || relZoom > 2.6)) {
              ctx.font = isSel ? 'bold 11px monospace' : '10px monospace';
              ctx.fillStyle = tr.is_broken_down ? '#fda4af' : tr.is_held ? '#fde68a' : '#f8fafc';
              ctx.textAlign = 'left';
              ctx.fillText(tr.train_number, sx + 9, sy + 3);
            }
          }

          // HUD coordinate footer inside canvas bottom-left
          if (hoverCoordRef.current) {
            ctx.font = '11px monospace';
            ctx.fillStyle = 'rgba(148, 163, 184, 0.85)';
            ctx.textAlign = 'right';
            ctx.fillText(
              `X: ${hoverCoordRef.current.x.toFixed(0)}m | Y: ${hoverCoordRef.current.y.toFixed(0)}m`,
              w - 16,
              h - 14
            );
          }
        }

        ctx.restore();
      }
      rafId = requestAnimationFrame(renderFrame);
    };

    rafId = requestAnimationFrame(renderFrame);
    return () => cancelAnimationFrame(rafId);
  }, []);

  // Mouse & keyboard interactions
  const handleWheel = (e) => {
    e.preventDefault();
    const rect = canvasRef.current.getBoundingClientRect();
    zoomAt(e.clientX - rect.left, e.clientY - rect.top, e.deltaY < 0 ? 1.22 : 1 / 1.22);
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
      hoverCoordRef.current = {
        x: (e.clientX - rect.left - offsetX) / scale,
        y: -(e.clientY - rect.top - offsetY) / scale,
      };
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

    const hitTrack = () => {
      const tolW = 14 / scale;
      const tolSq = tolW * tolW;
      let bestLane = null;
      let bestSq = tolSq;
      const lanes = st.network.lanes || [];
      for (let i = 0; i < lanes.length; i++) {
        const lane = lanes[i];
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

    if (st.selectMode === 'track') {
      const lane = hitTrack();
      if (lane && onSelectTrack) onSelectTrack(lane);
      else if (onClearSelection) onClearSelection();
      return;
    }

    // Priority in Auto mode: Train -> Station -> Track Lane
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

    const lane = hitTrack();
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
        className={`rail-canvas ${selectMode === 'track' ? 'rail-canvas-crosshair' : ''}`}
        tabIndex={0}
        onWheel={handleWheel}
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUp}
        onMouseLeave={() => {
          dragRef.current.active = false;
        }}
      />
    </div>
  );
});

export default RailMapCanvas;
