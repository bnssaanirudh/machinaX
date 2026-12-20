"""Safe archive extraction helpers blocking ZipSlip, symlinks, and zip bombs (C03, C09)."""

from __future__ import annotations

import stat
import zipfile
from pathlib import Path


class UnsafeArchiveError(ValueError):
    """Raised when an archive contains unsafe paths, symlinks, or excessive size."""


def safe_extract_zip(
    zip_path: Path,
    dest_dir: Path,
    *,
    max_files: int = 500,
    max_total_bytes: int = 2 * 1024 * 1024 * 1024,
    max_compression_ratio: float = 200.0,
) -> list[Path]:
    """Safely extract a zip archive into ``dest_dir``.

    Rejects:
    - absolute paths or Windows drive prefixes
    - ``..`` path traversal escaping ``dest_dir``
    - symbolic links inside zip entries
    - excessive file counts, total extracted size, or decompression ratios
    """
    dest_resolved = dest_dir.resolve()
    dest_resolved.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []
    total_uncompressed = 0

    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > max_files:
            raise UnsafeArchiveError(f"Archive has {len(infos)} entries, exceeding max_files={max_files}")

        for info in infos:
            name = info.filename
            # Reject backslashes normalized into traversal or absolute paths
            normalized = name.replace("\\", "/")
            if normalized.startswith("/") or (len(normalized) >= 2 and normalized[1] == ":"):
                raise UnsafeArchiveError(f"Absolute or drive-prefixed path rejected: '{name}'")
            parts = [p for p in normalized.split("/") if p not in ("", ".")]
            if any(p == ".." for p in parts):
                raise UnsafeArchiveError(f"Path traversal entry rejected: '{name}'")

            # Reject symlinks (Unix mode bits stored in upper 16 bits of external_attr)
            unix_mode = info.external_attr >> 16
            if unix_mode and stat.S_ISLNK(unix_mode):
                raise UnsafeArchiveError(f"Symlink entry rejected: '{name}'")

            target_path = (dest_resolved / Path(*parts)).resolve() if parts else dest_resolved
            try:
                target_path.relative_to(dest_resolved)
            except ValueError as exc:
                raise UnsafeArchiveError(f"Entry escapes destination directory: '{name}'") from exc

            if info.is_dir():
                target_path.mkdir(parents=True, exist_ok=True)
                continue

            total_uncompressed += info.file_size
            if total_uncompressed > max_total_bytes:
                raise UnsafeArchiveError(
                    f"Archive uncompressed size exceeds limit ({total_uncompressed} > {max_total_bytes})"
                )
            if info.compress_size > 0 and (info.file_size / info.compress_size) > max_compression_ratio:
                raise UnsafeArchiveError(
                    f"Suspicious compression ratio for '{name}': "
                    f"{info.file_size}/{info.compress_size}"
                )

            target_path.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target_path.open("wb") as dst:
                written = 0
                while True:
                    chunk = src.read(65536)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > max_total_bytes:
                        raise UnsafeArchiveError("Actual extracted bytes exceeded limit")
                    dst.write(chunk)
            extracted.append(target_path)

    return extracted
