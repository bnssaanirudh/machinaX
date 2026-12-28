# Final Submission Checklist — Silicon Valley Buildathon (`v1.0.0-rc4`)

**Deadline:** 29 December 2026, 10:15 AM IST (target buffer: **9:15 AM IST**)

## Technical & Repository Readiness (Completed)
- [x] Existing branding & all 11 operational views preserved
- [x] New `00 Command Center` + `Run Incident Demo` CTA integrated
- [x] All 4 scenarios working (`baseline_clean`, `sensor_dropout_6ch`, `all_sensors_missing`, `gradual_drift_noise`)
- [x] Paired Forced Argmax vs Selective comparison (`NOT COMPUTABLE` on all-missing/non-finite)
- [x] Local rule-based Evidence-Grounded Assistant (`uses_external_llm: false`, injection-safe)
- [x] Durable incident timeline + reload persistence (`#console/<tab>`)
- [x] JSON + HTML-escaped printable report export with canonical `report_digest`
- [x] Discrete Risk/Coverage Explorer + 4-dot Recharts scatter plot (`ensemble_guarded.json`)
- [x] `actuation_enabled=false`, `auto_work_order_created=false`, `causal_claim=false`
- [x] 3/3 zero-pickle model bundles verified via SHA-256
- [x] Migrations `001–010` validated (SQLite WAL + PostgreSQL CI)
- [x] Partial endurance runs independently verified (no fabricated 24h claim)
- [x] Curated screenshots (`screenshots/`), 5 generated figures (`figures/`), `Judge_Brief.pdf`, `Technical_Architecture.pdf`
- [x] Security disclosures retained & accurate (`pillow 13.0.0`, Bandit `B608`, Trivy `53 HIGH / 0 CRITICAL`)

## Final safety review
- [ ] Verify the scoped demo-mutation guard on the final candidate's CI before merging; use the dedicated local demo database only.
- [x] Synchronize submission metrics to 19/19 recorded browser checks and exact Git blob size (9,215,647 bytes). These are historical media/test artifacts, not a claim that the final safety patch was independently rerun.

## Owner-Only Actions Required Before Submitting
- [ ] **Eligibility:** Send `Eligibility_Disclosure.md` message to organizers and record written confirmation.
- [ ] **Demo Video:** Review and record a narrated 3-minute MP4 (or provide an accessible approved silent walkthrough with a clearly visible captioned explanation) (and optional 60–75 s cut) with OBS / Game Bar following `Demo_Script.md` (a real **silent** automated Chromium walkthrough capture is already included at `videos/demo_walkthrough_silent.webm`, `9,215,647 bytes (~8.79 MiB)`). Keep private until approved.
- [ ] **Devpost Form:** Fill in team-member details, approved unlisted video URL, public repo URL (`https://github.com/bnssaanirudh/machinaX`), upload curated 6 screenshots + thumbnail, and paste `Devpost_Submission.md`.
- [ ] **Final Review & Submit:** Personally review public visibility and submit before **9:15 AM IST on 29 Dec 2026**.
