import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity, AlertTriangle, ArrowLeft, Boxes, Cpu, Download, FileCheck2, FlaskConical,
  LayoutDashboard, Network, Pause, Play, RefreshCw, Search, SearchCode, TrendingDown, Users,
} from 'lucide-react';
import { CommandPalette, PaletteCommand } from './CommandPalette';
import { CountUp } from './motion/SafetyGatePlayground';
import { CommandCenterView } from './CommandCenterView';
import { IncidentsView } from './IncidentsView';
import { TopologyTwinView } from './TopologyTwinView';
import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, ComposedChart, Line, LineChart,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import {
  AlertHistoryEntry,
  AlertItem,
  AttributionPayload,
  AuthUser,
  DiagnosticEnvelope,
  DriftReport,
  FleetAssetItem,
  ModelMeta,
  OFFLINE_CMAPSS,
  OFFLINE_PADERBORN_9B,
  OFFLINE_PHM2012_FULL,
  OFFLINE_VERIFIED_MODELS,
  OperatingMode,
  OperatorFeedbackItem,
  PrognosticsPayload,
  ReliabilityExperimentEnvelope,
  TelemetryPoint,
  apiRequest,
} from '../api/client';

export type ConsoleTab = 'command' | 'fleet' | 'asset' | 'sensors' | 'investigate' | 'alerts' | 'rul' | 'models' | 'admin' | 'reliability' | 'twin' | 'incidents';

const SESSION_KEY_TOKEN = 'msx_v04_jwt';
const SESSION_KEY_USER = 'msx_v04_user';
const SESSION_KEY_EXP = 'msx_v04_exp';
const OPERATOR_ROLES = new Set(['operator', 'reliability_engineer', 'org_admin', 'admin']);

// Explicit opt-in offline example artifacts (NEVER substituted silently after a live backend error!)
const OFFLINE_EXAMPLE_ASSETS: FleetAssetItem[] = [
  { tenant_id: 'offline_example', asset_id: 'hyd_rig_01', asset_type: 'hydraulic_test_rig', display_name: 'Hydraulic Rig 01 (UCI 447 Example)', location: 'Lab Bay A', status: 'WATCH', open_alerts: 1, latest_diagnostic: null, last_telemetry_time_s: null, freshness_s: null, acquisition_type: 'offline_example' },
  { tenant_id: 'offline_example', asset_id: 'turbofan_sim_01', asset_type: 'turbofan_engine', display_name: 'C-MAPSS FD001 (Simulated Ref)', location: 'Virtual Bench', status: 'DEGRADED', open_alerts: 0, latest_diagnostic: null, last_telemetry_time_s: null, freshness_s: null, acquisition_type: 'simulated_trajectory' },
];

const SENSOR_CHANNELS = ['PS1', 'TS1', 'VS1', 'FS1', 'EPS1', 'CE'];

