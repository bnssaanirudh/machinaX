"""Typed, versioned public interface schemas for MachinaSense-X (C02)."""

from __future__ import annotations

import json
import math
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from machinasense.hashing import sha256_canonical

SCHEMA_VERSION = "1.0.0"
SUPPORTED_SCHEMA_VERSIONS = frozenset({"1.0.0"})

KNOWN_DATASET_IDS = frozenset(
    {
        "uci_hydraulic_447",
        "uci_ai4i_601",
        "nasa_cmapss",
        "external_vibration_cwru",
        "external_vibration_paderborn",
        "external_vibration_xjtu_sy",
        "fixture_hydraulic",
        "fixture_ai4i",
        "fixture_cmapss",
        "fixture_vibration",
    }
)

VALID_UNITS = frozenset(
    {
        "bar",
        "kPa",
        "psi",
        "l/min",
        "C",
        "degC",
        "K",
        "W",
        "kW",
        "mm/s",
        "m/s^2",
        "g",
        "%",
        "V",
        "A",
        "Hz",
        "rpm",
        "Nm",
        "min",
        "s",
        "ratio",
        "count",
        "index",
        "dimensionless",
    }
)

# Forbidden feature names that indicate target leakage if placed inside SensorCycle channels
FORBIDDEN_LEAKAGE_KEYS = frozenset(
    {
        "label",
        "labels",
        "target",
        "targets",
        "y",
        "cooler_condition",
        "valve_condition",
        "pump_leakage",
        "hydraulic_accumulator",
        "stable_flag",
        "machine_failure",
        "TWF",
        "HDF",
        "PWF",
        "OSF",
        "RNF",
        "rul",
        "RUL",
    }
)


class AcquisitionType(StrEnum):
    REAL_LAB_RIG = "real_lab_rig"
    REAL_INDUSTRIAL_FIELD = "real_industrial_field"
    SYNTHETIC_DATASET = "synthetic_dataset"
    SIMULATED_TRAJECTORY = "simulated_trajectory"
    SYNTHETIC_FIXTURE = "synthetic_fixture"


def _check_schema_version(value: str) -> str:
    if value not in SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError(
            f"Unsupported schema_version '{value}'. Supported: {sorted(SUPPORTED_SCHEMA_VERSIONS)}"
        )
    return value


def _check_dataset_id(value: str) -> str:
    if value not in KNOWN_DATASET_IDS:
        raise ValueError(f"Unknown dataset_id '{value}'. Known: {sorted(KNOWN_DATASET_IDS)}")
    return value


def _check_unit(value: str) -> str:
    if value not in VALID_UNITS:
        raise ValueError(f"Invalid unit '{value}'. Allowed: {sorted(VALID_UNITS)}")
    return value


class ChannelSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    unit: str
    sampling_rate_hz: float = Field(gt=0.0)
    expected_length: int = Field(gt=0)
    description: str = ""
    missing_value_convention: str = "NaN"

    @field_validator("unit")
    @classmethod
    def validate_unit(cls, v: str) -> str:
        return _check_unit(v)


class DatasetManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = SCHEMA_VERSION
    source_id: str
    version: str = Field(min_length=1)
    license: str = Field(min_length=1)
    source_url: str = Field(min_length=1)
    acquisition_type: AcquisitionType
    downloaded_at: str = Field(min_length=1)
    file_hashes: dict[str, str] = Field(min_length=1)
    data_schema: dict[str, ChannelSpec] = Field(alias="schema")
    missing_value_convention: str = "NaN"
    units: dict[str, str] = Field(default_factory=dict)
    n_samples: int = Field(ge=0)
    grouping_notes: str = ""
    limitations: list[str] = Field(default_factory=list)

    @field_validator("schema_version")
    @classmethod
    def validate_sv(cls, v: str) -> str:
        return _check_schema_version(v)

    @field_validator("source_id")
    @classmethod
    def validate_sid(cls, v: str) -> str:
        return _check_dataset_id(v)

    @field_validator("units")
    @classmethod
    def validate_units(cls, v: dict[str, str]) -> dict[str, str]:
        return {k: _check_unit(u) for k, u in v.items()}

    @field_validator("file_hashes")
    @classmethod
    def validate_hashes(cls, v: dict[str, str]) -> dict[str, str]:
        for fname, digest in v.items():
            if len(digest) != 64 or any(c not in "0123456789abcdefABCDEF" for c in digest):
                raise ValueError(f"Invalid SHA-256 hex digest for '{fname}': '{digest}'")
        return {k: d.lower() for k, d in v.items()}

    def digest(self) -> str:
        payload = self.model_dump(by_alias=True, mode="json")
        return sha256_canonical(payload)

    @classmethod
    def model_validate_json_file(cls, path: Path) -> DatasetManifest:
        return cls.model_validate(json.loads(path.read_text(encoding="utf-8")))


