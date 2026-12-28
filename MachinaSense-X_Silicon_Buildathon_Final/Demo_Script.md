# MachinaSense-X Incident Command Center — Demo Script (`v1.0.0-rc4`)

## Primary 3-Minute Walkthrough (Real App, Zero Mock Slides)
*Keep password entry offscreen. Launch locally via [HACKATHON_JUDGE_QUICKSTART.md](../docs/HACKATHON_JUDGE_QUICKSTART.md).*

| Time | Action | Narration Focus |
|---|---|---|
| **0:00–0:15** | Landing Page → click **Run Incident Demo** | "Most industrial AI optimizes to guess; unreliable sensor evidence deserves a different decision." |
| **0:15–0:40** | Sign in (`demo_org`) → click **Run Scenario** (`Baseline Reference Window`) | "MachinaSense-X runs a verified, zero-pickle 3-model ensemble on recorded UCI 447 lab-rig cycles when the dataset is available, or an explicitly labeled synthetic fixture." |
| **0:40–1:15** | Compare **Forced Argmax** vs **Selective Policy** → click **All Missing** | "On unreliable inputs it intentionally returns `UNKNOWN` with explicit reason codes — and marks forced argmax `NOT COMPUTABLE` instead of fabricating probabilities." |
| **1:15–1:45** | Inspect **Linked Evidence** (`Copy` digest) → **04 Investigation** → **10 Twin** | "Every diagnostic is SHA-256 sealed. Occlusion sensitivity shows model association, never physical causality; the twin separates illustrative topology from measured state." |
| **1:45–2:10** | Click **Why UNKNOWN?** in **Evidence-Grounded Assistant** → check **Chronological Timeline** | "Our local, deterministic rule-based assistant answers strictly from this incident's persisted evidence — zero external LLM hallucinations." |
| **2:10–2:35** | Click **Printable Report** & **JSON** → **11 Incidents** (`auto_work_order_created=false`) | "Humans stay in control: auditable advisory reports export locally with zero PLC actuation or automatic work orders." |
| **2:35–2:55** | Scroll to **Research Risk / Coverage Explorer** (`408 / 2205`, `812 / 2205`) | "We report error together with coverage across 5 guarded folds (`10.22%` @ `36.83%` reference; `0.49%` @ `18.50%` exploratory, not promoted) and a separate `5h 12m` synthetic checkpoint." |
| **2:55–3:00** | Close on brand + GitHub URL | "MachinaSense-X — Industrial AI that knows when not to guess." |

## 60–75 Second Highlight Cut
1. **0:00–0:15:** Landing → **Run Incident Demo** → Baseline real inference.
2. **0:15–0:35:** **All Missing** → `⊘ UNKNOWN` + `NOT COMPUTABLE` + **Why UNKNOWN?**.
3. **0:35–0:55:** **Chronological Timeline** + **Printable Report** (`actuation_enabled=false`).
4. **0:55–1:10:** **Research Explorer** (`10.22%` @ `36.83%` cov) + closing tagline.
