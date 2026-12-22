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

const STAGE_META = {
  0: { label: 'Stage 0: Base Slices', fill: 'rgba(56, 189, 248, 0.06)', text: '#38bdf8' },
  1: { label: 'Stage 1: Medium Stress', fill: 'rgba(192, 132, 252, 0.06)', text: '#c084fc' },
  2: { label: 'Stage 2: Heavy & Master Windows', fill: 'rgba(16, 185, 129, 0.06)', text: '#34d399' },
  3: { label: 'Stage 3: Full 122-Rake Fleet', fill: 'rgba(245, 158, 11, 0.07)', text: '#f59e0b' },
};

const CURVE_METRICS = {
  ep_comp_pct: {
    label: 'Completion %',
    valKey: 'val_completion_pct',
    unit: '%',
    isEpisodeMetric: true,
    fixedBounds: [50, 102],
  },
  ep_on_time_pct: {
    label: 'On-Time %',
    valKey: 'val_on_time_pct',
    unit: '%',
    isEpisodeMetric: true,
    fixedBounds: [0, 100],
  },
  ep_delay_sec: {
    label: 'Mean Delay (s)',
    valKey: 'val_mean_delay_sec',
    unit: 's',
    isEpisodeMetric: true,
    fixedBounds: null,
  },
  mean_train_rew: {
    label: 'Mean Step Reward',
    valKey: null,
    unit: '',
    isEpisodeMetric: false,
    fixedBounds: null,
  },
  entropy: {
    label: 'Policy Entropy',
    valKey: null,
    unit: '',
    isEpisodeMetric: false,
    fixedBounds: null,
  },
};

