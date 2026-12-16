import React from 'react';
import { NavLink, Link, useLocation } from 'react-router-dom';
import { Train, Activity, Info, Play, Zap, Database } from 'lucide-react';
import './Navbar.css';

export default function Navbar() {
  const location = useLocation();

  return (
    <header className="navbar-header">
      <div className="navbar-container">
        <Link to="/" className="navbar-brand">
          <div className="navbar-logo-icon">
            <Train className="logo-train-svg" size={22} />
            <Zap className="logo-spark-svg" size={13} />
          </div>
          <div className="navbar-brand-text">
            <div className="brand-title">
              <span className="brand-rail">RAIL</span>
              <span className="brand-dispatch">DISPATCH</span>
              <span className="brand-badge-ai">v2</span>
            </div>
            <span className="brand-subtitle">149-Station Physics & Interlocking TMS</span>
          </div>
        </Link>

        <nav className="navbar-nav" aria-label="Main Navigation">
          <NavLink
            to="/"
            className={({ isActive }) => `nav-link ${isActive ? 'nav-link-active' : ''}`}
            end
          >
            <span>Overview</span>
          </NavLink>

          <NavLink
            to="/simulation"
            className={({ isActive }) => `nav-link ${isActive ? 'nav-link-active' : ''}`}
          >
            <Activity size={15} />
            <span>Simulation</span>
            <span className="nav-live-chip">LIVE</span>
          </NavLink>

          <NavLink
            to="/query"
            className={({ isActive }) => `nav-link ${isActive ? 'nav-link-active' : ''}`}
          >
            <Database size={15} />
            <span>Fleet & Timetables</span>
          </NavLink>

          <NavLink
            to="/about"
            className={({ isActive }) => `nav-link ${isActive ? 'nav-link-active' : ''}`}
          >
            <Info size={15} />
            <span>Architecture & Metrics</span>
          </NavLink>
        </nav>

        <div className="navbar-actions">
          {location.pathname !== '/simulation' && (
            <Link to="/simulation" className="btn btn-primary btn-nav-sim">
              <Play size={14} fill="currentColor" />
              <span>Launch Sim</span>
            </Link>
          )}
        </div>
      </div>
    </header>
  );
}
