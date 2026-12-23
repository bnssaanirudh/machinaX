"""Immutable model bundle registry with checksum verification, rollback, and corrupt rejection (C45)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from machinasense.hashing import sha256_file
from machinasense.schemas import ModelBundle


def write_canonical_json_lf(path: Path, payload: Any) -> None:
    """Write deterministic UTF-8 JSON with Unix LF newlines across Windows/Linux/macOS (A01).

    Historical bundles (e.g. cnn1d_uci447@1.1.0) remain preserved byte-for-byte via .gitattributes.
    """
    text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


class CorruptBundleError(ValueError):
    """Raised when a model bundle fails schema, digest, or file SHA-256 verification."""


class LocalModelRegistry:
    """File-backed immutable model registry supporting versioned promotion and rollback."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir
        self.bundles_dir = root_dir / "bundles"
        self.state_path = root_dir / "registry_state.json"
        self.bundles_dir.mkdir(parents=True, exist_ok=True)
        if not self.state_path.is_file():
            self._write_state({"active": None, "history": []})

    def _read_state(self) -> dict[str, Any]:
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def _write_state(self, state: dict[str, Any]) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(self.state_path)

    def _bundle_key(self, model_id: str, model_version: str) -> str:
        return f"{model_id}@{model_version}"

    def register(self, bundle: ModelBundle, source_files: dict[str, Path]) -> Path:
        """Persist an immutable bundle directory after verifying all file hashes."""
        key = self._bundle_key(bundle.model_id, bundle.model_version)
        dest = self.bundles_dir / key.replace("@", "__")
        if dest.exists():
            raise FileExistsError(f"Immutable bundle '{key}' already exists in registry")

        sealed = bundle.sealed() if not bundle.bundle_digest else bundle
        for rel_name, expected in sealed.files_sha256.items():
            if rel_name not in source_files:
                raise CorruptBundleError(f"Missing source file '{rel_name}' required by bundle '{key}'")
            actual = sha256_file(source_files[rel_name])
            if actual != expected.lower():
                raise CorruptBundleError(
                    f"SHA-256 mismatch registering '{rel_name}': got {actual}, expected {expected}"
                )

        dest.mkdir(parents=True, exist_ok=False)
        for rel_name, src in source_files.items():
            target = dest / rel_name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
        (dest / "bundle.json").write_text(
            json.dumps(sealed.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        self.verify_bundle(bundle.model_id, bundle.model_version)
        return dest

    def verify_bundle(self, model_id: str, model_version: str) -> ModelBundle:
        key = self._bundle_key(model_id, model_version)
        bdir = self.bundles_dir / key.replace("@", "__")
        meta = bdir / "bundle.json"
        if not meta.is_file():
            raise CorruptBundleError(f"Bundle metadata missing for '{key}'")
        try:
            bundle = ModelBundle.model_validate(json.loads(meta.read_text(encoding="utf-8")))
        except Exception as exc:
            raise CorruptBundleError(f"Invalid bundle schema/digest for '{key}': {exc}") from exc
        for rel_name, expected in bundle.files_sha256.items():
            fp = bdir / rel_name
            if not fp.is_file():
                raise CorruptBundleError(f"Bundle file missing: {rel_name}")
            if sha256_file(fp) != expected.lower():
                raise CorruptBundleError(f"Bundle file checksum mismatch: {rel_name}")
        return bundle

    def promote(self, model_id: str, model_version: str) -> dict[str, Any]:
        self.verify_bundle(model_id, model_version)
        key = self._bundle_key(model_id, model_version)
        state = self._read_state()
        prev = state.get("active")
        if prev is not None and prev != key:
            state["history"].append(prev)
        state["active"] = key
        self._write_state(state)
        return state

    def rollback(self) -> dict[str, Any]:
        state = self._read_state()
        if not state.get("history"):
            raise RuntimeError("No previous bundle available for rollback")
        prev_key = state["history"].pop()
        mid, mver = prev_key.split("@", 1)
        self.verify_bundle(mid, mver)
        state["active"] = prev_key
        self._write_state(state)
        return state

    def active_bundle(self) -> ModelBundle | None:
        state = self._read_state()
        act = state.get("active")
        if not act:
            return None
        mid, mver = act.split("@", 1)
        return self.verify_bundle(mid, mver)

    def list_bundles(self) -> list[dict[str, Any]]:
        """List all registered immutable bundles in registry without mutating state."""
        state = self._read_state()
        active = state.get("active")
        items: list[dict[str, Any]] = []
        if not self.bundles_dir.is_dir():
            return items
        for bdir in sorted(self.bundles_dir.iterdir()):
            meta = bdir / "bundle.json"
            if not bdir.is_dir() or not meta.is_file():
                continue
            try:
                data = json.loads(meta.read_text(encoding="utf-8"))
                key = self._bundle_key(data["model_id"], data["model_version"])
                items.append(
                    {
                        "key": key,
                        "model_id": data["model_id"],
                        "model_version": data["model_version"],
                        "architecture": data.get("architecture", ""),
                        "dataset_id": data.get("dataset_id", ""),
                        "bundle_digest": data.get("bundle_digest", ""),
                        "active": key == active,
                        "metrics": data.get("metrics", {}),
                        "size_bytes": sum(p.stat().st_size for p in bdir.rglob("*") if p.is_file()),
                    }
                )
            except Exception:
                continue
        return items

    def bundle_dir(self, model_id: str, model_version: str) -> Path:
        return self.bundles_dir / self._bundle_key(model_id, model_version).replace("@", "__")
