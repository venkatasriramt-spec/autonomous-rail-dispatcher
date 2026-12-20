import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Activity,
  Cpu,
  Database,
  GitBranch,
  Layers,
  Play,
  ShieldCheck,
  Train,
  Zap,
} from 'lucide-react';
import Footer from '../components/Footer';
import './HomePage.css';

export default function HomePage() {
  const [summary, setSummary] = useState(null);

  useEffect(() => {
    let active = true;
    fetch('/api/analytics/summary')
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (active && d) setSummary(d);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  const ftAgg = summary?.full_timetable_7day?.aggregate;
  const hybridWeekly = ftAgg?.hybrid_ai;
  const ppoWeekly = ftAgg?.ai_entity_ppo;

  return (
    <div className="home-page">
      <section className="hero-section">
        <div className="hero-content">
          <div className="hero-eyebrow">
            <Zap size={14} />
            <span>Pure-Python Physics & Interlocking • Zero External Simulator Binaries</span>
          </div>
          <h1 className="hero-title">
            Autonomous Railway Traffic Management &{' '}
            <span className="hero-highlight">Entity-Attention PPO</span>
          </h1>
          <p className="hero-subtitle">
            Real-time microscopic dispatching across a 149-station, 23,654-edge national railway
            network with 1,060 scheduled daily services, 122 chained physical rakes, hot-swappable
            AI/heuristic policies, and live interactive track disruption testing.
          </p>
          <div className="hero-cta-row">
            <Link to="/simulation" className="btn btn-primary hero-btn-lg">
              <Play size={16} fill="currentColor" />
              <span>Open Simulation Studio</span>
            </Link>
            <Link to="/query" className="btn hero-btn-lg">
              <Database size={16} />
              <span>Explore Fleet & Timetables</span>
            </Link>
            <Link to="/about" className="btn hero-btn-lg">
              <Cpu size={16} />
              <span>Architecture & Benchmarks</span>
            </Link>
          </div>
        </div>

        <div className="kpi-ribbon">
          <div className="kpi-card glass-panel">
            <div className="kpi-val">149</div>
            <div className="kpi-label">Stations Across 5 Regions</div>
            <div className="kpi-sub">106 corridors • 29 flying wyes • 17 terminals</div>
          </div>
          <div className="kpi-card glass-panel">
            <div className="kpi-val">23,654</div>
            <div className="kpi-label">Directed Track Edges</div>
            <div className="kpi-sub">10,409 nodes • 8,743 signals • 21,742 blocks</div>
          </div>
          <div className="kpi-card glass-panel">
            <div className="kpi-val">1,060</div>
            <div className="kpi-label">Scheduled Daily Services</div>
            <div className="kpi-sub">122 physical rakes • 12 rolling stock types</div>
          </div>
          <div className="kpi-card glass-panel">
            <div className="kpi-val">
              {hybridWeekly ? `${hybridWeekly.mean_revenue_completion_pct.toFixed(1)}%` : '6'}
            </div>
            <div className="kpi-label">
              {hybridWeekly ? 'Hybrid AI Revenue Completion' : 'Swappable Dispatchers'}
            </div>
            <div className="kpi-sub">
              {ppoWeekly
                ? `PPO: ${ppoWeekly.total_collisions} collisions • ${ppoWeekly.mean_on_time_pct.toFixed(1)}% on-time`
                : 'Hybrid AI, Entity PPO, Lookahead, Priority, FIFO, Static'}
            </div>
          </div>
        </div>
      </section>

      <section className="features-section">
        <div className="section-heading">
          <h2>Platform Subsystems</h2>
          <p>End-to-end integration from physical track topology to live WebSocket dispatching.</p>
        </div>

        <div className="features-grid">
          <div className="feature-card glass-panel">
            <div className="feature-icon icon-cyan">
              <Layers size={22} />
            </div>
            <h3>149-Station National Track Graph</h3>
            <p>
              Models 300 km/h ETCS Level 2 corridors, two-level Turmbahnhof hubs, 15kV/25kV border
              electrification, double-scissors crossovers, passing loops, and 124 terminal buffer stops.
            </p>
            <Link to="/simulation" className="feature-link">
              Inspect on live map →
            </Link>
          </div>

          <div className="feature-card glass-panel">
            <div className="feature-icon icon-emerald">
              <Train size={22} />
            </div>
            <h3>1D Physics & Block Interlocking</h3>
            <p>
              Pure-Python longitudinal tractive-effort acceleration, Davis resistance, grade gravity,
              braking-distance lookahead, single-track token protection, and persistent rake chaining.
            </p>
            <Link to="/query" className="feature-link">
              Browse 12 consists & 122 rakes →
            </Link>
          </div>

          <div className="feature-card glass-panel">
            <div className="feature-icon icon-purple">
              <Cpu size={22} />
            </div>
            <h3>Entity-Attention PPO & Hybrid AI</h3>
            <p>
              Permutation-equivariant actor-critic (d_model=384, 8 attention heads, 3 fleet layers) hot-swappable
              mid-simulation alongside Smart Lookahead, Priority Greedy, FIFO, and Static baselines.
            </p>
            <Link to="/about" className="feature-link">
              View 7-day benchmarks →
            </Link>
          </div>

          <div className="feature-card glass-panel">
            <div className="feature-icon icon-amber">
              <ShieldCheck size={22} />
            </div>
            <h3>Custom Track Disruptions & Sandboxing</h3>
            <p>
              Click any track section on the map to inject closures or temporary speed restrictions
              for any custom duration, override individual trains, and run isolated Model B sessions.
            </p>
            <Link to="/simulation" className="feature-link">
              Launch disruption studio →
            </Link>
          </div>
        </div>
      </section>

      <section className="workflow-section">
        <div className="workflow-banner glass-panel">
          <div className="workflow-left">
            <div className="badge badge-cyan">
              <Activity size={12} />
              <span>Real-Time WebSocket Studio</span>
            </div>
            <h2>Test Disruptions & Compare Dispatchers Live</h2>
            <p>
              Switch between Monday nominal traffic and Friday heavy rush, close a corridor track for
              10 minutes, and watch Hybrid AI or Entity-Attention PPO dynamically reroute trains via
              passing loops, alternate platforms, and wrong-line detours.
            </p>
          </div>
          <div className="workflow-right">
            <Link to="/simulation" className="btn btn-primary hero-btn-lg">
              <GitBranch size={16} />
              <span>Start Interactive Session</span>
            </Link>
          </div>
        </div>
      </section>

      <Footer />
    </div>
  );
}
