import React, { useEffect, useMemo, useState } from 'react';
import { BarChart3, Cpu, GitMerge, Layers, Shield } from 'lucide-react';
import Footer from '../components/Footer';
import './AboutPage.css';

const POLICY_COLORS = {
  static: '#6b7280',
  fifo: '#f59e0b',
  priority_greedy: '#3b82f6',
  smart_lookahead: '#8b5cf6',
  ai_entity_ppo: '#06b6d4',
  hybrid_ai: '#10b981',
};

const POLICY_LABELS = {
  static: 'Static',
  fifo: 'FIFO',
  priority_greedy: 'Priority Greedy',
  smart_lookahead: 'Smart Lookahead',
  ai_entity_ppo: 'Entity PPO',
  hybrid_ai: 'Hybrid AI',
};

export default function AboutPage() {
  const [summary, setSummary] = useState(null);
  const [trainingCurves, setTrainingCurves] = useState([]);
  const [ftMetric, setFtMetric] = useState('revenue_completion_pct');
  const [curveMetric, setCurveMetric] = useState('ep_comp_pct');

  useEffect(() => {
    fetch('/api/analytics/summary')
      .then((r) => r.json())
      .then((d) => setSummary(d))
      .catch(() => {});

    fetch('/api/analytics/training-curves')
      .then((r) => r.json())
      .then((d) => setTrainingCurves(d.updates || []))
      .catch(() => {});
  }, []);

  const ft = summary?.full_timetable_7day || {};
  const ftAgg = ft.aggregate || {};
  const ftResults = ft.results || [];
  const bm = summary?.slice_and_peak_benchmark || {};
  const bmAgg = bm.aggregate || {};
  const modelsMeta = summary?.models || {};

  const days = ft.days || ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];
  const policies = Object.keys(ftAgg);

  const dayPolicyValue = (day, pol, key) => {
    const rec = ftResults.find((r) => r.day === day && r.policy === pol);
    if (!rec) return 0;
    if (key === 'rakes_stabled_pct') {
      return rec.total_rakes > 0 ? (100 * rec.stabled_rakes) / rec.total_rakes : 0;
    }
    return Number(rec[key] || 0);
  };

  const maxFtVal = useMemo(() => {
    if (ftMetric.includes('pct')) return 100;
    let m = 1;
    for (const d of days) {
      for (const p of policies) {
        m = Math.max(m, dayPolicyValue(d, p, ftMetric));
      }
    }
    return m * 1.1;
  }, [ftResults, ftMetric, days, policies]);

  const curveStats = useMemo(() => {
    if (!trainingCurves.length) return { pts: '', min: 0, max: 100 };
    const vals = trainingCurves.map((u) => Number(u[curveMetric] ?? 0));
    const minV = Math.min(...vals);
    const maxV = Math.max(...vals);
    const span = Math.max(1e-6, maxV - minV);
    const W = 720;
    const H = 200;
    const pts = trainingCurves
      .map((u, idx) => {
        const x = (idx / Math.max(1, trainingCurves.length - 1)) * (W - 40) + 20;
        const y = H - 20 - ((Number(u[curveMetric] ?? 0) - minV) / span) * (H - 40);
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(' ');
    return { pts, min: minV, max: maxV };
  }, [trainingCurves, curveMetric]);

  return (
    <div className="about-page">
      <div className="about-container">
        <header className="about-header">
          <div className="badge badge-cyan">
            <Cpu size={12} />
            <span>v2 Architecture & Empirical Benchmarks</span>
          </div>
          <h1>Entity-Attention PPO & 1D Interlocking Architecture</h1>
          <p>
            Every model, metric, and chart below is sourced directly from the v2 pure-Python{' '}
            <code className="mono">RailSimulator</code> and{' '}
            <code className="mono">dispatcher/logs/evaluations/</code> reports.
          </p>
        </header>

        {/* Architecture Blueprint */}
        <section className="arch-grid">
          <div className="arch-card glass-panel">
            <div className="arch-icon">
              <Layers size={20} />
            </div>
            <h3>1. Topology & Physics Engine</h3>
            <p>
              <strong>149 stations</strong>, <strong>10,409 nodes</strong>, and{' '}
              <strong>23,654 directed edges</strong> across 5 regions. Models tractive-effort
              acceleration, Davis resistance (A + Bv + Cv²), grade gravity, neutral-section
              coasting, and braking-distance block reservations.
            </p>
          </div>

          <div className="arch-card glass-panel">
            <div className="arch-icon">
              <GitMerge size={20} />
            </div>
            <h3>2. Permutation-Equivariant Attention</h3>
            <p>
              <code className="mono">EntityAttentionActorCritic</code> (
              <code className="mono">d_model=256</code>, <code className="mono">n_heads=8</code>)
              encodes ego state (<code className="mono">30-dim</code>), up to 10 neighbor trains via
              cross-attention (<code className="mono">14-dim</code>), fleet self-attention, and 4
              candidate routes (<code className="mono">KEEP</code>,{' '}
              <code className="mono">ALT_PLATFORM</code>, <code className="mono">PASSING_LOOP</code>,{' '}
              <code className="mono">DETOUR</code>).
            </p>
          </div>

          <div className="arch-card glass-panel">
            <div className="arch-icon">
              <Shield size={20} />
            </div>
            <h3>3. Neuro-Symbolic Safety Guardrails</h3>
            <p>
              <code className="mono">HybridAIDispatcher</code> pairs learned policy priors with
              deterministic interlocking checks: mandatory outage detours, occupied platform
              reassignment, passing-loop yield checks, opposing single-track meet holds, and
              green-wave speed pacing.
            </p>
          </div>
        </section>

        {/* 6 Policy Registry */}
        <section className="about-section glass-panel">
          <div className="section-title-row">
            <h2>Dispatching Policies (Hot-Swappable Live)</h2>
            <span className="badge">6 Policies</span>
          </div>
          <div className="policy-cards-grid">
            {Object.entries(modelsMeta).map(([id, meta]) => (
              <div key={id} className="policy-card">
                <div className="policy-card-head">
                  <span
                    className="policy-dot"
                    style={{ backgroundColor: POLICY_COLORS[id] || '#38bdf8' }}
                  />
                  <strong>{meta.name}</strong>
                </div>
                <div className="badge">{meta.category}</div>
                <p>{meta.description}</p>
              </div>
            ))}
          </div>
        </section>

        {/* 7-Day Full Timetable Benchmark */}
        <section id="benchmark" className="about-section glass-panel">
          <div className="section-title-row">
            <div>
              <h2>7-Day Whole-Timetable Benchmark (Mon–Sun, 60h Each)</h2>
              <p className="sub-text">
                42 full-network runs covering 1,060 Mon–Fri services (122 rakes) and 1,032 Sat–Sun
                services (116 rakes).
              </p>
            </div>
            <div className="metric-pills">
              {[
                ['revenue_completion_pct', 'Revenue Completion %'],
                ['rakes_stabled_pct', 'Rakes Stabled %'],
                ['on_time_pct', 'On-Time %'],
                ['mean_delay_sec', 'Mean Delay (s)'],
                ['signal_stops', 'Signal Stops'],
              ].map(([k, lbl]) => (
                <button
                  key={k}
                  type="button"
                  className={`pill-btn ${ftMetric === k ? 'pill-btn-active' : ''}`}
                  onClick={() => setFtMetric(k)}
                >
                  {lbl}
                </button>
              ))}
            </div>
          </div>

          {policies.length > 0 && (
            <>
              <div className="chart-legend">
                {policies.map((p) => (
                  <span key={p} className="legend-chip">
                    <span
                      className="policy-dot"
                      style={{ backgroundColor: POLICY_COLORS[p] || '#94a3b8' }}
                    />
                    {POLICY_LABELS[p] || p}
                  </span>
                ))}
              </div>

              <div className="bar-chart-grid">
                {days.map((d) => (
                  <div key={d} className="day-group">
                    <div className="bars-pair">
                      {policies.map((p) => {
                        const val = dayPolicyValue(d, p, ftMetric);
                        const pctH = Math.max(2, Math.min(100, (val / maxFtVal) * 100));
                        return (
                          <div
                            key={p}
                            className="bar-col"
                            title={`${d.toUpperCase()} • ${POLICY_LABELS[p] || p}: ${val.toFixed(1)}`}
                          >
                            <div
                              className="bar-fill"
                              style={{
                                height: `${pctH}%`,
                                backgroundColor: POLICY_COLORS[p] || '#38bdf8',
                              }}
                            />
                          </div>
                        );
                      })}
                    </div>
                    <div className="day-label mono">{d.toUpperCase()}</div>
                  </div>
                ))}
              </div>

              <div className="table-wrap" style={{ marginTop: 20 }}>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Policy</th>
                      <th>Mean Comp %</th>
                      <th>Revenue Comp %</th>
                      <th>Rakes Stabled %</th>
                      <th>Mean Delay (s)</th>
                      <th>On-Time %</th>
                      <th>Signal Stops</th>
                      <th>Collisions</th>
                      <th>Deadlocks</th>
                    </tr>
                  </thead>
                  <tbody>
                    {policies.map((p) => {
                      const a = ftAgg[p];
                      return (
                        <tr key={p}>
                          <td>
                            <span
                              className="policy-dot"
                              style={{
                                backgroundColor: POLICY_COLORS[p] || '#38bdf8',
                                marginRight: 8,
                              }}
                            />
                            <strong>{POLICY_LABELS[p] || p}</strong>
                          </td>
                          <td className="mono">{a.mean_completion_pct}%</td>
                          <td className="mono">{a.mean_revenue_completion_pct}%</td>
                          <td className="mono">{a.mean_rakes_stabled_pct}%</td>
                          <td className="mono">{a.mean_delay_sec}s</td>
                          <td className="mono">{a.mean_on_time_pct}%</td>
                          <td className="mono">{a.mean_signal_stops}</td>
                          <td className="mono">{a.total_collisions}</td>
                          <td className="mono">{a.total_deadlocks}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </section>

        {/* Held-Out Slices & Peak Windows */}
        <section className="about-section glass-panel">
          <div className="section-title-row">
            <div>
              <h2>Held-Out Zero-Shot Slices & Peak Windows (36 Runs)</h2>
              <p className="sub-text">
                Unseen Alpine & Coastal perturbed slices plus Morning/Evening Peak master windows.
              </p>
            </div>
            <BarChart3 size={20} color="#00f0ff" />
          </div>

          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Policy</th>
                  <th>Mean Comp %</th>
                  <th>Mean Delay (s)</th>
                  <th>On-Time %</th>
                  <th>Mean Signal Stops</th>
                  <th>Collisions</th>
                  <th>Deadlocks</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(bmAgg).map(([p, a]) => (
                  <tr key={p}>
                    <td>
                      <span
                        className="policy-dot"
                        style={{
                          backgroundColor: POLICY_COLORS[p] || '#38bdf8',
                          marginRight: 8,
                        }}
                      />
                      <strong>{POLICY_LABELS[p] || p}</strong>
                    </td>
                    <td className="mono">{a.mean_completion_pct}%</td>
                    <td className="mono">{a.mean_delay_sec}s</td>
                    <td className="mono">{a.mean_on_time_pct}%</td>
                    <td className="mono">{a.mean_signal_stops}</td>
                    <td className="mono">{a.total_collisions}</td>
                    <td className="mono">{a.total_deadlocks}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        {/* PPO Training Progression */}
        {trainingCurves.length > 0 && (
          <section className="about-section glass-panel">
            <div className="section-title-row">
              <div>
                <h2>PPO Curriculum Training Progression ({trainingCurves.length} Updates)</h2>
                <p className="sub-text">
                  Recorded from <code className="mono">dispatcher/logs/training_metrics.jsonl</code>.
                </p>
              </div>
              <div className="metric-pills">
                {[
                  ['ep_comp_pct', 'Episode Completion %'],
                  ['ep_on_time_pct', 'On-Time %'],
                  ['ep_delay_sec', 'Mean Delay (s)'],
                  ['mean_train_rew', 'Mean Reward'],
                ].map(([k, lbl]) => (
                  <button
                    key={k}
                    type="button"
                    className={`pill-btn ${curveMetric === k ? 'pill-btn-active' : ''}`}
                    onClick={() => setCurveMetric(k)}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
            </div>

            <div className="curve-chart-box">
              <div className="curve-bounds mono">
                <span>Max: {curveStats.max.toFixed(2)}</span>
                <span>
                  Latest (Update {trainingCurves[trainingCurves.length - 1].update}):{' '}
                  {Number(trainingCurves[trainingCurves.length - 1][curveMetric] ?? 0).toFixed(2)}
                </span>
                <span>Min: {curveStats.min.toFixed(2)}</span>
              </div>
              <svg viewBox="0 0 720 200" className="curve-svg" preserveAspectRatio="none">
                <line x1="20" y1="20" x2="700" y2="20" stroke="rgba(148,163,184,0.15)" />
                <line x1="20" y1="100" x2="700" y2="100" stroke="rgba(148,163,184,0.15)" />
                <line x1="20" y1="180" x2="700" y2="180" stroke="rgba(148,163,184,0.15)" />
                <polyline
                  fill="none"
                  stroke="#00f0ff"
                  strokeWidth="2.5"
                  strokeLinejoin="round"
                  points={curveStats.pts}
                />
              </svg>
            </div>
          </section>
        )}
      </div>

      <Footer />
    </div>
  );
}
