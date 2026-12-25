# MachinaSense-X — Live Demonstration Runbook (`v1.0.0-rc4`)

Use the actual React + FastAPI application connected to a fresh local SQLite WAL database with a unique local password (`MACHINASENSE_DEMO_PASSWORD`). **Do not substitute screenshots or mock websites for live interaction when judges request a live demo.**

## Pre-Demo Setup (2 Minutes)
1. Start the app via [PORTFOLIO_QUICKSTART.md](PORTFOLIO_QUICKSTART.md).
2. Confirm `GET /health` returns `version: "1.0.0-rc4"`, `models_loaded: 3`, `actuation_enabled: false`.
3. Open `http://127.0.0.1:5173` at `1440×900` (hide personal browser bookmarks/tabs).
4. Keep your chosen demo password off-screen; paste it into the login modal privately.

---

## 3-Minute Live Walkthrough (Full Judging Format)

| Time | View | Action & Key Talking Point |
|---|---|---|
| **0:00–0:30** | **Landing → `01 Fleet`** | Open landing page (**"Industrial AI that knows when to abstain"**). Note the explicitly labeled *synthetic partial endurance checkpoint* (`5h 12m`, `313/313` digests). Click **Open Console**, sign in to `demo_org`, and show live `/v2/observability/summary`, asset-state distribution, and `ensemble_uci447@1.0.0`. |
| **0:30–1:15** | **`02 Asset Diagnostics`** | Select `hyd_rig_01`. Click **Replay Real Cycle** (recorded lab rig data, real 3-model inference, confidence bars, entropy). Next click **Test All-Missing** to trigger deliberate **`⊘ UNKNOWN` abstention** with `ALL_SENSORS_MISSING` reason codes — emphasize abstention is an intentional safety outcome, not an error. |
| **1:15–1:50** | **`04 Investigation`** | Pick the clean replay record. Show the 4-step Evidence Lifecycle (`Input → Verified Model → Prediction → Sealed Record`), ranked horizontal **17-channel L1 occlusion sensitivity** (`non-causal`), and dark `SHA-256 SEALED` panel — click **Copy** on `record_digest`. |
| **1:50–2:25** | **`10 Topology & Twin`** | Click `COOLER`, `VALVE`, `PUMP`, `ACCUMULATOR` to inspect linked sensors and model-derived confidence. Point out `"illustrative topology · not measured flow"`. Set **Dropout = 75%**, click **Run Backend Simulation**, and show baseline-vs-scenario stress bars and `UNKNOWN` advisory — **measured state is never overwritten**. |
| **2:25–3:00** | **`05 Alerts` & `11 Incidents`** | Acknowledge an alert with a review note and inspect the **vertical audit timeline** (`NEW → OPEN → ACKNOWLEDGED`). Open **11 Incidents**, show the 3-stage HITL lifecycle bar, log a maintenance note, click **Approve & CMMS** (`auto_work_order_created=false`, `actuation_enabled=false`). Close honestly: `10.22%` 4-component error @ `36.83%` coverage on guarded 5-fold CV; `5h 12m` synthetic checkpoint (not 24h or plant qualified). |

---

## 75-Second Highlight Version (Pitch / Elevator Cut)
- **0:00–0:15:** Landing page + Fleet Overview (`ensemble_uci447@1.0.0`, `actuation_enabled=false`).
- **0:15–0:35:** Asset Diagnostics — **Replay Real Cycle** followed by **Test All-Missing → `UNKNOWN`**.
- **0:35–0:50:** Investigation — ranked L1 occlusion (`non-causal`) + `SHA-256 SEALED` digest.
- **0:50–1:05:** Digital Twin — click component + run simulated counterfactual dropout.
- **1:05–1:15:** Incidents — human approval (`auto_work_order_created=false`) + honest guarded CV (`10.22%` @ `36.83%` cov) & `5h 12m` checkpoint.

## Recording Status (Private Only)
- Automated headless browser recording tooling is not configured for MP4 assembly on this host; capture the 3-minute and 75-second videos directly using OBS / Windows Game Bar against the running app above.
- Keep recordings strictly private until owner approves sharing/upload for Devpost.
