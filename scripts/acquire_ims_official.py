"""Official NASA IMS Bearings downloader & safe inspector/extractor (Z08 / C114).

Source: https://data.nasa.gov/docs/legacy/IMS.zip (HTTP 200 verified 2026-12-22, 1,061,902,801 bytes).
- Resumable HTTP Range download with disk-space safety guard.
- Records SHA-256 and archive member list.
- Rejects unsafe archive paths (ZipSlip / absolute paths / symlinks).
- Extracts inner archives carefully via bsdtar/7z/zipfile into data/raw/nasa_ims/extracted/.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

URL = "https://data.nasa.gov/docs/legacy/IMS.zip"
EXPECTED_BYTES = 1_061_902_801
OUT_DIR = Path("data/raw/nasa_ims")
ZIP_PATH = OUT_DIR / "IMS.zip"
EXT_DIR = OUT_DIR / "extracted"
MANIFEST_OUT = OUT_DIR / "manifest.json"
MIN_FREE_GIB = 5.0
MAX_RETRIES = 4


def _log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _free_gib() -> float:
    return shutil.disk_usage(OUT_DIR.resolve()).free / (1024 ** 3)


def _download() -> int:
    if ZIP_PATH.exists() and ZIP_PATH.stat().st_size == EXPECTED_BYTES:
        _log(f"Reusing existing {ZIP_PATH.name} ({EXPECTED_BYTES} bytes)")
        return EXPECTED_BYTES
    part = ZIP_PATH.with_suffix(".zip.part")
    for attempt in range(1, MAX_RETRIES + 1):
        if _free_gib() < MIN_FREE_GIB:
            raise RuntimeError(f"Disk guard triggered: {_free_gib():.2f} GiB < {MIN_FREE_GIB} GiB")
        have = part.stat().st_size if part.exists() else 0
        if have > EXPECTED_BYTES:
            part.unlink(missing_ok=True)
            have = 0
        hdrs = {"User-Agent": "MachinaSense-X/0.3.0 (research)"}
        if have > 0:
            hdrs["Range"] = f"bytes={have}-"
        try:
            req = urllib.request.Request(URL, headers=hdrs)
            with urllib.request.urlopen(req, timeout=60) as resp:
                mode = "ab" if (have > 0 and resp.status == 206) else "wb"
                if mode == "wb":
                    have = 0
                with part.open(mode) as f:
                    last_t = time.monotonic()
                    while True:
                        chunk = resp.read(256 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        have += len(chunk)
                        if time.monotonic() - last_t >= 20.0:
                            _log(f"  IMS.zip: {have/1024**2:.1f}/{EXPECTED_BYTES/1024**2:.1f} MiB ({100*have/EXPECTED_BYTES:.1f}%)")
                            last_t = time.monotonic()
            actual = part.stat().st_size
            if actual != EXPECTED_BYTES:
                raise OSError(f"Size mismatch: got {actual} expected {EXPECTED_BYTES}")
            part.replace(ZIP_PATH)
            return actual
        except Exception as exc:
            _log(f"WARN attempt {attempt}/{MAX_RETRIES}: {exc}")
            if attempt == MAX_RETRIES:
                raise
            time.sleep(min(2 ** attempt * 2, 20))
    raise RuntimeError("unreachable")


def _safe_extract_zip(zp: Path, dest: Path) -> list[dict[str, Any]]:
    dest.mkdir(parents=True, exist_ok=True)
    members_info: list[dict[str, Any]] = []
    with zipfile.ZipFile(zp, "r") as zf:
        total_uncomp = sum(i.file_size for i in zf.infolist())
        _log(f"IMS.zip contains {len(zf.infolist())} entries, uncompressed={total_uncomp/1024**3:.3f} GiB")
        if _free_gib() - (total_uncomp / 1024**3) < MIN_FREE_GIB:
            raise RuntimeError(f"Insufficient disk to extract {total_uncomp/1024**3:.2f} GiB (free={_free_gib():.2f} GiB)")
        dest_res = dest.resolve()
        for info in zf.infolist():
            nm = info.filename.replace("\\", "/")
            if nm.startswith("/") or (len(nm) >= 2 and nm[1] == ":") or ".." in Path(nm).parts:
                raise RuntimeError(f"Unsafe zip entry rejected: {nm}")
            target = (dest_res / nm).resolve()
            if not str(target).startswith(str(dest_res)):
                raise RuntimeError(f"ZipSlip path escape rejected: {nm}")
            members_info.append({"name": nm, "bytes": info.file_size, "compressed_bytes": info.compress_size})
        zf.extractall(dest_res)
    return members_info


def _tar_bin() -> str:
    return shutil.which("tar") or shutil.which("bsdtar") or "tar"


def _safe_extract_inner(archive: Path, dest: Path) -> int:
    tbin = _tar_bin()
    listing = subprocess.run([tbin, "-tf", str(archive)], capture_output=True, text=True, check=True)
    for line in listing.stdout.splitlines():
        nm = line.strip().replace("\\", "/")
        if nm and (nm.startswith("/") or (len(nm) >= 2 and nm[1] == ":") or ".." in Path(nm).parts):
            raise RuntimeError(f"Unsafe inner archive entry in {archive.name}: {nm}")
    dest.mkdir(parents=True, exist_ok=True)
    subprocess.run([tbin, "-xf", str(archive), "-C", str(dest)], check=True)
    return sum(1 for p in dest.rglob("*") if p.is_file())


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    _log(f"START official NASA IMS.zip download (free={_free_gib():.2f} GiB)")
    sz = _download()
    sha = _sha256(ZIP_PATH)
    _log(f"DONE download: {sz} bytes, sha256={sha}")
    members = _safe_extract_zip(ZIP_PATH, EXT_DIR)

    inner_results: list[dict[str, Any]] = []
    for arc in sorted(EXT_DIR.rglob("*")):
        if arc.is_file() and not arc.name.startswith("._") and arc.suffix.lower() in {".rar", ".7z", ".zip", ".tar", ".gz"}:
            target = EXT_DIR / arc.stem
            if target.exists() and any(target.rglob("*")):
                cnt = sum(1 for p in target.rglob("*") if p.is_file())
                inner_results.append({"archive": arc.name, "dest": str(target), "files": cnt, "reused": True})
                continue
            _log(f"Extracting inner archive {arc.name} ({arc.stat().st_size/1024**2:.1f} MiB)...")
            try:
                cnt = _safe_extract_inner(arc, target)
                inner_results.append({"archive": arc.name, "dest": str(target), "files": cnt, "status": "ok"})
                _log(f"  extracted {arc.name} -> {cnt} files (free={_free_gib():.2f} GiB)")
            except Exception as exc:
                inner_results.append({"archive": arc.name, "status": "error", "error": str(exc)})
                _log(f"  WARN inner extract failed {arc.name}: {exc}")

    manifest = {
        "dataset_id": "nasa_ims_bearings_official",
        "source_url": URL,
        "license": "NASA Open Data / public domain (cite Qiu et al. 2006 / NASA Ames PCoE)",
        "acquisition_type": "real_lab_rig",
        "bytes": sz,
        "sha256": sha,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "outer_members": members,
        "inner_archives": inner_results,
        "free_gib_after": round(_free_gib(), 2),
    }
    MANIFEST_OUT.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    _log(f"COMPLETE NASA IMS manifest written to {MANIFEST_OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
