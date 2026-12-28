# MachinaSense-X — Silicon Valley Buildathon Devpost Draft

> **DO NOT SUBMIT AUTOMATICALLY.** Organizer confirmation regarding pre-existing student-owned code and the extended development window is required before submitting.
> Official references: [Rules](https://silicon-valley-buildathon.devpost.com/rules) · [Schedule (Dec 29, 2026, 10:15 AM IST)](https://silicon-valley-buildathon.devpost.com/details/dates)

## Title & Tagline
- **Title:** MachinaSense-X — Incident Command Center
- **Tagline:** *Industrial AI that knows when not to guess.*

## Inspiration & Problem
Industrial maintenance AI fails silently when sensors drop out, drift, or shift across operating conditions — producing confident wrong guesses instead of honest uncertainty. MachinaSense-X treats **`UNKNOWN` abstention as a first-class safety outcome**, preserves canonical evidence, and keeps humans in charge of maintenance decisions (`actuation_enabled=false`, `auto_work_order_created=false`).

## What Users Do
Judges enter via **`Run Incident Demo`** into the **Incident Command Center** (added cleanly alongside all 11 existing operational views):
1. Launch controlled reproducible scenarios (`baseline_clean`, `sensor_dropout_6ch`, `all_sensors_missing`, `gradual_drift_noise`).
2. Compare **counterfactual Forced Argmax vs Selective Trustworthy AI** on the exact same input & model generation — seeing **`NOT COMPUTABLE`** when all sensors are missing rather than fabricated probabilities.
3. Inspect the **Chronological Incident Timeline**, **17-channel L1 occlusion sensitivity** (`non-causal`), and **2D SVG hydraulic digital twin** (`illustrative topology · not measured flow`).
4. Ask the **local rule-based Evidence-Grounded Assistant** (8 intents, zero external LLM calls, injection-safe).
5. Export **JSON + HTML-escaped printable reports** with separate canonical `PredictionRecord.record_digest` and `report_digest`.
6. Explore immutable **guarded 5-fold CV risk/coverage tradeoffs** (`n=2,205`, 4 discrete policies — zero fake interpolation).

## Technology Stack
`Python 3.12` · `FastAPI` · `Pydantic v2` · `PyTorch` · `scikit-learn` · `XGBoost` · `PostgreSQL 16 / TimescaleDB 2.17.2` (`migrations 001–010`) · `SQLite WAL` · `Eclipse Mosquitto 2.0.20` · `React 18` · `TypeScript` · `Vite` · `Recharts` · `Playwright` · `Docker` · `GitHub Actions`

## Real Verified Results (Error Always Reported With Coverage)
- **Guarded 5-Fold Full 3-Model Ensemble (`UCI 447`, `n=2,205`, 40-cycle blocks, `gap=5`):**
  - Calibration-selected reference: **`812 / 2,205` accepted (`36.83%` cov), `83` errors (`10.22%` err)** — *5% target unmet*.
  - LR & XGB agree *(exploratory)*: `699 / 2,205` (`31.70%` cov), `65` errors (`9.30%`).
  - Confidence ≥ `0.70` *(exploratory post-hoc, not promoted)*: `408 / 2,205` (`18.50%` cov), `2` errors (`0.49%`), min fold cov `6.82%`.
  - Confidence ≥ `0.80` *(exploratory post-hoc, not promoted)*: `198 / 2,205` (`8.98%` cov), `0` obs. errors (rejects Fold 0; `0` obs. errors ≠ `0` true risk).
- **Independent Endurance Audit (Partial, Synthetic `TestClient`, Separate Runs — Never Summed):**
  - Dec 24 immutable checkpoint: **`5 h 12 min 3 s`** (`18,723 s`), `313` diagnostic cycles, `42,568` synthetic readings, **`313/313` digests**, `5` restarts, SQLite integrity `ok`, `0` gaps >`180 s`.
  - Dec 27 24h attempt (interrupted — owner switched to 2h target): `45m 6s`, `46` cycles, `46/46` digests, SQLite `ok`.
  - Dec 27 2h attempt (interrupted — host restart): `1h 0m 2s`, `61` cycles, `61/61` digests, SQLite `ok`.
  - **`full_24h_qualified: false`.**
- **Tests:** Ruff clean · mypy `101` files clean · Vite prod build clean · Playwright Chromium E2E across Command Center + existing views (`0` console/page errors, `0 px` overflow). *(Full offline pytest & final counts recorded in `MachinaSense-X_Silicon_Buildathon_Final/Verification_Report.json`.)*

## 60-Second Elevator Pitch
Most industrial maintenance AI is forced to guess — even when sensors drop out, clip, or shift across operating conditions. That turns sensor failure into confident wrong advice. **MachinaSense-X** treats **`UNKNOWN` abstention as a first-class safety outcome**. In our guided Incident Command Center, judges run four reproducible scenarios through a verified, zero-pickle 3-model ensemble, compare counterfactual **Forced Argmax** against **Selective Trustworthy AI** (returning `NOT COMPUTABLE` instead of fabricated probabilities when all sensors vanish), interrogate a **local rule-based Evidence-Grounded Assistant** with zero external LLM calls, and export **SHA-256-sealed, HTML-escaped advisory reports** where humans always stay in charge (`actuation_enabled=false`).

## Challenges Encountered & Lessons Learned
- **Line-ending checksum drift:** Git LF vs. CRLF silently broke historical SHA-256 model bundle manifests across Linux CI and Windows — solved via narrowly scoped `.gitattributes` preserving exact original bytes without weakening verification.
- **Operating-block distribution shift (Fold 2):** Guarded 5-fold CV (`block=40`, `gap=5`) revealed hydraulic accumulator F1 dropping to `0.5832` on Fold 2 (`26.13%` ref. error). Instead of hiding it behind pooled averages, the UI renders per-policy denominators and honest `5% target unmet` badges.
- **Distributed stale caches & expired workers:** Multi-replica tests exposed process-local registry reads and late commits — solved with per-inference shared registry generation sync (`C221`), monotonic lease fencing tokens (`C222`, migration `008`), and durable stream events (`009`).
- **Endurance honesty:** Two Dec 27 endurance runs were interrupted (owner switch to 2h; host restart). Individual runs are audited separately (`313/313`, `46/46`, `61/61` digests OK) and **never summed** to claim 24-hour qualification.

## What's Next (Future Scope)
1. Authorized physical ARM64/Jetson edge qualification and read-only plant PLC OPC-UA trial.
2. Uninterrupted 24-hour PostgreSQL/TimescaleDB endurance run in isolated staging.
3. Group-aware / conformal selective calibration targeting `<5%` blocked CV error at `≥40%` coverage without sacrificing Fold 2.
4. Narrated operator walkthrough & optional read-only Slack/email alert webhook notifications.

## Security & Safety Disclosures
- **Demo boundary:** scenario creation, execution and reset are restricted to the local seeded SQLite test rig; the prototype must not run fault simulations against operational assets.
- **Hard invariants:** `actuation_enabled=false`, `auto_work_order_created=false`, `read_only_opcua=true`, `uses_external_llm=false`, zero `.pkl`/`.joblib` bundles, `LEAKED_OR_PICKLE_COUNT: 0`.
- **Known dependency/scan findings (disclosed, never suppressed):**
  - `pip-audit`: `pillow 13.0.0` (`CVE-2026-137940`, no upstream fix) — absent from deployed `Dockerfile.api`, present only in legacy full `Dockerfile`/dev venv.
  - `bandit`: `0 HIGH`, `1 MEDIUM` (`B608` at `src/machinasense/serving/stream_worker.py:58` — fixed SQL literal, parameter-bound values), `14 LOW`.
  - Cluster Trivy (`51527291133`): `0 CRITICAL`, `53 HIGH` (`16` distinct CVEs, no upstream fix).

## Supporting Package Artifacts (`MachinaSense-X_Silicon_Buildathon_Final/`)
- Executive Brief PDF: `Judge_Brief.pdf` (1-page A4)
- Technical Architecture PDF: `Technical_Architecture.pdf` (2-page A4)
- Visual Figures (`figures/`): `thumbnail.png`, `system_architecture.png`, `forced_vs_selective_illustration.png`, `risk_coverage_plot.png`, `endurance_infographic.png`
- Screenshots (`screenshots/`): 16 curated captures including `devpost_top6/` and refreshed `cc_01..cc_05`
- Automated Walkthrough Capture: `videos/demo_walkthrough_silent.webm` (`9,215,647 bytes (~8.79 MiB)`, real silent Chromium run — *not* narrated MP4)
- Verification & Endurance JSON: `Verification_Report.json` (`112/112` offline pytest, `19/19` E2E, Ruff & mypy `101` files clean)

## Original-Work & Pre-Existing Code Disclosure (Mandatory)
- **Pre-existing student-owned baseline:** MachinaSense-X existed prior to the buildathon (`v1.0.0-rc4`, `228`-ticket register: `211 DONE / 16 PARTIAL / 1 BLOCKED`, baseline `4390afd` / `main` @ `f217708`).
- **Buildathon-window enhancement (`feat/hackathon-incident-command-center`):** Isolated `demo_sessions` (migration `010`), `/v2/command-center/*` API, `CommandCenterView`, forced-vs-selective comparator, evidence-grounded rule-based assistant, printable HTML/JSON report export + digest verification, and research risk/coverage explorer.
- **Public datasets:** UCI Hydraulic `447` (`CC BY 4.0`), UCI AI4I `2020` (synthetic), NASA C-MAPSS (simulated), Paderborn (`CC BY 4.0`), PHM2012/PRONOSTIA (mirror, license unspecified — raw data not redistributed), NASA IMS.
- **Team / Video placeholders (owner to fill after approval):**
  - Repository: https://github.com/bnssaanirudh/machinaX
  - Approved Demo Video Link: `[OWNER: insert unlisted YouTube/Loom link after recording]`
  - Team Contributions: `[OWNER: confirm solo/team contributor names & roles]`
  - Organizer Eligibility Confirmation: `[OWNER: confirm response on pre-existing code & extended window]`
