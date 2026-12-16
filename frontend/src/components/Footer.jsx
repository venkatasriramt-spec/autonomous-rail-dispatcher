import React from 'react';
import { Link } from 'react-router-dom';
import './Footer.css';

export default function Footer() {
  return (
    <footer className="site-footer">
      <div className="footer-inner">
        <div className="footer-brand">
          <div className="footer-title">Autonomous Rail Dispatcher v2</div>
          <p className="footer-desc">
            Pure-Python 1D longitudinal physics, block interlocking, 149-station TAKT network,
            and Entity-Attention PPO train dispatching platform.
          </p>
        </div>

        <div className="footer-links">
          <div className="footer-col">
            <h4>Workspace</h4>
            <Link to="/">Overview</Link>
            <Link to="/simulation">Live Simulation Studio</Link>
            <Link to="/query">Fleet & Timetables</Link>
            <Link to="/about">Architecture & Benchmarks</Link>
          </div>
          <div className="footer-col">
            <h4>Network Scale</h4>
            <span>149 Stations • 106 Corridors</span>
            <span>23,654 Directed Track Edges</span>
            <span>1,060 Services • 122 Physical Rakes</span>
            <span>6 Swappable Dispatch Policies</span>
          </div>
        </div>
      </div>
      <div className="footer-bottom">
        <span>MIT License • Autonomous Rail Dispatcher Platform</span>
      </div>
    </footer>
  );
}
