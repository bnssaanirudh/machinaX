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
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any

import numpy as np

from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CHANNELS
from machinasense.hashing import sha256_canonical
from machinasense.reliability.drift import compute_channel_drift
from machinasense.reliability.policy import ReliabilityAwarePolicy
from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.serving.diagnostic_service import DiagnosticService, ModelUnavailableError

_HYD_WINDOW_SAMPLES_MIN = 8  # minimum samples per channel to form an evaluable cycle window
_BAD_QUALITY_FLAGS = frozenset({"MISSING", "MISSING_VALUE", "CORRUPTED", "CORRUPTED_FLATLINE", "BAD_QUALITY", "SATURATED_BAD"})


class TelemetryInferencePipeline:
    """Thread-safe per-(tenant, asset) causal window assembler & advisory diagnostic runner."""

    def __init__(
        self,
        *,
        diagnostic_service: DiagnosticService,
        repo: Any,
        max_future_skew_s: float = 5.0,
        max_window_span_s: float = 120.0,
        allowed_lateness_s: float = 10.0,
        hydraulic_cycle_duration_s: float = 60.0,
        max_samples_per_channel: int = 2000,
        reliability_policy: ReliabilityAwarePolicy | None = None,
    ) -> None:
        self.diag = diagnostic_service
        self.repo = repo
        self.max_future_skew_s = max_future_skew_s
        self.max_window_span_s = max_window_span_s
        self.allowed_lateness_s = allowed_lateness_s
        self.hydraulic_cycle_duration_s = hydraulic_cycle_duration_s
        self.max_samples_per_channel = max_samples_per_channel
        self.reliability_policy = reliability_policy or ReliabilityAwarePolicy()
        self._lock = threading.RLock()
        self._asset_locks: dict[tuple[str, str], threading.Lock] = {}
        self._stats: dict[tuple[str, str], dict[str, int]] = {}
        self._last_arrivals: dict[tuple[str, str, str], tuple[float, int]] = {}

    def _asset_lock(self, key: tuple[str, str]) -> threading.Lock:
        with self._lock:
            lk = self._asset_locks.get(key)
            if lk is None:
                lk = threading.Lock()
                self._asset_locks[key] = lk
            return lk

    def _stat_bucket(self, key: tuple[str, str]) -> dict[str, int]:
        return self._stats.setdefault(key, {"duplicates": 0, "out_of_order": 0, "rejected_future": 0, "late_dropped": 0})

    def ingest_envelope(self, env: TelemetryEnvelopeV2) -> dict[str, Any]:
        """Validate, reject future-timestamped or watermark-expired events, persist idempotently, and buffer causally."""
        key = (env.tenant_id, env.asset_id)
        if float(env.device_time_s) > float(env.ingest_time_s) + self.max_future_skew_s:
            with self._lock:
                self._stat_bucket(key)["rejected_future"] += 1
            return {
                "accepted": False,
                "duplicate": False,
                "rejected_reason": "FUTURE_TIMESTAMP_EXCEEDS_SKEW",
                "event_key": env.event_key(),
            }
        last_end = self.repo.get_asset_watermark(env.tenant_id, env.asset_id)
        with self._lock:
            if last_end is not None and float(env.device_time_s) <= last_end - self.allowed_lateness_s:
                self._stat_bucket(key)["late_dropped"] += 1
                return {
                    "accepted": False,
                    "duplicate": False,
                    "rejected_reason": "LATE_BEHIND_WATERMARK",
                    "watermark_s": round(last_end - self.allowed_lateness_s, 3),
                    "event_key": env.event_key(),
                }
        stream_pending = env.sensor_id in HYDRAULIC_CHANNELS and (last_end is None or last_end == 0 or float(env.device_time_s) > last_end)
        inserted = self.repo.insert_telemetry_idempotent(env, stream_pending=stream_pending)
        if not inserted:
            with self._lock:
                self._stat_bucket(key)["duplicates"] += 1
            return {"accepted": True, "duplicate": True, "event_key": env.event_key()}
        with self._lock:
            arrival_key = (env.tenant_id, env.asset_id, env.sensor_id)
            item = (float(env.device_time_s), int(env.sequence))
            prev = self._last_arrivals.get(arrival_key)
            if prev is not None and item < prev:
                self._stat_bucket(key)["out_of_order"] += 1
            self._last_arrivals[arrival_key] = max(prev or item, item)
        return {"accepted": True, "duplicate": False, "event_key": env.event_key(), "queued_for_inference": stream_pending}

    def run_buffered_cycle(
        self,
        *,
        tenant_id: str,
        asset_id: str,
        sample_id: str,
        auth_mode: str = "jwt_hs256",
        compute_attribution: bool = True,
        min_samples_per_present_channel: int = _HYD_WINDOW_SAMPLES_MIN,
        min_present_channels: int = 1,
        require_full_duration: bool = False,
        min_cycle_duration_s: float | None = None,
    ) -> dict[str, Any]:
        """Assemble currently buffered causal observations for (tenant, asset) and diagnose.

        Enforces per-asset mutual exclusion (prevents concurrent double-inference of the same
        window), watermark advancement, idempotent window_id deduplication, optional 60-second
        hydraulic cycle duration contract, and snapshot-before-clear persistence recovery.
        """
        asset = self.repo.get_asset(tenant_id, asset_id)
        if asset is None:
            return {"status": "ASSET_NOT_FOUND", "tenant_id": tenant_id, "asset_id": asset_id}
        if asset["asset_type"] != "hydraulic_test_rig":
            return {
                "status": "UNSUPPORTED_ASSET_TYPE",
                "asset_type": asset["asset_type"],
                "detail": "Hydraulic CNN1D bundle supports only 'hydraulic_test_rig'; refusing fabricated diagnosis.",
            }
        key = (tenant_id, asset_id)
        with self._asset_lock(key):
            owner = f"pipeline_{uuid.uuid4().hex}"
            acquired, lease = self.repo.acquire_asset_lease(tenant_id, asset_id, owner, ttl_s=120.0)
            if not acquired:
                return {"status": "LEASE_HELD", "asset_id": asset_id}
            try:
                return self._run_owned_cycle(
                    tenant_id=tenant_id, asset_id=asset_id, sample_id=sample_id, auth_mode=auth_mode,
                    compute_attribution=compute_attribution, min_samples_per_present_channel=min_samples_per_present_channel,
                    min_present_channels=min_present_channels, require_full_duration=require_full_duration,
                    min_cycle_duration_s=min_cycle_duration_s, owner=owner, lease=lease,
                )
            finally:
                self.repo.release_asset_lease(tenant_id, asset_id, owner)

    def _run_owned_cycle(
        self, *, tenant_id: str, asset_id: str, sample_id: str, auth_mode: str, compute_attribution: bool,
        min_samples_per_present_channel: int, min_present_channels: int, require_full_duration: bool,
        min_cycle_duration_s: float | None, owner: str, lease: dict[str, Any],
    ) -> dict[str, Any]:
        key = (tenant_id, asset_id)
        # Rebuild from durable stream rows, including events ingested by another process.
        events, pending_total = self.repo.pending_stream_events(tenant_id, asset_id, self.max_samples_per_channel)
        buf: dict[str, list[tuple[float, int, float | None, tuple[str, ...]]]] = {}
        source_by_key: dict[tuple[str, int], str] = {}
        for env in events:
            if float(env.device_time_s) <= float(lease["watermark_time_s"]) and float(lease["watermark_time_s"]) > 0:
                continue
            if env.sensor_id in HYDRAULIC_CHANNELS:
                buf.setdefault(env.sensor_id, []).append(
                    (float(env.device_time_s), int(env.sequence), env.value, tuple(env.quality_flags)),
                )
                source_by_key[(env.sensor_id, int(env.sequence))] = env.acquisition_type
        for pts in buf.values():
            pts.sort(key=lambda t: (t[0], t[1]))
        with self._lock:
            if not buf:
                return {"status": "INSUFFICIENT_WINDOW", "present_channels": 0, "detail": "Buffer empty."}

            latest_t = max((pts[-1][0] for pts in buf.values() if pts), default=0.0)
            cutoff_t = latest_t - self.max_window_span_s
            channels: dict[str, list[float | None]] = {}
            masks: dict[str, list[bool]] = {}
            ch_counts: dict[str, int] = {}
            window_start_s: float | None = None
            window_end_s = latest_t
            quality_masked_count = 0
            stale_trimmed_count = 0
            consumed_keys: dict[str, set[tuple[float, int]]] = {}

            for ch in HYDRAULIC_CHANNEL_ORDER:
                raw_pts = buf.get(ch, [])
                if not raw_pts:
                    continue
                pts = [p for p in raw_pts if p[0] >= cutoff_t]
                stale_trimmed_count += len(raw_pts) - len(pts)
                if not pts:
                    continue
                vals_out: list[float | None] = []
                mask_out: list[bool] = []
                for p in pts:
                    val = p[2]
                    bad_flag = any(f.upper() in _BAD_QUALITY_FLAGS for f in p[3])
                    is_ok = (val is not None) and (not bad_flag)
                    if bad_flag and val is not None:
                        quality_masked_count += 1
                    vals_out.append(float(val) if (is_ok and val is not None) else None)
                    mask_out.append(is_ok)
                channels[ch] = vals_out
                masks[ch] = mask_out
                ch_counts[ch] = len(pts)
                window_start_s = pts[0][0] if window_start_s is None else min(window_start_s, pts[0][0])
                consumed_keys[ch] = {(p[0], p[1]) for p in pts}

            max_len = max(ch_counts.values(), default=0)
            span_s = max(0.0, float(window_end_s - (window_start_s if window_start_s is not None else window_end_s)))
            req_dur = min_cycle_duration_s if min_cycle_duration_s is not None else (self.hydraulic_cycle_duration_s if require_full_duration else 0.0)
            if len(ch_counts) < min_present_channels or max_len < min_samples_per_present_channel:
                return {
                    "status": "INSUFFICIENT_WINDOW",
                    "present_channels": len(ch_counts),
                    "required_min_channels": min_present_channels,
                    "max_channel_samples": max_len,
                    "required_min": min_samples_per_present_channel,
                    "window_span_s": round(span_s, 3),
                    "detail": "Completed observation window not yet assembled.",
                }
            if req_dur > 0.0 and span_s < req_dur - 1e-3:
                return {
                    "status": "INCOMPLETE_CYCLE_DURATION",
                    "window_span_s": round(span_s, 3),
                    "required_duration_s": req_dur,
                    "present_channels": len(ch_counts),
                    "detail": f"Refusing to label {span_s:.1f}s observation as a completed {req_dur:.1f}s hydraulic cycle (C174).",
                }

            window_id = f"win_{sha256_canonical({'tenant_id': tenant_id, 'asset_id': asset_id, 'start': round(float(window_start_s or 0.0), 3), 'end': round(float(window_end_s), 3), 'event_keys': {ch: sorted(keys) for ch, keys in consumed_keys.items()}})[:16]}"
            st_snap = dict(self._stat_bucket(key))

        win_meta: dict[str, Any] = {
            "window_id": window_id,
            "requested_sample_id": sample_id,
            "fencing_token": int(lease["fencing_token"]),
            "pending_snapshot_total": pending_total,
            "pending_over_capacity": max(0, pending_total - len(events)),
            "window_start_s": round(float(window_start_s or 0.0), 6),
            "window_end_s": round(float(window_end_s), 6),
            "window_span_s": round(span_s, 6),
            "watermark_s": round(float(window_end_s - self.allowed_lateness_s), 6),
            "hydraulic_contract_s": self.hydraulic_cycle_duration_s,
            "meets_60s_contract": span_s >= self.hydraulic_cycle_duration_s - 1e-3,
            "present_channels": len(ch_counts),
            "channel_counts": ch_counts,
            "sampling_rates_hz": {ch: float(HYDRAULIC_CHANNELS[ch].sampling_rate_hz) for ch in ch_counts},
            "out_of_order_count": st_snap["out_of_order"],
            "duplicates_dropped": st_snap["duplicates"],
            "rejected_future_count": st_snap["rejected_future"],
            "late_dropped_count": st_snap.get("late_dropped", 0),
            "stale_trimmed_count": stale_trimmed_count,
            "quality_masked_count": quality_masked_count,
        }

        # Preserve provenance: any simulated input keeps this window out of real-field claims.
        selected_sources = {source_by_key[(ch, seq)] for ch, keys in consumed_keys.items() for _, seq in keys}
        synthetic = any(src not in {"real_lab_rig", "real_field_device"} for src in selected_sources)
        acquisition = "synthetic_fixture" if synthetic else "recorded_telemetry"
        # No pending rows are acknowledged until the complete fenced write commits.
        result = self.diagnose_and_persist(
            tenant_id=tenant_id,
            asset_id=asset_id,
            sample_id=window_id,
            observed_until=window_end_s,
            channels=channels,
            masks=masks,
            dataset_id="uci_hydraulic_447",
            acquisition_type=acquisition,
            synthetic_or_demo=synthetic,
            auth_mode=auth_mode,
            compute_attribution=compute_attribution,
            window_metadata=win_meta,
            fence=(owner, int(lease["fencing_token"]), window_id, pending_total),
        )

        if result["status"] == "DIAGNOSED":
            with self._lock:
                self._stats[key] = {"duplicates": 0, "out_of_order": 0, "rejected_future": 0, "late_dropped": 0}
        return result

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
        window_metadata: dict[str, Any] | None = None,
        fence: tuple[str, int, str, int] | None = None,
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

        # C221: ALWAYS sync shared active-model generation on normal inference paths
        # (no dependency on callers hitting GET /v2/registry/models first!).
        eff_model_id = model_id
        reg_gen: int | None = None
        if eff_model_id is None and hasattr(self.diag, "sync_active_from_store"):
            eff_model_id, reg_gen = self.diag.sync_active_from_store(self.repo)
        try:
            rec, extra = self.diag.diagnose(
                sample_id=sample_id,
                work_unit_id=asset_id,
                dataset_id=dataset_id,
                group_id="platform_v2",
                observed_until=observed_until,
                channels=channels,
                masks=masks,
                model_id=eff_model_id,
                synthetic_or_demo=synthetic_or_demo,
                auth_mode=auth_mode,
                tenant_id=tenant_id,
                asset_id=asset_id,
                acquisition_type_override=acquisition_type,
                compute_attribution=compute_attribution,
                window_metadata=window_metadata,
                registry_generation=reg_gen,
            )
        except ModelUnavailableError:
            raise

        attr = extra.get("attribution")
        q_summary = extra.get("quality_summary", {})
        # Compute train-reference covariate drift and integrate into unified ReliabilityAwarePolicy (C171)
        drift_pts = [
            {"sensor_id": ch, "value": v}
            for ch, vals in channels.items()
            for v in vals
            if v is not None
        ]
        st_active = self.diag.select_model(rec.model_id)
        drift_report = compute_channel_drift(drift_pts, st_active.scaler)
        pol_dec = self.reliability_policy.evaluate(
            predicted_labels=rec.predicted_labels,
            joint_min_confidence=float(rec.quality.get("joint_min_confidence", 0.0)),
            uncertainty=rec.uncertainty,
            quality_summary=q_summary,
            drift_report=drift_report,
        )

        # Never mutate rec_dict after DiagnosticService seals record_digest!
        rec_dict = rec.model_dump(mode="json")
        # Derive conservative asset status strictly from unified ReliabilityAwarePolicy (C171)
        new_status = pol_dec.state
        if pol_dec.state == "UNKNOWN":
            alert_sev = "UNKNOWN"
            alert_reason = pol_dec.reason_codes[0] if pol_dec.reason_codes else "LOW_QUALITY_OR_CONF"
            alert_msg = f"Reliability policy abstention on {asset_id} ({sample_id}): {', '.join(pol_dec.reason_codes) or 'UNKNOWN'}."
        elif pol_dec.state in ("WATCH", "DEGRADED"):
            alert_sev = pol_dec.state
            alert_reason = pol_dec.reason_codes[0] if pol_dec.reason_codes else "COMPONENT_DEVIATION_ADVISORY"
            alert_msg = f"Cycle-end advisory on {asset_id} ({sample_id}) [{pol_dec.state}]: {', '.join(pol_dec.reason_codes)} (not early warning)."
        else:
            alert_sev = ""
            alert_reason = ""
            alert_msg = ""

        if fence is not None:
            owner, token, window_id, pending_count = fence
            committed = self.repo.persist_fenced_diagnostic(
                tenant_id=tenant_id, asset_id=asset_id, window_id=window_id, owner_id=owner,
                fencing_token=token, watermark_time_s=observed_until, expected_pending_count=pending_count, record=rec_dict, attribution=attr,
                asset_status=new_status, alert_severity=alert_sev, alert_reason=alert_reason,
                alert_message=alert_msg, actor_id=actor_id,
            )
            if committed is None:
                return {"status": "WINDOW_COMMIT_CONFLICT", "window_id": window_id, "detail": "Lease lost, duplicate window, or pending snapshot changed; retry from durable telemetry."}
            saved, created_alert = committed
        else:
            saved = self.repo.save_diagnostic(
                tenant_id=tenant_id, asset_id=asset_id, record=rec_dict, attribution=attr,
            )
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
            "reliability_policy": pol_dec.to_dict(),
            "drift_report": drift_report,
            "alert_created": created_alert,
            "advisory_only": True,
            "actuation_enabled": False,
        }


