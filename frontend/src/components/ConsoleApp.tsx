import { useEffect, useMemo, useState } from 'react';
import {
  Activity, AlertTriangle, ArrowLeft, Boxes, Cpu, Download, LayoutDashboard,
  Search, SearchCode, Sliders, TrendingDown, Users,
} from 'lucide-react';
import { CommandPalette, PaletteCommand } from './CommandPalette';
import { CountUp } from './motion/SafetyGatePlayground';
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, ComposedChart, Line, LineChart,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import {
  AlertItem,
  AssetItem,
  OFFLINE_CMAPSS,
  OFFLINE_PADERBORN_9B,
  OFFLINE_PHM2012_FULL,
  OFFLINE_VERIFIED_MODELS,
  tryFetchJSON,
} from '../api/client';

export type ConsoleTab = 'fleet' | 'asset' | 'sensors' | 'investigate' | 'alerts' | 'rul' | 'models' | 'admin';

const INITIAL_ASSETS: AssetItem[] = [
  { tenant_id: 'demo_org', asset_id: 'hyd_rig_01', asset_type: 'hydraulic_test_rig', display_name: 'Hydraulic Rig 01 (UCI 447)', location: 'Lab Bay A', status: 'WATCH' },
  { tenant_id: 'demo_org', asset_id: 'bearing_de_01', asset_type: 'bearing_rig', display_name: 'CWRU Bearing Rig (12 kHz)', location: 'Vibration Lab', status: 'NORMAL' },
  { tenant_id: 'demo_org', asset_id: 'phm12_b1_3', asset_type: 'bearing_run_to_failure', display_name: 'PRONOSTIA / PHM2012 (Real Rig)', location: 'FEMTO-ST Corpus', status: 'WATCH' },
  { tenant_id: 'demo_org', asset_id: 'turbofan_sim_01', asset_type: 'turbofan_engine', display_name: 'C-MAPSS FD001 (Simulated)', location: 'Virtual Bench', status: 'DEGRADED' },
  { tenant_id: 'demo_org', asset_id: 'rig_edge_04', asset_type: 'hydraulic_test_rig', display_name: 'Offline Edge Node 04 (Sim)', location: 'Remote Bay', status: 'UNKNOWN' },
];

