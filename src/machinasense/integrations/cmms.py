"""EAM/CMMS read-only advisory export contract requiring human review (C146)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from machinasense.hashing import sha256_canonical


def build_cmms_advisory_export(
    *,
    tenant_id: str,
    asset_id: str,
    alert_id: str,
    severity: str,
    summary: str,
    evidence_digest: str,
    reviewed_by: str,
    human_approved: bool,
    model_id: str,
) -> dict[str, Any]:
    """Build a CMMS advisory payload. Blocks export unless explicitly human-reviewed."""
    if not human_approved or not reviewed_by.strip():
        raise PermissionError("CMMS advisory export requires explicit human review and reviewer identity")
    payload: dict[str, Any] = {
        "schema_version": "1.0.0",
        "export_id": f"cmms_{uuid.uuid4().hex[:12]}",
        "exported_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "tenant_id": tenant_id,
        "asset_id": asset_id,
        "alert_id": alert_id,
        "severity": severity,
        "advisory_only": True,
        "auto_work_order_created": False,
        "summary": summary,
        "evidence_digest": evidence_digest,
        "model_id": model_id,
        "human_review": {"approved": True, "reviewed_by": reviewed_by},
    }
    payload["payload_sha256"] = sha256_canonical(payload)
    return payload


def write_cmms_export_file(payload: dict[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / f"{payload['export_id']}.json"
    p.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return p
