import React, { useEffect, useRef, useState } from 'react';
import { MapPin, X } from 'lucide-react';

export default function StationFocusCard({ station, day, platforms, trains, onSelectTrain, onClose }) {
  const [board, setBoard] = useState([]);
  const [pos, setPos] = useState({ x: null, y: null });
  const dragRef = useRef({ active: false, ox: 0, oy: 0 });

  useEffect(() => {
    if (!station) return;
    fetch(`/api/timetable/station/${encodeURIComponent(station.id)}?day=${day || 'mon'}`)
      .then((r) => r.json())
      .then((d) => setBoard((d.movements || []).slice(0, 10)))
      .catch(() => setBoard([]));
  }, [station?.id, day]);

  if (!station) return null;

  const livePlatforms = (platforms || []).filter((p) => p.station_id === station.id);
  const nearbyTrains = (trains || []).filter(
    (t) => t.upcoming_station === station.id || t.origin_station === station.id
  );

  const onHeaderMouseDown = (e) => {
    if (e.target.closest('button')) return;
    const card = e.currentTarget.parentElement.getBoundingClientRect();
    dragRef.current = { active: true, ox: e.clientX - card.left, oy: e.clientY - card.top };
    const onMove = (me) => {
      if (!dragRef.current.active) return;
      setPos({
        x: Math.max(10, me.clientX - dragRef.current.ox),
        y: Math.max(70, me.clientY - dragRef.current.oy),
      });
    };
    const onUp = () => {
      dragRef.current.active = false;
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  };

  const style = pos.x !== null ? { left: pos.x, top: pos.y, right: 'auto' } : undefined;

  return (
    <div className="floating-hud-card glass-panel station-focus-card" style={style}>
      <div className="hud-card-head draggable-head" onMouseDown={onHeaderMouseDown}>
        <div>
          <div className="badge badge-cyan">
            <MapPin size={12} />
            <span>{station.tier.replace('_', ' ')}</span>
          </div>
          <h3>{station.name}</h3>
          <div className="sub-cell mono">
            {station.id} • {station.region_id}
          </div>
        </div>
        <button type="button" className="hud-close-btn" onClick={onClose} aria-label="Close station card">
          <X size={16} />
        </button>
      </div>

      <div className="hud-mini-grid">
        <div>
          <span>Platforms</span>
          <strong>
            {station.platforms} ({station.platform_length_m}m)
          </strong>
        </div>
        <div>
          <span>Yards / Thru</span>
          <strong>
            {station.yards} / {station.thru_tracks}
          </strong>
        </div>
        <div>
          <span>Electrification</span>
          <strong>{station.electrification}</strong>
        </div>
        <div>
          <span>Active Platforms</span>
          <strong>{livePlatforms.length}</strong>
        </div>
      </div>

      {livePlatforms.length > 0 && (
        <div className="station-sublist">
          <div className="form-label">Live Platform Occupancy / Outages</div>
          {livePlatforms.map((p) => (
            <div key={p.platform_id} className="mini-row">
              <span className="mono">{p.platform_id}</span>
              {p.is_closed ? (
                <span className="badge badge-rose">CLOSED</span>
              ) : (
                <span className="badge badge-emerald">{p.occupying_train_id}</span>
              )}
            </div>
          ))}
        </div>
      )}

      <div className="station-sublist">
        <div className="form-label">Timetable Sample ({board.length})</div>
        <div className="station-board-scroll">
          {board.map((m, idx) => (
            <div key={`${m.train_number}-${idx}`} className="mini-row">
              <span className="mono">
                {m.train_number} ({m.service_class})
              </span>
              <span className="mono sub-cell">
                {m.arrival_time} / {m.departure_time}
              </span>
            </div>
          ))}
        </div>
      </div>

      {nearbyTrains.length > 0 && (
        <div className="station-sublist">
          <div className="form-label">Inbound / Originating Live Trains ({nearbyTrains.length})</div>
          <div className="nearby-chips">
            {nearbyTrains.slice(0, 8).map((t) => (
              <button
                key={t.train_number}
                type="button"
                className="chip-btn"
                onClick={() => onSelectTrain(t)}
              >
                {t.train_number}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
