# SLAY HACKS Submission Package — MachinaSense-X (`C199`, `C209`)

> [!CAUTION]
> **Official Rules Verification Warning (`C209`):** A web check of Devpost's **SLAY HACKS** rules confirms the standard hackathon originality expectation: **core code must be built primarily during the official hackathon timeline**. Entering an entirely pre-existing, completed application violates fairness/originality rules, whereas open-source frameworks, libraries, public datasets, and pre-trained models/APIs are allowed with clear attribution.
> **Action required before submitting:** Confirm with SLAY HACKS organizers whether incremental hackathon-window extensions on top of a disclosed pre-existing open-source baseline are permitted — if not, **do NOT submit MachinaSense-X as a fresh build**! Use a clearly separated hackathon-built project or disclose every pre-existing module honestly.

## 1. 60-Second Elevator Pitch
Industrial factories waste billions on blind alarms and uncalibrated AI dashboards that silently guess when sensors fail. **MachinaSense-X** is an uncertainty-aware, read-only industrial intelligence platform that refuses to guess: when sensors drop, drift, or corrupt, it abstains (`UNKNOWN`), shows *why* via real 17-channel occlusion attribution and SHA-256-sealed evidence, syncs a live digital twin, and generates human-approved maintenance advisories — never touching physical actuators.

## 2. 3-Minute Live Demo Script (`scripts/demo_start.{ps1,sh}`)
- **0:00–0:25 — Hook & Problem:** Start from landing page (`Open Console`). Explain why silent guessing & mock fallbacks fail in real factories.
- **0:25–0:55 — Live Multi-Tenant Login & Observability (`01 Fleet Overview`):** Sign in to `/v2`, show live tenant-scoped assets, real `/v2/observability/summary` telemetry card (DB healthy, recent abstention rate, p50/p95 latency), search/filter.
- **0:55–1:35 — Real Inference vs Safe Abstention (`02 Asset Diagnostics`):** Click **Replay Real Cycle** (`cnn1d_uci447@1.1.0`, SHA-256 verified weights, sealed digest). Then click **Test All-Missing** → instant **`UNKNOWN` abstention** + advisory alert created (proves zero silent guessing!).
- **1:35–2:05 — Evidence & Attribution (`03 Sensor Explorer` + `04 Investigation`):** Show real backend sensor waveforms, export CSV/JSON, switch to `04 Investigation` for L1 occlusion bars + non-causal disclaimer + SHA-256 digest + persistent operator feedback.
- **2:05–2:40 — Digital Twin & Human-Approved CMMS (`10 Topology & Twin` + `11 Incidents & CMMS`):** Click pump/valve on interactive 2D SVG rig, run counterfactual scenario (clearly tagged heuristic, never overwrites measured state), approve incident (`auto_work_order_created=false`), reload browser (F5) to prove durability.
- **2:40–3:00 — Honest Research Rigor & Close:** Highlight `C185` (`LR+XGB+CNN1D` ensemble: `1.39%` exact error at `51.1%` coverage on disjoint `cal_ids` threshold), `C173` (`FD001` `0%` engine false alarms after fixing 1-cycle lookahead), and `301.7 RPS` + `8/8` resilience tests.

## 3. Core Submission Copy
- **Title:** MachinaSense-X — Uncertainty-Aware Industrial Intelligence & Digital Twin Platform
- **Tagline:** Industrial AI that knows when to abstain — SHA-256-sealed diagnostics, digital twin, and human-approved advisories.
- **Tech Stack:** Python 3.12 · FastAPI · PyTorch · XGBoost · scikit-learn · ONNX Runtime · PostgreSQL / TimescaleDB · SQLite WAL · Eclipse Mosquitto · Prometheus / Grafana · React 18 · TypeScript · Vite · Recharts · Playwright · Docker Compose
- **Key Differentiators:**
  1. **Refuses to guess:** Quality- + drift-aware selective policy (`UNKNOWN` on dropouts/OOD), `actuation_enabled=false`.
  2. **Scientifically honest:** Discloses classical vs neural parity (`XGB 0.876` / ensemble `0.884` vs `CNN1D 0.717`), unseen-bearing failure modes (`Paderborn 31/31`), and `1.39%` error at `51.1%` coverage.
  3. **Production-hardened:** Multi-tenant JWT+RBAC with DB-backed revocation, consistent-hash sharded dispatcher, outbox retry/DLQ, TimescaleDB `001–006`, Bandit `0H/0M/11L`, and live 3-job CI.

## 4. Likely Judge Q&As
- **Q: Is it safe to hook to a real factory?** No — and we enforce that by design: read-only adapters, `CHECK(read_only=1)`, `actuation_enabled=false`, `auto_work_order_created=false`, and explicit `v1.0.0-rc1` status until field/PLC qualification happens.
- **Q: Why didn't deep learning win everything?** On `1,128` structured 60s cycles (`UCI 447`), summary/quantile features favor `XGBoost`/`LR`. Keeping classical models and reporting negative findings builds real industrial trust.
- **Q: What happens if a model file is tampered with?** SHA-256 verification fails closed (`CorruptBundleError` / HTTP `503`); zero mock fallback is returned.
- **Q: Does it actually persist after restart?** Yes — tested in `C183` (`622 ms` restart recovery), Playwright F5 reload, and live GitHub Actions TimescaleDB restart CI.

## 5. Pre-Demo Checklist & Backup Plan
- [ ] Run `scripts/demo_start.ps1` (or `.sh`) and verify `/ready` returns `200` and `models_loaded >= 1`.
- [ ] Verify `MACHINASENSE_DEMO_PASSWORD` is set in local env only (never committed).
- [ ] **Backup if live demo hiccups:** Pre-recorded walkthrough video + verified Playwright screenshots in `artifacts/qualification/qual_20261222_p01b/*.png` + live GitHub Actions run links.
- [ ] Verify SLAY HACKS pre-existing-code disclosure rules and clearly state which modules were created before vs during the hackathon.
