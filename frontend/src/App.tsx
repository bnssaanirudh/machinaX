import { useMemo, useState } from 'react';
import {
  Activity, AlertTriangle, Boxes, Cpu, Download, LayoutDashboard,
  SearchCode, ShieldCheck, Sliders, TrendingDown, Users,
} from 'lucide-react';
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, ComposedChart, Line, LineChart,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import { AlertItem, AssetItem, OFFLINE_CMAPSS, OFFLINE_VERIFIED_MODELS, tryFetchJSON } from './api/client';

type Tab = 'fleet' | 'asset' | 'sensors' | 'investigate' | 'alerts' | 'rul' | 'models' | 'admin';

const INITIAL_ASSETS: AssetItem[] = [
  { tenant_id: 'demo_org', asset_id: 'hyd_rig_01', asset_type: 'hydraulic_test_rig', display_name: 'Hydraulic Rig 01 (UCI 447)', location: 'Lab Bay A', status: 'WATCH' },
  { tenant_id: 'demo_org', asset_id: 'bearing_de_01', asset_type: 'bearing_rig', display_name: 'CWRU Bearing Rig (12 kHz)', location: 'Vibration Lab', status: 'NORMAL' },
  { tenant_id: 'demo_org', asset_id: 'turbofan_sim_01', asset_type: 'turbofan_engine', display_name: 'C-MAPSS FD001 (Simulated)', location: 'Virtual Bench', status: 'DEGRADED' },
  { tenant_id: 'demo_org', asset_id: 'rig_edge_04', asset_type: 'hydraulic_test_rig', display_name: 'Offline Edge Node 04 (Sim)', location: 'Remote Bay', status: 'UNKNOWN' },
];

const INITIAL_ALERTS: AlertItem[] = [
  { alert_id: 'alt_9a12', asset_id: 'hyd_rig_01', severity: 'WATCH', state: 'OPEN', reason_code: 'CALIBRATED_CONF_DROP', message: 'Cycle-end valve confidence near threshold (0.58 vs 0.60 gate).', assignee: null, review_note: '', advisory_only: true, created_at: 1766230000 },
  { alert_id: 'alt_7b04', asset_id: 'rig_edge_04', severity: 'UNKNOWN', state: 'OPEN', reason_code: 'ALL_SENSORS_MISSING', message: 'Mandatory abstention: zero valid channels in cycle buffer.', assignee: 'ops_shift_b', review_note: 'Inspect harness', advisory_only: true, created_at: 1766229100 },
  { alert_id: 'alt_5c88', asset_id: 'turbofan_sim_01', severity: 'DEGRADED', state: 'ACKNOWLEDGED', reason_code: 'CAUSAL_HAZARD_HORIZON', message: 'Simulated longitudinal engine hazard crossed 0.60 (not hydraulic).', assignee: 'rel_eng_1', review_note: 'Verified mirror FD001 trajectory', advisory_only: true, created_at: 1766225000 },
];

function buildSeries(points: number) {
  return Array.from({ length: points }, (_, i) => ({
    t: `t-${points - i}`,
    PS1: +(158 + Math.sin(i * 0.35) * 6 + (i > 18 ? 4 : 0)).toFixed(2),
    TS1: +(43.5 + i * 0.14 + Math.cos(i * 0.25) * 1.1).toFixed(2),
    VS1: +(0.58 + (i > 14 ? (i - 14) * 0.08 : 0.02 * Math.sin(i))).toFixed(3),
    quality: i === 12 || i === 13 ? 0.35 : 0.99,
  }));
}

function buildRulSeries() {
  return Array.from({ length: 24 }, (_, i) => {
    const cyc = (i + 1) * 8;
    const trueRul = Math.max(0, 192 - cyc);
    const pred = Math.max(0, Math.min(130, trueRul * 0.96 + Math.sin(i) * 5));
    const halfW = (1 + pred / 40) * 18;
    return { cycle: cyc, pred: +pred.toFixed(1), low: +Math.max(0, pred - halfW).toFixed(1), high: +(pred + halfW).toFixed(1), trueRul };
  });
}

function downloadFile(name: string, content: string, type: string) {
  const blob = new Blob([content], { type });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}