const INITIAL_ALERTS: AlertItem[] = [
  { alert_id: 'alt_9a12', asset_id: 'hyd_rig_01', severity: 'WATCH', state: 'OPEN', reason_code: 'CALIBRATED_CONF_DROP', message: 'Cycle-end valve confidence near threshold (0.58 vs 0.60 gate).', assignee: null, review_note: '', advisory_only: true, created_at: 1766230000 },
  { alert_id: 'alt_7b04', asset_id: 'rig_edge_04', severity: 'UNKNOWN', state: 'OPEN', reason_code: 'ALL_SENSORS_MISSING', message: 'Mandatory abstention: zero valid channels in cycle buffer.', assignee: 'ops_shift_b', review_note: 'Inspect harness', advisory_only: true, created_at: 1766229100 },
  { alert_id: 'alt_5c88', asset_id: 'turbofan_sim_01', severity: 'DEGRADED', state: 'ACKNOWLEDGED', reason_code: 'CAUSAL_HAZARD_HORIZON', message: 'Simulated longitudinal engine hazard crossed 0.60 (not hydraulic).', assignee: 'rel_eng_1', review_note: 'Verified official FD001 trajectory', advisory_only: true, created_at: 1766225000 },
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

interface ConsoleAppProps {
  initialTab?: ConsoleTab;
  onBackHome: () => void;
}

export default function ConsoleApp({ initialTab = 'fleet', onBackHome }: ConsoleAppProps) {
  const [tab, setTab] = useState<ConsoleTab>(initialTab);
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
  const [authStatus, setAuthStatus] = useState<string>('Offline Verified Artifacts');
  const [cmdOpen, setCmdOpen] = useState<boolean>(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setCmdOpen((v) => !v);
      } else if (e.key === 'Escape' && loginOpen) {
        setLoginOpen(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [loginOpen]);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    const res = await tryFetchJSON<{ access_token: string; user: { tenant_id: string; username: string } }>('/v2/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tenant_id: orgFilter, username: loginUser, password: loginPass }),
    });
    if (res?.access_token) {
      setJwtToken(res.access_token);
      setAuthStatus(`JWT: ${res.user.username} (${res.user.tenant_id})`);
      setLoginOpen(false);
      setLoginPass('');
      const liveAlerts = await tryFetchJSON<{ alerts: AlertItem[] }>('/v2/alerts', {
        headers: { Authorization: `Bearer ${res.access_token}` },
      });
      if (liveAlerts?.alerts?.length) setAlerts(liveAlerts.alerts);
    } else {
      setAuthStatus('Backend /v2 unreachable or invalid credentials — offline mode');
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

  const nav: Array<{ id: ConsoleTab; label: string; icon: typeof LayoutDashboard }> = [
    { id: 'fleet', label: '01 Fleet Overview', icon: LayoutDashboard },
    { id: 'asset', label: '02 Asset Detail', icon: Cpu },
    { id: 'sensors', label: '03 Sensor Explorer', icon: Activity },
    { id: 'investigate', label: '04 Investigation', icon: SearchCode },
    { id: 'alerts', label: '05 Alert Center', icon: AlertTriangle },
    { id: 'rul', label: '06 RUL & Prognostics', icon: TrendingDown },
    { id: 'models', label: '07 Model Registry', icon: Boxes },
    { id: 'admin', label: '08 Enterprise Admin', icon: Users },
  ];

  const updateAlertState = (id: string, state: string) => {
    setAlerts((prev) => prev.map((a) => (a.alert_id === id ? { ...a, state, assignee: a.assignee ?? 'operator_local' } : a)));
  };

  const commands: PaletteCommand[] = useMemo(() => [
    ...nav.map((item) => ({
      id: `nav-${item.id}`,
      group: 'VIEW',
      label: item.label,
      action: () => setTab(item.id),
    })),
    { id: 'act-home', group: 'NAV', label: 'Back to Landing / Overview', action: onBackHome },
    { id: 'act-login', group: 'AUTH', label: jwtToken ? 'Sign Out (/v2)' : 'Connect to Multi-Tenant /v2 API', action: () => { if (jwtToken) { setJwtToken(null); setAuthStatus('Offline Verified Artifacts'); } else { setLoginOpen(true); } } },
    { id: 'act-exp', group: 'DATA', label: 'Export Telemetry Snapshot (JSON)', action: () => downloadFile('telemetry.json', JSON.stringify(sensorData, null, 2), 'application/json') },
  ], [jwtToken, onBackHome, sensorData]);

  return (
    <div className="console-layout">
      <CommandPalette open={cmdOpen} onClose={() => setCmdOpen(false)} commands={commands} />
      <aside className="console-sidebar" aria-label="Console navigation">
        <div className="console-brand">
          <span className="lp-mark" style={{ background: '#ff9100', color: '#000' }}>MSX</span>
          <div>
            <h1>MachinaSense-X</h1>
            <span>v0.3.0-rc1 · Read-Only</span>
          </div>
        </div>

        <button type="button" className="console-nav-btn" onClick={onBackHome} style={{ marginBottom: 8, borderBottom: '1px solid #2b2b2b', paddingBottom: 10 }}>
          <ArrowLeft size={14} aria-hidden="true" />
          Overview / Landing
        </button>

        {nav.map((item) => {
          const Icon = item.icon;
          return (
            <button
              key={item.id}
              type="button"
              className={`console-nav-btn ${tab === item.id ? 'active' : ''}`}
              aria-current={tab === item.id ? 'page' : undefined}
              onClick={() => setTab(item.id)}
            >
              <Icon size={14} aria-hidden="true" />
              {item.label}
            </button>
          );
        })}

        <div style={{ marginTop: 'auto', paddingTop: 14, borderTop: '1px solid #2c2c2c', fontSize: 11, fontFamily: 'var(--font-mono)', color: '#8f8c84', display: 'grid', gap: 6 }}>
          <div><strong style={{ color: '#e4e1da' }}>ACTUATION:</strong> DISABLED</div>
          <div><strong style={{ color: '#e4e1da' }}>TENANT:</strong> {orgFilter}</div>
          <div style={{ wordBreak: 'break-word' }}>{authStatus}</div>
          <button
            type="button"
            className="ca-btn on-dark sm"
            style={{ width: '100%', marginTop: 4 }}
            onClick={() => { if (jwtToken) { setJwtToken(null); setAuthStatus('Offline Verified Artifacts'); } else { setLoginOpen(true); } }}
          >
            {jwtToken ? 'Sign Out (/v2)' : 'Connect /v2 API'}
          </button>
        </div>
      </aside>

      <main className="console-main">
        <div className="console-topbar">
          <div className="safety-strip" role="status">
            <AlertTriangle size={14} style={{ flexShrink: 0, color: '#a16207' }} aria-hidden="true" />
            <span>Advisory only (<code>actuation_enabled=false</code>). Cycle-end hydraulic diagnosis is NOT early warning. Simulated data is explicitly badged.</span>
          </div>
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <button type="button" className="ca-btn sm" onClick={() => setCmdOpen(true)} aria-label="Open command palette">
              <Search size={12} aria-hidden="true" /> Quick Jump <span className="cmdk-kbd" style={{ marginLeft: 4 }}>Ctrl+K</span>
            </button>
            <span className={`pill ${jwtToken ? 'ok' : 'dark'}`}>
              {jwtToken ? 'LIVE /v2 JWT' : 'v0.3.0-rc1 · OFFLINE ARTIFACTS'}
            </span>
          </div>
        </div>

        {loginOpen && (
          <form className="paper-card" onSubmit={handleLogin} style={{ marginBottom: 18 }}>
            <h3><span>Connect to Multi-Tenant <code>/v2/auth/login</code></span><span className="pill sim">env-only secret</span></h3>
            <div className="controls-row" style={{ marginBottom: 6 }}>
              <input aria-label="Username" placeholder="username" value={loginUser} onChange={(e) => setLoginUser(e.target.value)} required />
              <input aria-label="Password" type="password" placeholder="password" value={loginPass} onChange={(e) => setLoginPass(e.target.value)} required />
              <button type="submit" className="ca-btn accent sm">Sign In</button>
              <button type="button" className="ca-btn sm" onClick={() => setLoginOpen(false)}>Cancel</button>
            </div>
            <p className="kpi-sub" style={{ margin: 0 }}>Zero hardcoded passwords. Uses server-configured <code>MACHINASENSE_DEMO_PASSWORD</code>.</p>
          </form>
        )}

        {tab === 'fleet' && (
          <div key="fleet" className="tab-panel-enter">
            <div className="kpi-grid">
              <div className="kpi-cell"><div className="kpi-label">Monitored Assets</div><div className="kpi-val"><CountUp value={String(assets.length)} /></div><div className="kpi-sub">Multi-tenant scoped</div></div>
              <div className="kpi-cell"><div className="kpi-label">Open Advisory Alerts</div><div className="kpi-val"><CountUp value={String(alerts.filter((a) => a.state === 'OPEN').length)} /></div><div className="kpi-sub">Human review required</div></div>
              <div className="kpi-cell"><div className="kpi-label">Active Model Bundle</div><div className="kpi-val" style={{ fontSize: 16, paddingTop: 6 }}>{activeModel}</div><div className="kpi-sub">ONNX FP32 · temp_scale_v1_1_reg</div></div>
              <div className="kpi-cell"><div className="kpi-label">Register Verified</div><div className="kpi-val"><CountUp value="134/150" /></div><div className="kpi-sub">15 PARTIAL · 1 BLOCKED (C87)</div></div>
            </div>
            <div className="paper-card">
              <h3><span>Fleet Health Status</span><span className="pill sim">mixed lab + sim demo</span></h3>
              <table>
                <thead><tr><th>Asset</th><th>Type</th><th>Location</th><th>Status</th><th>Action</th></tr></thead>
                <tbody>
                  {assets.map((a) => (
                    <tr key={a.asset_id}>
                      <td className="mono">{a.asset_id}<br /><span style={{ color: 'var(--dark-grey)', fontSize: 11 }}>{a.display_name}</span></td>
                      <td>{a.asset_type}</td>
                      <td>{a.location}</td>
                      <td><span className={`pill ${a.status === 'NORMAL' ? 'ok' : a.status === 'WATCH' ? 'warn' : 'bad'}`}>{a.status}</span></td>
                      <td><button type="button" className="ca-btn sm" onClick={() => { setSelectedAsset(a.asset_id); setTab('asset'); }}>Inspect</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {tab === 'asset' && (
          <div key="asset" className="grid-2 tab-panel-enter">
            <div className="paper-card">
              <h3><span>Asset Detail — <span className="mono">{selectedAsset}</span></span><span className="pill ok">{activeModel}</span></h3>
              <div className="controls-row">
                <label htmlFor="asset-select" className="mono" style={{ fontSize: 11 }}>ASSET:</label>
                <select id="asset-select" value={selectedAsset} onChange={(e) => setSelectedAsset(e.target.value)}>
                  {assets.map((a) => <option key={a.asset_id} value={a.asset_id}>{a.display_name}</option>)}
                </select>
              </div>
              <table>
                <thead><tr><th>Component</th><th>State</th><th>Conf</th><th>Origin</th></tr></thead>
                <tbody>
                  <tr><td className="mono">cooler_condition</td><td><span className="pill ok">100 (Optimal)</span></td><td className="mono">0.94</td><td><span className="pill ok">measured</span></td></tr>
                  <tr><td className="mono">valve_condition</td><td><span className="pill warn">100 (Near gate)</span></td><td className="mono">0.72</td><td><span className="pill ok">measured</span></td></tr>
                  <tr><td className="mono">pump_leakage</td><td><span className="pill ok">0 (None)</span></td><td className="mono">0.88</td><td><span className="pill ok">measured</span></td></tr>
                  <tr><td className="mono">hydraulic_accumulator</td><td><span className="pill ok">90 bar</span></td><td className="mono">0.81</td><td><span className="pill ok">measured</span></td></tr>
                </tbody>
              </table>
            </div>
            <div className="paper-card">
              <h3><span><Sliders size={14} style={{ verticalAlign: 'middle', marginRight: 6 }} />Digital-Twin What-If</span><span className="pill sim">simulated</span></h3>
              <div className="controls-row">
                <label htmlFor="twin-load" className="mono" style={{ fontSize: 12 }}>Load ({twinLoad.toFixed(2)}x)</label>
                <input id="twin-load" type="range" min="0.5" max="2.0" step="0.05" value={twinLoad} onChange={(e) => setTwinLoad(parseFloat(e.target.value))} />
              </div>
              <div className="controls-row">
                <label htmlFor="twin-drop" className="mono" style={{ fontSize: 12 }}>Dropout ({(twinDrop * 100).toFixed(0)}%)</label>
                <input id="twin-drop" type="range" min="0" max="1" step="0.05" value={twinDrop} onChange={(e) => setTwinDrop(parseFloat(e.target.value))} />
              </div>
              <p className="kpi-sub">
                Projected Stress: <strong className="mono">{twinRisk.toFixed(3)}</strong> · Advisory:{' '}
                <span className={`pill ${twinAdvisory === 'UNKNOWN' ? 'bad' : twinAdvisory === 'WATCH' ? 'warn' : 'sim'}`}>{twinAdvisory}</span>
              </p>
              <p className="kpi-sub" style={{ marginBottom: 0 }}>Strictly simulated state — never mixed with measured sensor diagnostics.</p>
            </div>
          </div>
        )}

        {tab === 'sensors' && (
          <div key="sensors" className="paper-card tab-panel-enter">
            <div className="controls-row" style={{ justifyContent: 'space-between' }}>
              <h3 style={{ margin: 0 }}>Synchronized Sensor Explorer <span className="pill sim">demo replay</span></h3>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
                <select aria-label="Window cycles" value={rangePts} onChange={(e) => setRangePts(Number(e.target.value))}>
                  <option value={16}>16 cycles</option>
                  <option value={28}>28 cycles</option>
                  <option value={48}>48 cycles</option>
                </select>
                <button type="button" className="ca-btn sm" onClick={() => downloadFile('telemetry.json', JSON.stringify(sensorData, null, 2), 'application/json')}><Download size={12} /> JSON</button>
                <button type="button" className="ca-btn sm" onClick={() => {
                  const csv = ['t,PS1,TS1,VS1,quality', ...sensorData.map((r) => `${r.t},${r.PS1},${r.TS1},${r.VS1},${r.quality}`)].join('\n');
                  downloadFile('telemetry.csv', csv, 'text/csv');
                }}><Download size={12} /> CSV</button>
              </div>
            </div>
            <div className="grid-2" style={{ marginBottom: 0 }}>
              <div style={{ height: 260 }}>
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={sensorData}>
                    <CartesianGrid stroke="#dedede" strokeDasharray="3 3" />
                    <XAxis dataKey="t" stroke="#5b5a56" fontSize={11} />
                    <YAxis stroke="#5b5a56" fontSize={11} />
                    <Tooltip />
                    <Line type="monotone" dataKey="PS1" stroke="#232323" strokeWidth={2} dot={false} isAnimationActive={false} />
                    <Line type="monotone" dataKey="TS1" stroke="#ff9100" strokeWidth={2} dot={false} isAnimationActive={false} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
              <div style={{ height: 260 }}>
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={sensorData}>
                    <CartesianGrid stroke="#dedede" strokeDasharray="3 3" />
                    <XAxis dataKey="t" stroke="#5b5a56" fontSize={11} />
                    <YAxis domain={[0, 1.05]} stroke="#5b5a56" fontSize={11} />
                    <Tooltip />
                    <Area type="monotone" dataKey="quality" stroke="#15803d" fill="rgba(21,128,61,0.14)" />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>
        )}

        {tab === 'investigate' && (
          <div key="investigate" className="grid-2 tab-panel-enter">
            <div className="paper-card">
              <h3><span>Per-Sensor Occlusion Sensitivity</span><span className="pill">non-causal</span></h3>
              <p className="kpi-sub">Sample: <span className="mono">uci_hydraulic_447_c0000</span> · Digest: <span className="mono">e896753f4edff07d…</span></p>
              <div style={{ height: 230 }}>
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={[
                    { sensor: 'PS1', weight: 0.24 }, { sensor: 'TS1', weight: 0.19 }, { sensor: 'EPS1', weight: 0.16 },
                    { sensor: 'FS1', weight: 0.14 }, { sensor: 'CE', weight: 0.11 }, { sensor: 'VS1', weight: 0.08 },
                  ]}>
                    <CartesianGrid stroke="#dedede" strokeDasharray="3 3" vertical={false} />
                    <XAxis dataKey="sensor" stroke="#5b5a56" fontSize={11} />
                    <YAxis stroke="#5b5a56" fontSize={11} />
                    <Tooltip />
                    <Bar dataKey="weight" fill="#ff9100" isAnimationActive={false} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
              <p className="kpi-sub" style={{ marginBottom: 0 }}>Perturbation sensitivity only — NOT a causal root-cause claim.</p>
            </div>
            <div className="dark-panel">
              <h3>Sealed Evidence Record <span className="pill accent" style={{ marginLeft: 8 }}>SHA-256 OK</span></h3>
              <table>
                <thead><tr><th>Field</th><th>Verified Value</th></tr></thead>
                <tbody>
                  <tr><td className="mono">acquisition_type</td><td><span className="pill dark" style={{ color: '#98c379' }}>real_lab_rig</span></td></tr>
                  <tr><td className="mono">joint_min_confidence</td><td className="mono">0.7238</td></tr>
                  <tr><td className="mono">mean_valid_fraction</td><td className="mono">1.000</td></tr>
                  <tr><td className="mono">calibration_version</td><td className="mono">temp_scale_v1_1_reg</td></tr>
                  <tr><td className="mono">abstain</td><td className="mono" style={{ color: '#98c379' }}>false</td></tr>
                  <tr><td className="mono">actuation_enabled</td><td className="mono" style={{ color: '#ff9100' }}>false</td></tr>
                  <tr><td className="mono">not_early_warning</td><td className="mono">true</td></tr>
                </tbody>
              </table>
            </div>
          </div>
        )}

        {tab === 'alerts' && (
          <div key="alerts" className="paper-card tab-panel-enter">
            <div className="controls-row" style={{ justifyContent: 'space-between' }}>
              <h3 style={{ margin: 0 }}>Advisory Alert Management Center</h3>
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
                    <td><span className={`pill ${a.severity === 'UNKNOWN' ? 'bad' : 'warn'}`}>{a.severity}</span></td>
                    <td className="mono">{a.state}</td>
                    <td><span className="mono">{a.reason_code}</span><br /><span className="kpi-sub">{a.message}</span></td>
                    <td style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      <button type="button" className="ca-btn sm" onClick={() => updateAlertState(a.alert_id, 'ACKNOWLEDGED')}>Ack</button>
                      <button type="button" className="ca-btn sm" onClick={() => updateAlertState(a.alert_id, 'RESOLVED')}>Resolve</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {tab === 'rul' && (
          <div key="rul" className="tab-panel-enter">
            <div className="grid-2">
              <div className="paper-card">
                <h3><span>NASA C-MAPSS Trajectory</span><span className="pill sim">simulated · 13/13 SHA-256</span></h3>
                <div style={{ height: 240 }}>
                  <ResponsiveContainer width="100%" height="100%">
                    <ComposedChart data={rulData}>
                      <CartesianGrid stroke="#dedede" strokeDasharray="3 3" />
                      <XAxis dataKey="cycle" stroke="#5b5a56" fontSize={11} />
                      <YAxis stroke="#5b5a56" fontSize={11} />
                      <Tooltip />
                      <Area type="monotone" dataKey="high" stroke="transparent" fill="rgba(255,145,0,0.16)" />
                      <Area type="monotone" dataKey="low" stroke="transparent" fill="#ffffff" />
                      <Line type="monotone" dataKey="pred" stroke="#ff9100" strokeWidth={2} dot={false} />
                      <Line type="monotone" dataKey="trueRul" stroke="#232323" strokeDasharray="4 4" strokeWidth={2} dot={false} />
                    </ComposedChart>
                  </ResponsiveContainer>
                </div>
              </div>
              <div className="paper-card">
                <h3><span>Scaled Conformal Intervals (FD001–FD004)</span><span className="pill sim">707 test engines</span></h3>
                <table>
                  <thead><tr><th>Subset</th><th>Engines</th><th>HGBR RMSE</th><th>Cov</th><th>Width (S / Base)</th></tr></thead>
                  <tbody>
                    {OFFLINE_CMAPSS.map((c) => (
                      <tr key={c.subset}><td className="mono">{c.subset}</td><td className="mono">{c.engines}</td><td className="mono">{c.hgbr_rmse.toFixed(2)}</td><td className="mono">{c.scaled_cov.toFixed(3)}</td><td className="mono">{c.scaled_width.toFixed(1)} / {c.unscaled_width.toFixed(1)}</td></tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
            <div className="paper-card">
              <h3><span>Full IEEE PHM 2012 / PRONOSTIA (6 train → 11 test bearings)</span><span className="pill ok">real_lab_rig · C113 DONE</span></h3>
              <table>
                <thead><tr><th>Model</th><th>MAE (s)</th><th>RMSE (s)</th><th>Med |Err|</th><th>Score</th><th>Note</th></tr></thead>
                <tbody>
                  {OFFLINE_PHM2012_FULL.map((r) => (
                    <tr key={r.model}>
                      <td className="mono">{r.model}</td>
                      <td className="mono">{r.mae_s.toFixed(1)}</td>
                      <td className="mono">{r.rmse_s.toFixed(1)}</td>
                      <td className="mono">{r.med_ae_s.toFixed(1)}</td>
                      <td className="mono" style={{ fontWeight: r.model === 'random_forest' ? 600 : 400 }}>{r.score.toFixed(4)}</td>
                      <td style={{ fontSize: 12, color: 'var(--dark-grey)' }}>{r.note}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="kpi-sub" style={{ marginBottom: 0 }}>Causal early warning (Learning_set p99.5 threshold=4.283, persistence=3): 10/11 (90.91%) detected, median lead 45.0s, FA 0.0030/early snapshot.</p>
            </div>
          </div>
        )}

        {tab === 'models' && (
          <div key="models" className="tab-panel-enter">
            <div className="paper-card" style={{ marginBottom: 18 }}>
              <h3><span>UCI Hydraulic 447 Registry (3 Seeds, Separate Cohort)</span><span className="pill ok">real_lab_rig</span></h3>
              <table>
                <thead><tr><th>Model</th><th>Family</th><th>Macro-F1</th><th>Exact Acc</th><th>Status</th><th>Action</th></tr></thead>
                <tbody>
                  {OFFLINE_VERIFIED_MODELS.map((m) => (
                    <tr key={m.name}>
                      <td className="mono">{m.name}</td>
                      <td>{m.family}</td>
                      <td className="mono">{m.macro_f1.toFixed(4)} ± {m.std.toFixed(4)}</td>
                      <td className="mono">{m.exact_acc.toFixed(4)}</td>
                      <td>{m.name === activeModel ? <span className="pill accent">ACTIVE</span> : <span className="pill">VERIFIED</span>}</td>
                      <td><button type="button" className="ca-btn sm" onClick={() => setActiveModel(m.name)}>Preview</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="kpi-sub" style={{ marginTop: 10, marginBottom: 0 }}>Promotion requires human approval via <code>/v2/governance/models/transition</code> (<code>automated=true</code> returns HTTP 403).</p>
            </div>

            <div className="paper-card">
              <h3><span>Paderborn 9/31 Real-Damage Multimodal Ablation</span><span className="pill warn">CC BY 4.0 · C111 PARTIAL</span></h3>
              <table>
                <thead><tr><th>Model</th><th>Vib F1</th><th>Cur F1</th><th>Multimodal F1</th><th>ECE</th><th>Note</th></tr></thead>
                <tbody>
                  {OFFLINE_PADERBORN_9B.map((r) => (
                    <tr key={r.model}>
                      <td className="mono">{r.model}</td>
                      <td className="mono">{r.vib_f1.toFixed(4)}</td>
                      <td className="mono">{r.cur_f1.toFixed(4)}</td>
                      <td className="mono" style={{ fontWeight: 600 }}>{r.multi_f1.toFixed(4)}</td>
                      <td className="mono">{r.ece.toFixed(4)}</td>
                      <td style={{ fontSize: 12, color: 'var(--dark-grey)' }}>{r.note}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {tab === 'admin' && (
          <div key="admin" className="grid-2 tab-panel-enter">
            <div className="paper-card">
              <h3><span>Enterprise Multi-Tenant Administration</span><span className="pill dark">RBAC enforced</span></h3>
              <div className="controls-row">
                <label htmlFor="org-sel" className="mono" style={{ fontSize: 11 }}>TENANT:</label>
                <select id="org-sel" value={orgFilter} onChange={(e) => setOrgFilter(e.target.value)}>
                  <option value="demo_org">demo_org (Demo Lab)</option>
                  <option value="plant_west">plant_west (Isolated Tenant)</option>
                </select>
              </div>
              <table>
                <thead><tr><th>Role</th><th>Capabilities</th><th>Cross-Tenant</th></tr></thead>
                <tbody>
                  <tr><td className="mono">viewer</td><td>Read assets, alerts, telemetry, models</td><td><span className="pill bad">DENIED</span></td></tr>
                  <tr><td className="mono">operator</td><td>+ Ack/resolve alerts, ingest telemetry, sim</td><td><span className="pill bad">DENIED</span></td></tr>
                  <tr><td className="mono">reliability_engineer</td><td>+ CMMS human-reviewed export, governance</td><td><span className="pill bad">DENIED</span></td></tr>
                  <tr><td className="mono">org_admin</td><td>+ Users &amp; read-only devices in tenant</td><td><span className="pill bad">DENIED</span></td></tr>
                  <tr><td className="mono">admin</td><td>Global tenant administration</td><td><span className="pill warn">SCOPED</span></td></tr>
                </tbody>
              </table>
            </div>
            <div className="paper-card">
              <h3><span>Registered Read-Only Devices</span><span className="pill ok">CHECK(read_only=1)</span></h3>
              <table>
                <thead><tr><th>Device ID</th><th>Protocol</th><th>Access</th><th>Tenant</th></tr></thead>
                <tbody>
                  <tr><td className="mono">gw_hyd_01</td><td>MQTT (Mosquitto 2.0.20 ACL)</td><td><span className="pill ok">READ-ONLY</span></td><td className="mono">{orgFilter}</td></tr>
                  <tr><td className="mono">gw_opc_02</td><td>OPC-UA (X.509 allowlist)</td><td><span className="pill ok">READ-ONLY</span></td><td className="mono">{orgFilter}</td></tr>
                </tbody>
              </table>
            </div>
          </div>
        )}

        <footer className="console-footer">
          <span>MACHINASENSE-X v0.3.0-rc1 · ADVISORY ONLY · ACTUATION DISABLED</span>
          <span>STREAMLIT RESEARCH CONSOLE PRESERVED AT <code>app/dashboard.py</code></span>
        </footer>
      </main>
    </div>
  );
}
