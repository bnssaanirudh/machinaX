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
  { name: "fusion_concat", family: "fusion v1.1 (UCI 447)", macro_f1: 0.8258, std: 0.0062, exact_acc: 0.5591, notes: "Top clean neural fusion" },
  { name: "fusion_quality_gated_v1.3", family: "fusion v1.3 (aug=0.30)", macro_f1: 0.8021, std: 0.0075, exact_acc: 0.5, notes: "Balanced shift & clean" },
  { name: "fusion_mask_only", family: "fusion v1.1", macro_f1: 0.7449, std: 0.0131, exact_acc: 0.4917, notes: "Mask-only comparator" },
  { name: "cnn1d_uci447@1.1.0", family: "deep MVP (20 ep)", macro_f1: 0.7616, std: 0.0, exact_acc: 0.461, notes: "Active ONNX/PT bundle" },
  { name: "gru", family: "deep MVP (12 ep)", macro_f1: 0.6403, std: 0.032, exact_acc: 0.3558, notes: "Recurrent comparator" },
  { name: "tcn", family: "deep MVP (12 ep)", macro_f1: 0.5082, std: 0.0459, exact_acc: 0.344, notes: "Causal dilated comparator" },
];

export const OFFLINE_CMAPSS: ResearchBundle["cmapss"] = [
  { subset: "FD001", engines: 100, hgbr_rmse: 19.86, scaled_cov: 0.95, scaled_width: 77.8, unscaled_width: 190.7 },
  { subset: "FD002", engines: 259, hgbr_rmse: 29.87, scaled_cov: 0.857, scaled_width: 71.0, unscaled_width: 153.9 },
  { subset: "FD003", engines: 100, hgbr_rmse: 20.9, scaled_cov: 0.94, scaled_width: 74.2, unscaled_width: 370.3 },
  { subset: "FD004", engines: 248, hgbr_rmse: 30.69, scaled_cov: 0.883, scaled_width: 91.3, unscaled_width: 178.1 },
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