_CYCLE_CACHE_LOCK = threading.Lock()
_SPLIT_IDS_CACHE: dict[str, list[str]] = {}
_CYCLE_LRU_MAX = 16
_CYCLE_LRU: OrderedDict[tuple[str, str, str], tuple[str, dict[str, list[float | None]], dict[str, list[bool]]]] = OrderedDict()


def cycle_cache_stats() -> dict[str, int]:
    with _CYCLE_CACHE_LOCK:
        return {"entries": len(_CYCLE_LRU), "max_entries": _CYCLE_LRU_MAX}


def load_recorded_hydraulic_cycle(
    *,
    cycle_index: int | None = None,
    corrupt_mode: str | None = None,
    cache_path: Path = Path("data/raw/uci_hydraulic_447/parsed_cache.npz"),
    split_path: Path = Path("artifacts/runs/stage1_uci447_seed42/split_manifest.json"),
) -> dict[str, Any]:
    """Load ONE real held-out test cycle (zero labels read!) or deterministic synthetic fixture if absent.

    Uses a bounded LRU cache (`max_entries=16`) of ALREADY-DECIMATED `<=240 pt` channel dicts
    instead of holding all 2,205 full-resolution arrays in RAM (C214: drops RSS ~450 MB).
    Never caches predictions!
    """
    if cache_path.is_file() and split_path.is_file():
        sk = str(split_path.resolve())
        ck = str(cache_path.resolve())
        with _CYCLE_CACHE_LOCK:
            test_ids = _SPLIT_IDS_CACHE.get(sk)
            if test_ids is None:
                split = json.loads(split_path.read_text(encoding="utf-8"))
                test_ids = list(split["test_ids"])
                _SPLIT_IDS_CACHE[sk] = test_ids
            chosen_id = test_ids[0] if cycle_index is None else test_ids[cycle_index % len(test_ids)]
            lru_key = (ck, sk, chosen_id)
            hit = _CYCLE_LRU.get(lru_key)
            if hit is not None:
                _CYCLE_LRU.move_to_end(lru_key)
                sample_id, base_ch, base_mk = hit
                channels = {ch: list(vals) for ch, vals in base_ch.items()}
                masks = {ch: list(ms) for ch, ms in base_mk.items()}
            else:
                sample_id = chosen_id
                channels = {}
                masks = {}
        if not channels:
            raw_idx = int(chosen_id.rsplit("_c", 1)[1])
            with np.load(cache_path) as npz:
                for ch in HYDRAULIC_CHANNEL_ORDER:
                    x = np.asarray(npz[f"x_{ch}"][raw_idx], dtype=np.float32)
                    m = np.asarray(npz[f"m_{ch}"][raw_idx], dtype=bool)
                    if x.size > 240:
                        step = max(1, x.size // 240)
                        x = x[::step][:240]
                        m = m[::step][:240]
                    channels[ch] = [None if not bool(mv) else float(round(float(xv), 5)) for xv, mv in zip(x, m, strict=True)]
                    masks[ch] = [bool(mv) for mv in m]
            with _CYCLE_CACHE_LOCK:
                _CYCLE_LRU[lru_key] = (
                    chosen_id,
                    {ch: list(vals) for ch, vals in channels.items()},
                    {ch: list(ms) for ch, ms in masks.items()},
                )
                _CYCLE_LRU.move_to_end(lru_key)
                while len(_CYCLE_LRU) > _CYCLE_LRU_MAX:
                    _CYCLE_LRU.popitem(last=False)
        acq = "real_lab_rig"
        synth = False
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
