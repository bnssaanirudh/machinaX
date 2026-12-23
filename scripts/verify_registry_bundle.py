"""Verify active release model bundle integrity and clean-clone loadability (Prompt 01B).

Checks:
1. registry_state.json points to an active versioned bundle.
2. bundle.json schema + bundle_digest validate cleanly.
3. Every file listed in files_sha256 (including best.pt) exists and matches its SHA-256.
4. DiagnosticService.from_default_registry() loads the bundle with verified=True.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from machinasense.serving.diagnostic_service import DiagnosticService
from machinasense.storage.model_registry import LocalModelRegistry


def verify_registry(reg_root: Path) -> dict[str, object]:
    reg = LocalModelRegistry(reg_root)
    bundle = reg.active_bundle()
    if bundle is None:
        raise RuntimeError(f"No active bundle configured in {reg_root / 'registry_state.json'}")
    svc = DiagnosticService.from_default_registry(reg_root, allow_unverified_empty=False)
    models = svc.list_models()
    if not models or not models[0]["verified"]:
        raise RuntimeError(f"Active bundle did not load as verified: {models}")
    return {
        "ok": True,
        "registry_root": str(reg_root),
        "active_model": f"{bundle.model_id}@{bundle.model_version}",
        "bundle_digest": bundle.bundle_digest,
        "files_verified": sorted(bundle.files_sha256.keys()),
        "loaded_model": models[0],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify active MachinaSense-X model registry bundle.")
    parser.add_argument("--registry-root", type=Path, default=Path("artifacts/registry"))
    args = parser.parse_args(argv)
    report = verify_registry(args.registry_root)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
