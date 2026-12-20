# MachinaSense-X — Master Implementation Plan
**Date:** 20 December 2026  
**Status:** proposed implementation, not a verified repository audit.  
**Goal:** a reproducible, lightweight deep-learning system for industrial machine condition monitoring, uncertainty-aware fault diagnosis and (only where longitudinal failure labels exist) remaining-useful-life prognostics.

## 1. Delivery strategy

Build a reliable condition-monitoring vertical slice first. On the UCI hydraulic rig, predict component fault/severity from a completed 60-second sensor cycle. Output separate component diagnoses, confidence, traceable sensor evidence and an abstention/escalation recommendation. Do not call contemporaneous diagnosis "early prediction"; early prediction requires labels at a later horizon and a leakage-free temporal protocol. Never issue automatic shutdown or safety-critical maintenance orders from an unqualified model.

MVP: CPU-compatible, one real test-rig dataset, baseline + compact neural network, saved predictions, evaluation notebook, REST API and dashboard. Extend to robustness, selective decisions, RUL, stream replay and edge qualification only after MVP is tested. Proposed research direction: a quality-conditioned, calibrated selective diagnostic mechanism combining component-aware sensor fusion with operating-condition and missing-channel shifts. This is a hypothesis, not a confirmed original invention or patent claim.

## 2. Data and evidence contracts

