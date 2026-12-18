import React, { useEffect, useMemo, useState } from 'react';
import { AlertOctagon, Clock, Gauge, Layers, MapPin } from 'lucide-react';

const DURATION_PRESETS = [
  { label: '10m', val: 10, unit: 'min' },
  { label: '30m', val: 30, unit: 'min' },
  { label: '1h', val: 1, unit: 'hr' },
  { label: '2h', val: 2, unit: 'hr' },
];

export default function DisruptionBuilder({
  stations,
  corridors,
  canInject,
  simBusy,
  onInjectStation,
  onInjectCorridor,
}) {
  const [mode, setMode] = useState('station'); // 'station' | 'corridor'
  const [stationId, setStationId] = useState('');
  const [platforms, setPlatforms] = useState([]);
  const [platformId, setPlatformId] = useState('ALL');

  const [corridorId, setCorridorId] = useState('');
  const [corridorAction, setCorridorAction] = useState('tsr'); // 'tsr' | 'single_closure' | 'both_closure'
  const [speedCapKmh, setSpeedCapKmh] = useState(40);

  const [durationMode, setDurationMode] = useState('custom'); // 'custom' | 'indefinite'
  const [durationValue, setDurationValue] = useState(30);
  const [durationUnit, setDurationUnit] = useState('min');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const sortedStations = useMemo(
    () => [...(stations || [])].sort((a, b) => a.name.localeCompare(b.name)),
    [stations]
  );

  const sortedCorridors = useMemo(
    () => [...(corridors || [])].sort((a, b) => a.label.localeCompare(b.label)),
    [corridors]
  );

  useEffect(() => {
    if (!stationId && sortedStations.length > 0) {
      setStationId(sortedStations[0].id);
    }
  }, [stationId, sortedStations]);

  useEffect(() => {
    if (!corridorId && sortedCorridors.length > 0) {
      setCorridorId(sortedCorridors[0].corridor_id);
    }
  }, [corridorId, sortedCorridors]);

  useEffect(() => {
    if (!stationId) return;
    let active = true;
    fetch(`/api/network/stations/${encodeURIComponent(stationId)}/platforms`)
      .then((r) => (r.ok ? r.json() : { platforms: [] }))
      .then((d) => {
        if (active) {
          setPlatforms(d.platforms || []);
          setPlatformId('ALL');
        }
      })
      .catch(() => {
        if (active) setPlatforms([]);
      });
    return () => {
      active = false;
    };
  }, [stationId]);

  const computeDurationSec = () => {
    if (durationMode === 'indefinite') return null;
    const v = Math.max(1, Number(durationValue) || 1);
    return durationUnit === 'hr' ? v * 3600 : v * 60;
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    if (!canInject) {
      setError('Select a Dispatcher Policy and Schedule Window before injecting disruptions.');
      return;
    }
    setBusy(true);
    try {
      const dur = computeDurationSec();
      if (mode === 'station') {
        if (!stationId) throw new Error('Choose a station first.');
        await onInjectStation({
          station_id: stationId,
          platform_id: platformId === 'ALL' ? null : platformId,
          duration_sec: dur,
          force: true,
        });
      } else {
        if (!corridorId) throw new Error('Choose a corridor first.');
        const isTsr = corridorAction === 'tsr';
        const direction = corridorAction === 'both_closure' ? 'both' : isTsr ? 'both' : 'fw';
        await onInjectCorridor({
          corridor_id: corridorId,
          disruption_type: isTsr ? 'tsr' : 'closure',
          direction,
          duration_sec: dur,
          speed_cap_kmh: isTsr ? Number(speedCapKmh) : null,
          force: true,
        });
      }
    } catch (err) {
      setError(err.message || 'Failed to apply disruption');
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="window-picker-card disruption-builder" onSubmit={handleSubmit}>
      <div className="window-picker-head">
        <span>Inject Outage / Restriction</span>
      </div>

      <div className="type-toggle-row">
        <button
          type="button"
          className={`chip-btn ${mode === 'station' ? 'chip-active-cyan' : ''}`}
          onClick={() => {
            setMode('station');
            setError('');
          }}
        >
          <MapPin size={12} /> Station / Platform
        </button>
        <button
          type="button"
          className={`chip-btn ${mode === 'corridor' ? 'chip-active-cyan' : ''}`}
          onClick={() => {
            setMode('corridor');
            setError('');
          }}
        >
          <Layers size={12} /> Corridor / Track
        </button>
      </div>

      {mode === 'station' ? (
        <>
          <div className="control-block">
            <label>Station</label>
            <select
              value={stationId}
              onChange={(e) => setStationId(e.target.value)}
              disabled={busy || simBusy}
            >
              {sortedStations.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name} ({s.platforms} plat)
                </option>
              ))}
            </select>
          </div>
          <div className="control-block">
            <label>Affected Platforms</label>
            <select
              value={platformId}
              onChange={(e) => setPlatformId(e.target.value)}
              disabled={busy || simBusy}
            >
              <option value="ALL">Entire Station (All {platforms.length || ''} Platforms)</option>
              {platforms.map((p) => (
                <option key={p.platform_id} value={p.platform_id}>
                  {p.label} ({Math.round(p.length_m)}m)
                </option>
              ))}
            </select>
          </div>
        </>
      ) : (
        <>
          <div className="control-block">
            <label>Corridor</label>
            <select
              value={corridorId}
              onChange={(e) => setCorridorId(e.target.value)}
              disabled={busy || simBusy}
            >
              {sortedCorridors.map((c) => (
                <option key={c.corridor_id} value={c.corridor_id}>
                  {c.label} ({c.length_km} km • {c.max_speed_kmh} km/h)
                </option>
              ))}
            </select>
          </div>

          <div className="control-block">
            <label>Disruption Type</label>
            <div className="type-toggle-row">
              <button
                type="button"
                className={`chip-btn ${corridorAction === 'tsr' ? 'chip-active-amber' : ''}`}
                onClick={() => setCorridorAction('tsr')}
              >
                Speed Limit (TSR)
              </button>
              <button
                type="button"
                className={`chip-btn ${corridorAction === 'single_closure' ? 'chip-active-rose' : ''}`}
                onClick={() => setCorridorAction('single_closure')}
              >
                Single-Rail Closed
              </button>
              <button
                type="button"
                className={`chip-btn ${corridorAction === 'both_closure' ? 'chip-active-rose' : ''}`}
                onClick={() => setCorridorAction('both_closure')}
              >
                Full Blockage
              </button>
            </div>
          </div>

          {corridorAction === 'tsr' && (
            <div className="control-block">
              <div className="speed-head">
                <label>
                  <Gauge size={11} /> Speed Limit
                </label>
                <span className="mono badge badge-amber">{speedCapKmh} km/h</span>
              </div>
              <input
                type="range"
                min={10}
                max={200}
                step={5}
                value={speedCapKmh}
                onChange={(e) => setSpeedCapKmh(Number(e.target.value))}
              />
            </div>
          )}
        </>
      )}

      <div className="control-block">
        <label>
          <Clock size={11} /> Duration
        </label>
        <div className="preset-row">
          {DURATION_PRESETS.map((p) => (
            <button
              key={p.label}
              type="button"
              className={`chip-btn ${
                durationMode === 'custom' && durationValue === p.val && durationUnit === p.unit
                  ? 'chip-active-cyan'
                  : ''
              }`}
              onClick={() => {
                setDurationMode('custom');
                setDurationValue(p.val);
                setDurationUnit(p.unit);
              }}
            >
              {p.label}
            </button>
          ))}
          <button
            type="button"
            className={`chip-btn ${durationMode === 'indefinite' ? 'chip-active-rose' : ''}`}
            onClick={() => setDurationMode('indefinite')}
          >
            Indefinite
          </button>
        </div>
        {durationMode === 'custom' && (
          <div className="control-block-row" style={{ marginTop: 4 }}>
            <input
              type="number"
              className="sb-input mono"
              min={1}
              value={durationValue}
              onChange={(e) => setDurationValue(e.target.value)}
            />
            <select
              value={durationUnit}
              onChange={(e) => setDurationUnit(e.target.value)}
            >
              <option value="min">Minutes</option>
              <option value="hr">Hours</option>
            </select>
          </div>
        )}
      </div>

      {!canInject && (
        <span className="sub-cell" style={{ color: '#fbbf24' }}>
          Choose a Dispatcher Policy &amp; Schedule Window first.
        </span>
      )}
      {error && <div className="panel-error">{error}</div>}

      <button
        type="submit"
        className="btn btn-danger full-w"
        disabled={busy || simBusy || !canInject}
      >
        <AlertOctagon size={13} />
        <span>
          {busy
            ? 'Applying...'
            : mode === 'station'
              ? 'Inject Station Outage'
              : 'Inject Corridor Disruption'}
        </span>
      </button>
    </form>
  );
}