export default function AboutPage() {
  const [summary, setSummary] = useState(null);
  const [trainingCurves, setTrainingCurves] = useState([]);
  const [ftMetric, setFtMetric] = useState('revenue_completion_pct');
  const [hoveredBar, setHoveredBar] = useState(null);
  const [curveMetric, setCurveMetric] = useState('ep_comp_pct');
  const [hoveredUpdateIdx, setHoveredUpdateIdx] = useState(null);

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
    return Math.ceil(m * 1.1);
  }, [ftResults, ftMetric, days, policies]);

  // Build rich chart geometry with axes, stage bands, moving average, and validation checkpoints
  const chartData = useMemo(() => {
    if (!trainingCurves.length) return null;
    const cfg = CURVE_METRICS[curveMetric] || CURVE_METRICS.ep_comp_pct;
    const W = 860;
    const H = 310;
    const pad = { top: 34, right: 24, bottom: 44, left: 56 };
    const plotW = W - pad.left - pad.right;
    const plotH = H - pad.top - pad.bottom;

    const minUpd = trainingCurves[0].update;
    const maxUpd = trainingCurves[trainingCurves.length - 1].update;
    const updSpan = Math.max(1, maxUpd - minUpd);

    const trainPts = [];
    const valPts = [];
    for (let i = 0; i < trainingCurves.length; i++) {
      const row = trainingCurves[i];
      if (!cfg.isEpisodeMetric || (row.ep_count || 0) > 0) {
        trainPts.push({ idx: i, update: row.update, val: Number(row[curveMetric] ?? 0), row });
      }
      if (cfg.valKey && row[cfg.valKey] !== undefined && row[cfg.valKey] !== null) {
        valPts.push({
          idx: i,
          update: row.update,
          val: Number(row[cfg.valKey]),
          savedBest: Boolean(row.saved_best),
          row,
        });
      }
    }

    // Compute 5-point moving average over valid training points
    const maPts = trainPts.map((pt, k) => {
      const lo = Math.max(0, k - 2);
      const hi = Math.min(trainPts.length - 1, k + 2);
      let sum = 0;
      for (let j = lo; j <= hi; j++) sum += trainPts[j].val;
      return { ...pt, val: sum / (hi - lo + 1) };
    });

    const allVals = [...trainPts.map((p) => p.val), ...valPts.map((p) => p.val)];
    let minV = cfg.fixedBounds ? cfg.fixedBounds[0] : Math.min(...allVals);
    let maxV = cfg.fixedBounds ? cfg.fixedBounds[1] : Math.max(...allVals);
    if (!cfg.fixedBounds) {
      const margin = Math.max(1e-3, (maxV - minV) * 0.12);
      minV = minV >= 0 ? Math.max(0, minV - margin) : minV - margin;
      maxV = maxV + margin;
    }
    const vSpan = Math.max(1e-6, maxV - minV);

    const xOf = (upd) => pad.left + ((upd - minUpd) / updSpan) * plotW;
    const yOf = (v) => pad.top + plotH - ((v - minV) / vSpan) * plotH;

    // Stage contiguous spans
    const stageBands = [];
    let curStage = trainingCurves[0].stage;
    let startUpd = trainingCurves[0].update;
    for (let i = 1; i <= trainingCurves.length; i++) {
      const isEnd = i === trainingCurves.length;
      if (isEnd || trainingCurves[i].stage !== curStage) {
        const endUpd = isEnd ? trainingCurves[i - 1].update : trainingCurves[i].update;
        const x0 = xOf(startUpd);
        const x1 = xOf(endUpd);
        stageBands.push({
          stage: curStage,
          startUpd,
          endUpd: trainingCurves[i - 1].update,
          x0,
          w: Math.max(12, x1 - x0),
          meta: STAGE_META[curStage] || STAGE_META[0],
        });
        if (!isEnd) {
          curStage = trainingCurves[i].stage;
          startUpd = trainingCurves[i].update;
        }
      }
    }

    // Y ticks (5 clean grid levels)
    const yTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => {
      const v = minV + f * (maxV - minV);
      return { v, y: yOf(v) };
    });

    // X ticks
    const step = maxUpd - minUpd > 80 ? 20 : 10;
    const xTickVals = [minUpd];
    for (let u = step; u <= maxUpd; u += step) {
      if (u > minUpd) xTickVals.push(u);
    }
    if (xTickVals[xTickVals.length - 1] !== maxUpd) xTickVals.push(maxUpd);
    const xTicks = xTickVals.map((u) => ({ u, x: xOf(u) }));

    const toPolyline = (pts) =>
      pts.map((p) => `${xOf(p.update).toFixed(1)},${yOf(p.val).toFixed(1)}`).join(' ');

    const areaPath =
      trainPts.length > 1
        ? `M ${xOf(trainPts[0].update).toFixed(1)},${(pad.top + plotH).toFixed(1)} ` +
          trainPts
            .map((p) => `L ${xOf(p.update).toFixed(1)},${yOf(p.val).toFixed(1)}`)
            .join(' ') +
          ` L ${xOf(trainPts[trainPts.length - 1].update).toFixed(1)},${(pad.top + plotH).toFixed(1)} Z`
        : '';

    const valCheckpoints = trainingCurves.filter((r) => r.val_completion_pct !== undefined);
    const valInterval =
      valCheckpoints.length >= 2
        ? valCheckpoints[1].update - valCheckpoints[0].update
        : 10;
    const firstVal = valCheckpoints[0] || null;
    const bestVal = valCheckpoints.reduce(
      (best, r) => (r.saved_best ? r : best),
      valCheckpoints[0] || null
    );
    const omittedRollouts = Math.max(0, trainingCurves.length - trainPts.length);
    const totalEps = trainingCurves.reduce((acc, r) => acc + (r.ep_count || 0), 0);
    const totalWallMin = (trainingCurves[trainingCurves.length - 1].elapsed_sec || 0) / 60.0;

    return {
      W,
      H,
      pad,
      plotW,
      plotH,
      cfg,
      minV,
      maxV,
      xOf,
      yOf,
      trainPts,
      maPts,
      valPts,
      trainPolyline: toPolyline(trainPts),
      maPolyline: toPolyline(maPts),
      valPolyline: toPolyline(valPts),
      areaPath,
      stageBands,
      yTicks,
      xTicks,
      valInterval,
      firstVal,
      bestVal,
      omittedRollouts,
      totalEps,
      totalWallMin,
    };
  }, [trainingCurves, curveMetric]);

  const hoveredRow =
    hoveredUpdateIdx !== null && trainingCurves[hoveredUpdateIdx]
      ? trainingCurves[hoveredUpdateIdx]
      : null;

  const formatVal = (v, unit) => {
    if (unit === '%' || unit === 's') return `${Number(v).toFixed(1)}${unit}`;
    return Number(v).toFixed(3);
  };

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
              <code className="mono">d_model=384</code>, <code className="mono">n_heads=8</code>,{' '}
              <code className="mono">3</code> fleet layers) encodes ego state (
              <code className="mono">34-dim</code>), up to 10 neighbor trains via cross-attention (
              <code className="mono">14-dim</code>), 3-hop fleet self-attention, and 4 conflict-aware
              candidate routes (<code className="mono">13-dim</code>:{' '}
              <code className="mono">KEEP</code>, <code className="mono">ALT_PLATFORM</code>,{' '}
              <code className="mono">PASSING_LOOP</code>, <code className="mono">DETOUR</code>).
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
              <div className="chart-header-meta">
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
                <div className="hover-readout mono">
                  {hoveredBar
                    ? `${hoveredBar.day.toUpperCase()} • ${POLICY_LABELS[hoveredBar.policy]}: ${hoveredBar.val.toFixed(1)}${ftMetric.includes('pct') ? '%' : ftMetric.includes('delay') ? 's' : ''}`
                    : 'Hover any bar for exact day & policy value'}
                </div>
              </div>

              <div className="bar-chart-with-axis">
                <div className="bar-y-axis mono">
                  <span>{Math.round(maxFtVal)}</span>
                  <span>{Math.round(maxFtVal * 0.75)}</span>
                  <span>{Math.round(maxFtVal * 0.5)}</span>
                  <span>{Math.round(maxFtVal * 0.25)}</span>
                  <span>0</span>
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
                              onMouseEnter={() => setHoveredBar({ day: d, policy: p, val })}
                              onMouseLeave={() => setHoveredBar(null)}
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

        {/* PPO Training Progression (Descriptive Curriculum + Validation Overlay) */}
        {chartData && (
          <section className="about-section glass-panel">
            <div className="section-title-row">
              <div>
                <h2>PPO Curriculum Training Progression ({trainingCurves.length} Updates)</h2>
                <p className="sub-text">
                  4-stage progressive curriculum with held-out validation checkpoints every{' '}
                  {chartData.valInterval} updates (<code className="mono">training_metrics.jsonl</code>).
                </p>
              </div>
              <div className="metric-pills">
                {Object.entries(CURVE_METRICS).map(([k, m]) => (
                  <button
                    key={k}
                    type="button"
                    className={`pill-btn ${curveMetric === k ? 'pill-btn-active' : ''}`}
                    onClick={() => setCurveMetric(k)}
                  >
                    {m.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Training Summary KPI Strip */}
            <div className="training-kpi-strip">
              <div className="tkpi">
                <span>Best Validation Completion</span>
                <strong className="mono" style={{ color: '#10b981' }}>
                  {chartData.bestVal ? `${chartData.bestVal.val_completion_pct}%` : '-'}
                </strong>
                <small className="mono">
                  {chartData.bestVal ? `Saved best @ Update ${chartData.bestVal.update}` : ''}
                </small>
              </div>
              <div className="tkpi">
                <span>Validation Mean Delay</span>
                <strong className="mono" style={{ color: '#38bdf8' }}>
                  {chartData.bestVal ? `${chartData.bestVal.val_mean_delay_sec}s` : '-'}
                </strong>
                <small className="mono">
                  {chartData.firstVal && chartData.bestVal
                    ? `Down from ${chartData.firstVal.val_mean_delay_sec}s @ Upd ${chartData.firstVal.update}`
                    : ''}
                </small>
              </div>
              <div className="tkpi">
                <span>Validation On-Time (&le;3m)</span>
                <strong className="mono" style={{ color: '#c084fc' }}>
                  {chartData.bestVal ? `${chartData.bestVal.val_on_time_pct}%` : '-'}
                </strong>
                <small className="mono">
                  {chartData.firstVal && chartData.bestVal
                    ? `From ${chartData.firstVal.val_on_time_pct}% @ Upd ${chartData.firstVal.update}`
                    : ''}
                </small>
              </div>
              <div className="tkpi">
                <span>Training Volume & Wall Time</span>
                <strong className="mono">{chartData.totalEps} Episodes</strong>
                <small className="mono">
                  {trainingCurves.length} updates in {chartData.totalWallMin.toFixed(1)} min
                </small>
              </div>
            </div>

            <div className="curve-chart-box">
              <div className="curve-top-bar">
                <div className="chart-legend">
                  <span className="legend-chip">
                    <span className="legend-line-sample" style={{ background: '#00f0ff' }} />
                    Training Rollout
                  </span>
                  <span className="legend-chip">
                    <span className="legend-line-sample" style={{ background: '#38bdf8', opacity: 0.7 }} />
                    5-Update Moving Avg
                  </span>
                  {chartData.valPts.length > 0 && (
                    <span className="legend-chip">
                      <span
                        className="legend-line-sample legend-dashed"
                        style={{ borderColor: '#10b981' }}
                      />
                      Held-Out Validation (★ Saved Best)
                    </span>
                  )}
                </div>
                {chartData.cfg.isEpisodeMetric && chartData.omittedRollouts > 0 && (
                  <span className="sub-text mono">
                    Note: {chartData.omittedRollouts} rollout updates with 0 finished episodes omitted (no false 0% drops)
                  </span>
                )}
              </div>

              <svg
                viewBox={`0 0 ${chartData.W} ${chartData.H}`}
                className="curve-svg-rich"
                onMouseLeave={() => setHoveredUpdateIdx(null)}
                onMouseMove={(e) => {
                  const rect = e.currentTarget.getBoundingClientRect();
                  const sx = ((e.clientX - rect.left) / rect.width) * chartData.W;
                  const frac =
                    (sx - chartData.pad.left) / Math.max(1, chartData.plotW);
                  const idx = Math.max(
                    0,
                    Math.min(
                      trainingCurves.length - 1,
                      Math.round(frac * (trainingCurves.length - 1))
                    )
                  );
                  setHoveredUpdateIdx(idx);
                }}
              >
                <defs>
                  <linearGradient id="trainAreaGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#00f0ff" stopOpacity="0.22" />
                    <stop offset="100%" stopColor="#00f0ff" stopOpacity="0.01" />
                  </linearGradient>
                </defs>

                {/* Curriculum Stage Background Bands */}
                {chartData.stageBands.map((b) => (
                  <g key={b.stage}>
                    <rect
                      x={b.x0}
                      y={chartData.pad.top}
                      width={b.w}
                      height={chartData.plotH}
                      fill={b.meta.fill}
                    />
                    <line
                      x1={b.x0}
                      y1={chartData.pad.top}
                      x2={b.x0}
                      y2={chartData.pad.top + chartData.plotH}
                      stroke="rgba(148,163,184,0.22)"
                      strokeDasharray="3 3"
                    />
                    <text
                      x={b.x0 + 6}
                      y={chartData.pad.top - 10}
                      fill={b.meta.text}
                      fontSize="11"
                      fontWeight="700"
                    >
                      {b.meta.label}
                    </text>
                  </g>
                ))}

                {/* Horizontal Grid Lines & Y-Axis Labels */}
                {chartData.yTicks.map((t, i) => (
                  <g key={i}>
                    <line
                      x1={chartData.pad.left}
                      y1={t.y}
                      x2={chartData.pad.left + chartData.plotW}
                      y2={t.y}
                      stroke="rgba(148,163,184,0.14)"
                    />
                    <text
                      x={chartData.pad.left - 8}
                      y={t.y + 4}
                      textAnchor="end"
                      fill="#94a3b8"
                      fontSize="11"
                      fontFamily="monospace"
                    >
                      {formatVal(t.v, chartData.cfg.unit)}
                    </text>
                  </g>
                ))}

                {/* X-Axis Ticks & Label */}
                <line
                  x1={chartData.pad.left}
                  y1={chartData.pad.top + chartData.plotH}
                  x2={chartData.pad.left + chartData.plotW}
                  y2={chartData.pad.top + chartData.plotH}
                  stroke="rgba(148,163,184,0.35)"
                />
                {chartData.xTicks.map((xt) => (
                  <g key={xt.u}>
                    <line
                      x1={xt.x}
                      y1={chartData.pad.top + chartData.plotH}
                      x2={xt.x}
                      y2={chartData.pad.top + chartData.plotH + 5}
                      stroke="rgba(148,163,184,0.45)"
                    />
                    <text
                      x={xt.x}
                      y={chartData.pad.top + chartData.plotH + 19}
                      textAnchor="middle"
                      fill="#94a3b8"
                      fontSize="11"
                      fontFamily="monospace"
                    >
                      {xt.u}
                    </text>
                  </g>
                ))}
                <text
                  x={chartData.pad.left + chartData.plotW / 2}
                  y={chartData.H - 6}
                  textAnchor="middle"
                  fill="#64748b"
                  fontSize="11"
                >
                  PPO Training Update Step (1 → {trainingCurves.length})
                </text>

                {/* Area Fill under Training Rollout */}
                {chartData.areaPath && (
                  <path d={chartData.areaPath} fill="url(#trainAreaGrad)" />
                )}

                {/* Raw Training Rollout Line */}
                <polyline
                  fill="none"
                  stroke="#00f0ff"
                  strokeOpacity="0.45"
                  strokeWidth="1.6"
                  strokeLinejoin="round"
                  points={chartData.trainPolyline}
                />

                {/* 5-Update Moving Average */}
                <polyline
                  fill="none"
                  stroke="#38bdf8"
                  strokeWidth="2.6"
                  strokeLinejoin="round"
                  points={chartData.maPolyline}
                />

                {/* Validation Curve & Saved-Best Markers */}
                {chartData.valPolyline && (
                  <polyline
                    fill="none"
                    stroke="#10b981"
                    strokeWidth="2.4"
                    strokeDasharray="6 4"
                    points={chartData.valPolyline}
                  />
                )}
                {chartData.valPts.map((vp) => {
                  const cx = chartData.xOf(vp.update);
                  const cy = chartData.yOf(vp.val);
                  return (
                    <g key={vp.update}>
                      <circle
                        cx={cx}
                        cy={cy}
                        r={vp.savedBest ? 5.5 : 3.5}
                        fill={vp.savedBest ? '#facc15' : '#10b981'}
                        stroke="#060913"
                        strokeWidth="1.5"
                      />
                      {vp.savedBest && (
                        <text
                          x={cx}
                          y={cy - 9}
                          textAnchor="middle"
                          fill="#facc15"
                          fontSize="10"
                          fontWeight="700"
                        >
                          ★ {formatVal(vp.val, chartData.cfg.unit)}
                        </text>
                      )}
                    </g>
                  );
                })}

                {/* Hover Crosshair */}
                {hoveredRow && (
                  <line
                    x1={chartData.xOf(hoveredRow.update)}
                    y1={chartData.pad.top}
                    x2={chartData.xOf(hoveredRow.update)}
                    y2={chartData.pad.top + chartData.plotH}
                    stroke="#f8fafc"
                    strokeOpacity="0.45"
                    strokeDasharray="3 3"
                  />
                )}
              </svg>

              {/* Interactive Hover Details Strip */}
              <div className="curve-inspector-bar mono">
                {hoveredRow ? (
                  <>
                    <span>
                      <strong>Update {hoveredRow.update}</strong> ({STAGE_META[hoveredRow.stage]?.label})
                    </span>
                    <span>
                      Rollout:{' '}
                      {chartData.cfg.isEpisodeMetric && (hoveredRow.ep_count || 0) === 0
                        ? '0 finished eps'
                        : `${formatVal(hoveredRow[curveMetric], chartData.cfg.unit)} (${hoveredRow.ep_count} eps)`}
                    </span>
                    {chartData.cfg.valKey && hoveredRow[chartData.cfg.valKey] !== undefined && (
                      <span style={{ color: '#34d399' }}>
                        Val: {formatVal(hoveredRow[chartData.cfg.valKey], chartData.cfg.unit)}
                        {hoveredRow.saved_best ? ' ★ BEST' : ''}
                      </span>
                    )}
                    <span>
                      VF Loss: {Number(hoveredRow.vf_loss).toFixed(2)} • Entropy:{' '}
                      {Number(hoveredRow.entropy).toFixed(3)} • {(hoveredRow.elapsed_sec / 60).toFixed(1)}m
                    </span>
                  </>
                ) : (
                  <span className="sub-text">
                    Hover over the chart to inspect per-update rollout episodes, validation
                    checkpoints, value loss, and entropy.
                  </span>
                )}
              </div>
            </div>
          </section>
        )}
      </div>

      <Footer />
    </div>
  );
}