export default function App() {
  const [tab, setTab] = useState<Tab>('fleet');
  const [assets] = useState<AssetItem[]>(INITIAL_ASSETS);
  const [selectedAsset, setSelectedAsset] = useState<string>('hyd_rig_01');
  const [alerts, setAlerts] = useState<AlertItem[]>(INITIAL_ALERTS);
  const [alertFilter, setAlertFilter] = useState<string>('ALL');
  const [rangePts, setRangePts] = useState<number>(28);
  const [twinLoad, setTwinLoad] = useState<number>(1.1);
  const [twinDrop, setTwinDrop] = useState<number>(0.15);
  const [activeModel, setActiveModel] = useState<string>('cnn1d_uci447@1.1.0');
  const [orgFilter, setOrgFilter] = useState<string>('demo_org');
  const [jwtToken, setJwtToken] = useState<string | null>(null);
  const [loginOpen, setLoginOpen] = useState<boolean>(false);
  const [loginUser, setLoginUser] = useState<string>('demo_admin');
  const [loginPass, setLoginPass] = useState<string>('');
  const [authStatus, setAuthStatus] = useState<string>('Offline Verified Artifacts + Sim Demo');

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    const res = await tryFetchJSON<{ access_token: string; user: { tenant_id: string; username: string } }>('/v2/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tenant_id: orgFilter, username: loginUser, password: loginPass }),
    });
    if (res?.access_token) {
      setJwtToken(res.access_token);
      setAuthStatus(`Authenticated: ${res.user.username} (${res.user.tenant_id})`);
      setLoginOpen(false);
      setLoginPass('');
      const liveAlerts = await tryFetchJSON<{ alerts: AlertItem[] }>('/v2/alerts', {
        headers: { Authorization: `Bearer ${res.access_token}` },
      });
      if (liveAlerts?.alerts?.length) setAlerts(liveAlerts.alerts);
    } else {
      setAuthStatus('Backend /v2 unreachable or invalid credentials — staying in offline demo mode');
    }
  };

  const sensorData = useMemo(() => buildSeries(rangePts), [rangePts]);
  const rulData = useMemo(() => buildRulSeries(), []);
  const filteredAlerts = useMemo(
    () => (alertFilter === 'ALL' ? alerts : alerts.filter((a) => a.state === alertFilter)),
    [alerts, alertFilter]
  );
  const twinRisk = Math.min(1, Math.max(0, 0.35 * (twinLoad - 0.8) + 0.6 * twinDrop));
  const twinAdvisory = twinDrop >= 0.5 ? 'UNKNOWN' : twinRisk > 0.45 ? 'WATCH' : 'NOMINAL_SIMULATED';

  const nav: Array<{ id: Tab; label: string; icon: typeof LayoutDashboard }> = [
    { id: 'fleet', label: 'Fleet Overview', icon: LayoutDashboard },
    { id: 'asset', label: 'Asset Detail', icon: Cpu },
    { id: 'sensors', label: 'Sensor Explorer', icon: Activity },
    { id: 'investigate', label: 'Fault Investigation', icon: SearchCode },
    { id: 'alerts', label: 'Alert Center', icon: AlertTriangle },
    { id: 'rul', label: 'RUL & Early Warning', icon: TrendingDown },
    { id: 'models', label: 'Model Registry', icon: Boxes },
    { id: 'admin', label: 'Enterprise Admin', icon: Users },
  ];

  const updateAlertState = (id: string, state: string) => {
    setAlerts((prev) => prev.map((a) => (a.alert_id === id ? { ...a, state, assignee: a.assignee ?? 'operator_local' } : a)));
  };

  return (
    <div className="layout">
      <aside className="sidebar" aria-label="Primary navigation">
        <div className="brand">
          <ShieldCheck size={24} color="#22d3ee" aria-hidden="true" />
          <div>
            <h1>MachinaSense-X</h1>
            <span>v0.2.0 · Read-Only Advisory</span>
          </div>
        </div>
        {nav.map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              type="button"
              className={`nav-btn ${tab === item.id ? 'active' : ''}`}
              aria-current={tab === item.id ? 'page' : undefined}
              onClick={() => setTab(item.id)}
            >
              <Icon size={16} aria-hidden="true" />
              {item.label}
            </button>
          );
        })}
        <div style={{ marginTop: 'auto', paddingTop: 14, borderTop: '1px solid var(--border)', fontSize: 11, color: 'var(--muted)' }}>
          <div><strong>Actuation:</strong> Disabled</div>
          <div><strong>Tenant:</strong> <span className="mono">{orgFilter}</span></div>
          <div><strong>Mode:</strong> {authStatus}</div>
          <button
            type="button"
            className="btn"
            style={{ width: '100%', marginTop: 8 }}
            onClick={() => { if (jwtToken) { setJwtToken(null); setAuthStatus('Offline Verified Artifacts + Sim Demo'); } else { setLoginOpen(true); } }}
          >
            {jwtToken ? 'Sign Out (/v2)' : 'Connect /v2 API'}
          </button>
        </div>
      </aside>

      <main className="main">
        <div className="topbar">
          <div className="safety-banner" role="status">
            <AlertTriangle size={15} aria-hidden="true" />
            Operator advisory only (<code>actuation_enabled=false</code>). Cycle-end hydraulic diagnosis is NOT early warning. Simulated fleet telemetry is explicitly badged.
          </div>
          <span className={`badge ${jwtToken ? 'ok' : 'sim'}`}>{jwtToken ? 'Live /v2 JWT Session' : 'API v0.2.0 · Offline Artifacts'}</span>
        </div>

        {loginOpen && (
          <form className="card" onSubmit={handleLogin} style={{ marginBottom: 16 }}>
            <h3 style={{ marginTop: 0 }}>Connect to Multi-Tenant <code>/v2/auth/login</code></h3>
            <div className="controls-row">
              <input aria-label="Username" placeholder="username" value={loginUser} onChange={(e) => setLoginUser(e.target.value)} required />
              <input aria-label="Password" type="password" placeholder="password" value={loginPass} onChange={(e) => setLoginPass(e.target.value)} required />
              <button type="submit" className="btn primary">Sign In</button>
              <button type="button" className="btn" onClick={() => setLoginOpen(false)}>Cancel</button>
            </div>
            <p className="kpi-sub" style={{ margin: 0 }}>Zero hardcoded passwords. Uses env-configured <code>MACHINASENSE_DEMO_PASSWORD</code> on the server.</p>
          </form>
        )}

        {tab === 'fleet' && (
          <>
            <div className="grid-4">
              <div className="card"><div className="kpi-sub">Connected Assets</div><div className="kpi-val">{assets.length}</div><div className="kpi-sub">Multi-tenant scoped</div></div>
              <div className="card"><div className="kpi-sub">Open Advisory Alerts</div><div className="kpi-val">{alerts.filter((a) => a.state === 'OPEN').length}</div><div className="kpi-sub">Human review required</div></div>
              <div className="card"><div className="kpi-sub">Active Model Bundle</div><div className="kpi-val" style={{ fontSize: 17 }}>{activeModel}</div><div className="kpi-sub">temp_scale_v1_1_reg</div></div>
              <div className="card"><div className="kpi-sub">UCI 447 Top Baseline</div><div className="kpi-val">0.8737</div><div className="kpi-sub">Logistic Regression macro-F1</div></div>
            </div>
            <div className="card">
              <h2>Fleet Health Status</h2>
              <table>
                <thead><tr><th>Asset</th><th>Type</th><th>Location</th><th>Status</th><th>Action</th></tr></thead>
                <tbody>
                  {assets.map((a) => (
                    <tr key={a.asset_id}>
                      <td className="mono">{a.asset_id}<br /><span style={{ color: 'var(--muted)', fontSize: 11 }}>{a.display_name}</span></td>
                      <td>{a.asset_type}</td>
                      <td>{a.location}</td>
                      <td><span className={`badge ${a.status === 'NORMAL' ? 'ok' : a.status === 'WATCH' ? 'warn' : 'bad'}`}>{a.status}</span></td>
                      <td><button type="button" className="btn" onClick={() => { setSelectedAsset(a.asset_id); setTab('asset'); }}>Inspect</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}

        {tab === 'asset' && (
          <div className="grid-2">
            <div className="card">
              <h2>Asset Detail — <span className="mono">{selectedAsset}</span></h2>
              <div className="controls-row">
                <label htmlFor="asset-select">Asset:</label>
                <select id="asset-select" value={selectedAsset} onChange={(e) => setSelectedAsset(e.target.value)}>
                  {assets.map((a) => <option key={a.asset_id} value={a.asset_id}>{a.display_name}</option>)}
                </select>
                <span className="badge ok">Model: {activeModel}</span>
              </div>
              <table>
                <thead><tr><th>Component</th><th>State</th><th>Confidence</th><th>Origin</th></tr></thead>
                <tbody>
                  <tr><td>cooler_condition</td><td><span className="badge ok">100 (Optimal)</span></td><td className="mono">0.94</td><td><span className="badge ok">measured</span></td></tr>
                  <tr><td>valve_condition</td><td><span className="badge warn">100 (Near gate)</span></td><td className="mono">0.72</td><td><span className="badge ok">measured</span></td></tr>
                  <tr><td>pump_leakage</td><td><span className="badge ok">0 (None)</span></td><td className="mono">0.88</td><td><span className="badge ok">measured</span></td></tr>
                  <tr><td>hydraulic_accumulator</td><td><span className="badge ok">90 bar</span></td><td className="mono">0.81</td><td><span className="badge ok">measured</span></td></tr>
                </tbody>
              </table>
            </div>
            <div className="card">
              <h3><Sliders size={14} style={{ verticalAlign: 'middle' }} /> Digital-Twin What-If (Simulated) <span className="badge sim">simulated</span></h3>
              <div className="controls-row">
                <label htmlFor="twin-load">Load factor ({twinLoad.toFixed(2)}x):</label>
                <input id="twin-load" type="range" min="0.5" max="2.0" step="0.05" value={twinLoad} onChange={(e) => setTwinLoad(parseFloat(e.target.value))} />
              </div>
              <div className="controls-row">
                <label htmlFor="twin-drop">Sensor dropout ({(twinDrop * 100).toFixed(0)}%):</label>
                <input id="twin-drop" type="range" min="0" max="1" step="0.05" value={twinDrop} onChange={(e) => setTwinDrop(parseFloat(e.target.value))} />
              </div>
              <p className="kpi-sub">Projected Stress Index: <strong className="mono">{twinRisk.toFixed(3)}</strong> — Simulated Advisory: <span className={`badge ${twinAdvisory === 'UNKNOWN' ? 'bad' : twinAdvisory === 'WATCH' ? 'warn' : 'sim'}`}>{twinAdvisory}</span></p>
              <p className="kpi-sub">Strictly simulated state — never mixed with measured sensor diagnostics.</p>
            </div>
          </div>
        )}

        {tab === 'sensors' && (
          <div className="card">
            <div className="controls-row" style={{ justifyContent: 'space-between' }}>
              <h2 style={{ margin: 0 }}>Synchronized Sensor Explorer <span className="badge sim">demo replay</span></h2>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                <label htmlFor="rng-pts">Window:</label>
                <select id="rng-pts" value={rangePts} onChange={(e) => setRangePts(Number(e.target.value))}>
                  <option value={16}>16 cycles</option>
                  <option value={28}>28 cycles</option>
                  <option value={48}>48 cycles</option>
                </select>
                <button type="button" className="btn" onClick={() => downloadFile('telemetry.json', JSON.stringify(sensorData, null, 2), 'application/json')}><Download size={12} /> JSON</button>
                <button type="button" className="btn" onClick={() => {
                  const csv = ['t,PS1,TS1,VS1,quality', ...sensorData.map((r) => `${r.t},${r.PS1},${r.TS1},${r.VS1},${r.quality}`)].join('\n');
                  downloadFile('telemetry.csv', csv, 'text/csv');
                }}><Download size={12} /> CSV</button>
              </div>
            </div>
            <div className="grid-2">
              <div style={{ height: 240 }}>
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={sensorData}><CartesianGrid stroke="#253447" strokeDasharray="3 3" /><XAxis dataKey="t" stroke="#8b9bb0" /><YAxis stroke="#8b9bb0" /><Tooltip /><Line type="monotone" dataKey="PS1" stroke="#22d3ee" dot={false} /><Line type="monotone" dataKey="TS1" stroke="#f59e0b" dot={false} /></LineChart>
                </ResponsiveContainer>
              </div>
              <div style={{ height: 240 }}>
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={sensorData}><CartesianGrid stroke="#253447" strokeDasharray="3 3" /><XAxis dataKey="t" stroke="#8b9bb0" /><YAxis domain={[0, 1.05]} stroke="#8b9bb0" /><Tooltip /><Area type="monotone" dataKey="quality" stroke="#10b981" fill="rgba(16,185,129,0.18)" /></AreaChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>
        )}

        {tab === 'investigate' && (
          <div className="grid-2">
            <div className="card">
              <h2>Fault Investigation — Sealed Evidence</h2>
              <p className="kpi-sub">Sample: <span className="mono">uci_hydraulic_447_c0000</span> · Digest: <span className="mono">e896753f4edff07d...</span></p>
              <div style={{ height: 220 }}>
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={[
                    { sensor: 'PS1', weight: 0.24 }, { sensor: 'TS1', weight: 0.19 }, { sensor: 'EPS1', weight: 0.16 },
                    { sensor: 'FS1', weight: 0.14 }, { sensor: 'CE', weight: 0.11 }, { sensor: 'VS1', weight: 0.08 },
                  ]}>
                    <CartesianGrid stroke="#253447" strokeDasharray="3 3" /><XAxis dataKey="sensor" stroke="#8b9bb0" /><YAxis stroke="#8b9bb0" /><Tooltip /><Bar dataKey="weight" fill="#22d3ee" />
                  </BarChart>
                </ResponsiveContainer>
              </div>
              <p className="kpi-sub">Non-causal occlusion sensitivity — NOT a causal root-cause claim.</p>
            </div>
            <div className="card">
              <h3>Quality Flags & Reason Codes</h3>
              <table>
                <thead><tr><th>Field</th><th>Value</th></tr></thead>
                <tbody>
                  <tr><td>acquisition_type</td><td><span className="badge ok">real_lab_rig</span></td></tr>
                  <tr><td>joint_min_confidence</td><td className="mono">0.7238</td></tr>
                  <tr><td>mean_valid_fraction</td><td className="mono">1.000</td></tr>
                  <tr><td>calibration_version</td><td className="mono">temp_scale_v1_1_reg</td></tr>
                  <tr><td>abstain</td><td><span className="badge ok">false</span></td></tr>
                  <tr><td>not_early_warning</td><td className="mono">true</td></tr>
                </tbody>
              </table>
            </div>
          </div>
        )}

        {tab === 'alerts' && (
          <div className="card">
            <div className="controls-row" style={{ justifyContent: 'space-between' }}>
              <h2 style={{ margin: 0 }}>Advisory Alert Management Center</h2>
              <select aria-label="Filter alerts by state" value={alertFilter} onChange={(e) => setAlertFilter(e.target.value)}>
                <option value="ALL">All States</option>
                <option value="OPEN">OPEN</option>
                <option value="ACKNOWLEDGED">ACKNOWLEDGED</option>
                <option value="RESOLVED">RESOLVED</option>
              </select>
            </div>
            <table>
              <thead><tr><th>Alert</th><th>Asset</th><th>Severity</th><th>State</th><th>Reason</th><th>Actions</th></tr></thead>
              <tbody>
                {filteredAlerts.map((a) => (
                  <tr key={a.alert_id}>
                    <td className="mono">{a.alert_id}</td>
                    <td className="mono">{a.asset_id}</td>
                    <td><span className={`badge ${a.severity === 'UNKNOWN' ? 'bad' : 'warn'}`}>{a.severity}</span></td>
                    <td>{a.state}</td>
                    <td><span className="mono">{a.reason_code}</span><br /><span className="kpi-sub">{a.message}</span></td>
                    <td style={{ display: 'flex', gap: 6 }}>
                      <button type="button" className="btn" onClick={() => updateAlertState(a.alert_id, 'ACKNOWLEDGED')}>Ack</button>
                      <button type="button" className="btn" onClick={() => updateAlertState(a.alert_id, 'RESOLVED')}>Resolve</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {tab === 'rul' && (
          <div className="grid-2">
            <div className="card">
              <h2>C-MAPSS Longitudinal RUL Trajectory <span className="badge sim">simulated NASA</span></h2>
              <div style={{ height: 240 }}>
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={rulData}><CartesianGrid stroke="#253447" strokeDasharray="3 3" /><XAxis dataKey="cycle" stroke="#8b9bb0" /><YAxis stroke="#8b9bb0" /><Tooltip /><Area type="monotone" dataKey="high" stroke="transparent" fill="rgba(34,211,238,0.16)" /><Area type="monotone" dataKey="low" stroke="transparent" fill="#121a24" /><Line type="monotone" dataKey="pred" stroke="#22d3ee" strokeWidth={2} dot={false} /><Line type="monotone" dataKey="trueRul" stroke="#f59e0b" strokeDasharray="4 4" strokeWidth={2} dot={false} /></ComposedChart>
                </ResponsiveContainer>
              </div>
              <p className="kpi-sub">Official NASA CMAPSSData.zip verified (13/13 exact SHA-256 byte match). Simulated trajectories — NOT field validation.</p>
            </div>
            <div className="card">
              <h3>Scaled Conformal Intervals (FD001–FD004)</h3>
              <table>
                <thead><tr><th>Subset</th><th>Engines</th><th>HGBR RMSE</th><th>Cov</th><th>Width (Scaled / Base)</th></tr></thead>
                <tbody>
                  {OFFLINE_CMAPSS.map((c) => (
                    <tr key={c.subset}><td className="mono">{c.subset}</td><td>{c.engines}</td><td className="mono">{c.hgbr_rmse.toFixed(2)}</td><td className="mono">{c.scaled_cov.toFixed(3)}</td><td className="mono">{c.scaled_width.toFixed(1)} / {c.unscaled_width.toFixed(1)}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {tab === 'models' && (
          <div className="card">
            <h2>Model Registry & Verified Benchmarks (UCI Hydraulic 447, 3 seeds)</h2>
            <table>
              <thead><tr><th>Model</th><th>Family</th><th>Macro-F1</th><th>Exact Acc</th><th>Status</th><th>Action</th></tr></thead>
              <tbody>
                {OFFLINE_VERIFIED_MODELS.map((m) => (
                  <tr key={m.name}>
                    <td className="mono">{m.name}</td>
                    <td>{m.family}</td>
                    <td className="mono">{m.macro_f1.toFixed(4)} ± {m.std.toFixed(4)}</td>
                    <td className="mono">{m.exact_acc.toFixed(4)}</td>
                    <td>{m.name === activeModel ? <span className="badge ok">ACTIVE</span> : <span className="badge">VERIFIED</span>}</td>
                    <td><button type="button" className="btn" onClick={() => setActiveModel(m.name)}>Preview</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="kpi-sub" style={{ marginTop: 8 }}>Production promotion requires human approval via <code>/v2/governance/models/transition</code> (<code>automated=true</code> is rejected with HTTP 403).</p>
          </div>
        )}

        {tab === 'admin' && (
          <div className="grid-2">
            <div className="card">
              <h2>Enterprise Multi-Tenant Administration</h2>
              <div className="controls-row">
                <label htmlFor="org-sel">Active Tenant:</label>
                <select id="org-sel" value={orgFilter} onChange={(e) => setOrgFilter(e.target.value)}>
                  <option value="demo_org">demo_org (Demo Lab)</option>
                  <option value="plant_west">plant_west (Isolated Tenant)</option>
                </select>
              </div>
              <table>
                <thead><tr><th>Role</th><th>Capabilities</th><th>Cross-Tenant</th></tr></thead>
                <tbody>
                  <tr><td className="mono">viewer</td><td>Read assets, alerts, telemetry, models</td><td><span className="badge bad">DENIED</span></td></tr>
                  <tr><td className="mono">operator</td><td>+ Ack/resolve alerts, ingest telemetry, run sim</td><td><span className="badge bad">DENIED</span></td></tr>
                  <tr><td className="mono">reliability_engineer</td><td>+ CMMS human-reviewed export, governance</td><td><span className="badge bad">DENIED</span></td></tr>
                  <tr><td className="mono">org_admin</td><td>+ Users & read-only devices in own tenant</td><td><span className="badge bad">DENIED</span></td></tr>
                  <tr><td className="mono">admin</td><td>Global tenant administration</td><td><span className="badge warn">SCOPED</span></td></tr>
                </tbody>
              </table>
            </div>
            <div className="card">
              <h3>Registered Read-Only Devices</h3>
              <table>
                <thead><tr><th>Device ID</th><th>Protocol</th><th>Write Access</th><th>Tenant</th></tr></thead>
                <tbody>
                  <tr><td className="mono">gw_hyd_01</td><td>MQTT (TLS/Auth)</td><td><span className="badge ok">READ-ONLY</span></td><td className="mono">{orgFilter}</td></tr>
                  <tr><td className="mono">gw_opc_02</td><td>OPC-UA (allowlist)</td><td><span className="badge ok">READ-ONLY</span></td><td className="mono">{orgFilter}</td></tr>
                </tbody>
              </table>
            </div>
          </div>
        )}

        <footer className="footer-note">
          MachinaSense-X v0.2.0 — Private research & local industrial intelligence platform. Streamlit diagnostic console preserved at <code>app/dashboard.py</code>.
        </footer>
      </main>
    </div>
  );
}
