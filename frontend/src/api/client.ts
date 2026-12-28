export type OperatingMode = "CONNECTED_LIVE" | "RECORDED_REPLAY" | "SIMULATED_DEMO" | "OFFLINE_EXAMPLE";

export interface AuthUser {
  user_id: string;
  tenant_id: string;
  username: string;
  role: string;
}

export interface DiagnosticRecordBody {
  sample_id: string;
  work_unit_id: string;
  dataset_id: string;
  observed_until: number;
  model_id: string;
  model_hash: string;
  preprocessing_hash: string;
  calibration_hash: string;
  policy_version: string;
  prediction_time: string;
  component_probabilities: Record<string, Record<string, number>>;
  predicted_labels: Record<string, string>;
  uncertainty: Record<string, number>;
  quality: {
    all_missing: boolean;
    mean_valid_fraction: number;
    n_channels_flagged: number;
    joint_min_confidence: number;
    flags: string[];
    per_channel?: Record<string, { valid_fraction: number; flags?: string[] }>;
  };
  abstain: boolean;
  reason_codes: string[];
  evidence: { advisory_only?: boolean; not_early_warning?: boolean; synthetic_or_demo?: boolean; occlusion_computed?: boolean };
  latency_ms: number;
  record_digest: string;
  provenance: { acquisition_type: string; auth_mode?: string; tenant_id?: string; asset_id?: string };
}

export interface DiagnosticEnvelope {
  diagnostic_id: string;
  tenant_id: string;
  asset_id: string;
  acquisition_type: string;
  created_at: number;
  record: DiagnosticRecordBody;
  attribution: AttributionPayload | null;
}

export interface AttributionPayload {
  method: string;
  model_id: string;
  model_hash: string;
  causal_claim: boolean;
  note: string;
  sensors: Array<{ sensor: string; raw_delta_l1: number; normalized_weight: number; present: boolean }>;
}

export interface FleetAssetItem extends AssetItem {
  open_alerts: number;
  latest_diagnostic: DiagnosticEnvelope | null;
  last_telemetry_time_s: number | null;
  freshness_s: number | null;
  acquisition_type: string;
}

export interface AlertHistoryEntry {
  audit_id: string;
  alert_id: string;
  actor_id: string;
  actor_role: string;
  prev_state: string | null;
  new_state: string;
  assignee: string | null;
  review_note: string;
  created_at: number;
}

export interface ModelMeta {
  model_id: string;
  model_hash: string;
  preprocessing_hash: string;
  calibration_version: string;
  policy_version: string;
  acquisition_type: string;
  supported_asset_types: string[];
  verified: boolean;
}

export interface PrognosticsPayload {
  note: string;
  phm2012_full: {
    acquisition_type: string;
    metrics: Record<string, { mae_s: number; rmse_s: number; median_abs_err_s: number; phm2012_asymmetric_score: number }> | null;
    per_bearing_rf: Array<{ bearing: string; elapsed_s: number; actual_rul_s: number; pred_rul_s: number; error_s: number; a_i: number }> | null;
    early_warning: { detection_rate: number; median_lead_time_s: number; false_alert_rate_per_early_snapshot: number } | null;
  };
  cmapss_simulated: {
    acquisition_type: string;
    c156_corrected_early_warning: {
      bug_fixed: string;
      subsets: Record<string, {
        historical_pre_fix: { detection_rate: number; lead_time_median_cycles: number | null; false_alert_rate_per_healthy_cycle: number } | null;
        corrected_post_fix: { detection_rate: number; lead_time_median_cycles: number | null; false_alert_rate_per_healthy_cycle: number };
        sample_engine_trajectory: {
          engine_id: string;
          acquisition_type: string;
          warning_horizon_cycles: number;
          threshold: number;
          cycles: Array<{ cycle: number; causal_hazard_prob: number; retrospective_true_rul: number }>;
        } | null;
      }>;
    } | null;
  };
}

export interface ApiResult<T> {
  ok: boolean;
  status: number;
  data: T | null;
  error: string | null;
}

export interface OperatorFeedbackItem {
  feedback_id: string;
  diagnostic_id: string;
  actor_id: string;
  actor_role: string;
  verdict: "CONFIRMED" | "FALSE_POSITIVE" | "INCONCLUSIVE" | "SENSOR_FAULT";
  note: string;
  created_at: number;
}

