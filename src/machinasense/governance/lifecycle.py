"""Human-approved model governance preventing automatic production promotion (C147)."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Literal

ApprovalState = Literal["CANDIDATE", "VALIDATED", "APPROVED_FOR_PROMOTION", "ACTIVE", "REJECTED", "RETIRED"]


@dataclass
class ModelGovernanceRecord:
    model_id: str
    dataset_version_hash: str
    metrics_summary: dict[str, float]
    state: ApprovalState = "CANDIDATE"
    approvals: list[dict[str, Any]] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)


class ModelGovernanceWorkflow:
    """Strict state machine prohibiting promotion without explicit human approval."""

    def __init__(self, *, store: Any | None = None) -> None:
        self._records: dict[str, ModelGovernanceRecord] = {}
        self._feedback: list[dict[str, Any]] = []
        self._store = store
        if self._store is not None and hasattr(self._store, "list_governance_models"):
            for row in self._store.list_governance_models():
                self._records[str(row["model_id"])] = ModelGovernanceRecord(
                    model_id=str(row["model_id"]),
                    dataset_version_hash=str(row["dataset_version_hash"]),
                    metrics_summary=dict(row["metrics_summary"]),
                    state=row["state"],
                    approvals=list(row["approvals"]),
                )

    def _persist(self, rec: ModelGovernanceRecord, notes: str = "") -> None:
        if self._store is not None and hasattr(self._store, "upsert_governance_model"):
            self._store.upsert_governance_model(
                model_id=rec.model_id,
                split_hash=rec.dataset_version_hash,
                state=rec.state,
                metrics=rec.metrics_summary,
                approvals=rec.approvals,
                notes=notes,
            )

    def register_candidate(self, model_id: str, dataset_version_hash: str, metrics_summary: dict[str, float]) -> ModelGovernanceRecord:
        if model_id in self._records:
            return self._records[model_id]
        rec = ModelGovernanceRecord(model_id=model_id, dataset_version_hash=dataset_version_hash, metrics_summary=dict(metrics_summary))
        rec.history.append({"to": "CANDIDATE", "at": time.time(), "by": "system"})
        self._records[model_id] = rec
        self._persist(rec)
        return rec

    def mark_validated(self, model_id: str, *, reviewer: str, notes: str = "") -> ModelGovernanceRecord:
        rec = self._records[model_id]
        if rec.state != "CANDIDATE":
            raise ValueError(f"Cannot validate model in state {rec.state}")
        rec.state = "VALIDATED"
        rec.history.append({"to": "VALIDATED", "at": time.time(), "by": reviewer, "notes": notes})
        self._persist(rec, notes=notes)
        return rec

    def approve_for_promotion(self, model_id: str, *, approver: str, role: str) -> ModelGovernanceRecord:
        if role not in {"admin", "org_admin", "reliability_engineer"}:
            raise PermissionError(f"Role '{role}' cannot approve model promotion")
        rec = self._records[model_id]
        if rec.state != "VALIDATED":
            raise ValueError(f"Model must be VALIDATED before approval (current: {rec.state})")
        rec.state = "APPROVED_FOR_PROMOTION"
        rec.approvals.append({"approver": approver, "role": role, "at": time.time()})
        rec.history.append({"to": "APPROVED_FOR_PROMOTION", "at": time.time(), "by": approver})
        self._persist(rec)
        return rec

    def promote(self, model_id: str, *, actor: str, automated: bool = False) -> ModelGovernanceRecord:
        if automated:
            raise PermissionError("Automatic production model promotion is strictly prohibited (C147)")
        rec = self._records[model_id]
        if rec.state != "APPROVED_FOR_PROMOTION" or not rec.approvals:
            raise PermissionError("Model lacks human approval; cannot promote to ACTIVE")
        for other in self._records.values():
            if other.state == "ACTIVE" and other.model_id != model_id:
                other.state = "RETIRED"
                self._persist(other)
        rec.state = "ACTIVE"
        rec.history.append({"to": "ACTIVE", "at": time.time(), "by": actor})
        self._persist(rec)
        return rec

    def record_operator_feedback(
        self,
        *,
        tenant_id: str,
        prediction_digest: str,
        verdict: Literal["confirmed", "rejected", "uncertain"],
        reviewer: str,
        note: str = "",
    ) -> dict[str, Any]:
        item = {
            "feedback_id": f"fb_{uuid.uuid4().hex[:10]}",
            "tenant_id": tenant_id,
            "prediction_digest": prediction_digest,
            "verdict": verdict,
            "reviewer": reviewer,
            "note": note,
            "recorded_at": time.time(),
            "mutates_frozen_evidence": False,
            "triggers_auto_retrain": False,
        }
        self._feedback.append(item)
        return item

    def list_records(self) -> list[dict[str, Any]]:
        return [
            {
                "model_id": r.model_id,
                "dataset_version_hash": r.dataset_version_hash,
                "metrics_summary": r.metrics_summary,
                "state": r.state,
                "approvals": r.approvals,
            }
            for r in self._records.values()
        ]
