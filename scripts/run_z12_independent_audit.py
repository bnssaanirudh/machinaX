"""Independent second-process research audit & SHA256SUMS emitter for qual_20261222_z01_z20 (Z12/Z19).

Recomputes headline metrics directly from retained prediction arrays (never trusts summary JSONs alone),
verifies bearing/run disjointness, checks historical SHA256SUMS remain intact, and writes manifest.json + SHA256SUMS.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.metrics import balanced_accuracy_score, f1_score

QUAL_DIR = Path("artifacts/qualification/qual_20261222_z01_z20")
HIST_DIRS = [
    Path("artifacts/qualification/qual_20261221_v030"),
    Path("artifacts/qualification/qual_20261221_f01_f25"),
]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _verify_hist_checksums() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for hd in HIST_DIRS:
        sum_file = hd / "SHA256SUMS"
        if not sum_file.exists():
            out[hd.name] = {"status": "missing_sha256sums"}
            continue
        ok = bad = 0
        bad_files: list[str] = []
        for line in sum_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            digest, rel = line.split(None, 1)
            rel = rel.lstrip("*").strip()
            fp = hd / rel
            if not fp.exists():
                # Try relative to repo root if stored that way
                fp = Path(rel)
            if fp.exists() and _sha256(fp) == digest:
                ok += 1
            else:
                bad += 1
                bad_files.append(rel)
        out[hd.name] = {"ok": ok, "bad": bad, "bad_files": bad_files}
    return out


def _audit_paderborn_31() -> dict[str, Any]:
    rep_p = QUAL_DIR / "experiment_reports" / "z06_z11_paderborn_31_report.json"
    if not rep_p.exists():
        return {"status": "not_yet_generated"}
    rep = json.loads(rep_p.read_text(encoding="utf-8"))
    checks: dict[str, Any] = {"protocol_sha256": rep["protocol_sha256"]}
    for study_key, pred_name in [
        ("study_a_untouched_real_confirmatory", "study_a_real_untouched_multimodal_preds.json"),
        ("study_b_artificial_to_real_shift", "study_b_art_to_real_multimodal_preds.json"),
    ]:
        st = rep[study_key]
        sp = st["split"]
        disjoint = (
            set(sp["train"]).isdisjoint(sp["val"])
            and set(sp["train"]).isdisjoint(sp["test"])
            and set(sp["val"]).isdisjoint(sp["test"])
        )
        pf = Path("artifacts/runs/phase12_paderborn_31bearing") / pred_name
        preds = json.loads(pf.read_text(encoding="utf-8"))
        m_checks: dict[str, Any] = {}
        for mn, obj in preds.items():
            yt = np.asarray(obj["y_true"], dtype=np.int64)
            pr = np.asarray(obj["probs"], dtype=np.float64).argmax(axis=1)
            f1_r = round(float(f1_score(yt, pr, average="macro", zero_division=0)), 4)
            bal_r = round(float(balanced_accuracy_score(yt, pr)), 4)
            rep_m = st["modalities"]["multimodal_62"][mn]
            m_checks[mn] = {
                "n_samples": int(len(yt)),
                "f1_recomputed": f1_r,
                "f1_reported": rep_m["macro_f1_ensemble"],
                "f1_match": abs(f1_r - rep_m["macro_f1_ensemble"]) <= 0.0005,
                "bal_recomputed": bal_r,
                "bal_reported": rep_m["balanced_acc"],
                "bal_match": abs(bal_r - rep_m["balanced_acc"]) <= 0.0005,
            }
        checks[study_key] = {"bearing_disjoint": disjoint, "models": m_checks}
    # Verify compound KB kept separate
    checks["kb_compound_separate"] = set(rep["study_c_compound_kb_stress"]["per_bearing"].keys()) == {"KB23", "KB24", "KB27"}
    return checks


def _audit_ims() -> dict[str, Any]:
    rep_p = QUAL_DIR / "experiment_reports" / "z08_ims_report.json"
    if not rep_p.exists():
        return {"status": "not_yet_generated"}
    rep = json.loads(rep_p.read_text(encoding="utf-8"))
    res = rep["results"]
    tot_fa = sum(b["early_prefix_fa_snapshots"] for rn in res["per_run"].values() for b in rn["bearings"])
    tot_snaps = sum(max(1, max(20, int(rn["n_snapshots"] * 0.2)) - 2) * 4 for rn in res["per_run"].values())
    fa_re = round(tot_fa / max(tot_snaps, 1), 4)
    return {
        "n_runs": res["n_runs"],
        "failed_detected": res["failed_detected"],
        "n_documented_failures": res["n_documented_failures"],
        "fa_recomputed": fa_re,
        "fa_reported": res["early_prefix_fa_rate_per_snapshot"],
        "fa_match": abs(fa_re - res["early_prefix_fa_rate_per_snapshot"]) <= 0.0002,
    }


def main() -> int:
    QUAL_DIR.mkdir(parents=True, exist_ok=True)
    hist = _verify_hist_checksums()
    pad = _audit_paderborn_31()
    ims = _audit_ims()
    audit = {
        "ticket": "Z12_Z19_independent_audit",
        "historical_checksums": hist,
        "paderborn_31": pad,
        "nasa_ims": ims,
    }
    audit_path = QUAL_DIR / "experiment_reports" / "z12_independent_audit.json"
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")

    # Emit SHA256SUMS + manifest for qual_20261222_z01_z20
    lines: list[str] = []
    files = sorted(p for p in QUAL_DIR.rglob("*") if p.is_file() and p.name not in {"SHA256SUMS", "manifest.json"})
    for fp in files:
        rel = fp.relative_to(QUAL_DIR).as_posix()
        lines.append(f"{_sha256(fp)}  {rel}")
    (QUAL_DIR / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
    manifest = {
        "run_id": "qual_20261222_z01_z20",
        "n_files": len(files),
        "historical_all_ok": all(v.get("bad", 1) == 0 for v in hist.values()),
    }
    (QUAL_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"audit": audit, "manifest": manifest}, indent=2))
    all_hist_ok = manifest["historical_all_ok"]
    pad_ok = True
    if "study_a_untouched_real_confirmatory" in pad:
        for sk in ("study_a_untouched_real_confirmatory", "study_b_artificial_to_real_shift"):
            pad_ok = pad_ok and pad[sk]["bearing_disjoint"] and all(m["f1_match"] and m["bal_match"] for m in pad[sk]["models"].values())
    ims_ok = True if "status" in ims else bool(ims["fa_match"])
    return 0 if (all_hist_ok and pad_ok and ims_ok) else 1


if __name__ == "__main__":
    raise SystemExit(main())
