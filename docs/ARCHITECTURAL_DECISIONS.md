# MachinaSense-X — Architectural Decision Records (`ADR-001` – `ADR-014`)

> Every decision reflects implemented code in `src/machinasense/`, `migrations/postgres/`, `infra/`, and `frontend/`.

| ADR | Decision | Alternatives Considered | Why Chosen / Rejected | Honest Trade-off |
|---|---|---|---|---|
| **ADR-001** | Dual SQLite WAL + PostgreSQL/TimescaleDB behind one repository interface | Postgres-only | Postgres-only breaks zero-setup offline demos & edge nodes | Dual-SQL test surface; mitigated by shared live CI (`001–007`) |
| **ADR-002** | `.gitattributes` `artifacts/registry/** -text` for legacy `cnn1d_uci447@1.1.0` | Rewriting historical hashes to LF | Rewriting breaks historical provenance chain | Legacy bytes preserved verbatim; future bundles use canonical LF JSON |
| **ADR-003** | Consistent-hash `ShardedTelemetryDispatcher` in-process + PG `asset_leases` | External Kafka/RabbitMQ cluster | Kafka adds heavy ops overhead prior to physical fleet rollout | Single-node memory bound; clean partition seam for future extraction |
| **ADR-004** | Shared `DiagnosticService` for `/v1` and `/v2` | Separate inference microservice | Separate service risks train-serve / preprocessing skew | Couples API CPU to inference until worker pool extraction |
| **ADR-005** | Deterministic rule-based `advisory/engine.py` | LLM-driven safety policy | LLMs hallucinate procedures & fail deterministic audit | Templated prose instead of free-form explanations |
| **ADR-006** | 2D interactive SVG hydraulic topology (`TopologyTwinView.tsx`) | Three.js / WebGL 3D twin | WebGL bloats bundle & hurts keyboard/DOM accessibility | Schematic rather than photorealistic |
| **ADR-007** | Zero-pickle bundles (`pure JSON LR`, native XGB JSON, `weights_only=True`) | `pickle` / `joblib` | Pickle enables arbitrary code execution on load | Slightly larger JSON files (`1.87 MB` XGB, `2.49 MB` ensemble) |
| **ADR-008** | Promote `ensemble_uci447@1.0.0`, retain `xgb` + `cnn1d` in registry | Drop CNN1D or serve standalone XGB | Ensemble leads macro-F1 (`0.8962`), AURC (`0.0641`), exploratory err (`1.34%`) & keeps waveform sensitivity | Higher latency (`56.5 ms` +occ vs `15.7 ms` CNN1D) |
| **ADR-009** | Shared `model_registry_state` CAS (`generation`) + global-`admin`-only RBAC | Process-local dict + tenant `reliability_engineer` | Local dict causes replica drift; tenant role created cross-tenant privilege escalation | Adds 1 indexed DB read on `/v2/registry/models` sync |
| **ADR-010** | Bounded `LRU(16)` decimated cycle cache (`<=240 pt`) | Caching full `parsed_cache.npz` in RAM | Full cache spiked RSS to `788.83 MB` | Cache miss slices `.npz` lazily (~15–30 ms); drops RSS `-59.9%` |
| **ADR-011** | XGBoost `booster.inplace_predict()` | `xgb.DMatrix(x)` per request | `DMatrix` allocation dominated single-sample latency (`44.7 ms`) | Requires contiguous `float32` array (`-28%` direct / `-30%` +occ) |
| **ADR-012** | Slim `Dockerfile.api` in `infra/docker-compose.prod.yml` | Full `Dockerfile` with Streamlit | Full image pulled transitive `pillow 13.0.0` (`CVE-2026-137940`) | Legacy Streamlit kept separate in `Dockerfile` (explicit CI warning) |
| **ADR-013** | Additive-only migrations `001–007` | Destructive schema rewrites | Additive DDL enables zero-downtime rolling deploy & safe rollback | Old unused columns remain until planned cleanup |
| **ADR-014** | Fail-closed safety (`actuation_enabled=false`, `auto_work_order_created=false`) | Automated PLC write-back / auto tickets | Safety & liability boundary without field certification | Requires explicit human review & approval step |