class SensorCycle(BaseModel):
    """Input-only cycle container. Targets MUST be stored in a separate table."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    sample_id: str = Field(min_length=1)
    dataset_id: str
    group_id: str = Field(min_length=1)
    observed_until: float = Field(ge=0.0, description="Cycle end time in seconds.")
    channels: dict[str, list[float]]
    sampling_rates: dict[str, float]
    masks: dict[str, list[bool]]
    units: dict[str, str]
    quality_flags: dict[str, Any] = Field(default_factory=dict)

    @field_validator("schema_version")
    @classmethod
    def validate_sv(cls, v: str) -> str:
        return _check_schema_version(v)

    @field_validator("dataset_id")
    @classmethod
    def validate_did(cls, v: str) -> str:
        return _check_dataset_id(v)

    @field_validator("sampling_rates")
    @classmethod
    def validate_rates(cls, v: dict[str, float]) -> dict[str, float]:
        for k, rate in v.items():
            if not math.isfinite(rate) or rate <= 0.0:
                raise ValueError(f"Invalid sampling rate for channel '{k}': {rate}")
        return v

    @field_validator("units")
    @classmethod
    def validate_units(cls, v: dict[str, str]) -> dict[str, str]:
        return {k: _check_unit(u) for k, u in v.items()}

    @model_validator(mode="after")
    def validate_consistency(self) -> SensorCycle:
        channel_names = set(self.channels.keys())
        leak = channel_names.intersection(FORBIDDEN_LEAKAGE_KEYS)
        if leak:
            raise ValueError(f"Potential target leakage keys in SensorCycle channels: {sorted(leak)}")
        if set(self.sampling_rates.keys()) != channel_names:
            raise ValueError("sampling_rates keys must match channels keys exactly")
        if set(self.masks.keys()) != channel_names:
            raise ValueError("masks keys must match channels keys exactly")
        if set(self.units.keys()) != channel_names:
            raise ValueError("units keys must match channels keys exactly")
        for name, values in self.channels.items():
            if len(values) != len(self.masks[name]):
                raise ValueError(
                    f"Length mismatch for channel '{name}': values={len(values)}, masks={len(self.masks[name])}"
                )
        return self


class SplitManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = SCHEMA_VERSION
    dataset_id: str
    dataset_manifest_hash: str = Field(min_length=64, max_length=64)
    group_policy: str = Field(min_length=1)
    guard_gap: int = Field(ge=0)
    seed: int
    train_ids: list[str] = Field(min_length=1)
    validation_ids: list[str] = Field(min_length=1)
    calibration_ids: list[str] = Field(min_length=1)
    test_ids: list[str] = Field(min_length=1)
    group_assignments: dict[str, str] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)
    sha256: str = ""

    @field_validator("schema_version")
    @classmethod
    def validate_sv(cls, v: str) -> str:
        return _check_schema_version(v)

    @field_validator("dataset_id")
    @classmethod
    def validate_did(cls, v: str) -> str:
        return _check_dataset_id(v)

    @model_validator(mode="after")
    def validate_disjointness(self) -> SplitManifest:
        sets = {
            "train": set(self.train_ids),
            "validation": set(self.validation_ids),
            "calibration": set(self.calibration_ids),
            "test": set(self.test_ids),
        }
        for name, id_list in (
            ("train", self.train_ids),
            ("validation", self.validation_ids),
            ("calibration", self.calibration_ids),
            ("test", self.test_ids),
        ):
            if len(id_list) != len(sets[name]):
                raise ValueError(f"Duplicate sample IDs inside split '{name}'")
        names = list(sets.keys())
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                overlap = sets[names[i]].intersection(sets[names[j]])
                if overlap:
                    raise ValueError(
                        f"Split leakage: overlap between '{names[i]}' and '{names[j]}': {sorted(overlap)[:5]}"
                    )
        if self.group_assignments:
            group_to_split: dict[str, str] = {}
            for name, id_set in sets.items():
                for sid in id_set:
                    if sid not in self.group_assignments:
                        raise ValueError(f"Missing group assignment for sample_id '{sid}'")
                    gid = self.group_assignments[sid]
                    prev = group_to_split.get(gid)
                    if prev is not None and prev != name:
                        raise ValueError(
                            f"Group leakage: group '{gid}' appears in both '{prev}' and '{name}'"
                        )
                    group_to_split[gid] = name
        computed = self.compute_sha256()
        if self.sha256 and self.sha256 != computed:
            raise ValueError(
                f"SplitManifest sha256 mismatch: stored={self.sha256}, computed={computed}"
            )
        return self

    def compute_sha256(self) -> str:
        payload = self.model_dump(mode="json")
        payload["sha256"] = ""
        return sha256_canonical(payload)

    def with_computed_sha256(self) -> SplitManifest:
        return self.model_copy(update={"sha256": self.compute_sha256()})


class PredictionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = SCHEMA_VERSION
    sample_id: str = Field(min_length=1)
    work_unit_id: str = Field(min_length=1)
    dataset_id: str
    group_id: str = Field(min_length=1)
    observed_until: float = Field(ge=0.0)
    model_id: str = Field(min_length=1)
    model_version: str = Field(default="1.0.0")
    model_hash: str = Field(min_length=8)
    preprocessing_hash: str = Field(default="")
    calibration_hash: str = Field(default="")
    policy_version: str = Field(default="none")
    input_manifest_hash: str = Field(min_length=8)
    prediction_time: str = Field(min_length=1)
    component_probabilities: dict[str, dict[str, float]]
    predicted_labels: dict[str, str]
    uncertainty: dict[str, float] = Field(default_factory=dict)
    prediction_sets: dict[str, list[str]] = Field(default_factory=dict)
    quality: dict[str, Any] = Field(default_factory=dict)
    abstain: bool = False
    reason_codes: list[str] = Field(default_factory=list)
    evidence: dict[str, Any] = Field(default_factory=dict)
    latency_ms: float = Field(ge=0.0)
    provenance: dict[str, Any] = Field(default_factory=dict)
    record_digest: str = ""

    @field_validator("schema_version")
    @classmethod
    def validate_sv(cls, v: str) -> str:
        return _check_schema_version(v)

    @field_validator("dataset_id")
    @classmethod
    def validate_did(cls, v: str) -> str:
        return _check_dataset_id(v)

    @model_validator(mode="after")
    def validate_probs_and_digest(self) -> PredictionRecord:
        for comp, probs in self.component_probabilities.items():
            if not probs:
                raise ValueError(f"Empty probability map for component '{comp}'")
            for cls_name, p in probs.items():
                if not math.isfinite(p) or p < -1e-6 or p > 1.0 + 1e-6:
                    raise ValueError(
                        f"Invalid probability for {comp}.{cls_name}: {p}"
                    )
            total = sum(probs.values())
            if abs(total - 1.0) > 1e-3:
                raise ValueError(f"Probabilities for component '{comp}' sum to {total}, expected 1.0")
        if self.abstain and not self.reason_codes:
            raise ValueError("Abstained PredictionRecord must include at least one reason_code")
        if self.record_digest:
            expected = self.compute_digest()
            if self.record_digest != expected:
                raise ValueError(
                    f"PredictionRecord digest mismatch: stored={self.record_digest}, computed={expected}"
                )
        return self

    def compute_digest(self) -> str:
        payload = self.model_dump(mode="json")
        payload["record_digest"] = ""
        return sha256_canonical(payload)

    def sealed(self) -> PredictionRecord:
        return self.model_copy(update={"record_digest": self.compute_digest()})


class RULRecord(BaseModel):
    """Independent remaining-useful-life record for longitudinal trajectory datasets only."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = SCHEMA_VERSION
    dataset_id: str
    unit_id: str = Field(min_length=1)
    cycle: int = Field(ge=1)
    observed_until: float = Field(ge=0.0)
    point_estimate: float
    interval_low: float | None = None
    interval_high: float | None = None
    coverage_target: float | None = Field(default=None, gt=0.0, lt=1.0)
    model_id: str = Field(min_length=1)
    model_hash: str = Field(default="")
    acquisition_type: AcquisitionType = AcquisitionType.SIMULATED_TRAJECTORY
    provenance: dict[str, Any] = Field(default_factory=dict)

    @field_validator("schema_version")
    @classmethod
    def validate_sv(cls, v: str) -> str:
        return _check_schema_version(v)

    @field_validator("dataset_id")
    @classmethod
    def validate_did(cls, v: str) -> str:
        return _check_dataset_id(v)

    @model_validator(mode="after")
    def validate_interval(self) -> RULRecord:
        if not math.isfinite(self.point_estimate):
            raise ValueError("point_estimate must be finite")
        if (
            self.interval_low is not None
            and self.interval_high is not None
            and self.interval_low > self.interval_high
        ):
            raise ValueError("interval_low cannot exceed interval_high")
        if self.dataset_id in {"uci_hydraulic_447", "uci_ai4i_601"}:
            raise ValueError(
                f"Dataset '{self.dataset_id}' lacks longitudinal run-to-failure labels; cannot emit RULRecord"
            )
        return self


