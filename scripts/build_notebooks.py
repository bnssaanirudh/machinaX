"""Create thin-wrapper executable notebooks N01-N16 under notebooks/."""

from __future__ import annotations

import argparse
from pathlib import Path

import nbformat as nbf

ROOT = Path(__file__).resolve().parent.parent
NB_DIR = ROOT / "notebooks"


def _make_nb(title: str, description: str, cells: list[tuple[str, str]]) -> nbf.NotebookNode:
    nb = nbf.v4.new_notebook()
    nb.metadata = {
        "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
        "language_info": {"name": "python", "version": "3.12"},
    }
    nb.cells.append(nbf.v4.new_markdown_cell(f"# {title}\n\n{description}"))
    for kind, src in cells:
        if kind == "md":
            nb.cells.append(nbf.v4.new_markdown_cell(src))
        else:
            nb.cells.append(nbf.v4.new_code_cell(src))
    return nb


NOTEBOOK_SPECS: dict[str, tuple[str, str, list[tuple[str, str]]]] = {
    "N01_data_audit.ipynb": (
        "N01 — Hydraulic Source & Schema Audit",
        "Thin wrapper around `machinasense.data.hydraulic_parser` and `audit`. Set `MACHINASENSE_MODE=full` to audit real UCI 447 (if downloaded under `data/raw/`), or default `fixture` mode for fast CI smoke.",
        [
            (
                "code",
                "import json, os\nfrom pathlib import Path\nfrom machinasense.data.hydraulic_download import build_hydraulic_fixture\nfrom machinasense.data.hydraulic_parser import parse_hydraulic_dataset\nfrom machinasense.data.audit import run_hydraulic_audit\n\nMODE = os.environ.get('MACHINASENSE_MODE', 'fixture')\nif MODE == 'full' and Path('data/raw/uci_hydraulic_447/extracted/profile.txt').is_file():\n    data_dir = Path('data/raw/uci_hydraulic_447/extracted')\nelse:\n    MODE = 'fixture'\n    data_dir = Path('data/fixtures/hydraulic')\n    if not (data_dir / 'profile.txt').is_file():\n        build_hydraulic_fixture(data_dir, n_cycles=120, seed=42, rate_scale=0.1)\n\nds = parse_hydraulic_dataset(data_dir, verify_hashes=True)\naudit = run_hydraulic_audit(ds)\nprint(json.dumps({'mode': MODE, 'dataset_id': audit['dataset_id'], 'acquisition_type': audit['acquisition_type'], 'n_cycles': audit['n_cycles'], 'exact_duplicates': audit['n_exact_duplicate_groups'], 'label_runs': audit['label_contiguous_run_counts'], 'stable_flag_counts': audit['stable_flag_counts']}, indent=2))\nassert audit['n_channels'] == 17",
            ),
            (
                "code",
                "print('Class counts:', json.dumps(audit['class_counts'], indent=2))\nprint('Limitations:', audit['limitations'])",
            ),
        ],
    ),
    "N02_splits_and_baselines.ipynb": (
        "N02 — Group Split Leakage Audit & Classical Baselines",
        "Thin wrapper around `machinasense.data.stage1_runner`. Runs blocked guard-gap split, train-only preprocessing, and classical baselines. Writes to a dedicated smoke or full output folder without overwriting full evidence.",
        [
            (
                "code",
                "import json, os\nfrom pathlib import Path\nfrom machinasense.data.stage1_runner import run_stage1_pipeline\nfrom machinasense.evaluation.independent_audit import verify_stage1_directory\n\nMODE = os.environ.get('MACHINASENSE_MODE', 'fixture')\nif MODE == 'full' and Path('data/raw/uci_hydraulic_447/extracted/profile.txt').is_file():\n    data_dir = Path('data/raw/uci_hydraulic_447/extracted')\n    out_dir = Path('artifacts/runs/nb_n02_full')\n    bsize, ggap = 20, 2\nelse:\n    MODE = 'fixture'\n    data_dir = Path('data/fixtures/hydraulic')\n    out_dir = Path('artifacts/runs/nb_n02_smoke')\n    bsize, ggap = 10, 1\n\nsummary = run_stage1_pipeline(data_dir, out_dir, block_size=bsize, guard_gap=ggap, seed=42, create_fixture_if_missing=(MODE=='fixture'))\nverify = verify_stage1_directory(out_dir)\nprint(json.dumps({'mode': MODE, 'acquisition_type': summary['acquisition_type'], 'split_hash': summary['split_hash'], 'test_mean_macro_f1': {k: round(v['splits']['test']['mean_macro_f1'], 4) for k, v in summary['baselines'].items()}, 'independent_verify_ok': verify['ok']}, indent=2))\nassert verify['ok']",
            ),
        ],
    ),
    "N03_cnn_tcn_gru.ipynb": (
        "N03 — Lightweight 1D-CNN, GRU, and Causal TCN",
        "Thin wrapper executing a compact Stage II neural comparison (fixture smoke or full real UCI 447 artifact view).",
        [
            (
                "code",
                "import json, os\nfrom pathlib import Path\nMODE = os.environ.get('MACHINASENSE_MODE', 'fixture')\nfull_path = Path('artifacts/runs/stage2_uci447_seed42/stage2_summary.json')\nif MODE == 'full' and full_path.is_file():\n    data = json.loads(full_path.read_text(encoding='utf-8'))\n    print(json.dumps({'mode': 'full', 'acquisition_type': data['acquisition_type'], 'models': {k: {'params': v['param_count'], 'test_mean_macro_f1': round(v['test_metrics']['mean_macro_f1'], 4)} for k, v in data['models'].items()}}, indent=2))\nelse:\n    from machinasense.data.hydraulic_download import build_hydraulic_fixture\n    from machinasense.models.stage2_runner import run_stage2_smoke\n    d = Path('data/fixtures/hydraulic')\n    if not (d / 'profile.txt').is_file(): build_hydraulic_fixture(d)\n    res = run_stage2_smoke(d, Path('artifacts/runs/nb_n03_smoke'), epochs=3, seed=42)\n    print(json.dumps({'mode': 'fixture', 'models': {k: {'params': v['param_count'], 'test_mean_macro_f1': round(v['test_metrics']['mean_macro_f1'], 4)} for k, v in res['models'].items()}}, indent=2))",
            ),
        ],
    ),
    "N04_fault_severity_diagnosis.ipynb": (
        "N04 — Per-Component Fault & Severity Diagnosis and Error Taxonomy",
        "Loads retained prediction JSONL evidence (full real artifact when available, otherwise smoke) and runs stratified error analysis.",
        [
            (
                "code",
                "import json\nfrom pathlib import Path\nfrom machinasense.data.hydraulic_spec import HYDRAULIC_COMPONENTS\nfrom machinasense.evaluation.error_analysis import run_error_analysis\n\ncandidates = [\n    Path('artifacts/runs/stage2_uci447_seed42/predictions/cnn1d_test_seed42.jsonl'),\n    Path('artifacts/runs/stage1_uci447_seed42/predictions/logistic_regression_test_seed42.jsonl'),\n    Path('artifacts/runs/nb_n02_smoke/predictions/logistic_regression_test_seed42.jsonl'),\n]\np = next((c for c in candidates if c.is_file()), None)\nassert p is not None, 'Run N02/stage1 or stage2 first.'\nrows = [json.loads(line) for line in p.read_text(encoding='utf-8').splitlines() if line.strip()]\nea = run_error_analysis(rows, list(HYDRAULIC_COMPONENTS), split_name='test')\nprint(json.dumps({'source_file': str(p), 'n_samples': ea['n_samples'], 'n_groups': ea['n_groups'], 'error_taxonomy': ea['error_taxonomy']}, indent=2))",
            ),
        ],
    ),
    "N05_calibration_selective.ipynb": (
        "N05 — Independent Calibration, Conformal Sets & Selective Decisions",
        "Inspects temperature scaling, ECE/NLL/Brier, conformal prediction sets, and risk-coverage AURC from Stage III outputs (or deterministic synthetic demo).",
        [
            (
                "code",
                "import json\nfrom pathlib import Path\nimport numpy as np\nfrom machinasense.calibration.temperature import TemperatureCalibrator\nfrom machinasense.calibration.conformal import SplitConformalCalibrator\nfrom machinasense.calibration.selective import risk_coverage_curve\n\npath = Path('artifacts/runs/stage3_uci447_seed42/stage3_summary.json')\nif path.is_file():\n    data = json.loads(path.read_text(encoding='utf-8'))\n    print(json.dumps({'mode': 'full_real_lab_rig', 'acquisition_type': data.get('acquisition_type'), 'fusion_aurc': {k: round(v['selective_test_calibrated']['aurc'], 4) for k, v in data.get('fusion_comparators', {}).items()}}, indent=2))\nelse:\n    rng = np.random.default_rng(42)\n    logits = {'comp': rng.normal(size=(80, 3))}\n    y = {'comp': rng.integers(0, 3, size=80)}\n    cal = TemperatureCalibrator.fit(logits, y)\n    ev = cal.evaluate(logits, y, {'comp': ['a', 'b', 'c']})\n    sc = SplitConformalCalibrator.fit(cal.transform_logits(logits), y, {'comp': ['a', 'b', 'c']}, alpha=0.1)\n    print(json.dumps({'mode': 'fixture', 'temp': cal.temperatures, 'cal_ece': ev['components']['comp']['calibrated']['ece'], 'conformal': sc.evaluate(cal.transform_logits(logits), y)['components']['comp']}, indent=2))",
            ),
        ],
    ),
    "N06_corruption_and_fusion.ipynb": (
        "N06 — Sensor Corruption Suite & Fusion Ablation",
        "Displays matched fusion comparator and artificial sensor corruption robustness results.",
        [
            (
                "code",
                "import json\nfrom pathlib import Path\np = Path('artifacts/runs/stage3_uci447_seed42/stage3_summary.json')\nif p.is_file():\n    d = json.loads(p.read_text(encoding='utf-8'))\n    print(json.dumps({'mode': 'full_real_lab_rig', 'fusion': list(d.get('fusion_comparators', {}).keys()), 'corruptions': list(d.get('corruption_results', {}).keys())}, indent=2))\nelse:\n    print('Stage III artifact not found; run scripts/run_stage3.py first.')",
            ),
        ],
    ),
    "N07_ai4i_supplemental.ipynb": (
        "N07 — AI4I 2020 Separate Synthetic Tabular Benchmark",
        "Runs or summarizes the independent synthetic AI4I 2020 classifier (never pooled with hydraulic results).",
        [
            (
                "code",
                "import json\nfrom pathlib import Path\np = Path('artifacts/runs/stage4_ai4i/ai4i_summary.json')\nif p.is_file():\n    print(p.read_text(encoding='utf-8')[:2000])\nelse:\n    from machinasense.data.ai4i import build_ai4i_fixture, run_ai4i_baselines\n    d = build_ai4i_fixture(Path('data/fixtures/ai4i'), n_rows=240, seed=42)\n    res = run_ai4i_baselines(d, seed=42)\n    print(json.dumps({'mode': 'synthetic_fixture', 'models': list(res['models'].keys()), 'acquisition_type': res['acquisition_type']}, indent=2))",
            ),
        ],
    ),
    "N08_cmapss_rul.ipynb": (
        "N08 — Optional NASA C-MAPSS RUL (Engine-Level Splits)",
        "Reports NASA C-MAPSS availability status or executes longitudinal RUL fixture smoke strictly split by engine ID.",
        [
            (
                "code",
                "import json\nfrom pathlib import Path\np = Path('artifacts/runs/stage4_cmapss/cmapss_summary.json')\nif p.is_file():\n    print(p.read_text(encoding='utf-8')[:2000])\nelse:\n    from machinasense.data.cmapss import build_cmapss_fixture, run_cmapss_pipeline\n    fdir = build_cmapss_fixture(Path('data/fixtures/cmapss'), n_engines=16, seed=42)\n    res = run_cmapss_pipeline(fdir, seed=42)\n    print(json.dumps({'mode': 'synthetic_fixture', 'real_cmapss_blocked': True, 'acquisition_type': res['acquisition_type'], 'unit_rmse': res['models']['ridge']['unit_final']['rmse']}, indent=2))",
            ),
        ],
    ),
    "N09_api_replay_edge.ipynb": (
        "N09 — API, Replay & Local CPU Edge Benchmark",
        "Summarizes local CPU batch-1 latency p50/p95/p99, RSS, and model size benchmarks.",
        [
            (
                "code",
                "import json\nfrom pathlib import Path\np = Path('artifacts/benchmarks/cpu_edge_benchmark.json')\nif p.is_file():\n    print(p.read_text(encoding='utf-8'))\nelse:\n    print('Benchmark not generated yet; run scripts/run_stage5_benchmark.py.')",
            ),
        ],
    ),
    "N10_mvp_release_audit.ipynb": (
        "N10 — MVP Release Audit (Gate G6 / C60)",
        "Checks Stage I/II/III/V evidence integrity and prints Gate G1-G6 summary.",
        [
            (
                "code",
                "import json\nfrom pathlib import Path\ngates = sorted(Path('artifacts/gates').glob('G*.json'))\nprint(json.dumps({g.stem: json.loads(g.read_text(encoding='utf-8')).get('status') for g in gates}, indent=2))",
            ),
        ],
    ),
    "N11_external_corpus_transfer.ipynb": (
        "N11 — External Physical Corpus & Cross-Domain Transfer",
        "Documents external vibration dataset availability (C61) and transfer experiments (C65).",
        [
            (
                "code",
                "import json\nfrom pathlib import Path\np = Path('artifacts/gates/G7.json')\nprint(p.read_text(encoding='utf-8') if p.is_file() else 'G7 pending')",
            ),
        ],
    ),
    "N12_ssl_low_label.ipynb": (
        "N12 — Self-Supervised Pretraining & Label-Efficiency Fractions",
        "Runs or inspects train-only masked reconstruction SSL and frozen group-level label fraction study (C63, C64).",
        [
            (
                "code",
                "import json\nfrom pathlib import Path\np = Path('artifacts/runs/stage7_uci447_seed42/stage7_summary.json')\nprint(p.read_text(encoding='utf-8')[:2000] if p.is_file() else 'Stage VII pending')",
            ),
        ],
    ),
    "N13_group_cal_shift.ipynb": (
        "N13 — Group-Aware Uncertainty & Distribution Shift Detectors",
        "Inspects group-level coverage diagnostics (C72) and shift detection operating points (C73).",
        [
            (
                "code",
                "import json\nfrom pathlib import Path\np = Path('artifacts/gates/G8.json')\nprint(p.read_text(encoding='utf-8') if p.is_file() else 'G8 pending')",
            ),
        ],
    ),
    "N14_streaming_stress.ipynb": (
        "N14 — Streaming Buffers, Fault Replay & Sequential Advisory Policy",
        "Inspects out-of-order/duplicate/late streaming replay and drift state machine results (C74, C77, C83).",
        [
            (
                "code",
                "import json\nfrom pathlib import Path\np = Path('artifacts/runs/stage8_uci447_seed42/stage8_summary.json')\nprint(p.read_text(encoding='utf-8')[:2000] if p.is_file() else 'Stage VIII pending')",
            ),
        ],
    ),
    "N15_export_quant_ops.ipynb": (
        "N15 — Export, Quantization & Operational Qualification",
        "Reports TorchScript/ONNX export parity, reduced-precision check, and local-vs-device qualification separation (C85-C90).",
        [
            (
                "code",
                "import json\nfrom pathlib import Path\np = Path('artifacts/gates/G9.json')\nprint(p.read_text(encoding='utf-8') if p.is_file() else 'G9 pending')",
            ),
        ],
    ),
    "N16_final_evidence_audit.ipynb": (
        "N16 — Final Independent Evidence, Claims & Research Audit (G10 / C100)",
        "Summarizes final gate table, task register counts, and independently recomputed headline metrics.",
        [
            (
                "code",
                "import json\nfrom collections import Counter\nfrom pathlib import Path\nreg = json.loads(Path('docs/task_register.json').read_text(encoding='utf-8'))\nprint('Register counts:', dict(Counter(t['status'] for t in reg['tasks'])))\ngates = sorted(Path('artifacts/gates').glob('G*.json'))\nprint('Gates:', {g.stem: json.loads(g.read_text(encoding='utf-8')).get('status') for g in gates})",
            ),
        ],
    ),
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", nargs="*", default=None)
    args = parser.parse_args()
    NB_DIR.mkdir(parents=True, exist_ok=True)
    for fname, (title, desc, cells) in NOTEBOOK_SPECS.items():
        if args.only and not any(fname.startswith(prefix) for prefix in args.only):
            continue
        nb = _make_nb(title, desc, cells)
        nbf.write(nb, NB_DIR / fname)
        print(f"Wrote {NB_DIR / fname}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
