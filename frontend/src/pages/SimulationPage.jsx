import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlertOctagon,
  ChevronLeft,
  ChevronRight,
  Crosshair,
  Download,
  Maximize2,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  Search,
  SkipForward,
  Tag,
  Trash2,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import {
  apiFetch,
  clearSessionId,
  closeSession,
  formatDuration,
  getSessionId,
  getWebSocketUrl,
  hasExplicitUrlSession,
  setSessionId,
} from '../api';
import RailMapCanvas from '../components/sim/RailMapCanvas';
import DisruptionBuilder from '../components/sim/DisruptionBuilder';
import StationFocusCard from '../components/sim/StationFocusCard';
import TrackDisruptionPanel from '../components/sim/TrackDisruptionPanel';
import TrainInspectorPanel from '../components/sim/TrainInspectorPanel';
import './SimulationPage.css';

const DAYS = [
  { id: 'mon', label: 'Monday' },
  { id: 'tue', label: 'Tuesday' },
  { id: 'wed', label: 'Wednesday' },
  { id: 'thu', label: 'Thursday' },
  { id: 'fri', label: 'Friday' },
  { id: 'sat', label: 'Saturday' },
  { id: 'sun', label: 'Sunday' },
];

const MODELS = [
  { id: 'hybrid_ai', label: 'Hybrid AI (Entity PPO + Guardrails)' },
  { id: 'ai_entity_ppo', label: 'Entity-Attention PPO (Neural)' },
  { id: 'smart_lookahead', label: 'Smart Lookahead Heuristic' },
  { id: 'priority_greedy', label: 'Priority Greedy' },
  { id: 'fifo', label: 'FIFO Outage Recovery' },
  { id: 'static', label: 'Static Nominal (Baseline)' },
];

const MAP_LEGENDS = {
  class: {
    title: 'Track Class',
    items: [
      { label: 'High-Speed (15kV)', color: '#00f0ff' },
      { label: 'High-Speed (25kV)', color: '#c084fc' },
      { label: 'Regional / Fast', color: '#4ade80' },
      { label: 'Commuter / Ring', color: '#e879f9' },
      { label: 'Freight', color: '#fb923c' },
      { label: 'Station Platform', color: '#facc15' },
    ],
  },
  electrification: {
    title: 'Electrification',
    items: [
      { label: '15 kV AC', color: '#00f0ff' },
      { label: '25 kV AC', color: '#c084fc' },
      { label: 'Dual 15/25 kV', color: '#22d3ee' },
      { label: 'Diesel / Non-Elec', color: '#f59e0b' },
    ],
  },
  structure: {
    title: 'Structure',
    items: [
      { label: 'Surface (At-Grade)', color: '#38bdf8' },
      { label: 'Bridge / Viaduct', color: '#facc15' },
      { label: 'Tunnel (Dashed)', color: '#f43f5e', dashed: true },
    ],
  },
};

function hydrateGeometry(raw) {
  const lanes = (raw.lanes || []).map((lane) => {
    let x0 = Infinity;
    let y0 = Infinity;
    let x1 = -Infinity;
    let y1 = -Infinity;
    for (const pt of lane.coordinates || []) {
      if (pt[0] < x0) x0 = pt[0];
      if (pt[0] > x1) x1 = pt[0];
      if (pt[1] < y0) y0 = pt[1];
      if (pt[1] > y1) y1 = pt[1];
    }
    return { ...lane, _bbox: [x0, y0, x1, y1] };
  });
  return { ...raw, lanes };
}

function hhmmToSec(hhmm) {
  const [h, m] = (hhmm || '00:00').split(':').map(Number);
  return ((Number.isFinite(h) ? h : 0) * 3600 + (Number.isFinite(m) ? m : 0) * 60) % 86400;
}

function secToHhmm(sec) {
  const s = Math.max(0, Math.round(Number(sec) || 0)) % 86400;
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
}

const HOURS_24 = Array.from({ length: 24 }, (_, i) => String(i).padStart(2, '0'));
const MINUTES_60 = Array.from({ length: 60 }, (_, i) => String(i).padStart(2, '0'));

/** Locale-independent 24-hour HH:MM selector (never renders AM/PM). */
function Time24Picker({ value, onChange, disabled, ariaLabelPrefix }) {
  const [rawH, rawM] = String(value || '00:00').split(':');
  const hh = HOURS_24.includes(rawH) ? rawH : '00';
  const mm = MINUTES_60.includes(rawM) ? rawM : '00';

  return (
    <div className="time-24-picker">
      <select
        className="mono"
        aria-label={`${ariaLabelPrefix} Hour (24h)`}
        value={hh}
        onChange={(e) => onChange(`${e.target.value}:${mm}`)}
        disabled={disabled}
      >
        {HOURS_24.map((h) => (
          <option key={h} value={h}>
            {h}
          </option>
        ))}
      </select>
      <span className="time-24-sep mono">:</span>
      <select
        className="mono"
        aria-label={`${ariaLabelPrefix} Minute`}
        value={mm}
        onChange={(e) => onChange(`${hh}:${e.target.value}`)}
        disabled={disabled}
      >
        {MINUTES_60.map((m) => (
          <option key={m} value={m}>
            {m}
          </option>
        ))}
      </select>
    </div>
  );
}

function computeWindowPreview(startDay, startTime, endDay, endTime) {
  const order = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];
  const si = order.indexOf(startDay);
  const ei = order.indexOf(endDay);
  if (si < 0 || ei < 0) {
    return { hrs: null, mins: null, wraps: false, span: 0 };
  }
  const st = hhmmToSec(startTime);
  const et = hhmmToSec(endTime);
  let span = 0;
  if (ei > si) span = ei - si;
  else if (ei < si) span = 7 - si + ei;
  else span = et > st ? 0 : 7;
  const totalSec = span * 86400 + et - st;
  const hrs = Math.floor(totalSec / 3600);
  const mins = Math.round((totalSec % 3600) / 60);
  const wraps = ei < si || (ei === si && et <= st);
  return { hrs, mins, wraps, span };
}