export interface DriftChannelRow {
  channel: string;
  n_samples: number;
  ref_mean: number;
  ref_std: number;
  obs_mean: number;
  z_shift: number;
  std_ratio: number;
  out_of_3sigma_frac: number;
  status: string;
}

export interface DriftReport {
  status: string;
  reference_hash: string;
  max_abs_z_shift: number;
  n_shifted_channels: number;
  channels: DriftChannelRow[];
  note: string;
  model_id?: string;
}

export interface ReliabilityModeResult {
  mode: string;
  severity: number;
  seed: number;
  synthetic_perturbation: boolean;
  all_unknown: boolean;
  latency_p50_ms: number;
  latency_p95_ms: number;
  metrics: {
    n_samples: number;
    coverage: number;
    abstention_rate: number;
    mean_joint_confidence: number;
    mean_valid_fraction: number;
    aurc: number | null;
  };
}

export interface ReliabilityExperimentEnvelope {
  run_id: string;
  tenant_id: string;
  asset_id: string | null;
  fault_mode: string;
  seed: number;
  n_samples: number;
  record_digest: string;
  summary: {
    model_id: string;
    n_cycles: number;
    runtime_ms: number;
    modes: ReliabilityModeResult[];
  };
  created_at: number;
}

export async function apiRequest<T>(url: string, init?: RequestInit): Promise<ApiResult<T>> {
  try {
    const resp = await fetch(url, init);
    const raw = await resp.text();
    let parsed: unknown = null;
    try {
      parsed = raw ? JSON.parse(raw) : null;
    } catch {
      parsed = null;
    }
    if (!resp.ok) {
      const detail = parsed && typeof parsed === "object" && "detail" in parsed ? String((parsed as { detail: unknown }).detail) : `HTTP ${resp.status}`;
      return { ok: false, status: resp.status, data: null, error: detail };
    }
    return { ok: true, status: resp.status, data: parsed as T, error: null };
  } catch (err) {
    return { ok: false, status: 0, data: null, error: err instanceof Error ? err.message : "Network error" };
  }
}

export interface AssetItem {
  tenant_id: string;
  asset_id: string;
  asset_type: string;
  display_name: string;
  location: string;
  status: string;
}

export interface AlertItem {
  alert_id: string;
  asset_id: string;
  severity: string;
  state: string;
  reason_code: string;
  message: string;
  assignee: string | null;
  review_note: string;
  advisory_only: number | boolean;
  created_at: number;
}

export interface TelemetryPoint {
  sensor_id: string;
  device_time_s: number;
  unit: string;
  value: number | null;
  quality_flags: string[];
  acquisition_type: string;
}

export interface ResearchBundle {
  models: Array<{ name: string; family: string; macro_f1: number; std: number; exact_acc: number; notes: string }>;
  cmapss: Array<{ subset: string; engines: number; hgbr_rmse: number; scaled_cov: number; scaled_width: number; unscaled_width: number }>;
  ew_fd001?: { detection_rate: number; lead_time_median_cycles: number | null; false_alert_rate_per_healthy_cycle: number };
}

export const OFFLINE_VERIFIED_MODELS: ResearchBundle["models"] = [
  { name: "logistic_regression", family: "classical (UCI 447)", macro_f1: 0.8737, std: 0.0, exact_acc: 0.766, notes: "Retained top clean baseline" },
  { name: "gradient_boosting", family: "classical (UCI 447)", macro_f1: 0.8532, std: 0.0, exact_acc: 0.656, notes: "Strong tabular tree baseline" },
  { name: "random_forest", family: "classical (UCI 447)", macro_f1: 0.8423, std: 0.0153, exact_acc: 0.6489, notes: "3-seed robust" },
  { name: "xgboost", family: "classical (UCI 447)", macro_f1: 0.8365, std: 0.0021, exact_acc: 0.6336, notes: "Phase XII 3-seed check" },
  { name: "fusion_concat", family: "fusion v1.1 (UCI 447)", macro_f1: 0.8258, std: 0.0062, exact_acc: 0.5591, notes: "Top clean neural fusion" },
  { name: "fusion_quality_gated_v1.3", family: "fusion v1.3 (aug=0.30)", macro_f1: 0.8021, std: 0.0075, exact_acc: 0.5, notes: "Balanced shift & clean" },
  { name: "cnn1d_uci447@1.1.0", family: "deep MVP (20 ep)", macro_f1: 0.7616, std: 0.0, exact_acc: 0.461, notes: "Verified ONNX FP32 bundle (rollback target)" },
  { name: "compact_transformer_1d", family: "deep Phase XII (56.6k)", macro_f1: 0.6615, std: 0.0309, exact_acc: 0.4574, notes: "Beats 12-ep CNN/GRU/TCN" },
  { name: "patch_mae_ssl_probe", family: "train-only SSL probe", macro_f1: 0.6471, std: 0.0, exact_acc: 0.44, notes: "1,128 train cycles only" },
  { name: "gru", family: "deep MVP (12 ep)", macro_f1: 0.6403, std: 0.032, exact_acc: 0.3558, notes: "Recurrent comparator" },
  { name: "tcn", family: "deep MVP (12 ep)", macro_f1: 0.5082, std: 0.0459, exact_acc: 0.344, notes: "Causal dilated comparator" },
];

