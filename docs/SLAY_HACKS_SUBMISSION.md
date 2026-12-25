# SLAY HACKS 2026 | RC4 submission draft (not submitted)

## Eligibility and deadline gate — checked 24 December 2026

The [official schedule](https://slayy-hacks.devpost.com/details/dates) lists 25 December at 5:00 PM EST (26 December at 3:30 AM IST). The [rules page](https://slayy-hacks.devpost.com/rules) still names 7 December in its schedule section; verify the live submission portal and ask the organizers. The official rules require original work, accurate representation, meaningful AI, and rights to materials. They specify a development period but do not expressly resolve reuse of a participant's own pre-existing code. Do not assume eligibility or assert the entire project was built during the event. Submission also grants organizers permission to display demonstration materials. The owner chose private hosting and recorded demonstration; sharing requires owner authorization. No submission has been made.

**Ask organizers:** I have an existing student-owned industrial monitoring project, MachinaSense-X, which I continued developing during the event. May I submit a clearly disclosed baseline with a separately identified list of work completed within the official development window? If so, what evidence and repository access do you require, and is the Dec 25 deadline shown in the schedule controlling? I can disclose prior commits and third-party dependencies. Please confirm before I submit.

## Project description (copy after eligibility is confirmed)

**Title:** MachinaSense-X — Industrial AI that knows when to abstain

**Problem:** Industrial maintenance monitoring must cope with missing, drifting or corrupted sensor inputs without translating unreliable predictions into unsafe actions.

**Solution:** MachinaSense-X is a read-only, uncertainty-aware condition monitoring prototype. It integrates real model inference, quality checks, selective UNKNOWN abstention, audit-friendly evidence, a digital twin and human-reviewed advisories. React/TypeScript, FastAPI, PostgreSQL/TimescaleDB, PyTorch, scikit-learn, XGBoost, Mosquitto and Prometheus support the prototype.

**Technical differentiators:** SHA-256-verified model bundles; bounded causal windows and stable event identity; lease-fenced stream diagnostic commits; model registry governance; real backend-connected UI; separate model uncertainty and heuristic simulation.

**Evidence:** Guarded 5-fold evaluation of 2,205 UCI 447 lab cycles shows 10.22% accepted four-component error at 36.83% coverage. A post-hoc confidence floor achieved 0.49% at 18.50% coverage and was not promoted. A verified synthetic application checkpoint processed 42,568 readings across 313 diagnostic cycles over 5h 12m, matched all stored record digests and exercised five restart boundaries. This is not an industrial safety or uptime certification.

**Demo:** private captioned three-minute recording using captured application screenshots and a browser recording excerpt; actual inference using a synthetic fixture, no plant telemetry. See [portfolio handoff](PORTFOLIO_HANDOFF_RC4.md). Local walkthrough via [quickstart](PORTFOLIO_QUICKSTART.md).

**Disclosure:** This is an existing project evolved over multiple revisions. Exact pre-event and event-window changes, individual contributions, model/data licenses, team identities and accessible demo links must be confirmed before submission. Do not claim a new build from scratch, live plant validation, automated actuation or completed 24-hour endurance.

## Presentation plan

1. Problem and fleet overview (30s).
2. Real inference, UNKNOWN and sealed evidence (55s).
3. Reliability lab, twin and human approval (45s).
4. Verified endurance and model risk/coverage tradeoff (40s).
5. Limits and next step (10s).

Checklist: organizer response; actual commit window and team credit; license/attribution; owner permission for demo disclosure; test repository access; confirm deadline and submit personally.
