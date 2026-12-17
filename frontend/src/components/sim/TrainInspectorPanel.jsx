import React, { useEffect, useState } from 'react';
import {
  AlertTriangle,
  Gauge,
  GitBranch,
  PauseCircle,
  PlayCircle,
  Train,
  Wrench,
  X,
} from 'lucide-react';
import { apiFetch, formatDuration } from '../../api';

export default function TrainInspectorPanel({
  train,
  sessionId,
  onIntervene,
  onClose,
}) {
  const [holdSec, setHoldSec] = useState(120);
  const [breakdownSec, setBreakdownSec] = useState(300);
  const [speedCapKmh, setSpeedCapKmh] = useState(80);
  const [candidates, setCandidates] = useState([]);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');

  useEffect(() => {
    if (!train) return;
    setMsg('');
    setErr('');
    apiFetch(`/api/override/train/${encodeURIComponent(train.train_number)}/candidates`, {}, sessionId)
      .then((d) => setCandidates(d.candidates || []))
      .catch(() => setCandidates([]));
  }, [train?.train_number, train?.edge_idx, sessionId]);

  if (!train) return null;

  const exec = async (action, extra = {}) => {
    setBusy(true);
    setErr('');
    setMsg('');
    try {
      const res = await onIntervene({
        train_id: train.train_number,
        action,
        ...extra,
      });
      setMsg(res.message || 'Intervention applied');
      const c = await apiFetch(
        `/api/override/train/${encodeURIComponent(train.train_number)}/candidates`,
        {},
        sessionId
      );
      setCandidates(c.candidates || []);
    } catch (e) {
      setErr(e.message || 'Intervention failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="floating-hud-card glass-panel train-panel">
      <div className="hud-card-head">
        <div>
          <div className="badge badge-cyan">
            <Train size={12} />
            <span>{train.service_class}</span>
          </div>
          <h3>
            {train.commercial_number || train.train_number} — {train.train_name}
          </h3>
          <div className="sub-cell mono">
            ID {train.id} • Rake {train.rake_id} • {train.origin_station} → {train.dest_station}
          </div>
        </div>
        <button type="button" className="hud-close-btn" onClick={onClose} aria-label="Close train panel">
          <X size={16} />
        </button>
      </div>

      <div className="hud-mini-grid">
        <div>
          <span>Status</span>
          <strong className="mono">{train.status.toUpperCase()}</strong>
        </div>
        <div>
          <span>Speed / Limit</span>
          <strong className="mono">
            {train.speed_kmh} / {train.max_speed_kmh} km/h
          </strong>
        </div>
        <div>
          <span>Delay</span>
          <strong className="mono" style={{ color: train.delay_sec > 180 ? '#fb7185' : '#34d399' }}>
            {Math.round(train.delay_sec)}s
          </strong>
        </div>
        <div>
          <span>Next Stop / ETA</span>
          <strong>
            {train.upcoming_station || '-'}
            {train.next_stop_eta_sec ? ` (${formatDuration(train.next_stop_eta_sec)})` : ''}
          </strong>
        </div>
      </div>

      <div className="intervention-section">
        <div className="inline-action-row">
          <input
            type="number"
            min={15}
            step={15}
            value={holdSec}
            onChange={(e) => setHoldSec(Number(e.target.value))}
            title="Hold duration in seconds"
          />
          <button
            type="button"
            className="btn btn-warning"
            disabled={busy}
            onClick={() => exec('hold', { duration_sec: holdSec })}
          >
            <PauseCircle size={14} /> Hold (s)
          </button>
          {train.is_held && (
            <button
              type="button"
              className="btn"
              disabled={busy}
              onClick={() => exec('release_hold')}
            >
              <PlayCircle size={14} /> Release
            </button>
          )}
        </div>

        <div className="inline-action-row">
          <input
            type="number"
            min={30}
            step={30}
            value={breakdownSec}
            onChange={(e) => setBreakdownSec(Number(e.target.value))}
            title="Breakdown duration in seconds"
          />
          {!train.is_broken_down ? (
            <button
              type="button"
              className="btn btn-danger"
              disabled={busy}
              onClick={() => exec('breakdown', { duration_sec: breakdownSec })}
            >
              <AlertTriangle size={14} /> Breakdown (s)
            </button>
          ) : (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() => exec('repair')}
            >
              <Wrench size={14} /> Repair Now
            </button>
          )}
        </div>

        <div className="inline-action-row">
          <input
            type="number"
            min={10}
            max={300}
            step={10}
            value={speedCapKmh}
            onChange={(e) => setSpeedCapKmh(Number(e.target.value))}
            title="Speed cap km/h"
          />
          <button
            type="button"
            className="btn"
            disabled={busy}
            onClick={() => exec('speed_cap', { speed_cap_kmh: speedCapKmh })}
          >
            <Gauge size={14} /> Cap km/h
          </button>
          {train.speed_cap_kmh !== null && (
            <button
              type="button"
              className="btn"
              disabled={busy}
              onClick={() => exec('clear_speed_cap')}
            >
              Clear Cap
            </button>
          )}
        </div>
      </div>

      <div className="candidates-box">
        <div className="form-label">
          <GitBranch size={12} /> Route & Platform Options
        </div>
        <div className="candidates-list">
          {candidates
            .filter((c) => c.option_type !== 0)
            .map((c) => {
              const actionMap = {
                1: 'alt_platform',
                2: 'passing_loop',
                3: 'reroute',
              };
              return (
                <button
                  key={c.option_type}
                  type="button"
                  className="btn cand-btn"
                  disabled={busy || !c.valid}
                  onClick={() => exec(actionMap[c.option_type])}
                >
                  <span>{c.name}</span>
                  <span className="mono sub-cell">
                    {c.valid ? `+${c.extra_time_sec}s` : 'Unavailable'}
                  </span>
                </button>
              );
            })}
        </div>
      </div>

      {msg && <div className="hud-success">{msg}</div>}
      {err && <div className="hud-error">{err}</div>}
    </div>
  );
}