export const OFFLINE_CMAPSS: ResearchBundle["cmapss"] = [
  { subset: "FD001", engines: 100, hgbr_rmse: 19.86, scaled_cov: 0.95, scaled_width: 77.8, unscaled_width: 190.7 },
  { subset: "FD002", engines: 259, hgbr_rmse: 29.87, scaled_cov: 0.857, scaled_width: 71.0, unscaled_width: 153.9 },
  { subset: "FD003", engines: 100, hgbr_rmse: 20.9, scaled_cov: 0.94, scaled_width: 74.2, unscaled_width: 370.3 },
  { subset: "FD004", engines: 248, hgbr_rmse: 30.69, scaled_cov: 0.883, scaled_width: 91.3, unscaled_width: 178.1 },
];

export const OFFLINE_PHM2012_FULL = [
  { model: "random_forest", mae_s: 3610.8, rmse_s: 4831.0, med_ae_s: 2816.6, score: 0.1966, note: "Best official 11-bearing test score (3-seed mean 0.1734 ± 0.0265)" },
  { model: "hist_gbr", mae_s: 3889.1, rmse_s: 4705.6, med_ae_s: 2920.1, score: 0.1185, note: "Beats naive median-life baseline" },
  { model: "ridge", mae_s: 5868.0, rmse_s: 7767.7, med_ae_s: 5626.1, score: 0.1025, note: "Higher MAE than naive baseline" },
  { model: "naive_const_mean_rul", mae_s: 5552.3, rmse_s: 6092.7, med_ae_s: 7029.5, score: 0.0247, note: "Train-only constant baseline" },
  { model: "naive_median_life", mae_s: 3994.5, rmse_s: 4632.4, med_ae_s: 3030.0, score: 0.0214, note: "Train median life minus elapsed" },
];

export const OFFLINE_PADERBORN_9B = [
  { model: "logistic_regression", vib_f1: 0.5594, cur_f1: 0.3891, multi_f1: 0.6243, ece: 0.1246, note: "Untouched 8 real bearings (5/8=100%, 3/8 near 0%)" },
  { model: "compact_mlp", vib_f1: 0.4193, cur_f1: 0.4063, multi_f1: 0.5218, ece: 0.1687, note: "Top neural on Study A (Study B art→real 0.5737)" },
  { model: "random_forest", vib_f1: 0.4754, cur_f1: 0.4299, multi_f1: 0.3926, ece: 0.1691, note: "Study B vib-only reached 0.5944" },
  { model: "hist_gbr", vib_f1: 0.4838, cur_f1: 0.4375, multi_f1: 0.3778, ece: 0.2881, note: "Trails LR on unseen real bearings" },
  { model: "xgboost", vib_f1: 0.4639, cur_f1: 0.4644, multi_f1: 0.3755, ece: 0.1151, note: "Lowest ECE on Study A" },
];

export const OFFLINE_CWRU_DG = [
  { setting: "LOLO 0 HP", regime: "load_shift", macro_f1: 0.9891, note: "Recurring fault sizes (NOT unseen unit)" },
  { setting: "LOLO 1 HP", regime: "load_shift", macro_f1: 1.0, note: "Recurring fault sizes (NOT unseen unit)" },
  { setting: "LOLO 2 HP", regime: "load_shift", macro_f1: 1.0, note: "Recurring fault sizes (NOT unseen unit)" },
  { setting: "LOLO 3 HP", regime: "load_shift", macro_f1: 0.9984, note: "Recurring fault sizes (NOT unseen unit)" },
  { setting: "LODO held 0.007\"", regime: "severity", macro_f1: 0.956, note: "Spectral RF unseen diameter" },
  { setting: "LODO held 0.014\"", regime: "severity", macro_f1: 0.7465, note: "Spectral RF (+0.3072 vs raw CNN 0.4390)" },
];

