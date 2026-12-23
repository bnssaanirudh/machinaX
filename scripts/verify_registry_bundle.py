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
    active_key = f"{bundle.model_id}@{bundle.model_version}"
    active_loaded = next((m for m in models if m["model_id"] == active_key), None)
    if not active_loaded or not active_loaded["verified"]:
        raise RuntimeError(f"Active bundle did not load as verified: {models}")
    verified_all = []
    for item in reg.list_bundles():
        reg.verify_bundle(str(item["model_id"]), str(item["model_version"]))
        verified_all.append(str(item["key"]))
    return {
        "ok": True,
        "registry_root": str(reg_root),
        "active_model": active_key,
        "bundle_digest": bundle.bundle_digest,
        "files_verified": sorted(bundle.files_sha256.keys()),
        "all_bundles_verified": verified_all,
        "loaded_model": active_loaded,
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
