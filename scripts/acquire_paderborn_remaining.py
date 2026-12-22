"""Resumable Zenodo 15845309 Paderborn downloader for remaining 22/31 bearings (Z05 / C111).

- Preserves the 9 already-downloaded MD5-verified .rar archives and extracted directories.
- Verifies official Zenodo MD5 + records SHA-256 for every .rar archive.
- Checks archive member paths via bsdtar -tf before extraction (blocks traversal / absolute paths).
- Extracts one newly downloaded bearing at a time into a scratch folder, saves per-bearing
  features (62 spectral/envelope/context dims matching run_f07_paderborn_9bearing.py) PLUS a
  compact anti-aliased 4 kHz waveform snippet (3 ch x 2048 float16) to .npz shards, then cleans
  up ONLY the temporary unpacked .mat folder while keeping the verified .rar archive on disk.
- Writes data/raw/external_vibration_paderborn/manifest_31bearing.json with per-bearing status.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import math
import shutil
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np
from scipy.io import loadmat
from scipy.signal import resample_poly

ZENODO_API = "https://zenodo.org/api/records/15845309"
OUT_DIR = Path("data/raw/external_vibration_paderborn")
SHARD_DIR = OUT_DIR / "shards_31"
TMP_EXTRACT = OUT_DIR / "_tmp_extract"
EXISTING_EXT = OUT_DIR / "extracted"
MANIFEST_OUT = OUT_DIR / "manifest_31bearing.json"
MIN_FREE_GIB = 5.0
MAX_RETRIES = 4
WORKERS = 2

_LOCK = threading.Lock()


def _log(msg: str) -> None:
    with _LOCK:
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _hashes(path: Path) -> tuple[str, str]:
    md5 = hashlib.md5()
    sha = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            md5.update(chunk)
            sha.update(chunk)
    return md5.hexdigest(), sha.hexdigest()


def _free_gib() -> float:
    return shutil.disk_usage(OUT_DIR.resolve()).free / (1024 ** 3)


def _highrate_feats(sig: np.ndarray) -> np.ndarray:
    x = np.asarray(sig, dtype=np.float64).ravel()
    if x.size < 64:
        return np.zeros(18, dtype=np.float32)
    x = x - np.mean(x)
    rms = float(np.sqrt(np.mean(x * x)) + 1e-12)
    x_n = x / rms
    ptp = float(np.ptp(x_n))
    crest = float(np.max(np.abs(x_n)))
    kurt = float(np.mean(x_n ** 4))
    skew = float(np.mean(x_n ** 3))
    mav = float(np.mean(np.abs(x_n)))
    spec = np.abs(np.fft.rfft(x_n[: min(x_n.size, 65536)])) ** 2
    tot = float(np.sum(spec) + 1e-12)
    edges = np.linspace(0, spec.size, 9, dtype=int)
    fft_b = [math.log1p(float(np.sum(spec[edges[i] : edges[i + 1]])) / tot * 100.0) for i in range(8)]
    env = np.abs(x_n[: min(x_n.size, 65536)])
    env = env - np.mean(env)
    espec = np.abs(np.fft.rfft(env)) ** 2
    etot = float(np.sum(espec) + 1e-12)
    eedges = np.linspace(0, min(espec.size, 2048), 5, dtype=int)
    env_b = [math.log1p(float(np.sum(espec[eedges[i] : eedges[i + 1]])) / etot * 100.0) for i in range(4)]
    return np.asarray([math.log1p(rms), ptp, crest, kurt, skew, mav, *fft_b, *env_b], dtype=np.float32)


def _compact_wave(sig: np.ndarray, target_len: int = 2048) -> np.ndarray:
    """Anti-aliased 64 kHz -> 4 kHz (16x) decimation, center 2048 samples, RMS-normalized float16."""
    x = np.asarray(sig, dtype=np.float32).ravel()
    if x.size < 16384:
        return np.zeros(target_len, dtype=np.float16)
    x = x - float(np.mean(x))
    # Anti-aliased 16x decimation on first 65536 samples -> 4096 samples, take center 2048
    dec = resample_poly(x[:65536], 1, 16).astype(np.float32)
    std = float(np.std(dec) + 1e-6)
    dec = np.clip((dec - float(np.mean(dec))) / std, -12.0, 12.0)
    if dec.size >= target_len:
        start = (dec.size - target_len) // 2
        return dec[start : start + target_len].astype(np.float16)
    out = np.zeros(target_len, dtype=np.float16)
    out[: dec.size] = dec.astype(np.float16)
    return out


def _extract_mat_row(path: Path) -> tuple[np.ndarray, np.ndarray, str, str]:
    m = loadmat(str(path))
    key = next(k for k in m if not k.startswith("__"))
    rec = m[key][0, 0]
    ch_map = {str(c["Name"][0]): np.asarray(c["Data"]).ravel() for c in rec["Y"][0]}
    v_raw = ch_map.get("vibration_1", np.zeros(0))
    c1_raw = ch_map.get("phase_current_1", np.zeros(0))
    c2_raw = ch_map.get("phase_current_2", np.zeros(0))
    feats = [
        _highrate_feats(v_raw),
        _highrate_feats(c1_raw),
        _highrate_feats(c2_raw),
    ]
    ctx = []
    for nm in ("force", "speed", "torque", "temp_2_bearing_module"):
        arr = ch_map.get(nm, np.zeros(1))
        ctx.extend([float(np.mean(arr)), float(np.std(arr))])
    feat62 = np.concatenate([*feats, np.asarray(ctx, dtype=np.float32)])
    waves = np.stack([_compact_wave(v_raw), _compact_wave(c1_raw), _compact_wave(c2_raw)], axis=0)
    parts = path.stem.split("_")
    regime = "_".join(parts[:3]) if len(parts) >= 3 else "UNKNOWN"
    return feat62, waves, regime, path.name


def _tar_bin() -> str:
    return shutil.which("tar") or shutil.which("bsdtar") or "tar"


def _safe_extract_rar(rar_path: Path, dest_dir: Path) -> list[Path]:
    tbin = _tar_bin()
    listing = subprocess.run([tbin, "-tf", str(rar_path)], capture_output=True, text=True, check=True)
    for line in listing.stdout.splitlines():
        nm = line.strip().replace("\\", "/")
        if not nm:
            continue
        if nm.startswith("/") or (len(nm) >= 2 and nm[1] == ":") or ".." in Path(nm).parts:
            raise RuntimeError(f"Unsafe archive entry rejected in {rar_path.name}: {nm}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run([tbin, "-xf", str(rar_path), "-C", str(dest_dir)], check=True)
    return sorted(dest_dir.rglob("*.mat"))


def _build_shard(bearing: str, mat_files: list[Path], shard_path: Path) -> int:
    xs, ws, regs, fnames = [], [], [], []
    for mp in mat_files:
        f62, w3, reg, fn = _extract_mat_row(mp)
        xs.append(f62)
        ws.append(w3)
        regs.append(reg)
        fnames.append(fn)
    np.savez_compressed(
        shard_path,
        X=np.asarray(xs, dtype=np.float32),
        W=np.asarray(ws, dtype=np.float16),
        regime=np.asarray(regs),
        filename=np.asarray(fnames),
        bearing=np.asarray([bearing] * len(xs)),
    )
    return len(xs)


def _download_with_resume(url: str, dest: Path, expected_size: int, expected_md5: str) -> tuple[str, str]:
    part = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(1, MAX_RETRIES + 1):
        if _free_gib() < MIN_FREE_GIB:
            raise RuntimeError(f"Disk guard triggered: {_free_gib():.2f} GiB < {MIN_FREE_GIB} GiB")
        have = part.stat().st_size if part.exists() else 0
        if have > expected_size:
            part.unlink(missing_ok=True)
            have = 0
        headers = {"User-Agent": "MachinaSense-X/0.3.0 (research)"}
        if have > 0:
            headers["Range"] = f"bytes={have}-"
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=60) as resp:
                mode = "ab" if (have > 0 and resp.status == 206) else "wb"
                if mode == "wb":
                    have = 0
                with part.open(mode) as f:
                    last_report = time.monotonic()
                    while True:
                        chunk = resp.read(256 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        have += len(chunk)
                        if time.monotonic() - last_report >= 30.0:
                            _log(f"  downloading {dest.name}: {have/1024**2:.1f}/{expected_size/1024**2:.1f} MiB ({100*have/max(expected_size,1):.1f}%)")
                            last_report = time.monotonic()
            if part.stat().st_size != expected_size:
                raise OSError(f"Size mismatch for {dest.name}: got {part.stat().st_size} expected {expected_size}")
            md5, sha = _hashes(part)
            if md5 != expected_md5:
                part.unlink(missing_ok=True)
                raise OSError(f"MD5 mismatch for {dest.name}: got {md5} expected {expected_md5}")
            part.replace(dest)
            return md5, sha
        except Exception as exc:
            _log(f"  WARN attempt {attempt}/{MAX_RETRIES} failed for {dest.name}: {exc}")
            if attempt == MAX_RETRIES:
                raise
            time.sleep(min(2 ** attempt * 2, 20))
    raise RuntimeError("unreachable")


def _process_one(entry: dict[str, Any]) -> dict[str, Any]:
    fname = str(entry["key"])
    bearing = Path(fname).stem
    expected_size = int(entry["size"])
    expected_md5 = str(entry["checksum"]).removeprefix("md5:")
    url = str(entry["links"]["self"])
    rar_path = OUT_DIR / fname
    shard_path = SHARD_DIR / f"{bearing}.npz"
    result: dict[str, Any] = {
        "bearing": bearing,
        "filename": fname,
        "expected_bytes": expected_size,
        "expected_md5": expected_md5,
        "url": url,
    }
    try:
        already_verified = False
        if rar_path.exists() and rar_path.stat().st_size == expected_size:
            md5, sha = _hashes(rar_path)
            if md5 == expected_md5:
                already_verified = True
                result.update({"bytes": expected_size, "md5": md5, "sha256": sha, "md5_ok": True, "reused_existing": True})
        if not already_verified:
            _log(f"START download {fname} ({expected_size/1024**2:.1f} MiB, free={_free_gib():.2f} GiB)")
            md5, sha = _download_with_resume(url, rar_path, expected_size, expected_md5)
            result.update({"bytes": expected_size, "md5": md5, "sha256": sha, "md5_ok": True, "reused_existing": False})
            _log(f"DONE download+MD5 {fname} sha256={sha[:12]}...")

        if shard_path.exists():
            with np.load(shard_path, allow_pickle=False) as z:
                n_mat = int(z["X"].shape[0])
            result.update({"n_mat": n_mat, "shard": str(shard_path), "status": "ok"})
            return result

        # Prefer already-extracted folder (for the original 9 bearings) without deleting it
        existing_dir = EXISTING_EXT / bearing
        if existing_dir.is_dir() and any(existing_dir.rglob("*.mat")):
            mats = sorted(existing_dir.rglob("*.mat"))
            n_mat = _build_shard(bearing, mats, shard_path)
            _log(f"SHARDED existing {bearing}: {n_mat} .mat files")
            result.update({"n_mat": n_mat, "shard": str(shard_path), "extracted_kept": True, "status": "ok"})
        else:
            tmp_dir = TMP_EXTRACT / bearing
            if tmp_dir.exists():
                shutil.rmtree(tmp_dir)
            mats = _safe_extract_rar(rar_path, tmp_dir)
            if not mats:
                raise RuntimeError(f"No .mat files extracted from {fname}")
            n_mat = _build_shard(bearing, mats, shard_path)
            shutil.rmtree(tmp_dir)
            _log(f"SHARDED+CLEANED {bearing}: {n_mat} .mat files (free={_free_gib():.2f} GiB)")
            result.update({"n_mat": n_mat, "shard": str(shard_path), "extracted_kept": False, "status": "ok"})
        return result
    except Exception as exc:
        _log(f"ERROR {fname}: {exc}")
        result.update({"status": "error", "error": str(exc)})
        return result


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    SHARD_DIR.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(ZENODO_API, headers={"User-Agent": "MachinaSense-X/0.3.0 (research)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        rec = json.loads(r.read().decode())
    files = sorted(rec.get("files", []), key=lambda x: x["key"])
    lic = rec.get("metadata", {}).get("license", {}).get("id", "unknown")
    _log(f"Zenodo 15845309: {len(files)} files, license={lic}, free={_free_gib():.2f} GiB")

    results: list[dict[str, Any]] = []
    # Process existing shards first (fast local), then download remaining with bounded concurrency
    existing_keys = {p.name for p in OUT_DIR.glob("*.rar")}
    local_first = [f for f in files if f["key"] in existing_keys]
    remote_rest = [f for f in files if f["key"] not in existing_keys]

    for entry in local_first:
        results.append(_process_one(entry))

    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for res in ex.map(_process_one, remote_rest):
            results.append(res)

    if TMP_EXTRACT.exists() and not any(TMP_EXTRACT.iterdir()):
        TMP_EXTRACT.rmdir()

    results.sort(key=lambda r: r["bearing"])
    ok_count = sum(1 for r in results if r.get("status") == "ok")
    manifest = {
        "dataset_id": "paderborn_bearing_zenodo_15845309",
        "source_url": "https://zenodo.org/records/15845309",
        "license": lic,
        "acquisition_type": "real_lab_rig",
        "expected_bearings": len(files),
        "verified_bearings": ok_count,
        "total_mat_files": sum(int(r.get("n_mat", 0)) for r in results if r.get("status") == "ok"),
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "storage_note": "All verified .rar archives kept on disk under data/raw/external_vibration_paderborn/; original 9 extracted dirs retained; remaining 22 extracted into compact shards_31/*.npz (62 features + 3x2048 4kHz anti-aliased float16) and temp .mat dirs cleaned for disk safety.",
        "bearings": results,
    }
    MANIFEST_OUT.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    _log(f"COMPLETE: {ok_count}/{len(files)} bearings verified, {manifest['total_mat_files']} .mat files, free={_free_gib():.2f} GiB")
    return 0 if ok_count == len(files) else 1


if __name__ == "__main__":
    raise SystemExit(main())