export const HYDRAULIC_CHANNELS = [
  "PS1", "PS2", "PS3", "PS4", "PS5", "PS6",
  "EPS1", "FS1", "FS2", "TS1", "TS2", "TS3",
  "TS4", "VS1", "CE", "CP", "SE",
];

export interface FaultScenario {
  id: string;
  label: string;
  badge: string;
  desc: string;
  masked: string[];
  flagged: string[];
  confidence: number;
  validFraction: number;
  abstain: boolean;
  reasonCode: string;
  verdict: string;
  prediction: string;
}

export const FAULT_SCENARIOS: FaultScenario[] = [
  {
    id: "normal",
    label: "Normal Cycle",
    badge: "REAL TEST RECORD",
    desc: "All 17 multirate channels valid within train-calibrated physical bounds.",
    masked: [],
    flagged: [],
    confidence: 0.7238,
    validFraction: 1.0,
    abstain: false,
    reasonCode: "NONE",
    verdict: "ACCEPTED",
    prediction: "cooler=100 · valve=100 · pump=0",
  },
  {
    id: "missing_6",
    label: "6 Channels Dropped",
    badge: "ARTIFICIAL CORRUPTION",
    desc: "Packet drop across pressure & temperature banks; quality gate reweights remaining 11 channels.",
    masked: ["PS3", "PS4", "PS5", "TS2", "TS3", "FS2"],
    flagged: ["PS3", "PS4", "PS5", "TS2", "TS3", "FS2"],
    confidence: 0.562,
    validFraction: 0.647,
    abstain: true,
    reasonCode: "LOW_CALIBRATED_CONFIDENCE",
    verdict: "UNKNOWN",
    prediction: "ABSTAIN (below 0.60 gate)",
  },
  {
    id: "flatline",
    label: "Flatline / Stuck Sensor",
    badge: "ARTIFICIAL CORRUPTION",
    desc: "Primary pressure PS1, EPS1, TS1 and flow FS1 frozen at constant readout (zero variance).",
    masked: [],
    flagged: ["PS1", "EPS1", "TS1", "FS1", "PS2", "CE"],
    confidence: 0.418,
    validFraction: 0.647,
    abstain: true,
    reasonCode: "QUALITY_FLAG_RATIO_EXCEEDED",
    verdict: "UNKNOWN",
    prediction: "ABSTAIN (flagged ratio 0.35 > 0.30)",
  },
  {
    id: "noise",
    label: "Severe Drift + Noise",
    badge: "ARTIFICIAL CORRUPTION",
    desc: "Additive σ=0.5 noise + bias drift pushes raw context embeddings out of support.",
    masked: ["VS1"],
    flagged: ["PS1", "PS2", "TS1", "VS1", "EPS1", "CP", "SE"],
    confidence: 0.389,
    validFraction: 0.588,
    abstain: true,
    reasonCode: "OOD_QUALITY_AND_LOW_CONF",
    verdict: "UNKNOWN",
    prediction: "ABSTAIN (operator review required)",
  },
  {
    id: "all_missing",
    label: "All Sensors Missing",
    badge: "SAFETY INVARIANT",
    desc: "Total harness/gateway disconnect. Model is hard-wired to emit finite uniform entropy & UNKNOWN.",
    masked: HYDRAULIC_CHANNELS,
    flagged: HYDRAULIC_CHANNELS,
    confidence: 0.0,
    validFraction: 0.0,
    abstain: true,
    reasonCode: "ALL_CHANNELS_MISSING",
    verdict: "UNKNOWN",
    prediction: "MANDATORY ABSTENTION",
  },
];

export const QUALIFICATION_FACTS = [
  { value: "42,568", label: "Synthetic readings · 5h 12m partial checkpoint (not plant)" },
  { value: "313/313", label: "Diagnostic cycles with matched SHA-256 digests" },
  { value: "5", label: "Restart boundaries exercised · SQLite integrity OK" },
  { value: "211/228", label: "Register DONE (16 PARTIAL · 1 BLOCKED · RC4)" },
];

export interface RepoSnippet {
  path: string;
  tag: string;
  summary: string;
  code: string;
}