function formatFreshness(sec: number | null | undefined): string {
  if (sec == null) return 'no data';
  const s = Math.max(0, Math.round(sec));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `STALE (${Math.round(s / 3600)}h)`;
  if (s < 86400 * 365) return `STALE (${Math.round(s / 86400)}d)`;
  return `STALE (${(s / (86400 * 365)).toFixed(1)}y)`;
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
  const [tab, setTabState] = useState<ConsoleTab>(initialTab);
  const setTab = useCallback((next: ConsoleTab) => {
    setTabState(next);
    sessionStorage.setItem('msx_active_tab', next);
    if (window.location.hash.startsWith('#console')) {
      window.history.replaceState(null, '', `#console/${next}`);
    }
  }, []);
  const [mode, setMode] = useState<OperatingMode>(() => (sessionStorage.getItem(SESSION_KEY_TOKEN) ? 'CONNECTED_LIVE' : 'OFFLINE_EXAMPLE'));
  const [jwtToken, setJwtToken] = useState<string | null>(() => sessionStorage.getItem(SESSION_KEY_TOKEN));
  const [authUser, setAuthUser] = useState<AuthUser | null>(() => {
    const raw = sessionStorage.getItem(SESSION_KEY_USER);
    return raw ? (JSON.parse(raw) as AuthUser) : null;
  });
  const [tokenExpMs, setTokenExpMs] = useState<number | null>(() => {
    const raw = sessionStorage.getItem(SESSION_KEY_EXP);
    return raw ? Number(raw) : null;
  });

  // Auth modal state
  const [loginOpen, setLoginOpen] = useState<boolean>(false);
  const [orgInput, setOrgInput] = useState<string>('demo_org');
  const [loginUser, setLoginUser] = useState<string>('demo_admin');
  const [loginPass, setLoginPass] = useState<string>('');
  const [authError, setAuthError] = useState<string | null>(null);
  const [authBusy, setAuthBusy] = useState<boolean>(false);
  const [cmdOpen, setCmdOpen] = useState<boolean>(false);

  // Live backend state (zero silent fallback to fixtures on failure!)
  const [loading, setLoading] = useState<boolean>(false);
  const [connError, setConnError] = useState<string | null>(null);
  const [assets, setAssets] = useState<FleetAssetItem[]>([]);
  const [selectedAsset, setSelectedAsset] = useState<string>('');
  const [fleetSearch, setFleetSearch] = useState<string>('');
  const [fleetStatusFilter, setFleetStatusFilter] = useState<string>('ALL');
  const [fleetSort, setFleetSort] = useState<'asset_id' | 'status' | 'open_alerts' | 'freshness'>('asset_id');

  const [telemetry, setTelemetry] = useState<TelemetryPoint[]>([]);
  const [enabledChannels, setEnabledChannels] = useState<string[]>(['PS1', 'TS1', 'VS1']);
  const [playing, setPlaying] = useState<boolean>(false);
  const [playIdx, setPlayIdx] = useState<number>(30);

  const [diagnostics, setDiagnostics] = useState<DiagnosticEnvelope[]>([]);
  const [selectedDiagId, setSelectedDiagId] = useState<string>('');
  const [attribution, setAttribution] = useState<AttributionPayload | null>(null);
  const [replayBusy, setReplayBusy] = useState<boolean>(false);
  const [replayMessage, setReplayMessage] = useState<string | null>(null);

  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [alertFilter, setAlertFilter] = useState<string>('ALL');
  const [alertError, setAlertError] = useState<string | null>(null);
  const [alertNote, setAlertNote] = useState<string>('');
  const [alertAssignee, setAlertAssignee] = useState<string>('');
  const [selectedAlertId, setSelectedAlertId] = useState<string>('');
  const [alertHistory, setAlertHistory] = useState<AlertHistoryEntry[]>([]);

  const [models, setModels] = useState<ModelMeta[]>([]);
  const [prognostics, setPrognostics] = useState<PrognosticsPayload | null>(null);
  const [showRetroGT, setShowRetroGT] = useState<boolean>(false);
  const [obsSummary, setObsSummary] = useState<{ db_healthy: boolean; models_loaded: number; diagnostics_recent: number; abstention_rate_recent: number; infer_latency_p50_ms: number | null; infer_latency_p95_ms: number | null; open_alerts: number; open_incidents: number; top_reason_codes: Record<string, number> } | null>(null);

  // Phase XVII Reliability Lab & Operator Feedback (C166, C168)
  const [feedbackList, setFeedbackList] = useState<OperatorFeedbackItem[]>([]);
  const [fbVerdict, setFbVerdict] = useState<'CONFIRMED' | 'FALSE_POSITIVE' | 'INCONCLUSIVE' | 'SENSOR_FAULT'>('CONFIRMED');
  const [fbNote, setFbNote] = useState<string>('');
  const [fbMessage, setFbMessage] = useState<string | null>(null);
  const [driftReport, setDriftReport] = useState<DriftReport | null>(null);
  const [relExperiments, setRelExperiments] = useState<ReliabilityExperimentEnvelope[]>([]);
  const [relBusy, setRelBusy] = useState<boolean>(false);
  const [relMessage, setRelMessage] = useState<string | null>(null);
  const [shadowResult, setShadowResult] = useState<{ status: string; max_abs_prob_delta: number; abstention_agreement: number; n_compared: number } | null>(null);
  const [digestCopied, setDigestCopied] = useState<boolean>(false);

  const isOperator = authUser ? OPERATOR_ROLES.has(authUser.role) : false;
  const canApprove = authUser ? new Set(['reliability_engineer', 'org_admin', 'admin']).has(authUser.role) : false;
  const authHeaders = useMemo(() => (jwtToken ? { Authorization: `Bearer ${jwtToken}` } : undefined), [jwtToken]);

  const clearSession = useCallback((reason?: string) => {
    sessionStorage.removeItem(SESSION_KEY_TOKEN);
    sessionStorage.removeItem(SESSION_KEY_USER);
    sessionStorage.removeItem(SESSION_KEY_EXP);
    setJwtToken(null);
    setAuthUser(null);
    setTokenExpMs(null);
    if (reason) setConnError(reason);
  }, []);

  // Periodic session-expiry watch (C159)
  useEffect(() => {
    if (!tokenExpMs) return;
    const id = window.setInterval(() => {
      if (Date.now() >= tokenExpMs) {
        clearSession('Session expired — please sign in again. Live views paused (no silent fallback).');
      }
    }, 5000);
    return () => window.clearInterval(id);
  }, [tokenExpMs, clearSession]);

  const fetchLiveAll = useCallback(async (tok: string) => {
    setLoading(true);
    setConnError(null);
    const hdr = { Authorization: `Bearer ${tok}` };
    const [fl, al, dg, md, pr, rx, ob] = await Promise.all([
      apiRequest<{ assets: FleetAssetItem[] }>('/v2/fleet/overview', { headers: hdr }),
      apiRequest<{ alerts: AlertItem[] }>('/v2/alerts', { headers: hdr }),
      apiRequest<{ diagnostics: DiagnosticEnvelope[] }>('/v2/diagnostics?limit=50', { headers: hdr }),
      apiRequest<{ models: ModelMeta[] }>('/v2/models', { headers: hdr }),
      apiRequest<PrognosticsPayload>('/v2/prognostics/trajectories', { headers: hdr }),
      apiRequest<{ experiments: ReliabilityExperimentEnvelope[] }>('/v2/reliability/experiments?limit=10', { headers: hdr }),
      apiRequest<{ db_healthy: boolean; models_loaded: number; diagnostics_recent: number; abstention_rate_recent: number; infer_latency_p50_ms: number | null; infer_latency_p95_ms: number | null; open_alerts: number; open_incidents: number; top_reason_codes: Record<string, number> }>('/v2/observability/summary', { headers: hdr }),
    ]);
    setLoading(false);
    if ([fl, al, dg, md].some((r) => r.status === 401)) {
      clearSession('Session expired or revoked (HTTP 401). Sign in again to reconnect.');
      return;
    }
    if (!fl.ok) {
      setConnError(`Failed to load /v2/fleet/overview: ${fl.error}`);
      return;
    }
    const assetList = fl.data?.assets ?? [];
    setAssets(assetList);
    setSelectedAsset((prev) => (prev && assetList.some((a) => a.asset_id === prev) ? prev : (assetList[0]?.asset_id ?? '')));
    if (al.ok) setAlerts(al.data?.alerts ?? []);
    if (dg.ok) {
      const ds = dg.data?.diagnostics ?? [];
      setDiagnostics(ds);
      setSelectedDiagId((prev) => (prev && ds.some((d) => d.diagnostic_id === prev) ? prev : (ds[0]?.diagnostic_id ?? '')));
    }
    if (md.ok) setModels(md.data?.models ?? []);
    if (pr.ok) setPrognostics(pr.data);
    if (rx.ok) setRelExperiments(rx.data?.experiments ?? []);
    if (ob.ok && ob.data) setObsSummary(ob.data);
  }, [clearSession]);

  // Auto-load live backend on refresh if JWT still in sessionStorage (C160 step 11!)
  useEffect(() => {
    if (jwtToken && mode !== 'OFFLINE_EXAMPLE') {
      void fetchLiveAll(jwtToken);
    }
  }, [jwtToken, mode, fetchLiveAll]);

  // Fetch telemetry when selected asset changes in connected mode (C154)
  useEffect(() => {
    if (!jwtToken || !selectedAsset || mode === 'OFFLINE_EXAMPLE') return;
    void (async () => {
      const res = await apiRequest<{ points: TelemetryPoint[] }>(`/v2/telemetry/${encodeURIComponent(selectedAsset)}?limit=240`, {
        headers: { Authorization: `Bearer ${jwtToken}` },
      });
      if (res.status === 401) {
        clearSession('Session expired while reading telemetry.');
        return;
      }
      if (res.ok && res.data) {
        const ordered = [...res.data.points].sort((a, b) => a.device_time_s - b.device_time_s);
        setTelemetry(ordered);
        setPlayIdx(ordered.length);
      } else {
        setConnError(`Telemetry fetch failed for ${selectedAsset}: ${res.error}`);
      }
    })();
  }, [jwtToken, selectedAsset, mode, clearSession]);

  // Fetch real occlusion attribution + feedback when selected diagnostic changes (C157, C166)
  useEffect(() => {
    if (!jwtToken || !selectedDiagId || mode === 'OFFLINE_EXAMPLE') return;
    void (async () => {
      const [attrRes, fbRes] = await Promise.all([
        apiRequest<{ attribution: AttributionPayload }>(`/v2/diagnostics/${encodeURIComponent(selectedDiagId)}/attribution`, {
          headers: { Authorization: `Bearer ${jwtToken}` },
        }),
        apiRequest<{ feedback: OperatorFeedbackItem[] }>(`/v2/diagnostics/${encodeURIComponent(selectedDiagId)}/feedback`, {
          headers: { Authorization: `Bearer ${jwtToken}` },
        }),
      ]);
      if (attrRes.ok && attrRes.data) setAttribution(attrRes.data.attribution);
      else setAttribution(null);
      if (fbRes.ok && fbRes.data) setFeedbackList(fbRes.data.feedback);
      else setFeedbackList([]);
    })();
  }, [jwtToken, selectedDiagId, mode]);

  // Fetch train-reference drift when selected asset changes (C164)
  useEffect(() => {
    if (!jwtToken || !selectedAsset || mode === 'OFFLINE_EXAMPLE') return;
    void (async () => {
      const dr = await apiRequest<DriftReport>(`/v2/reliability/drift/${encodeURIComponent(selectedAsset)}`, {
        headers: { Authorization: `Bearer ${jwtToken}` },
      });
      if (dr.ok && dr.data) setDriftReport(dr.data);
      else setDriftReport(null);
    })();
  }, [jwtToken, selectedAsset, mode]);

  // Fetch persistent alert history when selected alert changes (C158)
  useEffect(() => {
    if (!jwtToken || !selectedAlertId || mode === 'OFFLINE_EXAMPLE') return;
    void (async () => {
      const res = await apiRequest<{ history: AlertHistoryEntry[] }>(`/v2/alerts/${encodeURIComponent(selectedAlertId)}/history`, {
        headers: { Authorization: `Bearer ${jwtToken}` },
      });
      if (res.ok && res.data) setAlertHistory(res.data.history);
    })();
  }, [jwtToken, selectedAlertId, mode]);

  // Playback timer for recorded telemetry (C154)
  useEffect(() => {
    if (!playing) return;
    const id = window.setInterval(() => {
      setPlayIdx((prev) => {
        if (prev >= chartRows.length) {
          setPlaying(false);
          return prev;
        }
        return prev + 1;
      });
    }, 350);
    return () => window.clearInterval(id);
  });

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
    setAuthBusy(true);
    setAuthError(null);
    const res = await apiRequest<{ access_token: string; expires_in: number; user: AuthUser }>('/v2/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tenant_id: orgInput, username: loginUser, password: loginPass }),
    });
    setAuthBusy(false);
    if (res.ok && res.data?.access_token) {
      const expMs = Date.now() + (res.data.expires_in ?? 900) * 1000;
      sessionStorage.setItem(SESSION_KEY_TOKEN, res.data.access_token);
      sessionStorage.setItem(SESSION_KEY_USER, JSON.stringify(res.data.user));
      sessionStorage.setItem(SESSION_KEY_EXP, String(expMs));
      setJwtToken(res.data.access_token);
      setAuthUser(res.data.user);
      setTokenExpMs(expMs);
      setMode('CONNECTED_LIVE');
      setConnError(null);
      setLoginOpen(false);
      setLoginPass('');
    } else {
      // Explicit failure — NEVER silently substitute static demo data!
      setAuthError(res.error || 'Authentication failed or /v2 backend unreachable.');
    }
  };

  const handleLogout = async () => {
    if (jwtToken) {
      await apiRequest('/v2/auth/logout', { method: 'POST', headers: { Authorization: `Bearer ${jwtToken}` } });
    }
    clearSession();
    setAssets([]);
    setAlerts([]);
    setDiagnostics([]);
    setTelemetry([]);
    setAttribution(null);
    setMode('OFFLINE_EXAMPLE');
  };

  const runRecordedReplay = async (corruptMode: null | 'all_missing' | 'drop_6ch' | 'flatline') => {
    if (!jwtToken || !selectedAsset) return;
    setReplayBusy(true);
    setReplayMessage(null);
    const res = await apiRequest<{ status: string; asset_status: string; diagnostic: DiagnosticEnvelope; telemetry_points_persisted: number; alert_created: AlertItem | null }>(
      `/v2/assets/${encodeURIComponent(selectedAsset)}/replay-recorded`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${jwtToken}` },
        body: JSON.stringify({ cycle_index: 0, corrupt_mode: corruptMode, persist_telemetry: true }),
      }
    );
    setReplayBusy(false);
    if (!res.ok || !res.data) {
      setReplayMessage(`ERROR: ${res.error}`);
      return;
    }
    setMode(corruptMode ? 'SIMULATED_DEMO' : 'RECORDED_REPLAY');
    setReplayMessage(
      `Executed ${res.data.diagnostic.record.sample_id} → asset=${res.data.asset_status}, ` +
      `abstain=${String(res.data.diagnostic.record.abstain)}, ` +
      `persisted=${res.data.telemetry_points_persisted} pts` +
      (res.data.alert_created ? `, alert=${res.data.alert_created.alert_id}` : '')
    );
    await fetchLiveAll(jwtToken);
    setSelectedDiagId(res.data.diagnostic.diagnostic_id);
  };

  const updateAlertState = async (id: string, state: string) => {
    if (!jwtToken || !isOperator) return;
    const prev = alerts;
    setAlertError(null);
    // Optimistic update with explicit rollback on backend failure (C158)
    setAlerts((cur) => cur.map((a) => (a.alert_id === id ? { ...a, state, assignee: alertAssignee || a.assignee, review_note: alertNote || a.review_note } : a)));
    const res = await apiRequest<AlertItem>(`/v2/alerts/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${jwtToken}` },
      body: JSON.stringify({ state, assignee: alertAssignee || undefined, review_note: alertNote || undefined }),
    });
    if (!res.ok || !res.data) {
      setAlerts(prev);
      setAlertError(`Alert update failed (rolled back UI): ${res.error}`);
      return;
    }
    const updated = res.data;
    setAlerts((cur) => cur.map((a) => (a.alert_id === id ? updated : a)));
    setSelectedAlertId(id);
    setAlertNote('');
    const h = await apiRequest<{ history: AlertHistoryEntry[] }>(`/v2/alerts/${encodeURIComponent(id)}/history`, { headers: authHeaders });
    if (h.ok && h.data) setAlertHistory(h.data.history);
  };

  const submitFeedback = async () => {
    if (!jwtToken || !isOperator || !selectedDiagId) return;
    setFbMessage(null);
    const res = await apiRequest<OperatorFeedbackItem>(`/v2/diagnostics/${encodeURIComponent(selectedDiagId)}/feedback`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${jwtToken}` },
      body: JSON.stringify({ verdict: fbVerdict, note: fbNote }),
    });
    if (!res.ok) {
      setFbMessage(`ERROR: ${res.error}`);
      return;
    }
    setFbNote('');
    setFbMessage(`Recorded ${fbVerdict} (mutates_frozen_evidence=false).`);
    const fbRes = await apiRequest<{ feedback: OperatorFeedbackItem[] }>(`/v2/diagnostics/${encodeURIComponent(selectedDiagId)}/feedback`, { headers: authHeaders });
    if (fbRes.ok && fbRes.data) setFeedbackList(fbRes.data.feedback);
  };

  const runReliabilitySweep = async () => {
    if (!jwtToken || !isOperator) return;
    setRelBusy(true);
    setRelMessage(null);
    const res = await apiRequest<ReliabilityExperimentEnvelope>('/v2/reliability/experiments', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${jwtToken}` },
      body: JSON.stringify({ asset_id: selectedAsset || null, n_cycles: 8, seed: 42 }),
    });
    setRelBusy(false);
    if (!res.ok || !res.data) {
      setRelMessage(`ERROR: ${res.error}`);
      return;
    }
    setRelExperiments((cur) => [res.data as ReliabilityExperimentEnvelope, ...cur]);
    setRelMessage(`Completed run ${res.data.run_id} (${res.data.summary.runtime_ms.toFixed(1)} ms, digest=${res.data.record_digest.slice(0, 12)}…)`);
    const sh = await apiRequest<{ status: string; max_abs_prob_delta: number; abstention_agreement: number; n_compared: number }>('/v2/reliability/shadow-compare', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${jwtToken}` },
      body: JSON.stringify({ n_cycles: 4 }),
    });
    if (sh.ok && sh.data) setShadowResult(sh.data);
  };

  // Timestamp-aligned sensor rows (preserve null gaps — NEVER synthesize fake waveforms!)
  const chartRows = useMemo(() => {
    const byTs = new Map<number, Record<string, number | string | null>>();
    for (const p of telemetry) {
      const bucket = Math.round(p.device_time_s);
      const row = byTs.get(bucket) ?? { ts: bucket, label: new Date(bucket * 1000).toISOString().slice(11, 19), flags: p.quality_flags.join('|'), acq: p.acquisition_type };
      row[p.sensor_id] = p.value;
      byTs.set(bucket, row);
    }
    return [...byTs.values()].sort((a, b) => Number(a.ts) - Number(b.ts));
  }, [telemetry]);
  const visibleChartRows = chartRows.slice(0, Math.max(1, playIdx));

  const displayAssets = useMemo(() => {
    const base = mode === 'OFFLINE_EXAMPLE' ? OFFLINE_EXAMPLE_ASSETS : assets;
    const q = fleetSearch.trim().toLowerCase();
    return base
      .filter((a) => (fleetStatusFilter === 'ALL' ? true : a.status === fleetStatusFilter))
      .filter((a) => (!q ? true : `${a.asset_id} ${a.display_name} ${a.asset_type} ${a.location}`.toLowerCase().includes(q)))
      .sort((a, b) => {
        if (fleetSort === 'open_alerts') return (b.open_alerts ?? 0) - (a.open_alerts ?? 0);
        if (fleetSort === 'status') return a.status.localeCompare(b.status);
        if (fleetSort === 'freshness') return (a.freshness_s ?? 1e9) - (b.freshness_s ?? 1e9);
        return a.asset_id.localeCompare(b.asset_id);
      });
  }, [mode, assets, fleetSearch, fleetStatusFilter, fleetSort]);

  const activeAssetObj = displayAssets.find((a) => a.asset_id === selectedAsset) ?? displayAssets[0] ?? null;
  const assetDiags = diagnostics.filter((d) => !selectedAsset || d.asset_id === selectedAsset);
  const activeDiag = diagnostics.find((d) => d.diagnostic_id === selectedDiagId) ?? assetDiags[0] ?? null;
  const filteredAlerts = useMemo(
    () => (alertFilter === 'ALL' ? alerts : alerts.filter((a) => a.state === alertFilter)),
    [alerts, alertFilter]
  );

  const nav: Array<{ id: ConsoleTab; label: string; icon: typeof LayoutDashboard }> = [
    { id: 'command', label: '00 Command Center', icon: Activity },
    { id: 'fleet', label: '01 Fleet Overview', icon: LayoutDashboard },
    { id: 'asset', label: '02 Asset Diagnostics', icon: Cpu },
    { id: 'sensors', label: '03 Sensor Explorer', icon: Activity },
    { id: 'investigate', label: '04 Investigation', icon: SearchCode },
    { id: 'alerts', label: '05 Alert Center', icon: AlertTriangle },
    { id: 'rul', label: '06 RUL & Prognostics', icon: TrendingDown },
    { id: 'models', label: '07 Model Registry', icon: Boxes },
    { id: 'admin', label: '08 Enterprise Admin', icon: Users },
    { id: 'reliability', label: '09 Reliability Lab', icon: FlaskConical },
    { id: 'twin', label: '10 Topology & Twin', icon: Network },
    { id: 'incidents', label: '11 Incidents & CMMS', icon: FileCheck2 },
  ];

  const commands: PaletteCommand[] = useMemo(() => [
    ...nav.map((item) => ({ id: `nav-${item.id}`, group: 'VIEW', label: item.label, action: () => setTab(item.id) })),
    { id: 'act-home', group: 'NAV', label: 'Back to Landing / Overview', action: onBackHome },
    { id: 'act-auth', group: 'AUTH', label: jwtToken ? 'Sign Out & Revoke JWT (/v2)' : 'Connect to /v2 API', action: () => { if (jwtToken) void handleLogout(); else setLoginOpen(true); } },
  ], [jwtToken, onBackHome]);

  const fd001Traj = prognostics?.cmapss_simulated?.c156_corrected_early_warning?.subsets?.FD001?.sample_engine_trajectory ?? null;

  return (
    <div className="console-layout">
      <CommandPalette open={cmdOpen} onClose={() => setCmdOpen(false)} commands={commands} />
      <aside className="console-sidebar" aria-label="Console navigation">
        <div className="console-brand">
          <span className="lp-mark" style={{ background: '#ff9100', color: '#000' }}>MSX</span>
          <div>
            <h1>MachinaSense-X</h1>
            <span>v1.0.0-rc4 · Read-Only</span>
          </div>
        </div>

        <button type="button" className="console-nav-btn" onClick={onBackHome} style={{ marginBottom: 8, borderBottom: '1px solid #2b2b2b', paddingBottom: 10 }}>
          <ArrowLeft size={14} aria-hidden="true" />
          Overview / Landing
        </button>

        <select className="mobile-view-picker" aria-label="Console view" value={tab}
          onChange={event => setTab(event.target.value as ConsoleTab)}>
          {nav.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
        </select>
        {nav.map((item) => {
          const Icon = item.icon;
          return (
            <button key={item.id} type="button" className={`console-nav-btn ${tab === item.id ? 'active' : ''}`} aria-current={tab === item.id ? 'page' : undefined} onClick={() => setTab(item.id)}>
              <Icon size={14} aria-hidden="true" />
              {item.label}
            </button>
          );
        })}

        <div style={{ marginTop: 'auto', paddingTop: 14, borderTop: '1px solid #2c2c2c', fontSize: 11, fontFamily: 'var(--font-mono)', color: '#8f8c84', display: 'grid', gap: 6 }}>
          <div><strong style={{ color: '#e4e1da' }}>MODE:</strong> {mode}</div>
          <div><strong style={{ color: '#e4e1da' }}>ACTUATION:</strong> DISABLED</div>
          <div><strong style={{ color: '#e4e1da' }}>TENANT:</strong> {authUser?.tenant_id ?? 'disconnected'}</div>
          {authUser && <div><strong style={{ color: '#e4e1da' }}>ROLE:</strong> {authUser.role}</div>}
          <button type="button" className="ca-btn on-dark sm" style={{ width: '100%', marginTop: 4 }} onClick={() => { if (jwtToken) void handleLogout(); else setLoginOpen(true); }}>
            {jwtToken ? 'Sign Out & Revoke' : 'Connect /v2 API'}
          </button>
        </div>
      </aside>

      <main className="console-main">
        <div className="console-topbar">
          <div className="safety-strip" role="status">
            <AlertTriangle size={14} style={{ flexShrink: 0, color: '#a16207' }} aria-hidden="true" />
            <span>Advisory only (<code>actuation_enabled=false</code>). Cycle-end hydraulic diagnosis is NOT early warning. Mode: <strong>{mode}</strong>.</span>
          </div>
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            {jwtToken && (
              <button type="button" className="ca-btn sm" onClick={() => void fetchLiveAll(jwtToken)} aria-label="Refresh live backend">
                <RefreshCw size={12} aria-hidden="true" /> Refresh
              </button>
            )}
            <button type="button" className="ca-btn sm" onClick={() => setCmdOpen(true)} aria-label="Open command palette">
              <Search size={12} aria-hidden="true" /> Quick Jump <span className="cmdk-kbd" style={{ marginLeft: 4 }}>Ctrl+K</span>
            </button>
            <span className={`pill ${connError ? 'bad' : jwtToken ? 'ok' : mode === 'OFFLINE_EXAMPLE' ? 'sim' : 'bad'}`}>
              {connError ? 'CONNECTION ERROR' : jwtToken ? `LIVE /v2 (${authUser?.role})` : mode}
            </span>
          </div>
        </div>

        {connError && (
          <div className="paper-card" role="alert" style={{ marginBottom: 14, borderColor: '#dc2626' }}>
            <strong style={{ color: '#dc2626' }}>Connection failed. Displayed readings may be stale.</strong> {connError}
            {jwtToken && <button type="button" className="ca-btn sm" onClick={() => void fetchLiveAll(jwtToken)}>Retry connection</button>}
          </div>
        )}

        {loginOpen && (
          <form className="paper-card" onSubmit={handleLogin} style={{ marginBottom: 18 }}>
            <h3><span>Connect to Multi-Tenant <code>/v2/auth/login</code></span><span className="pill sim">JWT + server revocation</span></h3>
            <div className="controls-row" style={{ marginBottom: 6 }}>
              <input aria-label="Tenant ID" placeholder="tenant_id" value={orgInput} onChange={(e) => setOrgInput(e.target.value)} required />
              <input aria-label="Username" placeholder="username" value={loginUser} onChange={(e) => setLoginUser(e.target.value)} required />
              <input aria-label="Password" type="password" placeholder="password" value={loginPass} onChange={(e) => setLoginPass(e.target.value)} required />
              <button type="submit" className="ca-btn accent sm" disabled={authBusy}>{authBusy ? 'Signing In…' : 'Sign In'}</button>
              <button type="button" className="ca-btn sm" onClick={() => setLoginOpen(false)}>Cancel</button>
            </div>
            {authError && <p role="alert" style={{ color: '#dc2626', fontSize: 12, margin: '4px 0 0' }}>{authError}</p>}
            <p className="kpi-sub" style={{ margin: '4px 0 0' }}>Zero hardcoded passwords. Uses server-configured <code>MACHINASENSE_DEMO_PASSWORD</code>.</p>
          </form>
        )}

        {tab === 'command' && (
          <CommandCenterView
            jwtToken={jwtToken}
            assetId={selectedAsset || 'hyd_rig_01'}
            isOperator={isOperator}
            onOpenConnect={() => setLoginOpen(true)}
            onDataMutated={() => { if (jwtToken) void fetchLiveAll(jwtToken); }}
            onJumpTab={(t) => setTab(t)}
          />
        )}

        {tab === 'fleet' && (
          <div key="fleet" className="tab-panel-enter">
            <div className="kpi-grid">
              <div className="kpi-cell"><div className="kpi-label">Monitored Assets</div><div className="kpi-val"><CountUp value={String(displayAssets.length)} /></div><div className="kpi-sub">{mode}</div></div>
              <div className="kpi-cell"><div className="kpi-label">Open Advisory Alerts</div><div className="kpi-val"><CountUp value={String(alerts.filter((a) => a.state === 'OPEN').length)} /></div><div className="kpi-sub">Human review required</div></div>
              <div className="kpi-cell"><div className="kpi-label">Loaded Verified Models</div><div className="kpi-val" style={{ fontSize: 16, paddingTop: 6 }}>{models[0]?.model_id ?? (jwtToken ? 'None (503)' : 'Connect /v2')}</div><div className="kpi-sub">{models[0] ? `${models[0].acquisition_type} · ${models[0].calibration_version}` : 'Not connected'}</div></div>
              <div className="kpi-cell"><div className="kpi-label">Register Verified</div><div className="kpi-val"><CountUp value="211/228" /></div><div className="kpi-sub">Phase XXII v1.0-rc4 Release Freeze</div></div>
            </div>
            {obsSummary && (
              <div className="paper-card" style={{ marginBottom: 16 }}>
                <h3><span>Live Operational Telemetry (/v2/observability/summary)</span><span className={`pill ${obsSummary.db_healthy ? 'ok' : 'bad'}`}>{obsSummary.db_healthy ? '● DB HEALTHY' : '⊘ DB DOWN'}</span></h3>
                <div className="obs-mini-grid" aria-label="Live operational summary metrics">
                  <div className="obs-mini-cell"><span className="obs-mini-lbl">RECENT DIAGS</span><strong className="obs-mini-val">{obsSummary.diagnostics_recent}</strong></div>
                  <div className="obs-mini-cell"><span className="obs-mini-lbl">ABSTAIN RATE</span><strong className="obs-mini-val">{(obsSummary.abstention_rate_recent * 100).toFixed(1)}%</strong></div>
                  <div className="obs-mini-cell"><span className="obs-mini-lbl">INFER P50</span><strong className="obs-mini-val">{obsSummary.infer_latency_p50_ms != null ? `${obsSummary.infer_latency_p50_ms} ms` : '—'}</strong></div>
                  <div className="obs-mini-cell"><span className="obs-mini-lbl">INFER P95</span><strong className="obs-mini-val">{obsSummary.infer_latency_p95_ms != null ? `${obsSummary.infer_latency_p95_ms} ms` : '—'}</strong></div>
                  <div className="obs-mini-cell"><span className="obs-mini-lbl">OPEN ALERTS</span><strong className="obs-mini-val">{obsSummary.open_alerts}</strong></div>
                  <div className="obs-mini-cell"><span className="obs-mini-lbl">OPEN INCIDENTS</span><strong className="obs-mini-val">{obsSummary.open_incidents}</strong></div>
                </div>
                {displayAssets.length > 0 && (
                  <div className="dist-strip" aria-label="Current asset state and alert severity distribution">
                    <div className="dist-group">
                      <span className="dist-label">ASSET STATES</span>
                      {(['NORMAL', 'WATCH', 'DEGRADED', 'UNKNOWN'] as const).map((st) => {
                        const n = displayAssets.filter((a) => a.status === st).length;
                        return (
                          <span key={st} className={`pill ${n > 0 ? (st === 'NORMAL' ? 'ok' : st === 'UNKNOWN' ? 'bad' : 'warn') : 'sim'}`}>
                            {st}: {n}
                          </span>
                        );
                      })}
                    </div>
                    <div className="dist-group">
                      <span className="dist-label">ALERTS BY SEVERITY</span>
                      {(['UNKNOWN', 'WATCH', 'DEGRADED'] as const).map((sev) => {
                        const n = alerts.filter((a) => a.severity === sev).length;
                        return (
                          <span key={sev} className={`pill ${n > 0 ? (sev === 'UNKNOWN' ? 'bad' : 'warn') : 'sim'}`}>
                            {sev}: {n}
                          </span>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            )}
            <div className="paper-card">
              <div className="controls-row" style={{ justifyContent: 'space-between' }}>
                <h3 style={{ margin: 0 }}>Fleet Health Overview <span className={`pill ${jwtToken ? 'ok' : 'sim'}`}>{mode}</span></h3>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  <input aria-label="Search assets" placeholder="Search assets…" value={fleetSearch} onChange={(e) => setFleetSearch(e.target.value)} />
                  <select aria-label="Filter asset status" value={fleetStatusFilter} onChange={(e) => setFleetStatusFilter(e.target.value)}>
                    <option value="ALL">All Statuses</option>
                    <option value="NORMAL">NORMAL</option>
                    <option value="WATCH">WATCH</option>
                    <option value="DEGRADED">DEGRADED</option>
                    <option value="UNKNOWN">UNKNOWN</option>
                  </select>
                  <select aria-label="Sort assets" value={fleetSort} onChange={(e) => setFleetSort(e.target.value as typeof fleetSort)}>
                    <option value="asset_id">Sort: ID</option>
                    <option value="status">Sort: Status</option>
                    <option value="open_alerts">Sort: Alerts</option>
                    <option value="freshness">Sort: Freshness</option>
                  </select>
                </div>
              </div>
              {loading ? (
                <p className="kpi-sub">Loading tenant-scoped assets from /v2/fleet/overview…</p>
              ) : displayAssets.length === 0 ? (
                <p className="kpi-sub">No assets match current filter (or tenant has zero assets). Connect to <code>/v2</code> API to inspect live assets.</p>
              ) : (
                <table>
                  <thead><tr><th>Asset</th><th>Type</th><th>Origin</th><th>Freshness</th><th>Open Alerts</th><th>Status</th><th>Action</th></tr></thead>
                  <tbody>
                    {displayAssets.map((a) => (
                      <tr key={a.asset_id}>
                        <td className="mono">{a.asset_id}<br /><span style={{ color: 'var(--dark-grey)', fontSize: 11 }}>{a.display_name}</span></td>
                        <td>{a.asset_type}</td>
                        <td><span className="pill">{a.acquisition_type}</span></td>
                        <td className="mono" title={a.freshness_s != null ? `${Math.round(a.freshness_s)}s since last reading` : 'No telemetry ingested yet'}>{formatFreshness(a.freshness_s)}</td>
                        <td className="mono">{a.open_alerts ?? 0}</td>
                        <td><span className={`pill ${a.status === 'NORMAL' ? 'ok' : a.status === 'WATCH' ? 'warn' : 'bad'}`}>{a.status}</span></td>
                        <td><button type="button" className="ca-btn sm" onClick={() => { setSelectedAsset(a.asset_id); setTab('asset'); }}>Inspect</button></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        )}

        {tab === 'asset' && (
          <div key="asset" className="grid-2 tab-panel-enter">
            <div className="paper-card">
              <h3><span>Asset Diagnostics — <span className="mono">{selectedAsset || 'none'}</span></span><span className={`pill ${activeDiag?.record.abstain ? 'bad' : activeDiag ? 'ok' : 'sim'}`}>{activeDiag ? activeDiag.record.model_id : 'no diag'}</span></h3>
              <div className="controls-row">
                <label htmlFor="asset-select" className="mono" style={{ fontSize: 11 }}>ASSET:</label>
                <select id="asset-select" value={selectedAsset} onChange={(e) => setSelectedAsset(e.target.value)}>
                  {displayAssets.map((a) => <option key={a.asset_id} value={a.asset_id}>{a.display_name}</option>)}
                </select>
                {jwtToken && isOperator && activeAssetObj?.asset_type === 'hydraulic_test_rig' && (
                  <>
                    <button type="button" className="ca-btn accent sm" disabled={replayBusy} onClick={() => void runRecordedReplay(null)}>Replay Real Cycle</button>
                    <button type="button" className="ca-btn sm" disabled={replayBusy} onClick={() => void runRecordedReplay('all_missing')}>Test All-Missing</button>
                    <button type="button" className="ca-btn sm" disabled={replayBusy} onClick={() => void runRecordedReplay('drop_6ch')}>Drop 6ch</button>
                  </>
                )}
              </div>
              {replayMessage && <p className="kpi-sub mono" role="status">{replayMessage}</p>}
              {!jwtToken ? (
                <p className="kpi-sub">Connect to <code>/v2</code> API to run genuine model inference and view persisted component predictions (no fabricated component confidences).</p>
              ) : !activeDiag ? (
                <p className="kpi-sub">No persisted diagnostic yet for <code>{selectedAsset}</code>. Operators can run <strong>Replay Real Cycle</strong> for hydraulic rigs.</p>
              ) : (
                <>
                  <div className="ev-validity-box">
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, marginBottom: 4 }} className="mono">
                      <span>INPUT VALIDITY</span>
                      <span>{(activeDiag.record.quality.mean_valid_fraction * 100).toFixed(1)}% · {activeDiag.record.abstain ? '⊘ ABSTAINED' : '● ACCEPTED'}</span>
                    </div>
                    <div className="conf-bar-track">
                      <div className="conf-bar-fill" style={{ width: `${Math.min(100, activeDiag.record.quality.mean_valid_fraction * 100)}%`, background: activeDiag.record.quality.mean_valid_fraction < 0.7 ? '#dc2626' : '#15803d' }} />
                    </div>
                  </div>
                  <table>
                    <thead><tr><th>Component</th><th>Predicted</th><th>Confidence</th><th>Entropy</th></tr></thead>
                    <tbody>
                      {Object.entries(activeDiag.record.predicted_labels).map(([comp, label]) => {
                        const probs = activeDiag.record.component_probabilities[comp] ?? {};
                        const maxC = Math.max(0, ...Object.values(probs));
                        const unc = activeDiag.record.uncertainty[comp] ?? 0;
                        const isUnk = label === 'UNKNOWN';
                        return (
                          <tr key={comp}>
                            <td className="mono">{comp}</td>
                            <td><span className={`pill ${isUnk ? 'bad' : 'ok'}`}>{isUnk ? '⊘ ' : '● '}{label}</span></td>
                            <td>
                              <div className="conf-bar-row">
                                <div className="conf-bar-track"><div className="conf-bar-fill" style={{ width: `${Math.min(100, maxC * 100)}%`, background: isUnk ? '#dc2626' : '#15803d' }} /></div>
                                <span className="mono" style={{ fontSize: 11, minWidth: 44 }}>{(maxC * 100).toFixed(1)}%</span>
                              </div>
                            </td>
                            <td className="mono">{unc.toFixed(4)}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                  <p className="kpi-sub mono" style={{ marginTop: 10, marginBottom: 0 }}>
                    abstain={String(activeDiag.record.abstain)} · reasons=[{activeDiag.record.reason_codes.join(', ') || 'NONE'}] · digest={activeDiag.record.record_digest.slice(0, 16)}…
                  </p>
                </>
              )}
            </div>
            <div className="paper-card">
              <h3><span>Decision Gate &amp; Twin Link</span><span className={`pill ${activeDiag?.record.abstain ? 'bad' : activeDiag ? 'ok' : 'sim'}`}>{activeDiag ? (activeDiag.record.abstain ? '⊘ ABSTAIN GATE' : '● ACCEPTED') : 'standby'}</span></h3>
              {activeDiag ? (
                <>
                  <div className="obs-mini-grid" style={{ gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', marginBottom: 12 }}>
                    <div className="obs-mini-cell"><span className="obs-mini-lbl">JOINT MIN CONF</span><strong className="obs-mini-val">{(activeDiag.record.quality.joint_min_confidence * 100).toFixed(1)}%</strong></div>
                    <div className="obs-mini-cell"><span className="obs-mini-lbl">VALID SENSORS</span><strong className="obs-mini-val">{(activeDiag.record.quality.mean_valid_fraction * 100).toFixed(1)}%</strong></div>
                    <div className="obs-mini-cell"><span className="obs-mini-lbl">ACQUISITION</span><strong className="obs-mini-val" style={{ fontSize: 12 }}>{activeDiag.acquisition_type}</strong></div>
                    <div className="obs-mini-cell"><span className="obs-mini-lbl">POLICY</span><strong className="obs-mini-val" style={{ fontSize: 11 }}>{activeDiag.record.policy_version}</strong></div>
                  </div>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginBottom: 12 }}>
                    {activeDiag.record.reason_codes.length > 0 ? activeDiag.record.reason_codes.map((rc) => (
                      <span key={rc} className="pill warn">{rc}</span>
                    )) : <span className="pill ok">NO_ABSTENTION_FLAGS</span>}
                  </div>
                  <div style={{ borderTop: '1px solid var(--ghost-grey)', paddingTop: 12 }}>
                    <p className="kpi-sub" style={{ marginTop: 0, marginBottom: 10 }}>Abstention is an intentional safety outcome, not a system failure. Simulated what-if runs never overwrite measured state.</p>
                    <button type="button" className="ca-btn sm" onClick={() => setTab('twin')}>Open 10 Topology &amp; Twin →</button>
                  </div>
                </>
              ) : (
                <>
                  <p className="kpi-sub">Run <strong>Replay Real Cycle</strong> to inspect the calibrated decision gate, input validity, reason codes, and model provenance side by side.</p>
                  <button type="button" className="ca-btn sm" onClick={() => setTab('twin')}>Open 10 Topology &amp; Twin →</button>
                </>
              )}
            </div>
          </div>
        )}

        {tab === 'sensors' && (
          <div key="sensors" className="paper-card tab-panel-enter">
            <div className="controls-row" style={{ justifyContent: 'space-between' }}>
              <h3 style={{ margin: 0 }}>Real Backend Sensor Explorer <span className={`pill ${telemetry.length ? 'ok' : 'sim'}`}>{telemetry[0]?.acquisition_type ?? mode}</span></h3>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
                <button type="button" className="ca-btn sm" disabled={chartRows.length === 0} onClick={() => setPlaying((p) => !p)}>
                  {playing ? <Pause size={12} /> : <Play size={12} />} {playing ? 'Pause' : 'Play'}
                </button>
                <button type="button" className="ca-btn sm" disabled={visibleChartRows.length === 0} onClick={() => downloadFile(`${selectedAsset || 'asset'}_telemetry.json`, JSON.stringify({ asset_id: selectedAsset, mode, rows: visibleChartRows }, null, 2), 'application/json')}><Download size={12} /> JSON</button>
                <button type="button" className="ca-btn sm" disabled={visibleChartRows.length === 0} onClick={() => {
                  const hdr = ['ts', 'label', ...enabledChannels, 'flags', 'acq'].join(',');
                  const csv = [hdr, ...visibleChartRows.map((r) => [r.ts, r.label, ...enabledChannels.map((ch) => r[ch] ?? ''), r.flags, r.acq].join(','))].join('\n');
                  downloadFile(`${selectedAsset || 'asset'}_telemetry.csv`, csv, 'text/csv');
                }}><Download size={12} /> CSV</button>
              </div>
            </div>
            <div className="controls-row">
              {SENSOR_CHANNELS.map((ch) => (
                <label key={ch} className="mono" style={{ fontSize: 11, display: 'inline-flex', gap: 4, alignItems: 'center' }}>
                  <input type="checkbox" checked={enabledChannels.includes(ch)} onChange={(e) => setEnabledChannels((prev) => (e.target.checked ? [...prev, ch] : prev.filter((x) => x !== ch)))} />
                  {ch}
                </label>
              ))}
            </div>
            {!jwtToken ? (
              <p className="kpi-sub">Connect to <code>/v2</code> API to inspect real persisted telemetry points (generated <code>Math.sin</code> waveforms removed).</p>
            ) : visibleChartRows.length === 0 ? (
              <p className="kpi-sub">No telemetry persisted for <code>{selectedAsset}</code> yet. Run <strong>Replay Real Cycle</strong> in Asset Diagnostics.</p>
            ) : (
              <>
                {visibleChartRows.every((r) => enabledChannels.every((ch) => r[ch] == null)) && (
                  <p className="kpi-sub mono" style={{ padding: '8px 12px', background: '#fff8eb', border: '1px solid #ebd094', borderRadius: 4, marginBottom: 10 }}>
                    All selected channels are null/missing in this window — <code>connectNulls=false</code> intentionally avoids fake interpolation. Replay a clean cycle to inspect waveforms.
                  </p>
                )}
                <div style={{ height: 280 }}>
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={visibleChartRows}>
                      <CartesianGrid stroke="#dedede" strokeDasharray="3 3" />
                      <XAxis dataKey="label" stroke="#5b5a56" fontSize={11} />
                      <YAxis stroke="#5b5a56" fontSize={11} />
                      <Tooltip />
                      {enabledChannels.map((ch, idx) => (
                        <Line key={ch} type="monotone" dataKey={ch} stroke={['#232323', '#ff9100', '#15803d', '#2563eb', '#9333ea', '#dc2626'][idx % 6]} strokeWidth={2} dot={false} connectNulls={false} isAnimationActive={false} />
                      ))}
                    </LineChart>
                  </ResponsiveContainer>
                </div>
                <div className="controls-row" style={{ marginTop: 8 }}>
                  <span className="mono" style={{ fontSize: 11 }}>Playback {visibleChartRows.length}/{chartRows.length}</span>
                  <input type="range" aria-label="Telemetry playback scrubber" min={1} max={Math.max(1, chartRows.length)} value={Math.min(playIdx, Math.max(1, chartRows.length))} onChange={(e) => setPlayIdx(Number(e.target.value))} style={{ flex: 1 }} />
                </div>
              </>
            )}
          </div>
        )}

        {tab === 'investigate' && (
          <div key="investigate" className="tab-panel-enter">
            <div className="ev-lifecycle" aria-label="Evidence record lifecycle">
              <span className="ev-step">1 · Input Window</span>
              <span className="hitl-arrow" aria-hidden="true">→</span>
              <span className="ev-step">2 · Verified Model</span>
              <span className="hitl-arrow" aria-hidden="true">→</span>
              <span className="ev-step">3 · Prediction + Quality</span>
              <span className="hitl-arrow" aria-hidden="true">→</span>
              <span className="ev-step done">4 · SHA-256 Sealed Record</span>
            </div>
            <div className="grid-2">
            <div className="paper-card">
              <h3><span>Per-Sensor Occlusion Sensitivity</span><span className="pill">non-causal</span></h3>
              {diagnostics.length > 0 && (
                <div className="controls-row">
                  <select aria-label="Select diagnostic record" style={{ width: '100%', maxWidth: '100%' }} value={selectedDiagId} onChange={(e) => setSelectedDiagId(e.target.value)}>
                    {diagnostics.map((d) => (
                      <option key={d.diagnostic_id} value={d.diagnostic_id}>
                        {d.asset_id} · {d.record.sample_id} · {d.acquisition_type}{d.record.abstain ? ' [ABSTAIN]' : ''}
                      </option>
                    ))}
                  </select>
                </div>
              )}
              {!attribution ? (
                <p className="kpi-sub">Connect to <code>/v2</code> and select a diagnostic record with computed occlusion sensitivity (hardcoded weights removed).</p>
              ) : attribution.sensors.every((s) => s.normalized_weight === 0) ? (
                <p className="kpi-sub">All sensors were missing or masked for this record — occlusion sensitivity is <code>0.0</code> across all 17 channels. Select a non-missing replay cycle to inspect active weights.</p>
              ) : (
                <>
                  <div style={{ height: 256 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={[...attribution.sensors].sort((a, b) => b.normalized_weight - a.normalized_weight).slice(0, 8)} layout="vertical" margin={{ left: 6, right: 16 }}>
                        <CartesianGrid stroke="#dedede" strokeDasharray="3 3" horizontal={false} />
                        <XAxis type="number" stroke="#5b5a56" fontSize={11} />
                        <YAxis type="category" dataKey="sensor" stroke="#232323" fontSize={11} width={44} />
                        <Tooltip />
                        <Bar dataKey="normalized_weight" name="Sensitivity" fill="#ff9100" radius={[0, 3, 3, 0]} isAnimationActive={false} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                  <p className="kpi-sub" style={{ marginBottom: 0 }}>{attribution.note}</p>
                </>
              )}
              {jwtToken && selectedDiagId && (
                <div style={{ marginTop: 14, paddingTop: 12, borderTop: '1px solid #dedede' }}>
                  <h4 style={{ margin: '0 0 8px', fontSize: 12, fontFamily: 'var(--font-mono)' }}>OPERATOR FEEDBACK (LABEL-SEPARATED · C166)</h4>
                  <div className="controls-row">
                    <select aria-label="Feedback verdict" value={fbVerdict} onChange={(e) => setFbVerdict(e.target.value as typeof fbVerdict)} disabled={!isOperator}>
                      <option value="CONFIRMED">CONFIRMED</option>
                      <option value="FALSE_POSITIVE">FALSE_POSITIVE</option>
                      <option value="INCONCLUSIVE">INCONCLUSIVE</option>
                      <option value="SENSOR_FAULT">SENSOR_FAULT</option>
                    </select>
                    <input aria-label="Feedback note" placeholder="review note" value={fbNote} onChange={(e) => setFbNote(e.target.value)} disabled={!isOperator} style={{ flex: 1 }} />
                    <button type="button" className="ca-btn sm" disabled={!isOperator} onClick={() => void submitFeedback()}>Save</button>
                  </div>
                  {fbMessage && <p className="kpi-sub mono">{fbMessage}</p>}
                  {feedbackList.length > 0 && (
                    <p className="kpi-sub mono" style={{ margin: 0 }}>Latest: {feedbackList[0].verdict} by {feedbackList[0].actor_id} ({feedbackList.length} total)</p>
                  )}
                </div>
              )}
            </div>
            <div className="dark-panel">
              <h3>Sealed Evidence Record <span className="pill accent" style={{ marginLeft: 8 }}>{activeDiag ? 'SHA-256 SEALED' : 'NO RECORD'}</span></h3>
              {!activeDiag ? (
                <p style={{ color: '#a6a39a', fontSize: 13 }}>No persisted diagnostic selected.</p>
              ) : (
                <table>
                  <thead><tr><th>Field</th><th>Verified Value</th></tr></thead>
                  <tbody>
                    <tr><td className="mono">diagnostic_id</td><td className="mono">{activeDiag.diagnostic_id}</td></tr>
                    <tr><td className="mono">acquisition_type</td><td className="mono">{activeDiag.acquisition_type}</td></tr>
                    <tr><td className="mono">model_id</td><td className="mono">{activeDiag.record.model_id}</td></tr>
                    <tr><td className="mono">model_hash</td><td className="mono">{activeDiag.record.model_hash.slice(0, 16)}…</td></tr>
                    <tr><td className="mono">joint_min_confidence</td><td className="mono">{activeDiag.record.quality.joint_min_confidence.toFixed(4)}</td></tr>
                    <tr><td className="mono">mean_valid_fraction</td><td className="mono">{activeDiag.record.quality.mean_valid_fraction.toFixed(3)}</td></tr>
                    <tr><td className="mono">abstain</td><td className="mono">{String(activeDiag.record.abstain)}</td></tr>
                    <tr>
                      <td className="mono">record_digest</td>
                      <td className="mono" style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                        <span>{activeDiag.record.record_digest.slice(0, 20)}…</span>
                        <button
                          type="button"
                          aria-label="Copy SHA-256 record digest"
                          className="repo-copy-btn"
                          onClick={() => {
                            void navigator.clipboard?.writeText(activeDiag.record.record_digest);
                            setDigestCopied(true);
                            window.setTimeout(() => setDigestCopied(false), 1600);
                          }}
                        >
                          {digestCopied ? 'Copied' : 'Copy'}
                        </button>
                      </td>
                    </tr>
                    <tr><td className="mono">actuation_enabled</td><td className="mono" style={{ color: '#ff9100' }}>false</td></tr>
                  </tbody>
                </table>
              )}
            </div>
            </div>
          </div>
        )}

        {tab === 'alerts' && (
          <div key="alerts" className="tab-panel-enter" style={{ display: 'grid', gap: 18, marginBottom: 18 }}>
            <div className="paper-card">
              <div className="controls-row" style={{ justifyContent: 'space-between' }}>
                <h3 style={{ margin: 0 }}>Persistent Alert Center</h3>
                <select aria-label="Filter alerts by state" value={alertFilter} onChange={(e) => setAlertFilter(e.target.value)}>
                  <option value="ALL">All States</option>
                  <option value="OPEN">OPEN</option>
                  <option value="ACKNOWLEDGED">ACKNOWLEDGED</option>
                  <option value="ASSIGNED">ASSIGNED</option>
                  <option value="RESOLVED">RESOLVED</option>
                  <option value="DISMISSED">DISMISSED</option>
                </select>
              </div>
              {alertError && <p role="alert" style={{ color: '#dc2626', fontSize: 12 }}>{alertError}</p>}
              <div className="controls-row">
                <input aria-label="Assignee" placeholder="assignee" value={alertAssignee} onChange={(e) => setAlertAssignee(e.target.value)} disabled={!isOperator} />
                <input aria-label="Review note" placeholder="operator review note" value={alertNote} onChange={(e) => setAlertNote(e.target.value)} disabled={!isOperator} style={{ flex: 1 }} />
              </div>
              {filteredAlerts.length === 0 ? (
                <p className="kpi-sub">{jwtToken ? 'No alerts in tenant scope.' : 'Connect to /v2 API to manage persistent alerts.'}</p>
              ) : (
                <table>
                  <thead><tr><th>Alert</th><th>Severity</th><th>State</th><th>Reason</th><th>Actions</th></tr></thead>
                  <tbody>
                    {filteredAlerts.map((a) => (
                      <tr key={a.alert_id} onClick={() => setSelectedAlertId(a.alert_id)} style={{ cursor: 'pointer' }}>
                        <td className="mono">{a.alert_id}<br /><span style={{ fontSize: 11 }}>{a.asset_id}</span></td>
                        <td><span className={`pill ${a.severity === 'UNKNOWN' ? 'bad' : 'warn'}`}>{a.severity}</span></td>
                        <td className="mono">{a.state}</td>
                        <td><span className="mono">{a.reason_code}</span><br /><span className="kpi-sub">{a.message}</span></td>
                        <td style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                          {(['ACKNOWLEDGED', 'ASSIGNED', 'RESOLVED', 'DISMISSED'] as const).map((st) => (
                            <button key={st} type="button" className="ca-btn sm" disabled={!isOperator} onClick={(e) => { e.stopPropagation(); void updateAlertState(a.alert_id, st); }}>
                              {st === 'ASSIGNED' ? 'ASG' : st.slice(0, 3)}
                            </button>
                          ))}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              {!isOperator && jwtToken && <p className="kpi-sub" style={{ marginTop: 8 }}>Read-only role (<code>{authUser?.role}</code>): alert mutations disabled client- and server-side (HTTP 403).</p>}
            </div>
            <div className="paper-card">
              <h3><span>Alert Audit History</span><span className="pill">{selectedAlertId || 'select alert'}</span></h3>
              {alertHistory.length === 0 ? (
                <p className="kpi-sub">Click an alert row to inspect its persistent <code>alert_audit_log</code> trail.</p>
              ) : (
                <ol className="audit-timeline" aria-label="Persistent alert audit timeline">
                  {alertHistory.map((h) => (
                    <li key={h.audit_id} className="audit-event">
                      <span className="audit-dot" aria-hidden="true" />
                      <div className="audit-body">
                        <div className="audit-head">
                          <span className="mono" style={{ fontWeight: 600 }}>{h.prev_state ?? 'NEW'} → {h.new_state}</span>
                          <span className="pill sim">{h.actor_role}</span>
                        </div>
                        <div className="mono" style={{ fontSize: 11, color: '#5b5a56' }}>{h.actor_id}</div>
                        <div style={{ fontSize: 12, marginTop: 2 }}>{h.review_note || '—'}</div>
                      </div>
                    </li>
                  ))}
                </ol>
              )}
            </div>
          </div>
        )}

        {tab === 'rul' && (
          <div key="rul" className="tab-panel-enter">
            <div className="grid-2">
              <div className="paper-card">
                <div className="controls-row" style={{ justifyContent: 'space-between' }}>
                  <h3 style={{ margin: 0 }}>Real C-MAPSS Trajectory <span className="pill sim">simulated</span></h3>
                  <label className="mono" style={{ fontSize: 11, display: 'inline-flex', gap: 6, alignItems: 'center' }}>
                    <input type="checkbox" checked={showRetroGT} onChange={(e) => setShowRetroGT(e.target.checked)} />
                    Retrospective GT
                  </label>
                </div>
                {!fd001Traj ? (
                  <p className="kpi-sub">Connect to <code>/v2</code> API to load evaluated real C-MAPSS &amp; PHM2012 trajectories (synthetic <code>Math.sin</code> curves removed).</p>
                ) : (
                  <div style={{ height: 240 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <ComposedChart data={fd001Traj.cycles}>
                        <CartesianGrid stroke="#dedede" strokeDasharray="3 3" />
                        <XAxis dataKey="cycle" stroke="#5b5a56" fontSize={11} />
                        <YAxis yAxisId="haz" domain={[0, 1]} stroke="#ff9100" fontSize={11} />
                        {showRetroGT && <YAxis yAxisId="rul" orientation="right" stroke="#232323" fontSize={11} />}
                        <Tooltip />
                        <Area yAxisId="haz" type="monotone" dataKey="causal_hazard_prob" stroke="#ff9100" fill="rgba(255,145,0,0.16)" isAnimationActive={false} />
                        {showRetroGT && <Line yAxisId="rul" type="monotone" dataKey="retrospective_true_rul" stroke="#232323" strokeDasharray="4 4" strokeWidth={2} dot={false} isAnimationActive={false} />}
                      </ComposedChart>
                    </ResponsiveContainer>
                  </div>
                )}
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
                      <td className="mono">{r.score.toFixed(4)}</td>
                      <td style={{ fontSize: 12, color: 'var(--dark-grey)' }}>{r.note}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {tab === 'models' && (
          <div key="models" className="tab-panel-enter">
            {models.length > 0 && (
              <div className="paper-card" style={{ marginBottom: 18 }}>
                <h3><span>Live Loaded Serving Bundles (/v2/models)</span><span className="pill ok">VERIFIED</span></h3>
                <table>
                  <thead><tr><th>Model ID</th><th>Hash</th><th>Calibration</th><th>Policy</th><th>Asset Types</th></tr></thead>
                  <tbody>
                    {models.map((m, idx) => (
                      <tr key={m.model_id} className={idx === 0 ? 'row-active-model' : undefined}>
                        <td className="mono">{m.model_id}{' '}{idx === 0 && <span className="pill ok">● ACTIVE</span>}</td>
                        <td className="mono">{m.model_hash.slice(0, 14)}…</td>
                        <td className="mono">{m.calibration_version}</td>
                        <td className="mono">{m.policy_version}</td>
                        <td>{m.supported_asset_types.join(', ')}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="paper-card" style={{ marginBottom: 18 }}>
              <h3><span>UCI Hydraulic 447 Research Benchmarks (Archived)</span><span className="pill ok">real_lab_rig</span></h3>
              <table>
                <thead><tr><th>Model</th><th>Family</th><th>Macro-F1</th><th>Exact Acc</th><th>Notes</th></tr></thead>
                <tbody>
                  {OFFLINE_VERIFIED_MODELS.map((m) => (
                    <tr key={m.name}>
                      <td className="mono">{m.name}</td>
                      <td>{m.family}</td>
                      <td className="mono">
                        <div className="conf-bar-row">
                          <div className="conf-bar-track" style={{ maxWidth: 88 }}><div className="conf-bar-fill" style={{ width: `${Math.min(100, m.macro_f1 * 100)}%`, background: m.macro_f1 >= 0.85 ? '#15803d' : '#ff9100' }} /></div>
                          <span>{m.macro_f1.toFixed(4)} ± {m.std.toFixed(4)}</span>
                        </div>
                      </td>
                      <td className="mono">{m.exact_acc.toFixed(4)}</td>
                      <td style={{ fontSize: 12, color: 'var(--dark-grey)' }}>{m.notes}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="paper-card">
              <h3><span>Paderborn 31/31 Real-Damage Study A (Untouched 8 Bearings)</span><span className="pill ok">CC BY 4.0 · C111 DONE</span></h3>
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
              <table>
                <thead><tr><th>Property</th><th>Current Session</th></tr></thead>
                <tbody>
                  <tr><td className="mono">operating_mode</td><td className="mono">{mode}</td></tr>
                  <tr><td className="mono">tenant_id</td><td className="mono">{authUser?.tenant_id ?? 'not authenticated'}</td></tr>
                  <tr><td className="mono">username</td><td className="mono">{authUser?.username ?? '—'}</td></tr>
                  <tr><td className="mono">role</td><td className="mono">{authUser?.role ?? '—'}</td></tr>
                  <tr><td className="mono">actuation_enabled</td><td className="mono">false (structural invariant)</td></tr>
                </tbody>
              </table>
            </div>
            <div className="paper-card">
              <h3><span>Operating Mode Policy (C159)</span><span className="pill ok">no silent fallback</span></h3>
              <p className="kpi-sub"><strong>CONNECTED_LIVE:</strong> Authenticated multi-tenant <code>/v2</code> API (JWT in <code>sessionStorage</code>, persistent DB revocation on sign-out).</p>
              <p className="kpi-sub"><strong>RECORDED_REPLAY:</strong> Held-out UCI 447 lab-rig cycles run through the real inference pipeline (zero labels leaked).</p>
              <p className="kpi-sub"><strong>SIMULATED_DEMO:</strong> Artificial corruptions, Digital-Twin what-if, and C-MAPSS simulated trajectories.</p>
              <p className="kpi-sub" style={{ marginBottom: 0 }}><strong>OFFLINE_EXAMPLE:</strong> Explicitly chosen archived summary view when disconnected; never substituted silently on error.</p>
            </div>
          </div>
        )}

        {tab === 'reliability' && (
          <div key="reliability" className="tab-panel-enter">
            <div className="grid-2">
              <div className="paper-card">
                <div className="controls-row" style={{ justifyContent: 'space-between' }}>
                  <h3 style={{ margin: 0 }}>Fault-Injection Stress Sweep <span className="pill sim">synthetic_perturbation</span></h3>
                  <div style={{ display: 'flex', gap: 6 }}>
                    {jwtToken && isOperator && (
                      <button type="button" className="ca-btn accent sm" disabled={relBusy} onClick={() => void runReliabilitySweep()}>
                        {relBusy ? 'Running…' : 'Run 6-Mode Sweep'}
                      </button>
                    )}
                    {relExperiments[0] && (
                      <button type="button" className="ca-btn sm" onClick={() => downloadFile(`reliability_${relExperiments[0].run_id}.json`, JSON.stringify(relExperiments[0], null, 2), 'application/json')}>
                        <Download size={12} /> JSON
                      </button>
                    )}
                  </div>
                </div>
                {relMessage && <p className="kpi-sub mono" role="status">{relMessage}</p>}
                {!relExperiments[0] ? (
                  <p className="kpi-sub">Connect to <code>/v2</code> as an operator and run a deterministic 6-mode fault sweep against the active verified model bundle.</p>
                ) : (
                  <>
                    <div style={{ height: 240 }}>
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={relExperiments[0].summary.modes.map((m) => ({ mode: m.mode, coverage: m.metrics.coverage, abstention: m.metrics.abstention_rate }))}>
                          <CartesianGrid stroke="#dedede" strokeDasharray="3 3" vertical={false} />
                          <XAxis dataKey="mode" stroke="#5b5a56" fontSize={10} />
                          <YAxis domain={[0, 1]} stroke="#5b5a56" fontSize={11} />
                          <Tooltip />
                          <Bar dataKey="coverage" fill="#15803d" isAnimationActive={false} />
                          <Bar dataKey="abstention" fill="#ff9100" isAnimationActive={false} />
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 10, marginBottom: 8 }} aria-label="Fault-injection scenario verification matrix">
                      {relExperiments[0].summary.modes.map((m) => (
                        <span key={m.mode} className={`pill ${m.metrics.abstention_rate >= 0.99 ? 'warn' : 'ok'}`}>
                          {m.mode}: {(m.metrics.abstention_rate * 100).toFixed(0)}% abstain
                        </span>
                      ))}
                    </div>
                    <p className="kpi-sub mono" style={{ marginBottom: 0 }}>
                      run={relExperiments[0].run_id} · model={relExperiments[0].summary.model_id} · n={relExperiments[0].n_samples} · digest={relExperiments[0].record_digest.slice(0, 16)}…
                    </p>
                  </>
                )}
                {shadowResult && (
                  <p className="kpi-sub mono" style={{ marginTop: 8, marginBottom: 0 }}>
                    Shadow parity: <strong>{shadowResult.status}</strong> (n={shadowResult.n_compared}, max_delta={shadowResult.max_abs_prob_delta}, abstain_agree={shadowResult.abstention_agreement})
                  </p>
                )}
              </div>
              <div className="paper-card">
                <h3><span>Train-Reference Covariate Drift</span><span className={`pill ${driftReport?.status === 'SHIFT_DETECTED' ? 'bad' : driftReport?.status === 'WATCH' ? 'warn' : 'ok'}`}>{driftReport?.status ?? 'no data'}</span></h3>
                {!driftReport || driftReport.channels.length === 0 ? (
                  <p className="kpi-sub">Select an asset with persisted telemetry to compare observed means/spreads against the active bundle&apos;s train-only scaler reference.</p>
                ) : (
                  <table>
                    <thead><tr><th>Ch</th><th>Obs μ</th><th>Ref μ</th><th>z-shift</th><th>Status</th></tr></thead>
                    <tbody>
                      {driftReport.channels.slice(0, 8).map((ch) => (
                        <tr key={ch.channel}>
                          <td className="mono">{ch.channel}</td>
                          <td className="mono">{ch.obs_mean.toFixed(2)}</td>
                          <td className="mono">{ch.ref_mean.toFixed(2)}</td>
                          <td className="mono">
                            <div className="z-cell">
                              <div className="z-track" aria-hidden="true">
                                <span className="z-zero" />
                                <span
                                  className="z-fill"
                                  style={{
                                    left: ch.z_shift < 0 ? `${Math.max(0, 50 - Math.min(50, (Math.abs(ch.z_shift) / 3) * 50))}%` : '50%',
                                    width: `${Math.min(50, (Math.abs(ch.z_shift) / 3) * 50)}%`,
                                    background: Math.abs(ch.z_shift) >= 2.5 ? '#dc2626' : Math.abs(ch.z_shift) >= 1.5 ? '#ff9100' : '#15803d',
                                  }}
                                />
                              </div>
                              <span style={{ minWidth: 42, textAlign: 'right' }}>{ch.z_shift >= 0 ? '+' : ''}{ch.z_shift.toFixed(2)}</span>
                            </div>
                          </td>
                          <td><span className={`pill ${ch.status === 'SHIFT_DETECTED' ? 'bad' : ch.status === 'WATCH' ? 'warn' : 'ok'}`}>{ch.status}</span></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
                {driftReport && <p className="kpi-sub" style={{ marginBottom: 0 }}>{driftReport.note}</p>}
              </div>
            </div>
          </div>
        )}
        {tab === 'twin' && <TopologyTwinView jwtToken={jwtToken} assetId={selectedAsset} activeModelId={models[0]?.model_id} />}

        {tab === 'incidents' && <IncidentsView jwtToken={jwtToken} assetId={selectedAsset} canApprove={canApprove} isOperator={isOperator} />}
      </main>
    </div>
  );
}
