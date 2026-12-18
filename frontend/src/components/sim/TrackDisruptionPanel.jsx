import React, { useState } from 'react';
import { AlertOctagon, Clock, Gauge, ShieldAlert, X } from 'lucide-react';

export default function TrackDisruptionPanel({ edgeInfo, onApplyDisruption, onClose }) {
  const [disruptionType, setDisruptionType] = useState(
    edgeInfo?.role === 'platform' ? 'platform_closure' : 'closure'
  );
  const [durationMode, setDurationMode] = useState('custom'); // 'custom' | 'indefinite'
  const [durationValue, setDurationValue] = useState(10);
  const [durationUnit, setDurationUnit] = useState('min'); // 'sec' | 'min' | 'hr'
  const [speedCapKmh, setSpeedCapKmh] = useState(40);
  const [includeReverse, setIncludeReverse] = useState(true);
  const [forceClosure, setForceClosure] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  if (!edgeInfo) return null;

  const presets = [
    { label: '2m', val: 2, unit: 'min' },
    { label: '5m', val: 5, unit: 'min' },
    { label: '15m', val: 15, unit: 'min' },
    { label: '30m', val: 30, unit: 'min' },
    { label: '1h', val: 1, unit: 'hr' },
  ];

  const computeDurationSec = () => {
    if (durationMode === 'indefinite') return null;
    const v = Math.max(1, Number(durationValue) || 1);
    if (durationUnit === 'sec') return v;
    if (durationUnit === 'hr') return v * 3600;
    return v * 60;
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setBusy(true);
    try {
      await onApplyDisruption({
        edge_id: edgeInfo.edge_id,
        disruption_type: disruptionType,
        duration_sec: computeDurationSec(),
        speed_cap_kmh: disruptionType === 'tsr' ? Number(speedCapKmh) : null,
        include_reverse: Boolean(edgeInfo.reverse_edge_id) && includeReverse,
        force: forceClosure,
      });
    } catch (err) {
      setError(err.message || 'Failed to apply track disruption');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="floating-hud-card glass-panel track-panel">
      <div className="hud-card-head">
        <div>
          <div className="badge badge-amber">
            <AlertOctagon size={12} />
            <span>Selected Track Section</span>
          </div>
          <h3>
            {(edgeInfo.corridor_id || edgeInfo.station_id || 'Track Segment').replaceAll('_', ' ')}
          </h3>
          <div className="sub-cell mono">{edgeInfo.edge_id}</div>
        </div>
        <button type="button" className="hud-close-btn" onClick={onClose} aria-label="Close panel">
          <X size={16} />
        </button>
      </div>

      <div className="hud-mini-grid">
        <div>
          <span>Location</span>
          <strong>{edgeInfo.station_id || edgeInfo.corridor_id || 'Junction'}</strong>
        </div>
        <div>
          <span>Class / Role</span>
          <strong>
            {edgeInfo.track_class} • {edgeInfo.role}
          </strong>
        </div>
        <div>
          <span>Line Speed / Len</span>
          <strong className="mono">
            {edgeInfo.speed_kmh} km/h • {edgeInfo.length_m}m
          </strong>
        </div>
        <div>
          <span>Power / Struct</span>
          <strong>
            {edgeInfo.electrification} • {edgeInfo.structure}
          </strong>
        </div>
      </div>

      <form className="disruption-form" onSubmit={handleSubmit}>
        <label className="form-label">Disruption Type</label>
        <div className="type-toggle-row">
          <button
            type="button"
            className={`chip-btn ${disruptionType === 'closure' ? 'chip-active-rose' : ''}`}
            onClick={() => setDisruptionType('closure')}
          >
            Track Closure
          </button>
          <button
            type="button"
            className={`chip-btn ${disruptionType === 'tsr' ? 'chip-active-amber' : ''}`}
            onClick={() => setDisruptionType('tsr')}
          >
            Speed Limit (TSR)
          </button>
          {edgeInfo.station_id && (
            <button
              type="button"
              className={`chip-btn ${disruptionType === 'platform_closure' ? 'chip-active-rose' : ''}`}
              onClick={() => setDisruptionType('platform_closure')}
            >
              Platform Close
            </button>
          )}
        </div>

        {disruptionType === 'tsr' && (
          <div className="form-group">
            <label className="form-label">
              <Gauge size={12} /> Temporary Speed Cap: <strong>{speedCapKmh} km/h</strong>
            </label>
            <input
              type="range"
              min={10}
              max={Math.max(20, Math.round(edgeInfo.speed_kmh || 160))}
              step={5}
              value={speedCapKmh}
              onChange={(e) => setSpeedCapKmh(Number(e.target.value))}
            />
          </div>
        )}

        <div className="form-group">
          <label className="form-label">
            <Clock size={12} /> Duration
          </label>
          <div className="preset-row">
            {presets.map((p) => (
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
              className={`chip-btn ${durationMode === 'indefinite' ? 'chip-active-cyan' : ''}`}
              onClick={() => setDurationMode('indefinite')}
            >
              Indefinite
            </button>
          </div>

          {durationMode === 'custom' && (
            <div className="custom-dur-row">
              <input
                type="number"
                min={1}
                step={1}
                value={durationValue}
                onChange={(e) => setDurationValue(e.target.value)}
                aria-label="Custom disruption duration"
              />
              <select value={durationUnit} onChange={(e) => setDurationUnit(e.target.value)}>
                <option value="sec">seconds</option>
                <option value="min">minutes</option>
                <option value="hr">hours</option>
              </select>
            </div>
          )}
        </div>

        {edgeInfo.reverse_edge_id && (
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={includeReverse}
              onChange={(e) => setIncludeReverse(e.target.checked)}
            />
            <span>
              Affect both directions (paired <code className="mono">{edgeInfo.reverse_edge_id}</code>)
            </span>
          </label>
        )}

        {disruptionType !== 'tsr' && (
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={forceClosure}
              onChange={(e) => setForceClosure(e.target.checked)}
            />
            <span>Force closure even if currently occupied (holds occupying train)</span>
          </label>
        )}

        {error && <div className="hud-error">{error}</div>}

        <button
          type="submit"
          disabled={busy}
          className={`btn ${disruptionType === 'tsr' ? 'btn-warning' : 'btn-danger'} full-w`}
        >
          <ShieldAlert size={15} />
          <span>{busy ? 'Applying...' : 'Inject Track Disruption'}</span>
        </button>
      </form>
    </div>
  );
}
