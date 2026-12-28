import { useEffect, useState } from 'react';
import { apiRequest } from '../api/client';

export interface TwinSnapshot {
  tenant_id: string;
  asset_id: string;
  asset_type: string;
  active_model_id: string;
  sensor_units: Record<string, string>;
  topology_edges: Array<{ source: string; target: string; relation: string }>;
  components: Record<string, { health_label: string; confidence: number; uncertainty_entropy: number; state_origin: string; updated_at_s: number }>;
  maintenance_history: Array<{ record_id: string; note: string; author: string; created_at: number }>;
}

export interface CounterfactualResult {
  state_origin: string;
  measured: boolean;
  validated_physical_forecast: boolean;
  baseline: { projected_stress_index: number; simulated_advisory: string; effective_valid_fraction: number };
  scenario: { projected_stress_index: number; delta_stress: number; simulated_advisory: string; effective_valid_fraction: number };
  disclaimer: string;
}

const COMP_POS: Record<string, { x: number; y: number; label: string }> = {
  cooler_condition: { x: 140, y: 80, label: 'COOLER' },
  valve_condition: { x: 380, y: 80, label: 'VALVE' },
  pump_leakage: { x: 140, y: 220, label: 'PUMP' },
  hydraulic_accumulator: { x: 380, y: 220, label: 'ACCUMULATOR' },
};

const SENSOR_POS: Record<string, { x: number; y: number }> = {
  TS1: { x: 36, y: 55 },
  CE: { x: 36, y: 105 },
  PS1: { x: 484, y: 55 },
  PS2: { x: 484, y: 105 },
  FS1: { x: 36, y: 195 },
  EPS1: { x: 36, y: 245 },
  PS3: { x: 484, y: 195 },
  VS1: { x: 484, y: 245 },
};

function statusColor(lbl?: string): string {
  if (!lbl || lbl === 'UNKNOWN') return '#dc2626';
  if (lbl === '100' || lbl === '0' || lbl === '130') return '#15803d';
  return '#ff9100';
}

interface Props {
  jwtToken: string | null;
  assetId: string;
  activeModelId?: string;
}