export const REPO_SNIPPETS: RepoSnippet[] = [
  {
    path: "src/machinasense/serving/platform_api.py",
    tag: "Fail-Closed Production Factory",
    summary: "Refuses silent SQLite fallback or weak JWT secrets in production mode.",
    code: `def create_platform_app_from_env() -> FastAPI:
    """ASGI --factory entrypoint for production containers."""
    env_name = os.environ.get("MACHINASENSE_ENV", "production")
    seed_flag = os.environ.get("MACHINASENSE_SEED_DEMO", "0").lower() in {"1", "true", "yes"}
    return create_platform_app(
        environment=env_name,
        seed_demo_tenant=seed_flag if env_name.lower() == "production" else None,
    )

@app.get("/ready")
def ready(response: Response) -> dict[str, Any]:
    ok = bool(repo.ping())
    if not ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "not_ready", "backend_kind": backend_kind}
    return {"status": "ready", "backend_kind": backend_kind, "actuation_enabled": False}`,
  },
  {
    path: "src/machinasense/storage/pg_repository.py",
    tag: "TimescaleDB Idempotent Storage",
    summary: "Explicit to_timestamp(ingest_time_s) guarantees conflict deduplication across transactions.",
    code: `INSERT INTO telemetry_points (
  tenant_id, asset_id, sensor_id, sequence,
  device_time_s, ingest_time, unit, value,
  source_protocol, acquisition_type, quality_flags_json
)
VALUES (%s, %s, %s, %s, %s, to_timestamp(%s), %s, %s, %s, %s, %s::jsonb)
ON CONFLICT DO NOTHING;

-- Verified live on timescale/timescaledb:2.17.2-pg16 (CI 50760641070)
-- Fresh-DB backup/restore: pg_dump -Fc -> pre_restore -> pg_restore -> post_restore`,
  },
  {
    path: "infra/mosquitto/acl.conf",
    tag: "Read-Only Industrial ACL",
    summary: "Subscriber may ONLY read telemetry; publishing commands is rejected by the broker.",
    code: `# Read-only subscriber ACL (C103 verified live on eclipse-mosquitto:2.0.20)
user machina_reader
topic read machinasense/readonly/#

# Isolated simulation publisher for CI/replay testing only
user machina_sim_pub
topic write machinasense/readonly/#

# Negative CI tests PASS:
#   anonymous connect   -> CONNACK != 0 (rejected)
#   machina_reader pub  -> blocked (accepted_total == 0)`,
  },
  {
    path: "artifacts/qualification/qual_20261221_f01_f25/manifest.json",
    tag: "Reproducible Qualification Manifest",
    summary: "Immutable run ID, exact 4-scope counts, SHA-256 verification, zero confidential IP.",
    code: `{
  "run_id": "qual_20261221_f01_f25",
  "version": "0.3.0-rc1",
  "baseline_origin_main": "67fb4bf",
  "remote_ci_runs_verified_on_67fb4bf": [50760641046, 50760641070],
  "counts": {
    "C01_C60":  { "DONE": 60 },
    "C01_C100": { "DONE": 96, "PARTIAL": 3, "BLOCKED": 1 },
    "C101_C150":{ "DONE": 38, "PARTIAL": 12 },
    "C01_C150": { "DONE": 134, "PARTIAL": 15, "BLOCKED": 1 }
  },
  "historical_v030_intact": true,
  "confidential_ip_excluded": true
}`,
  },
  {
    path: "scripts/run_f09_phm2012_full.py",
    tag: "Full IEEE PHM 2012 Benchmark",
    summary: "Zero-leakage 6 Learning_set -> 11 Test_set bearings with causal early-warning scoring.",
    code: `# Official IEEE PHM 2012 asymmetric score (4x harsher for late over-prediction)
def _phm2012_score(actual_s: list[float], pred_s: list[float]):
    for act, pred in zip(actual_s, pred_s, strict=True):
        er = 100.0 * (act - pred) / max(act, 1e-9)
        a_i = math.exp(-math.log(0.5) * (er / 5.0)) if er <= 0 else math.exp(math.log(0.5) * (er / 20.0))
    # random_forest: MAE=3610.8s, score=0.1966 (vs naive median-life 0.0214)
    # early warning: 10/11 (90.91%) detected, median lead 45.0s, FA 0.0030`,
  },
];

export async function tryFetchJSON<T>(url: string, init?: RequestInit): Promise<T | null> {
  try {
    const r = await fetch(url, init);
    if (!r.ok) return null;
    return (await r.json()) as T;
  } catch {
    return null;
  }
}