export default function SimulationPage() {
  const mapRef = useRef(null);
  const wsRef = useRef(null);

  const [sessionId, setActiveSessionId] = useState(() => getSessionId());
  const [network, setNetwork] = useState(null);
  const [corridors, setCorridors] = useState([]);
  const [netLoading, setNetLoading] = useState(true);
  const [netError, setNetError] = useState('');

  const [telemetry, setTelemetry] = useState(null);
  const [wsConnected, setWsConnected] = useState(false);
  const [simBusy, setSimBusy] = useState(false);

  // Sidebar & layout
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [sidebarWidth, setSidebarWidth] = useState(360);
  const [sidebarTab, setSidebarTab] = useState('controls'); // controls | disruptions | trains | log

  // Map view & selection
  const [colorMode, setColorMode] = useState('class');
  const [regionFilter, setRegionFilter] = useState('all');
  const [levelFilter, setLevelFilter] = useState('all');
  const [showLabels, setShowLabels] = useState(true);
  const [legendOpen, setLegendOpen] = useState(true);
  const [zoomRel, setZoomRel] = useState(1.0);
  const [mapSearch, setMapSearch] = useState('');

  const [selectedStation, setSelectedStation] = useState(null);
  const [selectedTrainId, setSelectedTrainId] = useState(null);
  const [selectedEdgeInfo, setSelectedEdgeInfo] = useState(null);

  // Controls state (multi-day window: Start Day/Time -> End Day/Time)
  const [startDayInput, setStartDayInput] = useState('');
  const [startTimeInput, setStartTimeInput] = useState('00:00');
  const [endDayInput, setEndDayInput] = useState('');
  const [endTimeInput, setEndTimeInput] = useState('00:00');
  const [speedDraft, setSpeedDraft] = useState(null);
  const [trainSearch, setTrainSearch] = useState('');
  const [trainStatusFilter, setTrainStatusFilter] = useState('all');
  const [trainClassFilter, setTrainClassFilter] = useState('all');
  const [bannerError, setBannerError] = useState('');
  const [summaryDismissed, setSummaryDismissed] = useState(false);
  const [logDownloaded, setLogDownloaded] = useState(false);

  // Re-arm completion modal and one-time log download flag whenever a fresh/reset run starts
  useEffect(() => {
    if (!telemetry?.day_completed) {
      setSummaryDismissed(false);
      setLogDownloaded(false);
    } else if (telemetry.log_available === false) {
      setLogDownloaded(true);
    }
  }, [telemetry?.day_completed, telemetry?.log_available]);

  const completedRef = useRef(false);
  useEffect(() => {
    completedRef.current = Boolean(telemetry?.day_completed);
  }, [telemetry?.day_completed]);

  // Clean up transient session on browser close/reload, or when leaving after a finished run
  useEffect(() => {
    if (hasExplicitUrlSession()) return undefined;
    const onPageHide = () => {
      try {
        navigator.sendBeacon(`/api/sim/sessions/${encodeURIComponent(sessionId)}/close`);
      } catch {
        // ignore beacon errors
      }
      clearSessionId(sessionId);
    };
    window.addEventListener('pagehide', onPageHide);
    return () => {
      window.removeEventListener('pagehide', onPageHide);
      if (completedRef.current) {
        completedRef.current = false;
        closeSession(sessionId);
        clearSessionId(sessionId);
      }
    };
  }, [sessionId]);

  // Sync window pickers on session load or server reset
  useEffect(() => {
    if (!telemetry) return;
    setStartDayInput(telemetry.start_day || '');
    setEndDayInput(telemetry.end_day || '');
    if (telemetry.start_time_sec !== undefined) setStartTimeInput(secToHhmm(telemetry.start_time_sec));
    if (telemetry.end_time_sec !== undefined) setEndTimeInput(secToHhmm(telemetry.end_time_sec));
  }, [
    telemetry?.start_day,
    telemetry?.end_day,
    telemetry?.start_time_sec,
    telemetry?.end_time_sec,
  ]);

  // Load 149-station network geometry & corridor index once
  useEffect(() => {
    let active = true;
    setNetLoading(true);
    Promise.all([
      fetch('/api/network').then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      }),
      fetch('/api/network/corridors')
        .then((r) => (r.ok ? r.json() : { corridors: [] }))
        .catch(() => ({ corridors: [] })),
    ])
      .then(([data, corrData]) => {
        if (active) {
          setNetwork(hydrateGeometry(data));
          setCorridors(corrData.corridors || []);
          setNetLoading(false);
        }
      })
      .catch((err) => {
        if (active) {
          setNetError(err.message || 'Failed to load rail network geometry.');
          setNetLoading(false);
        }
      });
    return () => {
      active = false;
    };
  }, []);

  // Connect WebSocket for current Model B session + fallback polling
  useEffect(() => {
    let closed = false;
    let reconnectTimer = null;
    let pollTimer = null;

    const fetchInitial = () => {
      apiFetch('/api/sim/telemetry', {}, sessionId)
        .then((frame) => {
          if (!closed) setTelemetry(frame);
        })
        .catch(() => {});
    };

    fetchInitial();

    const connectWs = () => {
      if (closed) return;
      const ws = new WebSocket(getWebSocketUrl(sessionId));
      wsRef.current = ws;

      ws.onopen = () => {
        if (!closed) setWsConnected(true);
      };

      ws.onmessage = (ev) => {
        if (closed) return;
        try {
          const data = JSON.parse(ev.data);
          if (data && data.kpis) setTelemetry(data);
        } catch {
          // ignore pong text frames
        }
      };

      ws.onclose = () => {
        if (closed) return;
        setWsConnected(false);
        reconnectTimer = setTimeout(connectWs, 2000);
      };

      ws.onerror = () => {
        ws.close();
      };
    };

    connectWs();

    pollTimer = setInterval(() => {
      if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) {
        fetchInitial();
      } else {
        try {
          wsRef.current.send('ping');
        } catch {
          // ignore
        }
      }
    }, 3000);

    return () => {
      closed = true;
      clearTimeout(reconnectTimer);
      clearInterval(pollTimer);
      if (wsRef.current) {
        wsRef.current.close();
        wsRef.current = null;
      }
    };
  }, [sessionId]);

  const kpis = telemetry?.kpis || {};
  const trains = telemetry?.trains || [];
  const platforms = telemetry?.platforms || [];
  const disruptions = telemetry?.active_disruptions || [];
  const recentActions = telemetry?.recent_actions || [];
  const simStatus = telemetry?.sim_status || 'STOPPED';
  const activeModel = telemetry?.dispatcher_model ?? '';
  const activeDay = telemetry?.start_day || telemetry?.calendar_day || '';
  const activeEndDay = telemetry?.end_day || '';
  const currentDayName = telemetry?.current_day_name || kpis.current_day_name || activeDay;
  const speedMult = speedDraft !== null ? speedDraft : telemetry?.speed_multiplier ?? 5;
  const windowPreview = useMemo(
    () => computeWindowPreview(startDayInput, startTimeInput, endDayInput, endTimeInput),
    [startDayInput, startTimeInput, endDayInput, endTimeInput]
  );

  const selectedTrain = useMemo(
    () => trains.find((t) => t.train_number === selectedTrainId) || null,
    [trains, selectedTrainId]
  );

  const selectedEdgeIds = useMemo(() => {
    if (!selectedEdgeInfo) return [];
    const ids = [selectedEdgeInfo.edge_id];
    if (selectedEdgeInfo.reverse_edge_id) ids.push(selectedEdgeInfo.reverse_edge_id);
    return ids;
  }, [selectedEdgeInfo]);

  const sendControl = useCallback(
    async (payload) => {
      setBannerError('');
      if (payload.action === 'play' || payload.action === 'step') {
        if (!activeModel) {
          setBannerError('Please select a Dispatcher Policy before starting the simulation.');
          return;
        }
        if ((!activeDay || !activeEndDay) && (!startDayInput || !endDayInput)) {
          setBannerError('Please choose Start Day and End Day before starting the simulation.');
          return;
        }
      }
      setSimBusy(true);
      try {
        if (
          (payload.action === 'play' || payload.action === 'step') &&
          (!activeDay || !activeEndDay) &&
          startDayInput &&
          endDayInput
        ) {
          await apiFetch(
            '/api/sim/day',
            {
              method: 'POST',
              body: JSON.stringify({
                start_day: startDayInput,
                start_time_sec: hhmmToSec(startTimeInput),
                end_day: endDayInput,
                end_time_sec: hhmmToSec(endTimeInput),
                pure_timetable: true,
              }),
            },
            sessionId
          );
        }
        const res = await apiFetch(
          '/api/sim/control',
          { method: 'POST', body: JSON.stringify(payload) },
          sessionId
        );
        if (res.frame) setTelemetry(res.frame);
      } catch (err) {
        setBannerError(err.message);
      } finally {
        setSimBusy(false);
      }
    },
    [
      sessionId,
      activeModel,
      activeDay,
      activeEndDay,
      startDayInput,
      startTimeInput,
      endDayInput,
      endTimeInput,
    ]
  );

  const handleModelSwitch = async (modelId) => {
    setBannerError('');
    try {
      await apiFetch(
        '/api/sim/model',
        { method: 'POST', body: JSON.stringify({ model: modelId }) },
        sessionId
      );
      const frame = await apiFetch('/api/sim/telemetry', {}, sessionId);
      setTelemetry(frame);
    } catch (err) {
      setBannerError(err.message);
    }
  };

  const handleApplyWindow = async (
    sDay = startDayInput,
    sTime = startTimeInput,
    eDay = endDayInput,
    eTime = endTimeInput
  ) => {
    setBannerError('');
    if (!sDay || !eDay) {
      const msg = 'Please choose both Start Day and End Day first.';
      setBannerError(msg);
      return { ok: false, error: msg };
    }
    setSimBusy(true);
    try {
      const res = await apiFetch(
        '/api/sim/day',
        {
          method: 'POST',
          body: JSON.stringify({
            start_day: sDay,
            start_time_sec: hhmmToSec(sTime),
            end_day: eDay,
            end_time_sec: hhmmToSec(eTime),
            pure_timetable: true,
          }),
        },
        sessionId
      );
      if (res.frame) setTelemetry(res.frame);
      return { ok: true };
    } catch (err) {
      setBannerError(err.message);
      return { ok: false, error: err.message };
    } finally {
      setSimBusy(false);
    }
  };

  const resetLocalSessionState = (newSid) => {
    completedRef.current = false;
    setSessionId(newSid);
    setActiveSessionId(newSid);
    setTelemetry(null);
    setStartDayInput('');
    setEndDayInput('');
    setStartTimeInput('00:00');
    setEndTimeInput('00:00');
    setSelectedEdgeInfo(null);
    setSelectedTrainId(null);
    setSelectedStation(null);
    setSummaryDismissed(false);
    setLogDownloaded(false);
    setBannerError('');
  };

  const handleNewSession = async () => {
    setBannerError('');
    const prevSid = sessionId;
    try {
      await closeSession(prevSid);
      const res = await fetch('/api/sim/sessions/new', { method: 'POST' });
      const data = await res.json();
      if (data.session?.session_id) {
        resetLocalSessionState(data.session.session_id);
      }
    } catch (err) {
      setBannerError(err.message || 'Failed creating new session');
    }
  };

  const handleEndRunCleanup = async () => {
    setSummaryDismissed(true);
    await handleNewSession();
  };

  const logAvailable = Boolean(telemetry?.day_completed && telemetry?.log_available && !logDownloaded);
  const latestActions = recentActions.slice(0, 5);

  const handleExportLog = async (fmt) => {
    if (!logAvailable) return;
    setBannerError('');
    try {
      const url = `/api/sim/logs/export?format=${encodeURIComponent(fmt)}&sessionId=${encodeURIComponent(sessionId)}`;
      const res = await fetch(url);
      if (!res.ok) {
        let detail = `Log download failed (${res.status})`;
        try {
          const err = await res.json();
          if (err.detail) detail = err.detail;
        } catch {
          // ignore non-json errors
        }
        throw new Error(detail);
      }
      const blob = await res.blob();
      const dispo = res.headers.get('content-disposition') || '';
      const match = dispo.match(/filename="?([^"]+)"?/i);
      const filename = match?.[1] || `rail_dispatch_${fmt === 'csv' ? 'log.csv' : 'report.json'}`;
      const objUrl = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = objUrl;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(objUrl);
      setLogDownloaded(true);
      const frame = await apiFetch('/api/sim/telemetry', {}, sessionId);
      setTelemetry(frame);
    } catch (err) {
      setBannerError(err.message || 'Failed to download operations log.');
    }
  };

  const canInjectDisruption = Boolean(activeModel && (activeDay || startDayInput) && (activeEndDay || endDayInput));

  const handleSelectTrack = async (lane) => {
    setSelectedStation(null);
    setSelectedTrainId(null);
    if (!canInjectDisruption) return;
    try {
      const detail = await fetch(`/api/network/edge/${encodeURIComponent(lane.edge_id)}`).then((r) =>
        r.json()
      );
      setSelectedEdgeInfo(detail);
    } catch {
      setSelectedEdgeInfo({
        edge_id: lane.edge_id,
        track_class: lane.track_class,
        role: lane.role,
        region_id: lane.region_id,
        speed_kmh: lane.speed_kmh,
        length_m: lane.length_m,
        electrification: lane.electrification,
        structure: lane.structure,
      });
    }
  };

  const applyDisruptionEndpoint = async (endpoint, payload) => {
    if (!activeDay && startDayInput && endDayInput) {
      const winRes = await handleApplyWindow(startDayInput, startTimeInput, endDayInput, endTimeInput);
      if (!winRes?.ok) {
        throw new Error(winRes?.error || 'Failed to initialize simulation window.');
      }
    }
    const res = await apiFetch(
      endpoint,
      { method: 'POST', body: JSON.stringify(payload) },
      sessionId
    );
    const frame = await apiFetch('/api/sim/telemetry', {}, sessionId);
    setTelemetry(frame);
    return res;
  };

  const handleApplyDisruption = (payload) => applyDisruptionEndpoint('/api/disruption/track', payload);
  const handleInjectStationDisruption = (payload) => applyDisruptionEndpoint('/api/disruption/station', payload);
  const handleInjectCorridorDisruption = (payload) => applyDisruptionEndpoint('/api/disruption/corridor', payload);

  const handleClearDisruption = async (disruptionId) => {
    setBannerError('');
    try {
      await apiFetch(
        `/api/disruption/clear/${encodeURIComponent(disruptionId)}`,
        { method: 'DELETE' },
        sessionId
      );
      const frame = await apiFetch('/api/sim/telemetry', {}, sessionId);
      setTelemetry(frame);
    } catch (err) {
      setBannerError(err.message);
    }
  };

  const handleClearAllDisruptions = async () => {
    setBannerError('');
    try {
      await apiFetch('/api/disruption/clear-all', { method: 'POST' }, sessionId);
      const frame = await apiFetch('/api/sim/telemetry', {}, sessionId);
      setTelemetry(frame);
    } catch (err) {
      setBannerError(err.message);
    }
  };

  const handleTrainIntervene = async (payload) => {
    const res = await apiFetch(
      '/api/override/train',
      { method: 'POST', body: JSON.stringify(payload) },
      sessionId
    );
    const frame = await apiFetch('/api/sim/telemetry', {}, sessionId);
    setTelemetry(frame);
    return res;
  };

  const handleRegionChange = (nextRegion) => {
    setRegionFilter(nextRegion);
    if (nextRegion === 'all') {
      mapRef.current?.resetView();
      return;
    }
    if (!network) return;
    let x0 = Infinity;
    let y0 = Infinity;
    let x1 = -Infinity;
    let y1 = -Infinity;
    for (const st of network.stations || []) {
      if (st.region_id === nextRegion) {
        if (st.x < x0) x0 = st.x;
        if (st.x > x1) x1 = st.x;
        if (st.y < y0) y0 = st.y;
        if (st.y > y1) y1 = st.y;
      }
    }
    for (const lane of network.lanes || []) {
      if (lane.region_id === nextRegion && lane._bbox) {
        const [bx0, by0, bx1, by1] = lane._bbox;
        if (bx0 < x0) x0 = bx0;
        if (by0 < y0) y0 = by0;
        if (bx1 > x1) x1 = bx1;
        if (by1 > y1) y1 = by1;
      }
    }
    if (Number.isFinite(x0)) {
      mapRef.current?.fitBounds(x0, y0, x1, y1);
    }
  };

  // Search suggestions (stations + live trains)
  const searchMatches = useMemo(() => {
    const q = mapSearch.trim().toLowerCase();
    if (!q || !network) return [];
    const stMatches = (network.stations || [])
      .filter((s) => s.name.toLowerCase().includes(q) || s.id.toLowerCase().includes(q))
      .slice(0, 6)
      .map((s) => ({ kind: 'station', id: s.id, label: s.name, sub: s.region_id, item: s }));
    const trMatches = trains
      .filter(
        (t) =>
          t.train_number.toLowerCase().includes(q) ||
          (t.train_name || '').toLowerCase().includes(q)
      )
      .slice(0, 5)
      .map((t) => ({
        kind: 'train',
        id: t.train_number,
        label: `${t.train_number} (${t.train_name})`,
        sub: `${t.speed_kmh} km/h • ${t.status}`,
        item: t,
      }));
    return [...trMatches, ...stMatches];
  }, [mapSearch, network, trains]);

  const filteredTrains = useMemo(() => {
    const q = trainSearch.trim().toLowerCase();
    return trains.filter((t) => {
      if (trainClassFilter !== 'all' && t.service_class !== trainClassFilter) return false;
      if (trainStatusFilter === 'delayed' && t.delay_sec <= 60) return false;
      if (trainStatusFilter === 'held' && !t.is_held) return false;
      if (trainStatusFilter === 'broken' && !t.is_broken_down) return false;
      if (trainStatusFilter === 'running' && t.status !== 'running') return false;
      if (
        q &&
        !t.train_number.toLowerCase().includes(q) &&
        !(t.train_name || '').toLowerCase().includes(q) &&
        !(t.origin_station || '').toLowerCase().includes(q) &&
        !(t.dest_station || '').toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [trains, trainSearch, trainStatusFilter, trainClassFilter]);

  const startResize = (e) => {
    const startX = e.clientX;
    const startW = sidebarWidth;
    const onMove = (me) => {
      setSidebarWidth(Math.max(280, Math.min(540, startW + (me.clientX - startX))));
    };
    const onUp = () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  return (
    <div className="sim-studio">
      {/* LEFT WORKBENCH SIDEBAR */}
      {sidebarOpen && (
        <aside className="sim-sidebar glass-panel" style={{ width: sidebarWidth }}>
          <div className="sidebar-top-bar">
            <div className="session-pill-row">
              <span className={`ws-dot ${wsConnected ? 'ws-on' : 'ws-off'}`} />
              <span className="session-id-txt">
                {wsConnected ? 'Live Workbench' : 'Connecting...'}
              </span>
            </div>
            <button
              type="button"
              className="mini-icon-btn"
              onClick={() => setSidebarOpen(false)}
              title="Collapse Sidebar"
            >
              <ChevronLeft size={15} />
            </button>
          </div>

          {/* Clock + Playback */}
          <div className="clock-card">
            <div>
              <div className="clock-time mono">
                <span className="clock-day-badge">{currentDayName ? currentDayName.toUpperCase() : '--'}</span>{' '}
                {kpis.time_formatted || '00:00:00'}
              </div>
              <div className="clock-sub">
                {activeDay && activeEndDay
                  ? `Window ${activeDay.toUpperCase()} ${secToHhmm(telemetry?.start_time_sec ?? 0)} → ${activeEndDay.toUpperCase()} ${secToHhmm(telemetry?.end_time_sec ?? 0)} • `
                  : 'No window selected • '}
                <span className="mono">{kpis.window_progress_pct ?? 0}%</span> •{' '}
                <span className={simStatus === 'RUNNING' ? 'txt-emerald' : 'txt-amber'}>
                  {kpis.auto_paused ? 'AUTO-PAUSED' : simStatus}
                </span>
              </div>
            </div>
            <div className="playback-btns">
              {simStatus === 'RUNNING' ? (
                <button
                  type="button"
                  className="btn btn-warning"
                  onClick={() => sendControl({ action: 'pause' })}
                  disabled={simBusy}
                  title="Pause"
                >
                  <Pause size={15} />
                </button>
              ) : (
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => sendControl({ action: 'play' })}
                  disabled={simBusy}
                  title="Play"
                >
                  <Play size={15} fill="currentColor" />
                </button>
              )}
              <button
                type="button"
                className="btn"
                onClick={() => sendControl({ action: 'step' })}
                disabled={simBusy || simStatus === 'RUNNING'}
                title="Step +2s"
              >
                <SkipForward size={15} />
              </button>
              <button
                type="button"
                className="btn"
                onClick={() =>
                  sendControl({
                    action: 'reset',
                    start_day: activeDay || startDayInput,
                    start_time_sec: hhmmToSec(startTimeInput),
                    end_day: activeEndDay || endDayInput,
                    end_time_sec: hhmmToSec(endTimeInput),
                  })
                }
                disabled={simBusy || !activeModel || (!activeDay && !startDayInput)}
                title="Reset Window"
              >
                <RotateCcw size={15} />
              </button>
            </div>
          </div>

          {/* Sidebar Tabs */}
          <div className="sidebar-tabs">
            {[
              ['controls', 'Controls'],
              ['disruptions', `Disruptions (${disruptions.length})`],
              ['trains', `Trains (${trains.length})`],
              ['log', 'AI Log'],
            ].map(([id, lbl]) => (
              <button
                key={id}
                type="button"
                className={`sb-tab ${sidebarTab === id ? 'sb-tab-active' : ''}`}
                onClick={() => setSidebarTab(id)}
              >
                {lbl}
              </button>
            ))}
          </div>

          <div className="sidebar-body">
            {sidebarTab === 'controls' && (
              <div className="sb-section">
                <div className="control-block">
                  <label>Dispatcher Policy (Hot-Swappable Live)</label>
                  <select
                    value={activeModel}
                    onChange={(e) => handleModelSwitch(e.target.value)}
                  >
                    <option value="" disabled>
                      -- Select Dispatcher Policy --
                    </option>
                    {MODELS.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.label}
                      </option>
                    ))}
                  </select>
                  {!activeModel && (
                    <span className="sub-cell" style={{ color: '#fbbf24' }}>
                      Choose a policy above to configure and run the simulation.
                    </span>
                  )}
                </div>

                {Boolean(activeModel) && (
                  <>
                    <div className="window-picker-card">
                      <div className="window-picker-head">
                        <span>Simulation Schedule Window</span>
                        <span className="mono badge badge-cyan">
                          {windowPreview.hrs === null
                            ? 'Select days'
                            : `${windowPreview.hrs}h ${String(windowPreview.mins).padStart(2, '0')}m${
                                windowPreview.wraps ? ' • wraps' : ''
                              }`}
                        </span>
                      </div>

                      <div className="control-block-row">
                        <div className="control-block">
                          <label>Start Day</label>
                          <select
                            value={startDayInput}
                            onChange={(e) => setStartDayInput(e.target.value)}
                            disabled={simBusy}
                          >
                            <option value="" disabled>
                              -- Choose Day --
                            </option>
                            {DAYS.map((d) => (
                              <option key={d.id} value={d.id}>
                                {d.label}
                              </option>
                            ))}
                          </select>
                        </div>
                        <div className="control-block">
                          <label>Start Time (24h)</label>
                          <Time24Picker
                            value={startTimeInput}
                            onChange={setStartTimeInput}
                            disabled={simBusy}
                            ariaLabelPrefix="Start Time"
                          />
                        </div>
                      </div>

                      <div className="control-block-row">
                        <div className="control-block">
                          <label>End Day</label>
                          <select
                            value={endDayInput}
                            onChange={(e) => setEndDayInput(e.target.value)}
                            disabled={simBusy}
                          >
                            <option value="" disabled>
                              -- Choose Day --
                            </option>
                            {DAYS.map((d) => (
                              <option key={d.id} value={d.id}>
                                {d.label}
                              </option>
                            ))}
                          </select>
                        </div>
                        <div className="control-block">
                          <label>End Time (24h)</label>
                          <Time24Picker
                            value={endTimeInput}
                            onChange={setEndTimeInput}
                            disabled={simBusy}
                            ariaLabelPrefix="End Time"
                          />
                        </div>
                      </div>

                      <button
                        type="button"
                        className="btn btn-primary full-w"
                        disabled={simBusy}
                        onClick={() => handleApplyWindow()}
                      >
                        <RotateCcw size={13} />
                        <span>{simBusy ? 'Preparing Window...' : 'Apply Schedule Window'}</span>
                      </button>
                    </div>

                    <div className="control-block">
                      <div className="speed-head">
                        <label>Simulation Speed</label>
                        <span className="mono badge badge-cyan">{Number(speedMult).toFixed(1)}x</span>
                      </div>
                      <input
                        type="range"
                        min={1}
                        max={50}
                        step={1}
                        value={speedMult}
                        onChange={(e) => setSpeedDraft(Number(e.target.value))}
                        onMouseUp={(e) => {
                          const val = Number(e.target.value);
                          setSpeedDraft(null);
                          sendControl({ action: 'set_speed', speed: val });
                        }}
                        onTouchEnd={(e) => {
                          const val = Number(e.target.value);
                          setSpeedDraft(null);
                          sendControl({ action: 'set_speed', speed: val });
                        }}
                      />
                    </div>

                    {/* Live KPIs */}
                    <div className="live-kpis-grid">
                      <div className="lkpi">
                        <span>Active / Done / Cxl</span>
                        <strong className="mono">
                          {kpis.active_trains_count ?? 0} / {kpis.completed_trains_count ?? 0} /{' '}
                          {kpis.cancelled_trains_count ?? 0}
                        </strong>
                      </div>
                      <div className="lkpi">
                        <span>Punctuality (&le;3m)</span>
                        <strong className="mono" style={{ color: '#34d399' }}>
                          {(kpis.punctuality_pct ?? 0).toFixed(1)}%
                        </strong>
                      </div>
                      <div className="lkpi">
                        <span>Mean / Max Delay</span>
                        <strong className="mono">
                          {Math.round(kpis.mean_delay_sec ?? 0)}s / {Math.round(kpis.max_delay_sec ?? 0)}s
                        </strong>
                      </div>
                      <div className="lkpi">
                        <span>AI Actions / Reroutes</span>
                        <strong className="mono">
                          {kpis.total_actions_taken ?? 0} / {kpis.reroutes_applied ?? 0}
                        </strong>
                      </div>
                      <div className="lkpi">
                        <span>Signal Stops</span>
                        <strong className="mono">{kpis.signal_stops ?? 0}</strong>
                      </div>
                      <div className="lkpi">
                        <span>Collisions / Deadlocks</span>
                        <strong
                          className="mono"
                          style={{
                            color:
                              (kpis.collisions ?? 0) + (kpis.deadlocks ?? 0) > 0
                                ? '#fb7185'
                                : '#34d399',
                          }}
                        >
                          {kpis.collisions ?? 0} / {kpis.deadlocks ?? 0}
                        </strong>
                      </div>
                    </div>

                    <div className="tip-box">
                      <Crosshair size={15} />
                      <span>
                        Open the <strong>Disruptions</strong> tab (or click any station or track
                        segment on the map) to test platform outages, speed limits, and automatic
                        rerouting.
                      </span>
                    </div>
                  </>
                )}
              </div>
            )}

            {sidebarTab === 'disruptions' && (
              <div className="sb-section">
                <DisruptionBuilder
                  stations={network?.stations || []}
                  corridors={corridors}
                  canInject={canInjectDisruption}
                  simBusy={simBusy}
                  onInjectStation={handleInjectStationDisruption}
                  onInjectCorridor={handleInjectCorridorDisruption}
                />

                <div className="sb-section-head">
                  <span>Active Disruptions &amp; Holds</span>
                  {disruptions.length > 0 && (
                    <button
                      type="button"
                      className="mini-icon-btn"
                      onClick={handleClearAllDisruptions}
                    >
                      <Trash2 size={12} /> Clear User
                    </button>
                  )}
                </div>
                {disruptions.length === 0 ? (
                  <p className="empty-hint">No active track closures, TSRs, or breakdowns.</p>
                ) : (
                  <div className="list-stack">
                    {disruptions.map((d) => (
                      <div key={d.id} className="list-item-card">
                        <div className="item-top">
                          <span
                            className={`badge ${
                              d.severity === 'critical'
                                ? 'badge-rose'
                                : d.severity === 'warning'
                                  ? 'badge-amber'
                                  : 'badge-cyan'
                            }`}
                          >
                            {d.kind}
                          </span>
                          <span className="mono sub-cell">
                            {d.remaining_sec !== null
                              ? `${formatDuration(d.remaining_sec)} left`
                              : 'Indefinite'}
                          </span>
                        </div>
                        <div className="item-title">{d.label}</div>
                        <div className="item-actions">
                          <button
                            type="button"
                            className="mini-icon-btn"
                            onClick={() => handleClearDisruption(d.id)}
                          >
                            Clear Now
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {sidebarTab === 'trains' && (
              <div className="sb-section">
                <input
                  type="text"
                  className="sb-input"
                  placeholder="Filter train #, name, station..."
                  value={trainSearch}
                  onChange={(e) => setTrainSearch(e.target.value)}
                />
                <div className="control-block-row">
                  <select
                    value={trainClassFilter}
                    onChange={(e) => setTrainClassFilter(e.target.value)}
                  >
                    <option value="all">All Classes</option>
                    <option value="HighSpeed">HighSpeed</option>
                    <option value="NightExpress">NightExpress</option>
                    <option value="Regional">Regional</option>
                    <option value="Commuter">Commuter</option>
                    <option value="Freight">Freight</option>
                  </select>
                  <select
                    value={trainStatusFilter}
                    onChange={(e) => setTrainStatusFilter(e.target.value)}
                  >
                    <option value="all">All States</option>
                    <option value="running">Running</option>
                    <option value="delayed">Delayed &gt; 60s</option>
                    <option value="held">Held</option>
                    <option value="broken">Broken Down</option>
                  </select>
                </div>

                <div className="list-stack">
                  {filteredTrains.slice(0, 80).map((t) => (
                    <button
                      key={t.train_number}
                      type="button"
                      className={`list-item-card clickable-card ${
                        selectedTrainId === t.train_number ? 'card-selected' : ''
                      }`}
                      onClick={() => {
                        setSelectedTrainId(t.train_number);
                        setSelectedStation(null);
                        setSelectedEdgeInfo(null);
                        mapRef.current?.flyTo(t.x, t.y, 0.05);
                      }}
                    >
                      <div className="item-top">
                        <strong className="mono">{t.train_number}</strong>
                        <span className="mono sub-cell">
                          {t.speed_kmh} km/h • {Math.round(t.delay_sec)}s delay
                        </span>
                      </div>
                      <div className="sub-cell">
                        {t.origin_station} → {t.dest_station} ({t.status})
                      </div>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {sidebarTab === 'log' && (
              <div className="sb-section">
                <div className="sb-section-head">
                  <span>Latest AI &amp; Ops Actions</span>
                  {logAvailable ? (
                    <div className="log-export-btns">
                      <button
                        type="button"
                        className="mini-icon-btn"
                        onClick={() => handleExportLog('csv')}
                        title="One-time CSV download (cleared after download)"
                      >
                        <Download size={12} /> CSV
                      </button>
                      <button
                        type="button"
                        className="mini-icon-btn"
                        onClick={() => handleExportLog('json')}
                        title="One-time JSON download (cleared after download)"
                      >
                        <Download size={12} /> JSON
                      </button>
                    </div>
                  ) : telemetry?.day_completed && logDownloaded ? (
                    <span className="badge badge-slate">Log downloaded</span>
                  ) : (
                    <span className="sub-cell">Export at run end</span>
                  )}
                </div>
                {telemetry?.day_completed ? (
                  <p className="sub-cell">
                    {logAvailable
                      ? 'One-time log ready — CSV or JSON will clear it from memory after download.'
                      : 'Full run log downloaded & cleared (not stored).'}
                  </p>
                ) : latestActions.length > 0 ? (
                  <p className="sub-cell">
                    Showing latest {latestActions.length} live event{latestActions.length > 1 ? 's' : ''} — full one-time log unlocks at run end.
                  </p>
                ) : null}
                <div className="list-stack">
                  {latestActions.length === 0 ? (
                    <p className="empty-hint">
                      Latest dispatcher &amp; outage event will appear here once active.
                    </p>
                  ) : (
                    latestActions.map((ev, idx) => {
                      const badgeCls =
                        ev.action_type.includes('CANCEL') ||
                        ev.action_type.includes('BREAKDOWN') ||
                        ev.action_type === 'TRACK_DISRUPTION'
                          ? 'badge-rose'
                          : ev.action_type === 'SHORT_TURNED' ||
                              ev.action_type === 'RESCHEDULED' ||
                              ev.action_type === 'HOLD' ||
                              ev.action_type === 'ALT_PLATFORM'
                            ? 'badge-amber'
                            : ev.action_type === 'SKIP_STOP' ||
                                ev.action_type === 'RAKE_SUBSTITUTED' ||
                                ev.action_type === 'WINDOW_COMPLETE'
                              ? 'badge-emerald'
                              : 'badge-cyan';
                      return (
                        <div key={`${ev.timestamp_sec}-${ev.vehicle_id}-${idx}`} className="list-item-card">
                          <div className="item-top">
                            <span className={`badge ${badgeCls}`}>
                              {idx === 0 ? 'LATEST · ' : ''}
                              {ev.action_type}
                            </span>
                            <span className="mono sub-cell">{ev.time_formatted}</span>
                          </div>
                          <div className="item-title mono">{ev.vehicle_id}</div>
                          <div className="sub-cell">{ev.details}</div>
                        </div>
                      );
                    })
                  )}
                </div>
              </div>
            )}
          </div>

          <div className="sidebar-resize-handle" onMouseDown={startResize} />
        </aside>
      )}

      {/* RIGHT CANVAS STAGE */}
      <div className="sim-stage">
        {!sidebarOpen && (
          <button
            type="button"
            className="expand-sidebar-btn glass-panel"
            onClick={() => setSidebarOpen(true)}
            title="Open Workbench Sidebar"
          >
            <ChevronRight size={18} />
          </button>
        )}

        {/* Top Floating Map Toolbar */}
        <div className="map-toolbar glass-panel">
          <div className="map-search-box">
            <Search size={14} />
            <input
              type="text"
              placeholder="Find station or live train..."
              value={mapSearch}
              onChange={(e) => setMapSearch(e.target.value)}
            />
            {searchMatches.length > 0 && (
              <div className="map-search-dropdown glass-panel">
                {searchMatches.map((m) => (
                  <button
                    key={`${m.kind}-${m.id}`}
                    type="button"
                    className="map-search-item"
                    onClick={() => {
                      setMapSearch('');
                      if (m.kind === 'station') {
                        setSelectedStation(m.item);
                        setSelectedTrainId(null);
                        setSelectedEdgeInfo(null);
                        mapRef.current?.flyTo(m.item.x, m.item.y, 0.055);
                      } else {
                        setSelectedTrainId(m.item.train_number);
                        setSelectedStation(null);
                        setSelectedEdgeInfo(null);
                        mapRef.current?.flyTo(m.item.x, m.item.y, 0.055);
                      }
                    }}
                  >
                    <span>{m.label}</span>
                    <span className="sub-cell mono">{m.sub}</span>
                  </button>
                ))}
              </div>
            )}
          </div>

          <div className="toolbar-controls">
            <select value={colorMode} onChange={(e) => setColorMode(e.target.value)}>
              <option value="class">Color: Track Class</option>
              <option value="electrification">Color: Electrification</option>
              <option value="structure">Color: Structure</option>
            </select>

            <select value={regionFilter} onChange={(e) => handleRegionChange(e.target.value)}>
              <option value="all">All 5 Regions</option>
              <option value="capital_metro">Capital Metro</option>
              <option value="west_industrial">West Industrial</option>
              <option value="north_maritime">North Maritime</option>
              <option value="alpine_highlands">Alpine Highlands</option>
              <option value="south_east_delta">South-East Delta</option>
            </select>

            <select value={levelFilter} onChange={(e) => setLevelFilter(e.target.value)}>
              <option value="all">All Track Levels</option>
              <option value="at_grade">Surface (At-Grade)</option>
              <option value="bridge">Bridges &amp; Upper Viaducts</option>
              <option value="tunnel">Tunnels &amp; Lower Halls</option>
            </select>

            <button
              type="button"
              className={`tool-btn ${showLabels ? 'tool-btn-active' : ''}`}
              onClick={() => setShowLabels((v) => !v)}
            >
              <Tag size={13} /> Labels
            </button>

            <button
              type="button"
              className="tool-btn"
              onClick={() => {
                setRegionFilter('all');
                setLevelFilter('all');
                mapRef.current?.resetView();
              }}
            >
              Full Map
            </button>
          </div>
        </div>

        {/* Active Alerts / Error Banner */}
        {(bannerError || disruptions.length > 0) && (
          <div className="canvas-alerts-strip">
            {bannerError && <div className="alert-pill alert-rose">{bannerError}</div>}
            {disruptions.slice(0, 2).map((d) => (
              <div key={d.id} className="alert-pill alert-amber">
                <span>{d.label}</span>
                {d.remaining_sec !== null && (
                  <span className="mono">({formatDuration(d.remaining_sec)})</span>
                )}
              </div>
            ))}
          </div>
        )}

        {/* Loading Overlay */}
        {(netLoading || netError) && (
          <div className="canvas-loading-overlay">
            <div className="glass-panel loading-box">
              {netError ? (
                <>
                  <AlertOctagon size={28} color="#fb7185" />
                  <h3>Network Load Failed</h3>
                  <p>{netError}</p>
                </>
              ) : (
                <>
                  <RefreshCw size={24} className="spin-icon" color="#00f0ff" />
                  <h3>Loading 149-Station Rail Network...</h3>
                  <p>Preparing 12,588 track segments, 1,060 services, and live WebSocket telemetry</p>
                </>
              )}
            </div>
          </div>
        )}

        {/* 60 FPS Full-Network Canvas */}
        <RailMapCanvas
          ref={mapRef}
          network={network}
          trains={trains}
          disruptions={disruptions}
          colorMode={colorMode}
          regionFilter={regionFilter}
          levelFilter={levelFilter}
          showLabels={showLabels}
          selectedStationId={selectedStation?.id}
          selectedTrainId={selectedTrainId}
          selectedEdgeIds={selectedEdgeIds}
          onZoomChange={setZoomRel}
          onSelectStation={(st) => {
            setSelectedStation(st);
            setSelectedTrainId(null);
            setSelectedEdgeInfo(null);
          }}
          onSelectTrain={(tr) => {
            setSelectedTrainId(tr.train_number);
            setSelectedStation(null);
            setSelectedEdgeInfo(null);
          }}
          onSelectTrack={handleSelectTrack}
          onClearSelection={() => {
            setSelectedStation(null);
            setSelectedTrainId(null);
            setSelectedEdgeInfo(null);
          }}
        />

        {/* Floating Color Legend */}
        {legendOpen ? (
          <div className="map-legend-card glass-panel">
            <div className="legend-head">
              <span>Legend: {MAP_LEGENDS[colorMode].title}</span>
              <button
                type="button"
                className="hud-close-btn"
                onClick={() => setLegendOpen(false)}
                title="Hide Legend"
              >
                <X size={13} />
              </button>
            </div>
            <div className="legend-items">
              {MAP_LEGENDS[colorMode].items.map((it) => (
                <div key={it.label} className="legend-item">
                  <span
                    className={`legend-swatch ${it.dashed ? 'legend-swatch-dashed' : ''}`}
                    style={{
                      background: it.dashed ? 'transparent' : it.color,
                      borderColor: it.color,
                    }}
                  />
                  <span>{it.label}</span>
                </div>
              ))}
              <div className="legend-item">
                <span className="legend-swatch" style={{ background: '#f43f5e' }} />
                <span>Closure / Breakdown</span>
              </div>
              <div className="legend-item">
                <span className="legend-swatch legend-swatch-dashed" style={{ borderColor: '#f59e0b' }} />
                <span>Speed Restriction / Hold</span>
              </div>
            </div>
          </div>
        ) : (
          <button
            type="button"
            className="map-legend-toggle glass-panel"
            onClick={() => setLegendOpen(true)}
          >
            <Tag size={12} /> Legend
          </button>
        )}

        {/* Floating Zoom Buttons */}
        <div className="floating-zoom-tools">
          <span className="zoom-badge mono">{zoomRel.toFixed(1)}x</span>
          <button
            type="button"
            className="cam-tool-btn"
            onClick={() => mapRef.current?.zoomIn()}
            title="Zoom In"
          >
            <ZoomIn size={16} />
          </button>
          <button
            type="button"
            className="cam-tool-btn"
            onClick={() => mapRef.current?.zoomOut()}
            title="Zoom Out"
          >
            <ZoomOut size={16} />
          </button>
          <button
            type="button"
            className="cam-tool-btn cam-tool-wide"
            onClick={() => mapRef.current?.zoomToTrackLevel()}
            title="Zoom to Individual Rail & Sleeper Level"
          >
            Rails
          </button>
          <button
            type="button"
            className="cam-tool-btn"
            onClick={() => mapRef.current?.resetView()}
            title="Fit Whole Network"
          >
            <Maximize2 size={15} />
          </button>
        </div>

        {/* Floating Inspector Panels */}
        {selectedEdgeInfo && (
          <TrackDisruptionPanel
            edgeInfo={selectedEdgeInfo}
            onApplyDisruption={handleApplyDisruption}
            onClose={() => setSelectedEdgeInfo(null)}
          />
        )}

        {selectedTrain && (
          <TrainInspectorPanel
            train={selectedTrain}
            sessionId={sessionId}
            onIntervene={handleTrainIntervene}
            onClose={() => setSelectedTrainId(null)}
          />
        )}

        {selectedStation && (
          <StationFocusCard
            station={selectedStation}
            day={activeDay}
            platforms={platforms}
            trains={trains}
            disruptions={disruptions}
            canInject={canInjectDisruption}
            onInjectStationDisruption={handleInjectStationDisruption}
            onClearDisruption={handleClearDisruption}
            onSelectTrain={(tr) => {
              setSelectedTrainId(tr.train_number);
              setSelectedStation(null);
            }}
            onClose={() => setSelectedStation(null)}
          />
        )}
      </div>

      {/* Simulation Window Completion Modal */}
      {telemetry?.day_completed && !summaryDismissed && (
        <div className="modal-backdrop">
          <div className="modal-card glass-panel cycle-modal">
            <div className="badge badge-emerald">
              <Activity size={12} />
              <span>Simulation Window Complete</span>
            </div>
            <h2>
              {activeDay.toUpperCase()} {secToHhmm(telemetry?.start_time_sec ?? 0)} →{' '}
              {activeEndDay.toUpperCase()} {secToHhmm(telemetry?.end_time_sec ?? 0)}
            </h2>
            <div className="hud-mini-grid">
              <div>
                <span>Punctuality (&le;3m)</span>
                <strong className="mono">{kpis.punctuality_pct}%</strong>
              </div>
              <div>
                <span>Mean / Max Delay</span>
                <strong className="mono">
                  {Math.round(kpis.mean_delay_sec)}s / {Math.round(kpis.max_delay_sec)}s
                </strong>
              </div>
              <div>
                <span>Completed / Cancelled</span>
                <strong className="mono">
                  {kpis.completed_trains_count} / {kpis.cancelled_trains_count ?? 0} (of{' '}
                  {kpis.total_trains_count})
                </strong>
              </div>
              <div>
                <span>Collisions / Deadlocks</span>
                <strong className="mono">
                  {kpis.collisions} / {kpis.deadlocks}
                </strong>
              </div>
            </div>
            <div className="cycle-modal-actions">
              {logAvailable ? (
                <>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => handleExportLog('csv')}
                    title="One-time download (not stored after export)"
                  >
                    <Download size={14} /> CSV Log (Once)
                  </button>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => handleExportLog('json')}
                    title="One-time download (not stored after export)"
                  >
                    <Download size={14} /> JSON Report (Once)
                  </button>
                </>
              ) : (
                <span className="badge badge-slate">Log downloaded &amp; cleared</span>
              )}
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => handleApplyWindow()}
              >
                <RotateCcw size={15} /> Replay Window
              </button>
              <button
                type="button"
                className="btn"
                onClick={handleEndRunCleanup}
              >
                <X size={15} /> Close
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