class ModelBundle(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = SCHEMA_VERSION
    model_id: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    task: Literal["multicomponent_diagnosis", "tabular_failure_mode", "rul_regression"]
    dataset_id: str
    acquisition_type: AcquisitionType
    architecture: str = Field(min_length=1)
    config_digest: str = Field(min_length=64, max_length=64)
    preprocessing_hash: str = Field(default="")
    calibration_hash: str = Field(default="")
    split_hash: str = Field(min_length=64, max_length=64)
    class_map: dict[str, list[str]] = Field(default_factory=dict)
    metrics: dict[str, Any] = Field(default_factory=dict)
    environment: dict[str, str] = Field(default_factory=dict)
    files_sha256: dict[str, str] = Field(min_length=1)
    model_card_path: str = ""
    created_at: str = Field(min_length=1)
    bundle_digest: str = ""

    @field_validator("schema_version")
    @classmethod
    def validate_sv(cls, v: str) -> str:
        return _check_schema_version(v)

    @field_validator("dataset_id")
    @classmethod
    def validate_did(cls, v: str) -> str:
        return _check_dataset_id(v)

    @model_validator(mode="after")
    def validate_digest(self) -> ModelBundle:
        if self.bundle_digest:
            expected = self.compute_digest()
            if self.bundle_digest != expected:
                raise ValueError(
                    f"ModelBundle digest mismatch: stored={self.bundle_digest}, computed={expected}"
                )
        return self

    def compute_digest(self) -> str:
        payload = self.model_dump(mode="json")
        payload["bundle_digest"] = ""
        return sha256_canonical(payload)

    def sealed(self) -> ModelBundle:
        return self.model_copy(update={"bundle_digest": self.compute_digest()})


class ConfigSpec(BaseModel):
    """Typed validated experiment configuration with deterministic SHA-256 digest."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: str = SCHEMA_VERSION
    config_id: str = Field(min_length=1)
    dataset_id: str
    task: Literal["multicomponent_diagnosis", "tabular_failure_mode", "rul_regression"]
    seed: int = 42
    seeds: list[int] = Field(default_factory=lambda: [17, 42, 88])
    units: dict[str, str] = Field(default_factory=dict)
    params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("schema_version")
    @classmethod
    def validate_sv(cls, v: str) -> str:
        return _check_schema_version(v)

    @field_validator("dataset_id")
    @classmethod
    def validate_did(cls, v: str) -> str:
        return _check_dataset_id(v)

    @field_validator("units")
    @classmethod
    def validate_units(cls, v: dict[str, str]) -> dict[str, str]:
        return {k: _check_unit(u) for k, u in v.items()}

    def digest(self) -> str:
        return sha256_canonical(self.model_dump(mode="json"))


def load_config(path: Path) -> ConfigSpec:
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() in {".yaml", ".yml"}:
        data = yaml.safe_load(raw)
    elif path.suffix.lower() == ".json":
        data = json.loads(raw)
    else:
        raise ValueError(f"Unsupported config extension: {path.suffix}")
    if not isinstance(data, dict):
        raise ValueError(f"Config root must be a mapping in {path}")
    return ConfigSpec.model_validate(data)


def export_json_schemas(output_dir: Path) -> list[Path]:
    """Export versioned JSON Schema files for all public contract models."""
    output_dir.mkdir(parents=True, exist_ok=True)
    models: dict[str, type[BaseModel]] = {
        "dataset_manifest.v1.schema.json": DatasetManifest,
        "sensor_cycle.v1.schema.json": SensorCycle,
        "split_manifest.v1.schema.json": SplitManifest,
        "prediction_record.v1.schema.json": PredictionRecord,
        "rul_record.v1.schema.json": RULRecord,
        "model_bundle.v1.schema.json": ModelBundle,
        "config_spec.v1.schema.json": ConfigSpec,
    }
    written: list[Path] = []
    for fname, model_cls in models.items():
        schema = model_cls.model_json_schema(by_alias=True)
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        schema["$id"] = f"https://machinasense-x.local/schemas/{fname}"
        schema["x-schema-version"] = SCHEMA_VERSION
        out = output_dir / fname
        out.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        written.append(out)
    return written
