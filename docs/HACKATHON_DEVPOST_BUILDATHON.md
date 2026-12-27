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
- **Historical Verified Endurance Checkpoint (Partial, Synthetic `TestClient`):** **`5 h 12 min 3 s`**, `313` diagnostic cycles, `42,568` synthetic readings, `313/313` matched digests, `5` restarts, SQLite integrity `ok`. *(Separate concurrent 24h soak launched locally on baseline `4390afd`; NOT claimed qualified until complete.)*
- **Tests:** `23/23` backend Command Center + regression tests · Ruff clean · mypy `101` files clean · Vite prod build clean · Playwright Chromium E2E across Command Center + existing views (`0` console/page errors, `0 px` overflow).

## Original-Work & Pre-Existing Code Disclosure (Mandatory)
- **Pre-existing student-owned baseline:** MachinaSense-X existed prior to the buildathon (`v1.0.0-rc4`, `228`-ticket register: `211 DONE / 16 PARTIAL / 1 BLOCKED`, baseline `4390afd` / `main` @ `f217708`).
- **Buildathon-window enhancement (`feat/hackathon-incident-command-center`):** Isolated `demo_sessions` (migration `010`), `/v2/command-center/*` API, `CommandCenterView`, forced-vs-selective comparator, evidence-grounded rule-based assistant, printable HTML/JSON report export + digest verification, and research risk/coverage explorer.
- **Public datasets:** UCI Hydraulic `447` (`CC BY 4.0`), UCI AI4I `2020` (synthetic), NASA C-MAPSS (simulated), Paderborn (`CC BY 4.0`), PHM2012/PRONOSTIA (mirror, license unspecified — raw data not redistributed), NASA IMS.
- **Team / Video placeholders (owner to fill after approval):**
  - Repository: https://github.com/bnssaanirudh/machinaX
  - Approved Demo Video Link: `[OWNER: insert unlisted YouTube/Loom link after recording]`
  - Team Contributions: `[OWNER: confirm solo/team contributor names & roles]`
  - Organizer Eligibility Confirmation: `[OWNER: confirm response on pre-existing code & extended window]`
