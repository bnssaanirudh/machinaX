# MachinaSense-X

Reproducible, lightweight industrial condition monitoring, uncertainty-aware multi-component fault/severity diagnosis, and (only for datasets with longitudinal failure trajectories) remaining-useful-life (RUL) prognostics.

> **Important Scope & Safety Notice**
>
> - **Cycle-end diagnosis is not early warning.** Diagnoses made at the end of a measured 60-second cycle reflect contemporaneous component state, not advance failure prediction.
> - **Operator advisory only.** This system abstains (`UNKNOWN`) when evidence or sensor quality is insufficient. It never issues commands to physical equipment, promises safety, or prescribes maintenance actions.
> - **License & IP status:** Provisional private research repository (`All Rights Reserved`). Do not redistribute, publish, or claim patentability/production certification without explicit owner authorization and professional review.
> - **Qualification distinction:** Fixture smoke tests, experimental lab rig benchmarks (UCI Hydraulic Systems), synthetic tabular demos (AI4I 2020), simulated trajectories (NASA C-MAPSS), local CPU demos, edge device qualification, and external industrial field validation are strictly separated and never pooled into a single headline metric.

## Repository Layout

```text
configs/{data,train,eval}/     Deterministic YAML/JSON configurations
src/machinasense/
  data/                        Manifests, downloaders, parsers, audits, splits, adapters
  features/                    Train-only scaling, statistical features, quality metrics
  models/                      Classical baselines, 1D-CNN, GRU, TCN, fusion, SSL, graph, RUL
  calibration/                 Temperature scaling, split conformal, selective policy, group UQ
  evaluation/                  Metrics, error analysis, independent recomputer, stats audit
  robustness/                  Corruptions, shifts, drift state machine, red-team suite
  serving/                     FastAPI service, security controls, alerts, observability
  replay/                      Hardware-agnostic read-only gateway, streaming buffers, replay
  storage/                     SQLite transactional audit store, outbox, model registry, feedback
  monitoring/                  Drift monitoring, structured logging, observability
scripts/                       CLI entrypoints (fetch_data, train, evaluate, report, replay, verify_evidence)
notebooks/                     Thin wrappers N01–N16 (fixture/smoke and full artifact modes)
app/                           Streamlit operator advisory dashboard
schemas/                       Versioned JSON schemas for all public contracts
docs/                          Baseline audit, task register, protocol, model cards, runbook, prior art
tests/{unit,integration,regression}/
artifacts/{runs,gates,benchmarks}/
```

## Quick Start (CPU, Python 3.11 / 3.12)

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -e ".[dev]"
.venv/Scripts/python.exe -m pytest -m "not real_data and not network"
.venv/Scripts/python.exe -m ruff check src tests scripts
```

See [docs/TASK_REGISTER.md](docs/TASK_REGISTER.md) and [docs/BASELINE_AUDIT.md](docs/BASELINE_AUDIT.md) for current verified status, commands, and blockers.
