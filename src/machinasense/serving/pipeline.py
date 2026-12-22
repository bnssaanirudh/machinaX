"""End-to-end causal industrial telemetry-to-inference pipeline (C152).

Workflow:
  TelemetryEnvelopeV2 -> validation -> per-(tenant, asset) buffer -> completed window assembly
  -> DiagnosticService (scaling, anti-aliased resampling, QualityMonitor, calibration, UNKNOWN)
  -> persistent diagnostics record -> asset status update -> advisory alert (advisory_only=True).

Never uses future observations, never coerces unsupported asset types into hydraulic diagnosis,
and never leaks ground-truth target labels to the model.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import numpy as np

from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CHANNELS
from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.serving.diagnostic_service import DiagnosticService, ModelUnavailableError

_HYD_WINDOW_SAMPLES_MIN = 8  # minimum samples per channel to form an evaluable cycle window


class TelemetryInferencePipeline:
    """Thread-safe per-(tenant, asset) causal window assembler & advisory diagnostic runner."""

    def __init__(self, *, diagnostic_service: DiagnosticService, repo: Any) -> None:
        self.diag = diagnostic_service
        self.repo = repo
        self._lock = threading.RLock()
        # (tenant_id, asset_id) -> channel -> list[(device_time_s, sequence, value, quality_flags)]
        self._buffers: dict[tuple[str, str], dict[str, list[tuple[float, int, float | None, tuple[str, ...]]]]] = {}

    def ingest_envelope(self, env: TelemetryEnvelopeV2) -> dict[str, Any]:
        """Validate, persist idempotently, and buffer one telemetry sample without lookahead."""
        inserted = self.repo.insert_telemetry_idempotent(env)
        if not inserted:
            return {"accepted": True, "duplicate": True, "event_key": env.event_key()}
        with self._lock:
            buf = self._buffers.setdefault((env.tenant_id, env.asset_id), {})
            ch_list = buf.setdefault(env.sensor_id, [])
            ch_list.append((float(env.device_time_s), int(env.sequence), env.value, tuple(env.quality_flags)))
            # Sort strictly by causal device_time_s, sequence (out-of-order tolerated within window)
            ch_list.sort(key=lambda t: (t[0], t[1]))
            # Bound buffer per channel
            if len(ch_list) > 2000:
                del ch_list[:-2000]
        return {"accepted": True, "duplicate": False, "event_key": env.event_key()}

    def run_buffered_cycle(
        self,
        *,
        tenant_id: str,
        asset_id: str,
        sample_id: str,
        auth_mode: str = "jwt_hs256",
        compute_attribution: bool = True,
        min_samples_per_present_channel: int = _HYD_WINDOW_SAMPLES_MIN,
    ) -> dict[str, Any]:
        """Assemble currently buffered causal observations for (tenant, asset) and diagnose."""
        asset = self.repo.get_asset(tenant_id, asset_id)
        if asset is None:
            return {"status": "ASSET_NOT_FOUND", "tenant_id": tenant_id, "asset_id": asset_id}
        if asset["asset_type"] != "hydraulic_test_rig":
            return {
                "status": "UNSUPPORTED_ASSET_TYPE",
                "asset_type": asset["asset_type"],
                "detail": "Hydraulic CNN1D bundle supports only 'hydraulic_test_rig'; refusing fabricated diagnosis.",
            }
        with self._lock:
            buf = self._buffers.get((tenant_id, asset_id), {})
            if not buf:
                return {"status": "INSUFFICIENT_WINDOW", "present_channels": 0, "detail": "Buffer empty."}
            max_len = max((len(v) for v in buf.values()), default=0)
            if max_len < min_samples_per_present_channel:
                return {
                    "status": "INSUFFICIENT_WINDOW",
                    "max_channel_samples": max_len,
                    "required_min": min_samples_per_present_channel,
                    "detail": "Completed observation window not yet assembled.",
                }
            channels: dict[str, list[float | None]] = {}
            observed_until = 0.0
            for ch in HYDRAULIC_CHANNEL_ORDER:
                pts = buf.get(ch, [])
                if pts:
                    channels[ch] = [p[2] for p in pts]
                    observed_until = max(observed_until, pts[-1][0])
            # Clear consumed window only after successful snapshot
            self._buffers[(tenant_id, asset_id)] = {}

        return self.diagnose_and_persist(
            tenant_id=tenant_id,
            asset_id=asset_id,
            sample_id=sample_id,
            observed_until=observed_until,
            channels=channels,
            masks=None,
            dataset_id="uci_hydraulic_447",
            acquisition_type="recorded_telemetry",
            synthetic_or_demo=False,
            auth_mode=auth_mode,
            compute_attribution=compute_attribution,
        )

    def diagnose_and_persist(
        self,
        *,
        tenant_id: str,
        asset_id: str,
        sample_id: str,
        observed_until: float,
        channels: dict[str, list[float | None]],
        masks: dict[str, list[bool]] | None = None,
        dataset_id: str = "uci_hydraulic_447",
        acquisition_type: str = "real_lab_rig",
        synthetic_or_demo: bool = False,
        auth_mode: str = "jwt_hs256",
        model_id: str | None = None,
        compute_attribution: bool = True,
        actor_id: str = "pipeline",
    ) -> dict[str, Any]:
        """Run DiagnosticService, persist record + attribution, update asset status & alert."""
        asset = self.repo.get_asset(tenant_id, asset_id)
        if asset is None:
            raise LookupError(f"Asset '{asset_id}' not found in tenant '{tenant_id}'")
        if asset["asset_type"] != "hydraulic_test_rig":
            return {
                "status": "UNSUPPORTED_ASSET_TYPE",
                "asset_type": asset["asset_type"],
                "detail": "Hydraulic diagnostic bundle supports only 'hydraulic_test_rig'; refusing fabricated diagnosis.",
            }

        try:
            rec, extra = self.diag.diagnose(
                sample_id=sample_id,
                work_unit_id=asset_id,
                dataset_id=dataset_id,
                group_id="platform_v2",
                observed_until=observed_until,
                channels=channels,
                masks=masks,
                model_id=model_id,
                synthetic_or_demo=synthetic_or_demo,
                auth_mode=auth_mode,
                tenant_id=tenant_id,
                asset_id=asset_id,
                acquisition_type_override=acquisition_type,
                compute_attribution=compute_attribution,
            )
        except ModelUnavailableError:
            raise

        attr = extra.get("attribution")
        q_summary = extra.get("quality_summary", {})
        rec_dict = rec.model_dump(mode="json")
        rec_dict["quality"]["per_channel"] = q_summary.get("per_channel", {})
        saved = self.repo.save_diagnostic(
            tenant_id=tenant_id,
            asset_id=asset_id,
            record=rec_dict,
            attribution=attr,
        )

        # Derive conservative asset status strictly from calibrated prediction + abstention
        if rec.abstain or rec.quality.get("all_missing"):
            new_status = "UNKNOWN"
            alert_sev = "UNKNOWN"
            alert_reason = rec.reason_codes[0] if rec.reason_codes else "LOW_QUALITY_OR_CONF"
            alert_msg = f"Advisory abstention on {asset_id} ({sample_id}): {', '.join(rec.reason_codes) or 'UNKNOWN'}."
        else:
            # Check for non-optimal component predictions (advisory only)
            non_opt = []
            if rec.predicted_labels.get("cooler_condition") not in ("100", "UNKNOWN"):
                non_opt.append(f"cooler={rec.predicted_labels['cooler_condition']}")
            if rec.predicted_labels.get("valve_condition") not in ("100", "UNKNOWN"):
                non_opt.append(f"valve={rec.predicted_labels['valve_condition']}")
            if rec.predicted_labels.get("pump_leakage") not in ("0", "UNKNOWN"):
                non_opt.append(f"pump={rec.predicted_labels['pump_leakage']}")
            if non_opt:
                new_status = "WATCH" if float(rec.quality.get("joint_min_confidence", 0.0)) < 0.85 else "DEGRADED"
                alert_sev = new_status
                alert_reason = "COMPONENT_DEVIATION_ADVISORY"
                alert_msg = f"Cycle-end advisory on {asset_id} ({sample_id}): {', '.join(non_opt)} (not early warning)."
            else:
                new_status = "NORMAL"
                alert_sev = ""
                alert_reason = ""
                alert_msg = ""

        self.repo.update_asset_status(tenant_id, asset_id, new_status)
        created_alert = None
        if alert_sev:
            created_alert = self.repo.create_alert(tenant_id, asset_id, alert_sev, alert_reason, alert_msg)
            if hasattr(self.repo, "append_alert_audit"):
                self.repo.append_alert_audit(
                    tenant_id=tenant_id,
                    alert_id=created_alert["alert_id"],
                    actor_id=actor_id,
                    actor_role="system_advisory",
                    prev_state=None,
                    new_state="OPEN",
                    assignee=None,
                    review_note=f"Auto-created from diagnostic {saved['diagnostic_id']} ({rec.record_digest[:12]})",
                )

        return {
            "status": "DIAGNOSED",
            "diagnostic": saved,
            "asset_status": new_status,
            "alert_created": created_alert,
            "advisory_only": True,
            "actuation_enabled": False,
        }


def load_recorded_hydraulic_cycle(
    *,
    cycle_index: int | None = None,
    corrupt_mode: str | None = None,
    cache_path: Path = Path("data/raw/uci_hydraulic_447/parsed_cache.npz"),
    split_path: Path = Path("artifacts/runs/stage1_uci447_seed42/split_manifest.json"),
) -> dict[str, Any]:
    """Load ONE real held-out test cycle (zero labels read!) or deterministic synthetic fixture if absent."""
    if cache_path.is_file() and split_path.is_file():
        split = json.loads(split_path.read_text(encoding="utf-8"))
        test_ids = split["test_ids"]
        chosen_id = test_ids[0] if cycle_index is None else test_ids[cycle_index % len(test_ids)]
        raw_idx = int(chosen_id.rsplit("_c", 1)[1])
        cache = np.load(cache_path)
        channels: dict[str, list[float | None]] = {}
        masks: dict[str, list[bool]] = {}
        for ch in HYDRAULIC_CHANNEL_ORDER:
            x = np.asarray(cache[f"x_{ch}"][raw_idx], dtype=np.float32)
            m = np.asarray(cache[f"m_{ch}"][raw_idx], dtype=bool)
            # Downsample high-rate channels uniformly to <= 240 pts for fast API/UI transfer while preserving shape
            if x.size > 240:
                step = max(1, x.size // 240)
                x = x[::step][:240]
                m = m[::step][:240]
            channels[ch] = [None if not bool(mv) else float(round(float(xv), 5)) for xv, mv in zip(x, m, strict=True)]
            masks[ch] = [bool(mv) for mv in m]
        acq = "real_lab_rig"
        synth = False
        sample_id = chosen_id
    else:
        # Honest explicit synthetic fallback ONLY when raw UCI archive is absent (e.g. clean offline CI)
        rng = np.random.default_rng(42)
        channels = {}
        masks = {}
        for ch in HYDRAULIC_CHANNEL_ORDER:
            vals = (150.0 + rng.normal(0.0, 2.0, size=60)) if ch.startswith("PS") else (40.0 + rng.normal(0.0, 1.0, size=60))
            channels[ch] = [float(round(float(v), 4)) for v in vals]
            masks[ch] = [True] * 60
        acq = "synthetic_fixture"
        synth = True
        sample_id = "synthetic_hydraulic_fixture_c0000"

    if corrupt_mode == "all_missing":
        for ch in HYDRAULIC_CHANNEL_ORDER:
            channels[ch] = [None] * len(channels[ch])
            masks[ch] = [False] * len(masks[ch])
        acq = f"{acq}_corrupted_all_missing"
    elif corrupt_mode == "drop_6ch":
        for ch in ("PS1", "PS2", "PS3", "TS1", "VS1", "FS1"):
            channels[ch] = [None] * len(channels[ch])
            masks[ch] = [False] * len(masks[ch])
        acq = f"{acq}_corrupted_drop6"
    elif corrupt_mode == "flatline":
        for ch in HYDRAULIC_CHANNEL_ORDER:
            channels[ch] = [0.0] * len(channels[ch])
            masks[ch] = [True] * len(masks[ch])
        acq = f"{acq}_corrupted_flatline"

    return {
        "sample_id": sample_id,
        "dataset_id": "uci_hydraulic_447" if not synth else "fixture_hydraulic",
        "acquisition_type": acq,
        "synthetic_or_demo": synth or (corrupt_mode is not None),
        "sampling_rates": {ch: float(HYDRAULIC_CHANNELS[ch].sampling_rate_hz) for ch in HYDRAULIC_CHANNEL_ORDER},
        "channels": channels,
        "masks": masks,
        "corrupt_mode": corrupt_mode,
    }
