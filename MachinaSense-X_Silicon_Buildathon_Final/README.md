# MachinaSense-X — Silicon Valley Buildathon Final Package (`v1.0.0-rc4`)

**Tagline:** *Industrial AI that knows when not to guess.*  
**Repository:** https://github.com/bnssaanirudh/machinaX  
**Review Branch:** `feat/final-submission-freeze-rc4`  
**Hard Safety Invariants:** `actuation_enabled=false` · `auto_work_order_created=false` · `read_only_opcua=true` · `uses_external_llm=false` · `full_24h_qualified=false`

## Package Contents

| Deliverable | File | Purpose |
|---|---|---|
| **Executive Brief (PDF)** | `Judge_Brief.pdf` | 1-page A4 judge summary, 2-min pitch sequence, verified metrics & backup demo |
| **Technical Architecture (PDF)** | `Technical_Architecture.pdf` | 2-page A4 architecture, migrations `001–010`, API routes & guarded 5-fold CV |
| **Devpost Submission** | `Devpost_Submission.md` | Complete copy-paste-ready submission draft with mandatory provenance disclosures |
| **Demo Script** | `Demo_Script.md` | 3-minute primary walkthrough & 60–75 s highlight cut |
| **Endurance Report** | `Endurance_Report.md` | Independent audit of 3 separate partial runs (never summed) |
| **Eligibility Disclosure** | `Eligibility_Disclosure.md` | Pre-existing baseline vs. Dec 27–28 additions + organizer email template |
| **Judge Q&A** | `Judge_Questions_and_Answers.md` | 30 concise, technically defensible answers |
| **Verification Report** | `Verification_Report.json` | Machine-readable test, E2E, ML, endurance & security snapshot |
| **Final Checklist** | `Final_Submission_Checklist.md` | Completed engineering checks + owner-only submission steps |
| **Figures (5 PNGs)** | `figures/` | Thumbnail, architecture, forced-vs-selective, risk–coverage & endurance charts |
| **Screenshots (16 PNGs)** | `screenshots/` | `devpost_top6/`, refreshed `cc_01..cc_05`, plus views `03`, `07`, `08`, `10`, `11` |
| **Walkthrough Video** | `videos/demo_walkthrough_silent.webm` | Real **silent** automated Chromium walkthrough (`9,215,647 bytes (~8.79 MiB)`; not narrated MP4) |

## Quick Local Check
No `.pkl`/`.joblib`, no raw SQLite databases, no secrets, and no restricted raw datasets are included in this folder. See `Final_Submission_Checklist.md` for the remaining owner-only actions prior to manual Devpost submission.