export function TopologyTwinView({ jwtToken, assetId, activeModelId }: Props) {
  const [twin, setTwin] = useState<TwinSnapshot | null>(null);
  const [selectedComp, setSelectedComp] = useState<string>('valve_condition');
  const [loadFactor, setLoadFactor] = useState<number>(1.1);
  const [tempDelta, setTempDelta] = useState<number>(5);
  const [dropout, setDropout] = useState<number>(0.15);
  const [biasSigma, setBiasSigma] = useState<number>(0.0);
  const [netDown, setNetDown] = useState<boolean>(false);
  const [simResult, setSimResult] = useState<CounterfactualResult | null>(null);
  const [simErr, setSimErr] = useState<string | null>(null);

  useEffect(() => {
    if (!jwtToken || !assetId) {
      setTwin(null);
      return;
    }
    void (async () => {
      const res = await apiRequest<TwinSnapshot>(`/v2/digital-twin/${encodeURIComponent(assetId)}`, {
        headers: { Authorization: `Bearer ${jwtToken}` },
      });
      if (res.ok && res.data) setTwin(res.data);
      else setTwin(null);
    })();
  }, [jwtToken, assetId]);

  const runCounterfactual = async () => {
    if (!jwtToken || !assetId) return;
    setSimErr(null);
    const res = await apiRequest<CounterfactualResult>(`/v2/digital-twin/${encodeURIComponent(assetId)}/simulate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${jwtToken}` },
      body: JSON.stringify({
        load_factor: loadFactor,
        ambient_temp_delta_c: tempDelta,
        sensor_dropout_ratio: dropout,
        bias_shift_sigma: biasSigma,
        network_interruption: netDown,
      }),
    });
    if (!res.ok || !res.data) {
      setSimErr(res.error || 'Simulation failed');
      return;
    }
    setSimResult(res.data);
  };

  if (!jwtToken) {
    return (
      <div className="paper-card">
        <h3><span>Interactive Asset Topology &amp; Counterfactual Lab</span><span className="pill sim">connect /v2</span></h3>
        <p className="kpi-sub">Connect to <code>/v2</code> API to load backend-synchronized hydraulic digital-twin topology (no frontend-only mock risk calculation).</p>
      </div>
    );
  }

  if (!twin) {
    return (
      <div className="paper-card">
        <h3><span>Asset Topology — <span className="mono">{assetId}</span></span><span className="pill">unsupported</span></h3>
        <p className="kpi-sub">No hydraulic digital twin available for <code>{assetId}</code>. Select a <code>hydraulic_test_rig</code> asset.</p>
      </div>
    );
  }

  const selState = twin.components[selectedComp];
  const relEdges = twin.topology_edges.filter((e) => e.target === selectedComp);

  return (
    <div className="grid-2 tab-panel-enter">
      <div className="paper-card">
        <h3><span>Hydraulic Rig Topology (SVG)</span><span className="pill ok">{activeModelId || twin.active_model_id}</span></h3>
        <div className="controls-row" style={{ marginBottom: 10, fontSize: 11 }}>
          <span className="pill ok">● optimal</span>
          <span className="pill warn">▲ degraded</span>
          <span className="pill bad">⊘ unknown / abstain</span>
          <span className="pill sim">illustrative topology · not measured flow</span>
        </div>
        <svg viewBox="0 0 540 310" style={{ width: '100%', height: 'auto', background: '#faf8f5', border: '1px solid #d7d2c8', borderRadius: 6 }} role="img" aria-label="Hydraulic rig component and sensor topology">
          {/* Illustrative hydraulic manifold loop (not measured flow) */}
          <rect x={140} y={84} width={260} height={142} rx={18} fill="none" stroke="#d8d4ca" strokeWidth={10} />
          <rect x={140} y={84} width={260} height={142} rx={18} fill="none" stroke="#9e998e" strokeWidth={1.6} strokeDasharray="7 7" className="twin-flow-dash" />
          {/* Sensor-to-component links */}
          {twin.topology_edges.map((e) => {
            const sp = SENSOR_POS[e.source];
            const cp = COMP_POS[e.target];
            if (!sp || !cp) return null;
            const active = e.target === selectedComp;
            const sx = sp.x + 10;
            const cx = cp.x + 10;
            const cy = cp.y + 4;
            return (
              <g key={`${e.source}-${e.target}`}>
                <line
                  x1={sx} y1={sp.y + 4} x2={cx} y2={cy}
                  stroke={active ? '#ff9100' : '#c6c3bb'}
                  strokeWidth={active ? 2.6 : 1.3}
                />
                <circle cx={sx} cy={sp.y + 4} r={3} fill={active ? '#ff9100' : '#737067'} />
              </g>
            );
          })}
          {/* Sensor nodes */}
          {Object.entries(SENSOR_POS).map(([sid, pos]) => {
            const isLinked = relEdges.some((e) => e.source === sid);
            const sx = pos.x + 10;
            const sy = pos.y + 4;
            return (
              <g key={sid}>
                <rect x={sx - 25} y={sy - 13} width={50} height={26} rx={4} fill={isLinked ? '#ff9100' : '#232323'} />
                <text x={sx} y={sy + 4} textAnchor="middle" fill={isLinked ? '#111111' : '#f7f5f0'} fontSize="10" fontWeight={isLinked ? '700' : '500'} fontFamily="monospace">{sid}</text>
              </g>
            );
          })}
          {/* Component nodes */}
          {Object.entries(COMP_POS).map(([cid, pos]) => {
            const st = twin.components[cid];
            const col = statusColor(st?.health_label);
            const isSel = cid === selectedComp;
            const cx = pos.x + 10;
            const cy = pos.y + 4;
            const glyph = !st || st.health_label === 'UNKNOWN' ? '⊘' : (st.health_label === '100' || st.health_label === '0' || st.health_label === '130' ? '●' : '▲');
            return (
              <g key={cid} onClick={() => setSelectedComp(cid)} onKeyDown={(ev) => { if (ev.key === 'Enter' || ev.key === ' ') setSelectedComp(cid); }} role="button" tabIndex={0} aria-label={`Inspect ${cid}`} style={{ cursor: 'pointer' }}>
                {isSel && <rect x={cx - 66} y={cy - 36} width={132} height={72} rx={9} fill="rgba(255,145,0,0.08)" stroke="#ff9100" strokeWidth={1.5} strokeDasharray="4 3" />}
                <rect
                  x={cx - 60} y={cy - 30} width={120} height={60} rx={6}
                  fill="#ffffff" stroke={isSel ? '#ff9100' : col} strokeWidth={isSel ? 2.8 : 2}
                />
                <rect x={cx - 60} y={cy - 30} width={120} height={6} rx={3} fill={col} />
                <text x={cx} y={cy - 4} textAnchor="middle" fill="#181818" fontSize="10" fontWeight="700" fontFamily="monospace">{pos.label}</text>
                <text x={cx} y={cy + 14} textAnchor="middle" fill={col} fontSize="11" fontWeight="600" fontFamily="monospace">
                  {st ? `${glyph} ${st.health_label} (${(st.confidence * 100).toFixed(0)}%)` : 'NO DATA'}
                </text>
              </g>
            );
          })}
          <text x={270} y={160} textAnchor="middle" fill="#737067" fontSize="9.5" fontFamily="monospace">
            HYDRAULIC TEST RIG · CLICK COMPONENT TO INSPECT
          </text>
        </svg>
        <div style={{ marginTop: 12, paddingTop: 12, borderTop: '1px solid #dedede', fontSize: 12 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 6 }}>
            <strong className="mono">{selectedComp}</strong>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              <span className={`pill ${selState?.state_origin === 'measured' ? 'ok' : 'sim'}`}>{selState?.state_origin ?? 'uninitialized'}</span>
              <span className="pill sim">model-derived</span>
            </div>
          </div>
          {selState ? (
            <div style={{ marginTop: 8 }}>
              <div className="conf-bar-row">
                <span className="mono" style={{ fontSize: 11, color: '#5b5a56' }}>CONF</span>
                <div className="conf-bar-track"><div className="conf-bar-fill" style={{ width: `${Math.min(100, selState.confidence * 100)}%`, background: statusColor(selState.health_label) }} /></div>
                <span className="mono" style={{ fontSize: 11 }}>{(selState.confidence * 100).toFixed(1)}%</span>
              </div>
              <p className="kpi-sub mono" style={{ margin: '6px 0 0' }}>
                label={selState.health_label} · entropy={selState.uncertainty_entropy.toFixed(4)} · sensors=[{relEdges.map((e) => e.source).join(', ')}]
              </p>
            </div>
          ) : (
            <p className="kpi-sub" style={{ margin: '6px 0 0' }}>Run <strong>Replay Real Cycle</strong> in Asset Diagnostics to populate measured twin state.</p>
          )}
        </div>
      </div>

      <div className="paper-card">
        <h3><span>Counterfactual Scenario Lab (Backend)</span><span className="pill sim">simulated · never mutates measured</span></h3>
        <div className="controls-row"><label className="mono" style={{ fontSize: 11, minWidth: 125 }}>Load ({loadFactor.toFixed(2)}x)</label><input aria-label="Load multiplier" type="range" min="0.5" max="2.0" step="0.05" value={loadFactor} onChange={(e) => setLoadFactor(Number(e.target.value))} style={{ flex: 1 }} /></div>
        <div className="controls-row"><label className="mono" style={{ fontSize: 11, minWidth: 125 }}>Temp Δ ({tempDelta}°C)</label><input aria-label="Temperature shift" type="range" min="-10" max="40" step="1" value={tempDelta} onChange={(e) => setTempDelta(Number(e.target.value))} style={{ flex: 1 }} /></div>
        <div className="controls-row"><label className="mono" style={{ fontSize: 11, minWidth: 125 }}>Dropout ({(dropout * 100).toFixed(0)}%)</label><input aria-label="Sensor dropout ratio" type="range" min="0" max="1" step="0.05" value={dropout} onChange={(e) => setDropout(Number(e.target.value))} style={{ flex: 1 }} /></div>
        <div className="controls-row"><label className="mono" style={{ fontSize: 11, minWidth: 125 }}>Bias ({biasSigma.toFixed(1)}σ)</label><input aria-label="Sensor bias shift" type="range" min="-4" max="4" step="0.5" value={biasSigma} onChange={(e) => setBiasSigma(Number(e.target.value))} style={{ flex: 1 }} /></div>
        <div className="controls-row">
          <label className="mono" style={{ fontSize: 11, display: 'inline-flex', gap: 6, alignItems: 'center' }}>
            <input type="checkbox" checked={netDown} onChange={(e) => setNetDown(e.target.checked)} />
            Network Interruption
          </label>
          <button type="button" className="ca-btn accent sm" onClick={() => void runCounterfactual()}>Run Backend Simulation</button>
        </div>
        {simErr && <p role="alert" style={{ color: '#dc2626', fontSize: 12 }}>{simErr}</p>}
        {simResult && (
          <div style={{ marginTop: 10, paddingTop: 10, borderTop: '1px solid #dedede' }}>
            <div className="conf-bar-row" style={{ marginBottom: 6 }}>
              <span className="mono" style={{ fontSize: 11, minWidth: 66 }}>BASE</span>
              <div className="conf-bar-track"><div className="conf-bar-fill" style={{ width: `${Math.min(100, simResult.baseline.projected_stress_index * 100)}%`, background: '#5b5a56' }} /></div>
              <span className="mono" style={{ fontSize: 11 }}>{simResult.baseline.projected_stress_index.toFixed(3)}</span>
            </div>
            <div className="conf-bar-row" style={{ marginBottom: 10 }}>
              <span className="mono" style={{ fontSize: 11, minWidth: 66 }}>SCENARIO</span>
              <div className="conf-bar-track"><div className="conf-bar-fill" style={{ width: `${Math.min(100, simResult.scenario.projected_stress_index * 100)}%`, background: simResult.scenario.simulated_advisory === 'UNKNOWN' ? '#dc2626' : '#ff9100' }} /></div>
              <span className="mono" style={{ fontSize: 11 }}>{simResult.scenario.projected_stress_index.toFixed(3)}</span>
            </div>
            <table>
              <thead><tr><th>Metric</th><th>Baseline</th><th>Scenario</th></tr></thead>
              <tbody>
                <tr><td className="mono">stress_index</td><td className="mono">{simResult.baseline.projected_stress_index.toFixed(4)}</td><td className="mono">{simResult.scenario.projected_stress_index.toFixed(4)} ({simResult.scenario.delta_stress >= 0 ? '+' : ''}{simResult.scenario.delta_stress.toFixed(4)})</td></tr>
                <tr><td className="mono">valid_fraction</td><td className="mono">{simResult.baseline.effective_valid_fraction.toFixed(2)}</td><td className="mono">{simResult.scenario.effective_valid_fraction.toFixed(2)}</td></tr>
                <tr><td className="mono">advisory</td><td className="mono">{simResult.baseline.simulated_advisory}</td><td className="mono"><span className={`pill ${simResult.scenario.simulated_advisory === 'UNKNOWN' ? 'bad' : 'sim'}`}>{simResult.scenario.simulated_advisory}</span></td></tr>
              </tbody>
            </table>
          </div>
        )}
        {simResult && <p className="kpi-sub" style={{ marginBottom: 0 }}>{simResult.disclaimer}</p>}
      </div>
    </div>
  );
}
