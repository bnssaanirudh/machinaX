import { useEffect, useState } from 'react';
import { Download } from 'lucide-react';
import { apiRequest } from '../api/client';

export interface IncidentRecord {
  incident_id: string;
  asset_id: string;
  diagnostic_id: string | null;
  alert_id: string | null;
  severity: string;
  state: string;
  approved_by: string | null;
  record_digest: string;
  advisory: {
    policy_state: string;
    recommended_inspection_steps: string[];
    limitations: string[];
    auto_work_order_created: boolean;
    actuation_enabled: boolean;
  };
  created_at: number;
}

interface Props {
  jwtToken: string | null;
  assetId: string;
  canApprove: boolean;
  isOperator: boolean;
}

function downloadJson(name: string, obj: unknown) {
  const blob = new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}

export function IncidentsView({ jwtToken, assetId, canApprove, isOperator }: Props) {
  const [incidents, setIncidents] = useState<IncidentRecord[]>([]);
  const [maintNote, setMaintNote] = useState<string>('');
  const [maintList, setMaintList] = useState<Array<{ record_id: string; note: string; author: string }>>([]);
  const [msg, setMsg] = useState<string | null>(null);

  const load = async () => {
    if (!jwtToken) return;
    const [incRes, mRes] = await Promise.all([
      apiRequest<{ incidents: IncidentRecord[] }>('/v2/incidents', { headers: { Authorization: `Bearer ${jwtToken}` } }),
      assetId
        ? apiRequest<{ records: Array<{ record_id: string; note: string; author: string }> }>(`/v2/maintenance/${encodeURIComponent(assetId)}`, { headers: { Authorization: `Bearer ${jwtToken}` } })
        : Promise.resolve({ ok: false, status: 0, data: null, error: null }),
    ]);
    if (incRes.ok && incRes.data) setIncidents(incRes.data.incidents);
    if (mRes.ok && mRes.data) setMaintList(mRes.data.records);
  };

  useEffect(() => {
    void load();
  }, [jwtToken, assetId]);

  const createInc = async () => {
    if (!jwtToken || !assetId) return;
    const res = await apiRequest<IncidentRecord>('/v2/incidents', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${jwtToken}` },
      body: JSON.stringify({ asset_id: assetId }),
    });
    if (res.ok && res.data) {
      setMsg(`Created incident ${res.data.incident_id} (digest=${res.data.record_digest.slice(0, 12)}…)`);
      void load();
    } else setMsg(`ERROR: ${res.error}`);
  };

  const approveAndExport = async (incId: string) => {
    if (!jwtToken) return;
    const res = await apiRequest<{ incident: IncidentRecord; cmms_export: unknown }>(`/v2/incidents/${encodeURIComponent(incId)}/approve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${jwtToken}` },
      body: JSON.stringify({ human_approved: true, export_cmms: true }),
    });
    if (res.ok && res.data) {
      setMsg(`Approved ${incId}; exported advisory CMMS JSON (auto_work_order_created=false).`);
      downloadJson(`cmms_${incId}.json`, res.data.cmms_export);
      void load();
    } else setMsg(`ERROR: ${res.error}`);
  };

  const saveMaint = async () => {
    if (!jwtToken || !assetId || maintNote.trim().length < 3) return;
    const res = await apiRequest(`/v2/maintenance/${encodeURIComponent(assetId)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${jwtToken}` },
      body: JSON.stringify({ note: maintNote.trim() }),
    });
    if (res.ok) {
      setMaintNote('');
      void load();
    } else setMsg(`ERROR: ${res.error}`);
  };

  if (!jwtToken) {
    return (
      <div className="paper-card">
        <h3><span>Incident Timeline &amp; Maintenance Advisory</span><span className="pill sim">connect /v2</span></h3>
        <p className="kpi-sub">Connect to <code>/v2</code> API to review persistent incidents, human-approved CMMS advisory exports, and maintenance history.</p>
      </div>
    );
  }

  return (
    <div className="grid-2 tab-panel-enter">
      <div className="paper-card">
        <div className="controls-row" style={{ justifyContent: 'space-between' }}>
          <h3 style={{ margin: 0 }}>Incident &amp; Advisory Workflow</h3>
          {isOperator && assetId && (
            <button type="button" className="ca-btn accent sm" onClick={() => void createInc()}>Generate Advisory Incident</button>
          )}
        </div>
        <div className="hitl-steps" style={{ gap: 6, fontSize: 11.5 }} aria-label="Human-in-the-loop incident lifecycle">
          <span className={`hitl-step ${incidents.length > 0 ? 'done' : ''}`}>1 · Generated</span>
          <span className="hitl-arrow" aria-hidden="true">→</span>
          <span className={`hitl-step ${incidents.some((i) => i.state === 'OPEN') ? 'active' : ''}`}>2 · Awaiting Review</span>
          <span className="hitl-arrow" aria-hidden="true">→</span>
          <span className={`hitl-step ${incidents.some((i) => i.state === 'REVIEWED') ? 'done' : ''}`}>3 · Reviewed</span>
        </div>
        {msg && <p className="kpi-sub mono" role="status">{msg}</p>}
        {incidents.length === 0 ? (
          <p className="kpi-sub">No incidents persisted yet. Replay a corrupted cycle or click <strong>Generate Advisory Incident</strong>.</p>
        ) : (
          <table>
            <thead><tr><th>Incident</th><th>Sev / State</th><th>Inspection Steps</th><th>Action</th></tr></thead>
            <tbody>
              {incidents.map((inc) => (
                <tr key={inc.incident_id}>
                  <td className="mono">{inc.incident_id}<br /><span style={{ fontSize: 10 }}>{inc.asset_id}</span></td>
                  <td><span className={`pill ${inc.severity === 'UNKNOWN' ? 'bad' : 'warn'}`}>{inc.severity}</span><br /><span className="mono" style={{ fontSize: 10 }}>{inc.state}</span></td>
                  <td style={{ fontSize: 11 }}>{inc.advisory.recommended_inspection_steps[0] ?? '—'}</td>
                  <td style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                    <button type="button" className="ca-btn sm" disabled={!canApprove || inc.state === 'REVIEWED'} onClick={() => void approveAndExport(inc.incident_id)}>Approve &amp; CMMS</button>
                    <button type="button" className="ca-btn sm" onClick={() => downloadJson(`incident_${inc.incident_id}.json`, inc)}><Download size={11} /></button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="kpi-sub" style={{ marginBottom: 0 }}>Advisory only · <code>auto_work_order_created=false</code> · <code>actuation_enabled=false</code>.</p>
      </div>

      <div className="paper-card">
        <h3><span>Durable Maintenance Log — <span className="mono">{assetId}</span></span><span className="pill ok">persisted</span></h3>
        <div className="controls-row">
          <input aria-label="Maintenance note" placeholder="inspection / maintenance note" value={maintNote} onChange={(e) => setMaintNote(e.target.value)} disabled={!isOperator} style={{ flex: 1 }} />
          <button type="button" className="ca-btn sm" disabled={!isOperator} onClick={() => void saveMaint()}>Log</button>
        </div>
        {maintList.length === 0 ? (
          <p className="kpi-sub">No maintenance notes recorded for <code>{assetId}</code>.</p>
        ) : (
          <table>
            <thead><tr><th>Author</th><th>Note</th></tr></thead>
            <tbody>
              {maintList.map((m) => (
                <tr key={m.record_id}>
                  <td className="mono">{m.author}</td>
                  <td style={{ fontSize: 12 }}>{m.note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
