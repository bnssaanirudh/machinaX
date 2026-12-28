import { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle, Check, Copy, Download, FileText, MessageSquare, Play, RefreshCw, RotateCcw, ShieldCheck,
} from 'lucide-react';
import {
  CartesianGrid, Cell, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis,
} from 'recharts';
import { apiRequest } from '../api/client';

interface ScenarioMeta {
  scenario_id: string;
  title: string;
  description: string;
  mode: string;
  default_severity: number;
  default_seed: number;
  provenance_note: string;
  expected_behavior: string;
}

interface SessionRecord {
  session_id: string;
  tenant_id: string;
  asset_id: string;
  title: string;
  created_by: string;
  status: string;
  active_step: string;
  reset_count: number;
  created_at: number;
  updated_at: number;
}

interface ForcedVsSelective {
  computable: boolean;
  not_computable_reason: string | null;
  same_input_digest: string;
  model_id: string;
  registry_generation: number | null;
  valid_fraction: number;
  joint_min_confidence?: number;
  selective_abstain: boolean;
  selective_labels: Record<string, string>;
  selective_reason_codes: string[];
  forced_labels: Record<string, string>;
  forced_confidences?: Record<string, number>;
  disagreement_components: string[];
  forced_note: string;
  operator_action?: string;
  disclaimer: string;
}

interface TimelineEvent {
  event_id: string;
  timestamp: string;
  event_type: string;
  status: string;
  detail: string;
}

interface ResearchPolicy {
  id: string;
  label: string;
  accepted: number;
  rejected: number;
  total: number;
  errors: number;
  coverage: number;
  accepted_error: number;
  min_fold_coverage: number | null;
  worst_fold_error: number | null;
  qualification: string;
  promoted: boolean;
}

interface ResearchPayload {
  available: boolean;
  reason?: string;
  source_artifact?: string;
  dataset?: string;
  total_cycles?: number;
  protocol?: string;
  policies: ResearchPolicy[];
  caveat?: string;
}

interface AssistantAnswer {
  assistant_type: string;
  uses_external_llm: boolean;
  intent: string;
  has_sufficient_evidence: boolean;
  decision_summary: string;
  observed_evidence: string[];
  uncertainty_notes: string[];
  evidence_refs: string[];
  suggested_checks: string[];
  safety_note: string;
}

interface RunResult {
  run_id: string;
  scenario_id: string;
  seed: number;
  severity: number;
  provenance_label: string;
  synthetic_or_demo: boolean;
  diagnostic_id: string | null;
  alert_id: string | null;
  record_digest: string | null;
  model_id: string | null;
  registry_generation: number | null;
  created_at: number;
  summary: {
    asset_status?: string;
    abstain?: boolean;
    reason_codes?: string[];
    mean_valid_fraction?: number;
    joint_min_confidence?: number;
    forced_vs_selective?: ForcedVsSelective;
    channel_stats?: Record<string, { valid_n: number; mean: number | null }>;
  };
}

interface Props {
  jwtToken: string | null;
  assetId: string;
  isOperator: boolean;
  onOpenConnect: () => void;
  onDataMutated?: () => void;
  onJumpTab: (tab: 'investigate' | 'alerts' | 'twin' | 'incidents' | 'sensors') => void;
}

const STEPS = [
  { id: 'baseline', label: '1 · Baseline' },
  { id: 'fault', label: '2 · Fault Injected' },
  { id: 'compare', label: '3 · Diagnose & Compare' },
  { id: 'review', label: '4 · Review Evidence' },
  { id: 'export', label: '5 · Advisory / Export' },
];

const QUICK_QUESTIONS = [
  'Why UNKNOWN?',
  'Which signals changed?',
  'What model was used?',
  'What is the evidence digest?',
  'What data was simulated?',
  'What changed since baseline?',
  'What should be validated?',
  'What do we know?',
];