| Source | Use | Reality and limitations |
|---|---|---|
| [UCI Hydraulic Systems](https://archive.ics.uci.edu/dataset/447/condition%2Bmonitoring%2Bof%2Bhydraulic%2Bsystems) | Primary multi-task fault/severity classification; cycle-grouped robustness | 2,205 measured 60-second cycles from an experimental hydraulic test rig, multiple sensor rates, four component conditions. Physical lab data, not field fleet validation. Stable-condition indicator must be carefully interpreted; avoid using target-side metadata as inputs. |
| [UCI AI4I 2020](https://archive.ics.uci.edu/dataset/601/ai4i) | Supplemental tabular classification and failure-mode demonstrations | 10,000 synthetic examples, 6 features. Exclude identifiers, machine-failure flag and failure-mode flags from features for corresponding prediction tasks. Never present as measured industrial data or genuine run-to-failure trajectories. |
| [NASA CMAPSS Jet Engine Simulated Data](https://data.nasa.gov/dataset/cmapss-jet-engine-simulated-data) | Optional RUL benchmark, distinct from hydraulic task | Simulated fleet trajectories; split by engine. Verify files, terms and download availability before beginning. Distinguish dataset from simulator/software download, whose availability may be restricted. |
| Additional real machinery corpus | Optional cross-domain robustness replication | Select only after checking official dataset, acquisition setting, license, labels and split grouping; no assumption of direct hydraulic label equivalence. |

No fabricated results, no silent synthetic substitution, no redistribution of restricted raw data. Download scripts record origin, date, license, SHA-256, shape, schema, and failures. Freeze raw files, split index files, configs, seeds and dependency lock. Do not commit raw data by default. All preprocessing fit on training only. Missing-data stress tests explicitly separate natural and injected missingness. Audit adjacent cycle correlations, repeated settings and recorded episode/condition metadata before splitting: prioritize independent physical runs or contiguous/well-separated blocks where available; if only ordered cycles exist, predefine conservative time blocks and document inability to establish run-level independence. Retain a fixed held-out test; calibration group disjoint from train, model selection and test. Do not repeatedly tune on test. Use group identifiers for grouping only, not target-derived predictive shortcuts. If any condition level has insufficient support for a feasible group split, report it, redefine estimand or label coverage before model selection; do not quietly random-split correlated cycles.

## 3. Architecture

```text
dataset adapter -> raw manifest -> split registry -> training-only preprocessing
                                            |
                      fixed cycle / engine window representation + masks
                                            |
     statistical features -> classical baselines
     sensor streams -> per-rate / per-sensor encoder -> quality-aware fusion
                                                            |
                                   component heads / optional RUL head
                                                            |
                             independent calibration + OOD/quality checks
                                                            |
                        structured diagnostic / abstention + evidence record
                                                            |
                   local replay -> FastAPI -> operator dashboard / audit store
```

Suggested stack: Python 3.11/3.12, numpy, pandas, scipy, scikit-learn, PyTorch, pytest, FastAPI/Pydantic, SQLite for local replay history, Streamlit for initial dashboard, GitHub Actions. Version-lock compatible dependencies rather than assuming versions. CPU smoke default, optional CUDA GPU runs. Keep dataset modules and task-specific outputs independent.

Proposed interfaces:
- DatasetManifest(source_id, license, version, file_hashes, schema, acquisition_type).
- SensorCycle(sample_id, dataset_id, group_id, observed_until, channels, sampling_rates, masks); labels held in a separate target table.
- SplitManifest(train_ids, validation_ids, calibration_ids, test_ids, group_policy, seed, sha256).
- PredictionRecord(sample_id, model_id, input_manifest_hash, prediction_time, component_probabilities, uncertainty, quality, abstain, reason_codes, evidence, latency_ms).
- RULRecord(unit_id, cycle, point_estimate, interval, coverage_target, model_id), optional distinct endpoint.
- ModelBundle(model weights, config, normalizer, class map, calibration state, train/split hash, metrics, environment, model card).
- Explainability: per-channel occlusion/sensitivity and stable features, not claims of causal diagnosis.

Suggested repo:
```text
configs/{data,train,eval}/
src/machinasense/{data,features,models,calibration,evaluation,robustness,serving,replay,storage}/
scripts/{fetch_data,train,evaluate,report,replay,verify_evidence}.py
notebooks/N01_data_audit.ipynb ... N10_release_audit.ipynb
tests/{unit,integration,regression}/
app/  docs/  schemas/  .github/workflows/
artifacts/   # local output, publish reviewed compact evidence only
```

## 4. Implementation register — C01–C60

For every ticket: implement in small commits; add reproducible tests; note exact paths, command, exit status and evidence in docs/TASK_REGISTER.md. Status must be TODO, IN_PROGRESS, PARTIAL, BLOCKED or DONE; no DONE before acceptance runs. Missing data/hardware dependencies are BLOCKED or PARTIAL, never simulated as actual qualification.

### Stage I — foundation, data, leakage controls (C01–C10)
- C01 Repository bootstrap: pyproject, license/ownership decision, README, src-layout, Ruff, pytest, ignored artifacts. Acceptance: clean editable install + import + tests.
- C02 Config and manifest schemas: typed validation, deterministic config digest, schema version. Reject unknown dataset IDs and invalid units.
- C03 UCI hydraulic downloader: idempotent download, SHA256, source/license provenance. Acceptance: verified manifest and safe archive extraction; offline fixture path.
- C04 Hydraulic parser: parse supplied sensor files at native rates, profile targets and cycle alignment; check shapes, column semantics and masks, fail on mismatch.
- C05 Exploratory audit: distributions, rates, class/severity counts, correlation, stability labels, duplicate/adjacent cycles. Record actual dataset provenance and limitations.
- C06 Deterministic split registry: group/blocked split strategy before inspecting test metrics; train/validation/calibration/test disjointness assertions; seed and index artifact.
- C07 Feature/preprocess pipeline: per-channel train-only scaling; statistics including mean, std, quantiles, RMS, slope; missing indicators; verify no target leakage and reproducible transform.
- C08 Classical baselines: majority, logistic regression, random forest, optional gradient boosting; consistent split, class imbalance strategy and train/validation model selection.
- C09 Dataset quality tests: corrupted files, unsafe zip paths, invalid timestamps, missing channels, target-mutation and split leakage detection.
- C10 Stage gate: N01/N02 reproducible CPU run; saved manifests and predictions; no deep training until data protocol and baselines pass.

### Stage II — first deep-learning MVP (C11–C20)
- C11 Tensor adapter: native-rate channel tensors or documented anti-aliased resampling; per-channel masks; batch collation and deterministic loaders.
- C12 Compact 1D-CNN baseline: temporal convolution, pooling, independent component heads; cross-entropy and train-only balanced weighting. Test shapes, gradients, CPU forward.
- C13 GRU or TCN comparator: modest size and comparable tuning budget; frozen model selection protocol and latency measurements.
- C14 Multi-task loss and class map: component-specific legal severity mappings; mask unavailable labels; per-component loss logging; no stability label leakage.
- C15 Trainer: seeded training, early stopping on validation macro-F1, checkpoint/restart, finite loss, best model export, CPU/GPU profile.
- C16 Evaluator: component macro-F1, balanced accuracy, per-class precision/recall, confusion matrix, exact multi-component accuracy; PR-AUC only with clear binary event definition/support.
- C17 Error analysis: stratify by severity, condition grouping and stability status where legitimate; keep split and support visible.
- C18 Basic REST endpoint: /health, /v1/models, /v1/diagnose; deterministic model loading and input validation; output model hash and flags.
- C19 Streamlit local dashboard: upload demo or replay authorized samples, sensor traces, diagnosis, confidence, component view, unavailable/abstention state; label all demo data.
- C20 MVP gate: independent clean-install replay; one physical-data end-to-end model run, baseline comparison, actual held-out predictions, endpoint tests, one documented demo. Do not require neural superiority to declare working MVP.

### Stage III — trustworthy diagnostic research (C21–C32)
- C21 Independent calibration: fit temperature scaling on calibration only; report reliability diagram, ECE with bin details, NLL, Brier per head.
- C22 Quality metrics: missingness, clipping, flatlines, timestamp irregularity, saturation and range checks. Quality thresholds calibrated on train/validation; test explicitly.
- C23 Quality-conditioned fusion: separate sensor encoders, mask-aware normalized gating, quality vector input; all-missing case must abstain; test channel ordering and invalid masks.
- C24 Fusion comparators: concatenation, equal pooling, mask-only gating and learned quality gating; matched train/tuning budget, parameter counts and latency.
- C25 Selective diagnostics: confidence/quality decision gate, explicit reason code and UNKNOWN. Tune coverage/risk operating point on calibration only; evaluate risk-coverage curves/AURC; avoid treating abstentions as correct.
- C26 Conformal prediction option: component-wise split conformal sets using disjoint calibration; demonstrate empirical coverage and set size under intended exchangeability assumptions; no unqualified shifted-data coverage guarantee.
- C27 Sensor corruption suite: deterministic missing channel, packet drop, additive noise, clipping, bias drift and timestamp faults; publish severity and masks; keep corruptions labeled artificial.
- C28 Operating-condition evaluation: held-out blocks/conditions if supported, distinguish covariate shift and unseen labels; unknown class rejection only with defensible setup.
- C29 Evidence attribution: per-sensor occlusion and compact diagnostic evidence record, check faithfulness through ablation and consistency under perturbation; no causal claim.
- C30 Unified decision record: bind prediction to input digest, model digest, calibration version, policy, result, quality flags; canonical serialization and tamper tests.
- C31 Controlled ablation: remove quality gate, calibration, missing masks and multi-task fusion individually; risk-coverage and paired group-level uncertainty; compare to simpler models.
- C32 Research gate: frozen protocol, 3+ predefined seeds where feasible, complete per-sample evidence, clear failures and negative findings; result claims restricted to evaluated setting.

### Stage IV — optional AI4I and prognostics (C33–C42)
- C33 AI4I downloader/schema; target leakage tests including all fault labels; distinguish synthetic.
- C34 AI4I baselines: calibrated logistic, random forest/boosted trees and small MLP; class imbalance and PR-AUC/recall/false alarms with support.
- C35 AI4I adapter and UI mode: independent model/task, no artificial temporal sequences or cross-dataset pooled headline score.
- C36 NASA C-MAPSS dataset availability audit and parser: official provenance/license, exact subsets, engine ID, cycles/settings/sensors; block if files absent.
- C37 Engine-level splits: fit preprocessing only on training engines; official test where available; windows cannot cross engines; compute RUL using training failure history and supplied test labels.
- C38 RUL baseline: validation-selected mean/median and regression models; optional LSTM/TCN comparators. Document label clipping if used; report uncapped evaluation.
- C39 RUL uncertainty: quantile regression or conformal interval, MAE/RMSE/coverage/width; calibration by engine, not overlapping window count.
- C40 RUL evaluation: per-unit final prediction and per-cycle diagnostics separately; official score only with verified formula; no conflation with hydraulic health.
- C41 Replay for RUL: chronological causal windows, simulated engine provenance displayed; no automatic maintenance decisions.
- C42 Extension gate: reports per source; optional unavailable assets recorded as BLOCKED; no simulated dataset called field validation.

### Stage V — deployable demonstration (C43–C52)
- C43 Persistent SQLite audit: transactional inserts, schema migrations, uniqueness and crash recovery tests.
- C44 Replay service: time-ordered events, configurable speed, deterministic replay, late/duplicate/missing event handling; explicit synthetic vs recorded flag.
- C45 Model registry: immutable bundles, file checksums, model/calibration hash validation, rollback, reject corrupt bundle.
- C46 API security: request size limits, input range/schema rules, authenticated deployment profile; no secrets in repo, explicit local-only mode, rate limiting.
- C47 Operational dashboard: fleet demo, fault/severity, uncertainty and abstention, sensor quality, alarm history, artifact links; keyboard accessibility and labels.
- C48 Alert policy: configurable persistence/debounce/hysteresis; demonstrate false alerts per cycle or per recorded hour only when valid; acknowledgement, no actuation.
- C49 Deployment: Docker build, compose health checks actually call API, pinned dependencies, non-root user and minimal runtime; local demo verified.
- C50 Edge benchmark: CPU batch-1 latency p50/p95/p99, throughput, memory, model size, warmup and hardware declared; optional export/quantization with accuracy/calibration equivalence.
- C51 Observability: structured logs, endpoint latency, quality metrics, drift indicator, alert reason counts; never expose raw sensitive data by default.
- C52 Reliability gate: malformed inputs, unavailable sensor, corrupt model, restart/replay, offline demo and rollback tests. No claim of hardware/industrial qualification without real trial.

### Stage VI — reproducibility, research and release (C53–C60)
- C53 Formal experimental protocol: specify RQs, baseline budget, split hashes, metrics, aggregation and confidence intervals before final tests.
- C54 Benchmark matrix: 3+ seeds, same split/model search resources, paired comparisons via block/engine bootstrap where defensible, full metric tables with effect sizes/support.
- C55 Independent evidence audit: recompute headline metrics from predictions; verify all artifact hashes, reproducible notebook paths and expected counts; separate current vs historical runs.
- C56 Notebook execution: runnable docs with smoke/full profiles and preserved real results; do not overwrite full evidence with smoke runs.
- C57 Technical report and model cards: dataset type, failure modes, shifts, reject conditions, privacy/operational risk, honest results and limitations.
- C58 Literature/prior-art review: search sensor fusion, fault diagnosis, selective classification, calibration, missing modality robustness and maintenance systems. Record closest methods and exact distinctions; confidential invention review before further public disclosure if pursuing patent.
- C59 Release CI: lint/types as configured, unit/integration smoke, dependency audit, container and evidence checks, reproducibility instructions and tagged artifact manifest. Verify CI status, not just YAML.
- C60 Final acceptance: release checklist, architecture diagram, placement demo, runbook, test/evidence matrix, bug backlog and limitations. No patentability or production readiness assertion without external verification.

## 5. Notebook map

| Notebook | Purpose | Output |
|---|---|---|
| N01 | Provenance, hydraulic shape & label audit | Manifest, coverage report |
| N02 | Split leakage and feature baselines | Frozen split, baseline predictions |
| N03 | CNN and temporal comparator | Learning curves, checkpoints |
| N04 | Fault and severity metrics | Per-component results, errors |
| N05 | Calibration and selective prediction | Reliability and coverage-risk curves |
| N06 | Sensor corruption and fusion ablation | Per-condition/seed robustness tables |
| N07 | AI4I independent supplemental task | Tabular results labeled synthetic |
| N08 | Optional C-MAPSS RUL | Engine-based metrics and intervals |
| N09 | API/replay/edge performance | Request traces, device timing |
| N10 | Evidence verification and final report | Verified hashes, metrics, model cards |

Keep notebook code thin: import tested library functions; one command executes CPU smoke; full notebook retrieves immutable artifact paths and explicitly runs training if requested. Data/network unavailable -> informative SKIP/BLOCKED. Preserve raw predictions for every evaluated sample and seeds; aggregate scripts must be deterministic.

## 6. Research questions and acceptance

- RQ1: Does a compact multi-task neural model improve held-out physical-rig fault/severity diagnosis over strong classical baselines? Require per-component macro-F1, paired uncertainty and latency. Improvement is tested, not pre-assumed.
- RQ2: Does quality-aware fusion improve diagnostic risk at matched coverage under controlled sensor dropout/noise, vs mask-only and plain fusion? Evaluate clean and shifted test sets separately; freeze corruption parameters.
- RQ3: Can calibration/abstention reduce accepted errors without unacceptable loss of coverage? Report accepted risk, coverage, calibration error and class-specific rejection rates.
- RQ4 (optional): Does uncertainty-aware longitudinal prognostics produce useful RUL intervals on explicitly simulated engine trajectories? Report unit-level error and coverage; no cross-task pooled score.
- RQ5: Can the pipeline run reliably on commodity CPU or selected edge hardware? Measure actual device and data shape. A demo is not a plant deployment.

Engineering acceptance: deterministic split, reproducible metrics, no leakage in audited paths, no crash on bad inputs, explicit UNKNOWN, evidence verifiable. Performance targets are proposed operational objectives, not already achieved: use 0.8 nominal coverage and 5% accepted-error risk as calibration study targets where attainable; if infeasible present the tradeoff, not relaxed retrospective targets. No arbitrary accuracy claim. Avoid single best-seed reporting; avoid false precision. Don't use sample-wise bootstrap for highly correlated cycles. Clearly state limitations of grouping and calibration exchangeability. For resource-constrained runs start with lightweight CNN, small classical baseline search and seeds 17, 42, 88; increase budget only after observing actual profiling.

## 7. Work order and timeline (indicative, not a commitment)

1. C01–C10 (1–2 focused days): get data and valid comparisons.
2. C11–C20 (2–4 days): first trained neural model + dashboard/API. This is the easiest usable flagship slice.
3. C21–C32 (3–6 days): defensible robustness and uncertainty contributions.
4. C33–C42 (2–5 days, conditional availability): optional independent datasets/tasks.
5. C43–C52 (2–4 days): product engineering and deployment.
6. C53–C60 (2–5 days): experiments, evidence audit, final release.
Time assumes available developer time, data and compute; repeat failed gates as necessary. Avoid spending time on optional tasks before the main hydraulic evaluation is sound.

## 8. Codex handoff — first implementation

> You are a senior industrial machine-learning engineer. Implement MachinaSense-X stages C01–C20 in the existing repository if present; inspect files, git history, and open tests before editing. If the repository is empty, establish the proposed src layout. Never overwrite unrelated work. Treat the 60-ticket register as a proposal to reconcile with verified existing implementation. Implement C01–C10 first and run its gate; proceed only after leakage, provenance, manifest and classical baselines are correct. Use the measured UCI hydraulic test-rig dataset as the primary cohort. AI4I and C-MAPSS are optional, separate and simulated; do not use them as substitutes for measured hydraulic data. Fit transforms exclusively on training; freeze grouped or conservative temporal-block splits and an independent calibration subset; do not use test for development. Document grouping limits. Build compact 1D CNN and GRU/TCN, distinct component heads, CPU smoke, validation-based selection, frozen test metrics, FastAPI diagnosis and Streamlit replay. Add typed schemas, tests, deterministic configs, dependency locking, CI, result manifests and notebook N01–N04. If data is blocked, implement fixture tests, document blocker, and leave real experiments pending. Do not fabricate metrics, call leakage-prone random windows independent, or mark optional work done. On completion return exact commit(s), changed files, test commands and exit codes, metric artifacts with sample support, gate PASS/PARTIAL/BLOCKED, ticket register and next recommended task. Do not push or create public disclosure unless repository owner explicitly authorizes it.

## 9. Final decision
Ship C01–C20 first, then assess C21–C32 using independently verified evidence. Keep research novelty provisional until closest prior art and actual results establish differentiation. Patent eligibility, inventor attribution, disclosures and filing strategy require a qualified practitioner and institution policy review. This document is a reconstructed proposal based on the previously discussed MachinaSense-X direction; it does not assert the original plan existed as a saved file or establish current GitHub completion.
