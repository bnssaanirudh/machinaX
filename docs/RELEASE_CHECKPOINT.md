# MachinaSense-X | Release checkpoint

## Run and operate

Use the [quickstart](PORTFOLIO_QUICKSTART.md) for replay. For a continuous deployment apply migrations 001 through 009, configure the same PostgreSQL URL, JWT signing secret and verified model registry as the API, then run a separate process:

    python -m machinasense.serving.stream_worker --interval 10

Use --once for a single sweep. Supervise the process with restart on failure. It reads 64 asset keys per page and calls the same fenced pipeline with the 60-second duration requirement. It uses the pipeline's latest-window policy. Backlogs may coalesce and it does not promise every historical cycle. Monitor FAILED, lease contention and pending counts. Do not run this command against the UI replay store expecting replay data to be staged.

Retention defaults to disabled. Optional --retention-days 7 removes only incomplete staging groups below 59.999 seconds when all reported ingest times are older than seven days. Enable it only with trustworthy ingest timestamps. Raw history and deduplication records are retained. Other stale groups need review. A worker restart can retry pending data.

## Rebuild the experiment

    python scripts/validate_full_ensemble.py data/raw/uci_hydraulic_447 artifacts/qualification/ensemble_guarded.json

Requires parsed_cache.npz and extracted/profile.txt. See [per-fold results](../artifacts/qualification/ensemble_guarded.json).
All 2,205 cycles were held out once, grouped into 40-cycle blocks. Five cycles were excluded around every held-out boundary between training, calibration and evaluation. Each fold refits logistic regression, XGBoost and a 12-epoch CompactCNN1D. Calibration fits temperatures and selects a threshold on the calibration partition. The weights are 45%, 35%, 20%. CNN inputs are normalized after resampling with training-only statistics. This reproduces the ensemble architecture with a new training recipe, not the published checkpoint. Standardization, weights and thresholds from deployed artifacts are never used to fit these folds.

The calibration-selected policy accepted 812 cycles and made 83 four-component errors (10.22% risk at 36.83% coverage). Fold index 2 contributed 58 errors. Its accumulator macro-F1 was 0.5832. The 5% target failed.

A post-hoc confidence floor of 0.80 accepted 198 cycles with zero observed errors, rejecting 2,007 including an entire fold. This low-coverage experiment is exploratory. Do not promote it or claim a safety guarantee. Freeze a minimum useful coverage with operators and evaluate on independent machines before changing policy.

## Three-minute demo and interview notes

- 0:00-0:30. Connect to the local demo tenant, open Fleet and identify the hydraulic rig. Explain recorded data provenance.
- 0:30-1:15. Replay a recorded cycle. Open Investigation, show the component predictions and sensor attribution. Explain why attribution does not establish causality.
- 1:15-2:00. Show an incomplete or corrupted sensor case in the reliability lab. Explain abstention, the 83 errors and why rejecting nearly everything is misleading.
- 2:00-2:35. Open the topology twin and incident review. Demonstrate human approval with actuation disabled.
- 2:35-3:00. Explain how a second worker resumes pending samples after a crash. Show the rollback regression and [architecture](END_TO_END_DISTRIBUTED_VALIDATION.md).

Resume bullet: Built a hydraulic condition-monitoring platform with React, FastAPI and PostgreSQL, implemented lease-fenced diagnostic writes and tested a three-model ensemble on 2,205 cycles across five guarded folds.

## Scope

The browser workflow records the automated walkthrough as a WebM together with screenshots. The cluster workflow builds an isolated image, reports high and critical scan findings, then tests pod replacement in a disposable kind cluster. Check the current workflow results before claiming either. A clean job does not mean a clean vulnerability report. No image is pushed. Staging needs an authorized host, domain and budget. No PLC, physical device, unattended 24-hour qualification or multi-machine validation is claimed. Keep the RC4 label and disclose the pre-existing code when checking hackathon eligibility.

## Follow-up validation

All policies below use the same five guarded folds and calibration thresholds.
The extra floors and agreement rule were evaluated after inspecting earlier results.
They are exploratory. The deployed policy remains unchanged.

| Additional rule | Accepted / 2205 | Four-component errors | Coverage | Accepted error |
|---|---:|---:|---:|---:|
| None | 812 | 83 | 36.83% | 10.22% |
| Logistic regression and XGBoost agree on all four components | 699 | 65 | 31.70% | 9.30% |
| Confidence at least 0.70 | 408 | 2 | 18.50% | 0.49% |
| Both rules | 401 | 2 | 18.19% | 0.50% |
| Confidence at least 0.80 | 198 | 0 | 8.98% | 0% |

At 0.70 the lowest fold coverage is 6.82% and the highest fold error is 1.61%.
Report coverage with error. This study alone cannot establish a reliable 5% bound for new machines.
Use an independent machine dataset with compatible channels and labels before promotion.

## Verify a local soak

Use a clean shell without a production database URL. Keep the machine awake for the full run.
Run from the project root in an installed environment:

    python scripts/run_rc4_application_soak.py --out artifacts/local-soak
    python scripts/verify_application_soak.py artifacts/local-soak

Use a new output directory per attempt. Interrupted attempts cannot be combined.
The verifier returns success only for PASS_24H. It cross-checks wall and monotonic
time, gaps, counts, per-prediction digests and SQLite integrity. A short smoke run
reports SHORT_RUN and exits nonzero even when all its checks pass. Run output
includes a local test database and should stay private. This is a synthetic
application qualification, with no network, plant or hardware claims.

Verified partial endurance evidence: [24 December 2026 checkpoint](ENDURANCE_CHECKPOINT_20261224.md). This does not close the 24-hour qualification gate.