export function CommandCenterView({ jwtToken, assetId, isOperator, onOpenConnect, onDataMutated, onJumpTab }: Props) {
  const [scenarios, setScenarios] = useState<ScenarioMeta[]>([]);
  const [selectedScenario, setSelectedScenario] = useState<string>('baseline_clean');
  const [sessions, setSessions] = useState<SessionRecord[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string>(() => sessionStorage.getItem('msx_cc_session') || '');
  const [session, setSession] = useState<SessionRecord | null>(null);
  const [runs, setRuns] = useState<RunResult[]>([]);
  const [latestComp, setLatestComp] = useState<ForcedVsSelective | null>(null);
  const [timeline, setTimeline] = useState<TimelineEvent[]>([]);
  const [reportDigest, setReportDigest] = useState<string>('');
  const [research, setResearch] = useState<ResearchPayload | null>(null);
  const [selectedPolicyId, setSelectedPolicyId] = useState<string>('reference_cal');

  const [question, setQuestion] = useState<string>('');
  const [assistantAns, setAssistantAns] = useState<AssistantAnswer | null>(null);
  const [busy, setBusy] = useState<boolean>(false);
  const [err, setErr] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [copied, setCopied] = useState<boolean>(false);
  const [exported, setExported] = useState<boolean>(false);

  const authHdr = jwtToken ? { Authorization: `Bearer ${jwtToken}` } : undefined;

  const loadSessionDetail = useCallback(async (sid: string, tok: string) => {
    const res = await apiRequest<{
      session: SessionRecord;
      runs: RunResult[];
      forced_vs_selective: ForcedVsSelective;
      timeline: TimelineEvent[];
      report_digest: string;
    }>(`/v2/command-center/sessions/${encodeURIComponent(sid)}`, { headers: { Authorization: `Bearer ${tok}` } });
    if (!res.ok || !res.data) {
      if (res.status === 404) {
        sessionStorage.removeItem('msx_cc_session');
        setActiveSessionId('');
        setSession(null);
      } else {
        setErr(res.error || 'Failed to load command-center session');
      }
      return;
    }
    setSession(res.data.session);
    setRuns(res.data.runs);
    setLatestComp(res.data.forced_vs_selective);
    setTimeline(res.data.timeline);
    setReportDigest(res.data.report_digest);
  }, []);

  useEffect(() => {
    if (!jwtToken) return;
    void (async () => {
      setErr(null);
      const [scRes, ssRes, rxRes] = await Promise.all([
        apiRequest<{ scenarios: ScenarioMeta[] }>('/v2/command-center/scenarios', { headers: { Authorization: `Bearer ${jwtToken}` } }),
        apiRequest<{ sessions: SessionRecord[] }>('/v2/command-center/sessions', { headers: { Authorization: `Bearer ${jwtToken}` } }),
        apiRequest<ResearchPayload>('/v2/command-center/research', { headers: { Authorization: `Bearer ${jwtToken}` } }),
      ]);
      if (scRes.ok && scRes.data) setScenarios(scRes.data.scenarios);
      if (rxRes.ok && rxRes.data) setResearch(rxRes.data);
      if (ssRes.ok && ssRes.data) {
        setSessions(ssRes.data.sessions);
        const keep = activeSessionId && ssRes.data.sessions.some((s) => s.session_id === activeSessionId)
          ? activeSessionId
          : (ssRes.data.sessions[0]?.session_id ?? '');
        if (keep) {
          setActiveSessionId(keep);
          sessionStorage.setItem('msx_cc_session', keep);
          await loadSessionDetail(keep, jwtToken);
        }
      }
    })();
  }, [jwtToken, activeSessionId, loadSessionDetail]);

  const ensureSession = async (): Promise<string | null> => {
    if (!jwtToken) return null;
    if (session?.session_id) return session.session_id;
    const targetAsset = assetId || 'hyd_rig_01';
    const res = await apiRequest<{ session: SessionRecord }>('/v2/command-center/sessions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${jwtToken}` },
      body: JSON.stringify({ asset_id: targetAsset, title: 'Silicon Valley Buildathon Incident Drill' }),
    });
    if (!res.ok || !res.data) {
      setErr(res.error || 'Could not create incident session');
      return null;
    }
    const sid = res.data.session.session_id;
    setSession(res.data.session);
    setActiveSessionId(sid);
    setSessions((prev) => [res.data!.session, ...prev]);
    sessionStorage.setItem('msx_cc_session', sid);
    return sid;
  };

  const runScenario = async (overrideId?: string, overrideCycleIndex?: number) => {
    if (!jwtToken) return;
    setBusy(true);
    setErr(null);
    setStatusMsg(null);
    try {
      const sid = await ensureSession();
      if (!sid) return;
      const scId = overrideId || selectedScenario;
      const cycIdx = overrideCycleIndex ?? 53;
      setSelectedScenario(scId);
      const res = await apiRequest<{
        run: RunResult;
        forced_vs_selective: ForcedVsSelective;
        timeline: TimelineEvent[];
        report_digest: string;
      }>(`/v2/command-center/sessions/${encodeURIComponent(sid)}/run`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${jwtToken}` },
        body: JSON.stringify({ scenario_id: scId, cycle_index: cycIdx, seed: 42 }),
      });
      if (!res.ok || !res.data) {
        setErr(res.error || 'Scenario execution failed');
        return;
      }
      setRuns((prev) => [...prev, res.data!.run]);
      setLatestComp(res.data.forced_vs_selective);
      setTimeline(res.data.timeline);
      setReportDigest(res.data.report_digest);
      setStatusMsg(`Executed ${scId} → model=${res.data.run.model_id ?? 'n/a'} · gen=${res.data.run.registry_generation ?? 'n/a'} · abstain=${String(res.data.run.summary.abstain)}`);
      await loadSessionDetail(sid, jwtToken);
      onDataMutated?.();
    } finally {
      setBusy(false);
    }
  };

  const askCopilot = async (q: string) => {
    if (!jwtToken || !session) return;
    setErr(null);
    const res = await apiRequest<AssistantAnswer>(`/v2/command-center/sessions/${encodeURIComponent(session.session_id)}/ask`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${jwtToken}` },
      body: JSON.stringify({ question: q }),
    });
    if (!res.ok || !res.data) {
      setErr(res.error || 'Assistant request failed');
      return;
    }
    setAssistantAns(res.data);
  };

  const downloadReport = async (kind: 'json' | 'html') => {
    if (!jwtToken || !session) return;
    setErr(null);
    try {
      const resp = await fetch(`/v2/command-center/sessions/${encodeURIComponent(session.session_id)}/report.${kind}`, {
        headers: authHdr,
      });
      if (!resp.ok) {
        setErr(`Report download failed (HTTP ${resp.status})`);
        return;
      }
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `machinasense_${session.session_id}.${kind}`;
      a.click();
      URL.revokeObjectURL(url);
      setExported(true);
      setStatusMsg(`Downloaded verified ${kind.toUpperCase()} report (report_digest=${reportDigest.slice(0, 12)}…)`);
    } catch (e) {
      setErr(String(e));
    }
  };

  const resetSession = async () => {
    if (!jwtToken || !session) return;
    setBusy(true);
    setErr(null);
    try {
      const res = await apiRequest<{ session: SessionRecord }>(`/v2/command-center/sessions/${encodeURIComponent(session.session_id)}/reset`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${jwtToken}` },
      });
      if (!res.ok || !res.data) {
        setErr(res.error || 'Reset failed');
        return;
      }
      setSession(res.data.session);
      setRuns([]);
      setLatestComp(null);
      setAssistantAns(null);
      setStatusMsg('Demo session reset cleanly. Historical diagnostic and alert records preserved.');
      await loadSessionDetail(session.session_id, jwtToken);
      onDataMutated?.();
    } finally {
      setBusy(false);
    }
  };

  if (!jwtToken) {
    return (
      <div className="paper-card tab-panel-enter">
        <h3><span>Incident Command Center</span><span className="pill sim">connect /v2</span></h3>
        <p className="kpi-sub">
          Guided real-inference demonstration: launch a controlled fault scenario, compare forced argmax against calibrated
          selective <code>UNKNOWN</code> abstention, inspect durable evidence, ask the local rule-based assistant, and export a printable report.
        </p>
        <p className="kpi-sub"><strong>Zero silent mock fallback:</strong> authenticate with your local <code>/v2</code> API to start an isolated session.</p>
        <button type="button" className="ca-btn accent" onClick={onOpenConnect}>Connect /v2 API to Run Incident Demo →</button>
      </div>
    );
  }

  const latestRun = runs[runs.length - 1] ?? null;
  const activePolicy = research?.policies.find((p) => p.id === selectedPolicyId) ?? research?.policies[0] ?? null;
  const stepIdx = !latestRun ? 0 : (exported ? 4 : latestRun.scenario_id === 'baseline_clean' ? 2 : 3);

  return (
    <div className="tab-panel-enter" style={{ display: 'grid', gap: 18 }}>
      {/* Header & 5-Step Guided Rail */}
      <div className="paper-card">
        <div className="controls-row" style={{ justifyContent: 'space-between', marginBottom: 10 }}>
          <div>
            <h3 style={{ margin: 0 }}>
              Incident Command Center
              <span className={`pill ${latestRun?.synthetic_or_demo ? 'sim' : latestRun ? 'ok' : 'sim'}`}>
                {latestRun ? latestRun.provenance_label : 'standby · real backend'}
              </span>
            </h3>
            <p className="kpi-sub mono" style={{ margin: '4px 0 0' }}>
              session={session?.session_id ?? 'new on run'} · asset={session?.asset_id ?? (assetId || 'hyd_rig_01')} · actuation_enabled=false · direct UI replay (not stream worker)
            </p>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {sessions.length > 1 && (
              <select aria-label="Select incident session" value={activeSessionId} onChange={(e) => { setActiveSessionId(e.target.value); sessionStorage.setItem('msx_cc_session', e.target.value); }}>
                {sessions.map((s) => <option key={s.session_id} value={s.session_id}>{s.session_id} ({s.asset_id})</option>)}
              </select>
            )}
            <button type="button" className="ca-btn sm" disabled={!session} onClick={() => void downloadReport('json')}><Download size={12} /> JSON</button>
            <button type="button" className="ca-btn sm" disabled={!session} onClick={() => void downloadReport('html')}><FileText size={12} /> Printable Report</button>
            {isOperator && session && (
              <button type="button" className="ca-btn sm" disabled={busy} onClick={() => void resetSession()}><RotateCcw size={12} /> Reset Session</button>
            )}
          </div>
        </div>

        <div className="ev-lifecycle" aria-label="Guided incident progress">
          {STEPS.map((st, idx) => (
            <span key={st.id} style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
              <span className={`ev-step ${idx < stepIdx ? 'done' : idx === stepIdx ? 'active-step' : ''}`}>{st.label}</span>
              {idx < STEPS.length - 1 && <span className="hitl-arrow" aria-hidden="true">→</span>}
            </span>
          ))}
        </div>

        <div className="controls-row" style={{ marginTop: 10 }}>
          <select aria-label="Select incident scenario" value={selectedScenario} onChange={(e) => setSelectedScenario(e.target.value)} style={{ minWidth: 260 }}>
            {scenarios.map((sc) => <option key={sc.scenario_id} value={sc.scenario_id}>{sc.title}</option>)}
          </select>
          {isOperator && (
            <>
              <button type="button" className="ca-btn accent sm" disabled={busy} onClick={() => void runScenario()}>
                <Play size={12} /> {busy ? 'Running…' : 'Run Scenario'}
              </button>
              <button type="button" className="ca-btn sm" disabled={busy} onClick={() => void runScenario('baseline_clean', 53)}>Accepted (#53)</button>
              <button type="button" className="ca-btn sm" disabled={busy} onClick={() => void runScenario('baseline_clean', 0)}>Uncertain (#0)</button>
              <button type="button" className="ca-btn sm" disabled={busy} onClick={() => void runScenario('sensor_dropout_6ch', 53)}>Drop 6ch</button>
              <button type="button" className="ca-btn sm" disabled={busy} onClick={() => void runScenario('all_sensors_missing', 53)}>All Missing</button>
              <button type="button" className="ca-btn sm" disabled={busy} onClick={() => void runScenario('gradual_drift_noise', 53)}>Drift + Noise</button>
            </>
          )}
        </div>
        {err && <p role="alert" style={{ color: '#dc2626', fontSize: 12, margin: '8px 0 0' }}><AlertTriangle size={12} /> {err}</p>}
        {statusMsg && <p role="status" className="kpi-sub mono" style={{ margin: '8px 0 0' }}>{statusMsg}</p>}
      </div>

      {/* Signature Panel: Forced Prediction vs Trustworthy AI */}
      <div className="grid-2" style={{ marginBottom: 0 }}>
        <div className="paper-card">
          <h3><span>Forced Prediction vs Trustworthy AI</span><span className={`pill ${latestComp?.selective_abstain ? 'bad' : latestComp?.computable ? 'ok' : 'sim'}`}>same input &amp; model</span></h3>
          {!latestComp || latestComp.not_computable_reason === 'NO_RUN_YET' ? (
            <p className="kpi-sub">Run any scenario above to compare counterfactual unguarded argmax against the calibrated quality-gated selective decision.</p>
          ) : (
            <>
              <div className="obs-mini-grid" style={{ gridTemplateColumns: 'repeat(3, minmax(0, 1fr))' }}>
                <div className="obs-mini-cell"><span className="obs-mini-lbl">VALID FRAC</span><strong className="obs-mini-val">{((latestComp.valid_fraction ?? 0) * 100).toFixed(1)}%</strong></div>
                <div className="obs-mini-cell"><span className="obs-mini-lbl">MODEL GEN</span><strong className="obs-mini-val">#{latestComp.registry_generation ?? '—'}</strong></div>
                <div className="obs-mini-cell"><span className="obs-mini-lbl">COMPUTABLE</span><strong className="obs-mini-val">{latestComp.computable ? 'YES' : 'NO'}</strong></div>
              </div>
              {!latestComp.computable ? (
                <div style={{ padding: '12px 14px', background: '#fef2f2', border: '1px solid #f0b5b5', borderRadius: 4, marginBottom: 10 }}>
                  <strong className="mono" style={{ fontSize: 12, color: '#991b1b' }}>⊘ Forced argmax: NOT COMPUTABLE ({latestComp.not_computable_reason})</strong>
                  <p className="kpi-sub" style={{ margin: '4px 0 0' }}>{latestComp.forced_note}</p>
                </div>
              ) : (
                <table>
                  <thead><tr><th>Component</th><th>Forced Argmax (Demo)</th><th>Selective Policy</th></tr></thead>
                  <tbody>
                    {Object.keys(latestComp.selective_labels ?? {}).map((comp) => {
                      const fLbl = latestComp.forced_labels?.[comp] ?? '—';
                      const fConf = latestComp.forced_confidences?.[comp];
                      const sLbl = latestComp.selective_labels?.[comp] ?? 'UNKNOWN';
                      const diff = fLbl !== sLbl;
                      return (
                        <tr key={comp}>
                          <td className="mono">{comp}</td>
                          <td className="mono">
                            <div className="conf-bar-row">
                              <div className="conf-bar-track" style={{ maxWidth: 64 }}>
                                <div className="conf-bar-fill" style={{ width: `${Math.min(100, (fConf ?? 0) * 100)}%`, background: diff ? '#ff9100' : '#15803d' }} />
                              </div>
                              <span>{fLbl}{fConf != null ? ` (${(fConf * 100).toFixed(1)}%)` : ''}</span>
                            </div>
                          </td>
                          <td><span className={`pill ${sLbl === 'UNKNOWN' ? 'bad' : diff ? 'warn' : 'ok'}`}>{sLbl === 'UNKNOWN' ? '⊘ ' : '● '}{sLbl}</span></td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
              <p className="kpi-sub" style={{ marginTop: 10, marginBottom: 6 }}>{latestComp.forced_note}</p>
              {latestComp.operator_action && (
                <div style={{ padding: '8px 10px', background: latestComp.selective_abstain ? '#fff8eb' : '#f0fdf4', border: `1px solid ${latestComp.selective_abstain ? '#ebd094' : '#bbf7d0'}`, borderRadius: 4, fontSize: 12, marginBottom: 8 }}>
                  <strong>{latestComp.operator_action}</strong>
                </div>
              )}
              <p className="kpi-sub mono" style={{ marginBottom: 0 }}>
                reasons=[{(latestComp.selective_reason_codes ?? []).join(', ') || 'NONE'}] · {latestComp.disclaimer}
              </p>
            </>
          )}
        </div>

        {/* Durable Evidence & Deep Links */}
        <div className="dark-panel">
          <h3>
            Linked Evidence &amp; Advisory
            <span className="pill accent" style={{ marginLeft: 8 }}>{latestRun ? 'SHA-256 SEALED' : 'NO RUN'}</span>
          </h3>
          {!latestRun ? (
            <p style={{ color: '#a6a39a', fontSize: 13 }}>No durable scenario run linked yet. Click <strong>Run Scenario</strong> to execute genuine model inference.</p>
          ) : (
            <>
              <table>
                <tbody>
                  <tr><td className="mono">diagnostic_id</td><td className="mono">{latestRun.diagnostic_id ?? '—'}</td></tr>
                  <tr><td className="mono">alert_id</td><td className="mono">{latestRun.alert_id ?? 'none'}</td></tr>
                  <tr><td className="mono">model_id</td><td className="mono">{latestRun.model_id ?? '—'}</td></tr>
                  <tr><td className="mono">record_digest</td><td className="mono" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                    <span>{String(latestRun.record_digest || '').slice(0, 18)}…</span>
                    <button type="button" style={{ flexShrink: 0 }} className="repo-copy-btn" onClick={() => { void navigator.clipboard?.writeText(String(latestRun.record_digest || '')); setCopied(true); window.setTimeout(() => setCopied(false), 1500); }}>
                      {copied ? <Check size={11} /> : <Copy size={11} />} {copied ? 'Copied' : 'Copy'}
                    </button>
                  </td></tr>
                  <tr><td className="mono">report_digest</td><td className="mono">{reportDigest.slice(0, 18)}…</td></tr>
                  <tr><td className="mono">actuation_enabled</td><td className="mono" style={{ color: '#ff9100' }}>false</td></tr>
                </tbody>
              </table>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 12 }}>
                <button type="button" className="ca-btn on-dark sm" onClick={() => onJumpTab('investigate')}>04 Investigation →</button>
                <button type="button" className="ca-btn on-dark sm" onClick={() => onJumpTab('sensors')}>03 Sensors →</button>
                <button type="button" className="ca-btn on-dark sm" onClick={() => onJumpTab('alerts')}>05 Alerts →</button>
                <button type="button" className="ca-btn on-dark sm" onClick={() => onJumpTab('twin')}>10 Twin →</button>
                <button type="button" className="ca-btn on-dark sm" onClick={() => onJumpTab('incidents')}>11 Incidents →</button>
              </div>
            </>
          )}
        </div>
      </div>

      {/* Side-by-Side Session Comparison Matrix (1-Glance Judge Story) */}
      {runs.length > 0 && (
        <div className="paper-card">
          <div className="controls-row" style={{ justifyContent: 'space-between', marginBottom: 6 }}>
            <h3 style={{ margin: 0 }}>
              Session Scenario Comparison Matrix
              <span className="pill ok" style={{ marginLeft: 8 }}>{runs.length} run{runs.length === 1 ? '' : 's'}</span>
            </h3>
            <span className="kpi-sub mono" style={{ margin: 0 }}>side-by-side · same verified model · zero mock fallback</span>
          </div>
          <div style={{ overflowX: 'auto' }}>
            <table aria-label="Session scenario comparison matrix">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Scenario</th>
                  <th>Valid %</th>
                  <th>Min Conf</th>
                  <th>Forced Guess</th>
                  <th>Selective Outcome</th>
                  <th>Reasons</th>
                  <th>Digest</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((r, i) => {
                  const fc = r.summary?.forced_vs_selective;
                  const abst = Boolean(r.summary?.abstain);
                  const validPct = ((r.summary?.mean_valid_fraction ?? 0) * 100).toFixed(1);
                  const confPct = ((r.summary?.joint_min_confidence ?? 0) * 100).toFixed(1);
                  const forcedText = !fc
                    ? '—'
                    : !fc.computable
                      ? 'NOT COMPUTABLE'
                      : Object.entries(fc.forced_labels || {}).map(([k, v]) => `${k.split('_')[0]}=${v}`).join(' · ');
                  return (
                    <tr key={r.run_id}>
                      <td className="mono">{i + 1}</td>
                      <td className="mono" style={{ fontWeight: 600 }}>{r.scenario_id}</td>
                      <td className="mono">{validPct}%</td>
                      <td className="mono">{confPct}%</td>
                      <td className="mono" style={{ fontSize: 11, color: !fc?.computable ? '#991b1b' : '#5b5a56' }}>{forcedText}</td>
                      <td>
                        <span className={`pill ${abst ? 'bad' : 'ok'}`}>
                          {abst ? '⊘ UNKNOWN' : '● PREDICT'}
                        </span>
                      </td>
                      <td className="mono" style={{ fontSize: 10.5 }}>{(r.summary?.reason_codes || []).join(', ') || 'NONE'}</td>
                      <td className="mono" style={{ fontSize: 10.5 }}>{String(r.record_digest || '').slice(0, 10)}…</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Evidence-Grounded Rule-Based Assistant + Timeline */}
      <div className="grid-2" style={{ marginBottom: 0 }}>
        <div className="paper-card">
          <h3><span><MessageSquare size={14} style={{ verticalAlign: -2, marginRight: 6 }} />Evidence-Grounded Assistant</span><span className="pill sim">rule-based · local · no LLM</span></h3>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginBottom: 10 }}>
            {QUICK_QUESTIONS.map((q) => (
              <button key={q} type="button" className="ca-btn sm" disabled={!session} onClick={() => { setQuestion(q); void askCopilot(q); }}>{q}</button>
            ))}
          </div>
          <form className="controls-row" onSubmit={(e) => { e.preventDefault(); if (question.trim().length >= 2) void askCopilot(question); }}>
            <input aria-label="Ask evidence-grounded assistant" placeholder="Ask about this incident's evidence…" value={question} onChange={(e) => setQuestion(e.target.value)} style={{ flex: 1 }} />
            <button type="submit" className="ca-btn accent sm" disabled={!session || question.trim().length < 2}>Ask</button>
          </form>
          {assistantAns && (
            <div style={{ marginTop: 10, padding: '10px 12px', background: '#faf8f5', border: '1px solid var(--ghost-grey)', borderRadius: 4, fontSize: 12 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 6, marginBottom: 6 }}>
                <strong className="mono">{assistantAns.intent}</strong>
                <span className={`pill ${assistantAns.has_sufficient_evidence ? 'ok' : 'warn'}`}>{assistantAns.has_sufficient_evidence ? 'EVIDENCE-GROUNDED' : 'INSUFFICIENT / UNSUPPORTED'}</span>
              </div>
              <p style={{ margin: '0 0 6px' }}>{assistantAns.decision_summary}</p>
              {assistantAns.observed_evidence.length > 0 && (
                <p className="mono" style={{ fontSize: 11, color: '#5b5a56', margin: '0 0 6px' }}>{assistantAns.observed_evidence.join(' · ')}</p>
              )}
              <ul style={{ margin: '0 0 6px', paddingLeft: 18 }}>
                {assistantAns.suggested_checks.map((c) => <li key={c}>{c}</li>)}
              </ul>
              <div className="mono" style={{ fontSize: 10.5, color: '#737067' }}>{assistantAns.safety_note}</div>
            </div>
          )}
        </div>

        <div className="paper-card">
          <h3><span>Chronological Incident Timeline</span><span className="pill ok"><ShieldCheck size={11} /> {timeline.length} durable</span></h3>
          {timeline.length === 0 ? (
            <p className="kpi-sub">No persisted session events yet.</p>
          ) : (
            <ol className="audit-timeline" aria-label="Incident command center timeline">
              {timeline.map((ev) => (
                <li key={ev.event_id} className="audit-event">
                  <span className="audit-dot" aria-hidden="true" />
                  <div className="audit-body">
                    <div className="audit-head">
                      <span className="mono" style={{ fontWeight: 600, fontSize: 12 }}>{ev.event_type}</span>
                      <span className="pill ok">{ev.status}</span>
                    </div>
                    <div className="mono" style={{ fontSize: 10.5, color: '#737067' }}>{ev.timestamp}</div>
                    <div style={{ fontSize: 12, marginTop: 2 }}>{ev.detail}</div>
                  </div>
                </li>
              ))}
            </ol>
          )}
        </div>
      </div>

      {/* Discrete Risk / Coverage Research Explorer (MX-H09) */}
      <div className="paper-card">
        <div className="controls-row" style={{ justifyContent: 'space-between' }}>
          <h3 style={{ margin: 0 }}>Research Risk / Coverage Explorer <span className="pill sim">immutable artifact · UCI 447 (n={research?.total_cycles ?? 2205})</span></h3>
          {activePolicy && <span className={`pill ${activePolicy.promoted ? 'ok' : 'warn'}`}>{activePolicy.qualification}</span>}
        </div>
        {!research || !research.available ? (
          <p className="kpi-sub">{research?.reason || 'Evaluation artifact unavailable.'}</p>
        ) : (
          <>
            <p className="kpi-sub" style={{ marginTop: 6 }}>{research.protocol}</p>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginBottom: 12 }} role="group" aria-label="Select precomputed evaluation policy">
              {research.policies.map((p) => (
                <button key={p.id} type="button" className={`ca-btn sm ${selectedPolicyId === p.id ? 'accent' : ''}`} onClick={() => setSelectedPolicyId(p.id)}>
                  {p.label}
                </button>
              ))}
            </div>
            {activePolicy && (
              <div className="obs-mini-grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(120px, 1fr))' }}>
                <div className="obs-mini-cell"><span className="obs-mini-lbl">ACCEPTED / TOTAL</span><strong className="obs-mini-val">{activePolicy.accepted} / {activePolicy.total}</strong></div>
                <div className="obs-mini-cell"><span className="obs-mini-lbl">REJECTED</span><strong className="obs-mini-val">{activePolicy.rejected}</strong></div>
                <div className="obs-mini-cell"><span className="obs-mini-lbl">4-COMP ERRORS</span><strong className="obs-mini-val">{activePolicy.errors}</strong></div>
                <div className="obs-mini-cell"><span className="obs-mini-lbl">COVERAGE</span><strong className="obs-mini-val">{(activePolicy.coverage * 100).toFixed(2)}%</strong></div>
                <div className="obs-mini-cell"><span className="obs-mini-lbl">ACCEPTED ERROR</span><strong className="obs-mini-val">{(activePolicy.accepted_error * 100).toFixed(2)}%</strong></div>
                <div className="obs-mini-cell"><span className="obs-mini-lbl">MIN FOLD COV</span><strong className="obs-mini-val">{activePolicy.min_fold_coverage != null ? `${(activePolicy.min_fold_coverage * 100).toFixed(2)}%` : '—'}</strong></div>
              </div>
            )}
            <div style={{ height: 220, marginBottom: 10 }} aria-label="Discrete risk versus coverage scatter plot">
              <ResponsiveContainer width="100%" height="100%">
                <ScatterChart margin={{ top: 10, right: 20, bottom: 16, left: 6 }}>
                  <CartesianGrid stroke="#dedede" strokeDasharray="3 3" />
                  <XAxis type="number" dataKey="covPct" name="Coverage" unit="%" domain={[0, 45]} stroke="#5b5a56" fontSize={11} label={{ value: 'Coverage (%)', position: 'insideBottom', offset: -8, fontSize: 11, fill: '#5b5a56' }} />
                  <YAxis type="number" dataKey="errPct" name="Accepted Error" unit="%" domain={[0, 12]} stroke="#5b5a56" fontSize={11} label={{ value: '4-Comp Error (%)', angle: -90, position: 'insideLeft', fontSize: 11, fill: '#5b5a56' }} />
                  <Tooltip
                    cursor={{ strokeDasharray: '3 3' }}
                    formatter={(val: number, name: string) => [`${val.toFixed(2)}%`, name]}
                    labelFormatter={(_l, payload) => {
                      const d = payload?.[0]?.payload as { label?: string; accepted?: number; total?: number; errors?: number } | undefined;
                      return d ? `${d.label} (${d.accepted}/${d.total}, ${d.errors} err)` : '';
                    }}
                  />
                  <Scatter
                    name="Precomputed Policy"
                    data={research.policies.map((p) => ({
                      id: p.id,
                      label: p.label,
                      covPct: Number((p.coverage * 100).toFixed(2)),
                      errPct: Number((p.accepted_error * 100).toFixed(2)),
                      accepted: p.accepted,
                      total: p.total,
                      errors: p.errors,
                    }))}
                    isAnimationActive={false}
                    onClick={(pt) => { if (pt?.id) setSelectedPolicyId(String(pt.id)); }}
                  >
                    {research.policies.map((p) => (
                      <Cell
                        key={p.id}
                        fill={p.id === selectedPolicyId ? '#ff9100' : (p.id === 'reference_cal' ? '#232323' : '#737067')}
                        r={p.id === selectedPolicyId ? 8 : 6}
                      />
                    ))}
                  </Scatter>
                </ScatterChart>
              </ResponsiveContainer>
            </div>
            <p className="kpi-sub mono" style={{ marginBottom: 0 }}>
              <RefreshCw size={10} style={{ verticalAlign: -1 }} /> Source: <code>{research.source_artifact}</code> · {research.caveat}
            </p>
          </>
        )}
      </div>
    </div>
  );
}
