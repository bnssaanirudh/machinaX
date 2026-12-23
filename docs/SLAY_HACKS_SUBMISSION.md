# SLAY HACKS Submission Package — MachinaSense-X (`C199`, `C209`, `C219`)

> [!CAUTION]
> **Official Rules Verification Warning (`C209`, `C219`):** A web check of Devpost's **SLAY HACKS** rules confirms standard hackathon originality requirements: **core code must be built primarily during the official hackathon timeline**. Entering an entirely pre-existing, completed application violates fairness/originality rules, whereas open-source frameworks, libraries, public datasets, and pre-trained models/APIs are allowed with clear attribution.
> **Action required before submitting:** Obtain organizer confirmation on whether incremental extensions on a disclosed pre-existing baseline are permitted. If not, keep MachinaSense-X as your **flagship placement project** and submit a separately eligible hackathon-built project.

## 1. 60-Second Elevator Pitch
Industrial factories waste billions on blind alarms and uncalibrated AI dashboards that silently guess when sensors fail. **MachinaSense-X (`v1.0.0-rc3`)** is an uncertainty-aware, read-only industrial intelligence platform that refuses to guess: when sensors drop, drift, or corrupt, it abstains (`UNKNOWN`), shows *why* via batched 17-channel occlusion attribution and SHA-256-sealed evidence, syncs a live digital twin, and generates human-approved maintenance advisories — never touching physical actuators.

## 2. 3-Minute Live Demo Script (`scripts/demo_start.{ps1,sh}`)
- **0:00–0:25 — Hook & Problem:** Start from landing page (`Open Console`). Explain why silent guessing & mock fallbacks fail in real factories.
- **0:25–0:55 — Live Multi-Tenant Login & Observability (`01 Fleet Overview`):** Sign in to `/v2`, show live tenant-scoped assets, real `/v2/observability/summary` telemetry card (DB healthy, recent abstention rate, p50/p95 latency), active model **`ensemble_uci447@1.0.0`** (zero-pickle!), and search/filter.
- **0:55–1:35 — Real Inference vs Safe Abstention (`02 Asset Diagnostics`):** Click **Replay Real Cycle** (**`ensemble_uci447@1.0.0`**, SHA-256-verified pure-JSON LR + native XGB JSON + `weights_only=True` CNN1D, sealed digest). Then click **Test All-Missing** → instant **`UNKNOWN` abstention** + advisory alert created!
- **1:35–2:05 — Evidence & Attribution (`03 Sensor Explorer` + `04 Investigation`):** Show real backend sensor waveforms, export CSV/JSON, switch to `04 Investigation` for batched L1 occlusion bars + non-causal disclaimer + SHA-256 digest + persistent operator feedback.
- **2:05–2:40 — Digital Twin & Human-Approved CMMS (`10 Topology & Twin` + `11 Incidents & CMMS`):** Click pump/valve on interactive 2D SVG rig, run counterfactual scenario (clearly tagged heuristic, never overwrites measured state), approve incident (`auto_work_order_created=false`), reload browser (F5) to prove durability.
- **2:40–3:00 — Honest Research Rigor & Close:** Highlight **`ensemble_uci447@1.0.0`** (`0.8962` F1 / `1.34%` err @ `52.8%` cov *exploratory* vs honest 5-fold blocked CV `6.37–10.52%`!), **`6.2×` HTTP replay speedup** (`902 → 146 ms` p50), **global-admin CAS model registry + 2-process WAL consistency**, and **`Dockerfile.api` zero-`pillow` production Compose**.

## 3. Core Submission Copy
- **Title:** MachinaSense-X — Uncertainty-Aware Industrial Intelligence & Digital Twin Platform
- **Tagline:** Industrial AI that knows when to abstain — zero-pickle ensemble serving, distributed CAS registry, digital twin, and human-approved advisories.
- **Tech Stack:** Python 3.12 · FastAPI · PyTorch · XGBoost (`inplace_predict`) · scikit-learn · PostgreSQL / TimescaleDB (`001–007`) · SQLite WAL · Eclipse Mosquitto · Prometheus / Grafana · React 18 · TypeScript · Vite · Recharts · Playwright · Docker Compose (`Dockerfile.api`)
- **Key Differentiators:**
  1. **Refuses to guess:** Quality- + drift-aware selective policy (`UNKNOWN` on dropouts/OOD), `actuation_enabled=false`.
  2. **Scientifically honest:** Reports both exploratory single-split (`ensemble 0.8962 F1 / 1.34% err @ 52.8% cov`, `XGB 0.8760 F1 / 1.52% err`) **and** 5-fold guard-gapped blocked CV (`lr_xgb_blend 0.9081 ± 0.0351 F1`, `6.37–10.52%` out-of-block error!), plus unseen-bearing failure modes (`Paderborn 31/31`: `0.6243` macro-F1).
  3. **Production-hardened:** Zero-pickle SHA-256 bundles, global-admin CAS promotion/rollback + durable asset leases (`007_v1_rc3_distributed.sql`), 2-process WAL consistency, `Dockerfile.api` zero-`pillow` deployed in prod Compose, Bandit `0H/0M/11L`, and live 3-job CI.

## 4. Likely Judge Q&As
- **Q: Is it safe to hook to a real factory?** No — enforced by design: read-only adapters, `CHECK(read_only=1)`, `actuation_enabled=false`, `auto_work_order_created=false`, and explicit **`v1.0.0-rc3`** status.
- **Q: Why promote `ensemble_uci447@1.0.0` over `cnn1d_uci447@1.1.0`?** Highest macro-F1 (`0.8962` vs `0.7616`), lowest AURC (`0.0641` vs `0.2491`), lowest exploratory accepted error (`1.34%` vs `26.06%`), while retaining CNN1D in `history` for instant rollback and disclosing honest 5-fold blocked-CV risk.
- **Q: How do you secure model promotions across replicas?** Global-admin-only RBAC (tenant `reliability_engineer` blocked with `403`), atomic Compare-And-Swap (`generation` integer → `409 Conflict` on stale writes), immutable audit log, and zero-pickle artifact verification.
- **Q: Does it actually run cleanly without `pillow`?** Yes — `infra/docker-compose.prod.yml` deploys **`Dockerfile.api`**, and live CI asserts `importlib.util.find_spec('PIL') is None` inside the running Compose `api` container.

## 5. Pre-Demo Checklist & Backup Plan
- [ ] Run `scripts/demo_start.ps1` (or `.sh`) and verify `/ready` returns `200` and `models_loaded == 3`.
- [ ] Verify `MACHINASENSE_DEMO_PASSWORD` is set in local env only (never committed).
- [ ] **Backup if live demo hiccups:** Pre-recorded walkthrough video + verified Playwright screenshots in `artifacts/qualification/qual_20261222_p01b/*.png` + live GitHub Actions run links.
- [ ] **Eligibility:** Verify SLAY HACKS rules and disclose pre-existing baseline code explicitly.
