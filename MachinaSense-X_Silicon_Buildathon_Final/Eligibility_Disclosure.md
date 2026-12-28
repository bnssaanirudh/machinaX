# Original-Work & Eligibility Disclosure — Silicon Valley Buildathon

> **Status:** Pending written organizer confirmation. **Do NOT submit to Devpost until the owner reviews this disclosure and receives organizer clarification.**

## Official References
- Rules: https://silicon-valley-buildathon.devpost.com/rules *(note: older Dec 15 wording still appears on the rules page)*
- Schedule: https://silicon-valley-buildathon.devpost.com/details/dates *(lists extended deadline: **29 December 2026, 10:15 AM IST**)*

*Note: An extended submission deadline does NOT automatically imply permission to submit pre-existing code without disclosure or written organizer confirmation.*

## Honest Provenance Separation
1. **Pre-existing student-owned baseline (`MachinaSense-X v1.0.0-rc4`, up to `4390afd` / `origin/main` @ `f217708`):**
   - Multi-stage industrial monitoring platform evolved over Phases I–XXII (`228`-ticket register: `211 DONE / 16 PARTIAL / 1 BLOCKED`).
   - Includes FastAPI `/v2`, PostgreSQL/TimescaleDB migrations `001–009`, zero-pickle model bundles (`ensemble_uci447@1.0.0`, `xgb_uci447@1.0.0`, `cnn1d_uci447@1.1.0`), 11-view React control room, digital twin, and historical `5h 12m` endurance checkpoint.
2. **New Incident Command Center additions (Dec 27–28, 2026, `68f4e5a` + final polish branch):**
   - Isolated tenant-scoped `demo_sessions` & `demo_session_runs` (migration `010_demo_sessions.sql`).
   - `/v2/command-center/*` API + `incident_command.py` pure orchestration logic.
   - Guided `CommandCenterView.tsx` (`Run Incident Demo` CTA + `00 Command Center` tab).
   - Counterfactual **Forced Argmax vs Selective Trustworthy AI** comparator (`NOT COMPUTABLE` on all-missing/non-finite inputs).
   - Deterministic local **Evidence-Grounded Assistant** (8 intents, zero external LLM calls, injection-safe).
   - Digest-verified JSON + HTML-escaped printable report export.
   - Interactive discrete **Risk / Coverage Research Explorer** (4 immutable `ensemble_guarded.json` policies + Recharts scatter plot) & `#console/<tab>` reload persistence.
   - Final submission figures, PDFs, Q&A, and handoff package.
3. **Datasets & Third-Party Credits:**
   - UCI Hydraulic Systems `447` (`CC BY 4.0`), UCI AI4I `2020` (synthetic), NASA C-MAPSS (simulated), Paderborn Bearing (`CC BY 4.0`), PHM2012/PRONOSTIA (mirror, license unspecified — raw data not redistributed), NASA IMS.
   - Open-source libraries: Python, FastAPI, Pydantic, PyTorch, scikit-learn, XGBoost, PostgreSQL/TimescaleDB, Eclipse Mosquitto, React, TypeScript, Vite, Recharts, Playwright.

## Organizer Clarification Email / Message Template
> Hi Silicon Valley Buildathon team — I am a student builder submitting **MachinaSense-X — Incident Command Center**, which extends my pre-existing open-source student project (`v1.0.0-rc4`, baseline commit `f217708`) with a newly built Incident Command Center (`demo_sessions`, forced-vs-selective comparator, evidence-grounded local assistant, digest-verified HTML/JSON reporting, and research explorer) completed on Dec 27–28, 2026. All pre-existing commits and public datasets are openly disclosed in the repository. Could you please confirm (1) whether a disclosed baseline + new event-window extension is eligible, and (2) that the extended schedule deadline of Dec 29, 2026 (10:15 AM IST) governs submission? Thank you!

## Owner-Specific Placeholders Required Before Submission
- Contributor names & roles: `[OWNER: fill in solo/team details]`
- Demo video hosting & public/unlisted permission: `[OWNER: approve & insert link]`
- Organizer reply status: `[OWNER: paste confirmation date/reference]`
