# MachinaSense-X | RC4 portfolio handoff (24 December 2026)

**Placement/demo scope:** feature-complete release candidate, not industrially qualified. The canonical register remains 211 DONE, 16 PARTIAL, 1 BLOCKED of 228 tickets. No public staging, paid infrastructure, plant access, or external data upload is authorized. The owner chose the private recorded demo.

## Start here

- [Quickstart](PORTFOLIO_QUICKSTART.md): run the local app with a unique local password.
- [Release checkpoint](RELEASE_CHECKPOINT.md): stream worker and model evaluation.
- [Endurance evidence](ENDURANCE_CHECKPOINT_20261224.md): 5h 12m 3s, 313 cycles, 42,568 synthetic readings, 313/313 independently matched digests, five exercised restart boundaries, SQLite integrity OK.
- [RC4 correctness](RC4_HOTFIX_VALIDATION.md): fenced diagnostic writes, SQL staging, shared rate limits, stable event deduplication.
- [Resume](RESUME_PROJECT_DESCRIPTION.md) and [technical guide](TECHNICAL_INTERVIEW_GUIDE.md): role-specific talking points; older technical-guide metrics refer to their original releases.
- [Hackathon draft](SLAY_HACKS_SUBMISSION.md): eligibility and disclosure decision still required.

## Architecture and failure boundaries

```mermaid
flowchart LR
  A[Recorded or synthetic telemetry] --> B[FastAPI /v2 ingestion]
  B --> C[(Raw events and SQL pending rows)]
  C --> D[Lease-fenced stream worker]
  D --> E[Verified model registry and diagnostic service]
  E --> F[Quality checks and selective abstention]
  F --> G[(Fenced diagnostic transaction)]
  G --> H[Alerts, audit and asset state]
  H --> I[React control room and digital twin]
  I --> J[Human-reviewed advisory]
  G --> K[Prometheus and operational metrics]
```

Direct UI replay deliberately bypasses stream staging; it shares the diagnostic core but does not establish the same multi-step transactional guarantee. MQTT and OPC-UA adapters are read-only; physical plant integration has not been validated. PostgreSQL/Timescale is the continuous deployment path, SQLite is the local demo. The pipeline processes bounded latest windows: backlog coalescence is possible, raw history is retained, and exactly-once delivery is not promised.

## Private recorded demonstration

A three-minute, silent captioned MP4 was assembled locally from captured RC4 browser E2E screens and a short browser recording excerpt. The report associated with those screenshots explicitly identifies the clean-CI replay input as **synthetic**; inference is real, input is not a field measurement. The video neither claims new field footage nor disguises screenshots as live actions. It is not committed, hosted, or shared.

Local filename: `artifacts/demo-video/MachinaSense-X_Private_RC4_Walkthrough.mp4`. The source screenshots are linked from the README. A fresh local demo is preferable when judges require interaction.

## Interview preparation: current pitch

30 seconds: MachinaSense-X is an uncertainty-aware industrial monitoring prototype. It combines verified ML inference, safe abstention on unreliable inputs, a digital twin and human-reviewed maintenance advice. The backend persists telemetry and evidence, uses fenced leases to coordinate workers, and exposes measured operational metrics. It is read-only and intentionally not a plant controller.

90 seconds: Explain the 60-second bounded windows, stable event identity, durable pending rows, lease expiry and monotonically increasing fencing token. A transaction acknowledges pending telemetry together with the diagnostic, alerts and audit, refusing stale or changed snapshots. The verified model bundle uses LR, XGBoost and CNN weights; missing or shifted inputs can abstain. React receives real API state and never silently substitutes a mock. Report the guarded model result and five-hour endurance checkpoint, then explain what is not yet proven.

### Twelve questions to master

| Question | What to explain |
|---|---|
| Why abstain? | The decision trades coverage for error; UNKNOWN is a deliberate outcome, not a default healthy state. |
| Why a fencing token instead of only a lock? | An expired worker might still operate; a monotonic token and commit-time validation reject stale writes. |
| What exactly is atomic? | Diagnostic, asset state, alert, audit, watermark and pending-row acknowledgement for the fenced stream path. |
| What happens after a crash? | Pending rows remain durable; another worker can acquire a lease and retry. |
| Exactly once? | No: at-least-once delivery plus idempotent event identity and fenced commits. |
| Late telemetry? | Raw history is retained according to the contract; committed causal cuts are not rewritten. |
| How are tenants isolated? | Tenant-scoped authorization; global model governance requires global admin. |
| Why a signed-in dashboard? | The API enforces authorization; the UI renders actual state rather than relying on hidden controls. |
| What does SHA-256 prove? | Canonical content integrity; it does not alone establish authenticity, privacy, or causality. |
| Why grouped CV? | Adjacent cycles are correlated; guard gaps and separate calibration partitions reduce leakage. |
| Is 0.49% your deployed error? | No, post-hoc floor accepted 408/2205 with two errors (18.50% coverage); no production promotion. |
| What needs a real pilot? | Independent machines, physical device/PLC authorization, security assessment, full-duration testing, operator-approved coverage. |

## Final verification and security boundaries

Local recheck used the existing installed environment, not a fresh machine: register valid (228 tickets), all three registry bundles verified, Ruff passed, mypy reported no issues in 99 source files. Historical RC4 hotfix offline suite: 101 passed, one skipped; the captured browser report records 20/20 checks. Remote evidence must be checked on the current commit; a passing CI job is not a substitute for reviewing vulnerability scan findings. The hardened runtime image is not the legacy developer image. The previous [disposable-cluster audit](https://github.com/bnssaanirudh/machinaX/actions/runs/51527291133) completed image build/scan and replica replacement; its log lists 53 HIGH package findings (16 distinct CVE IDs) and zero CRITICAL, none with a supplied fixed version. This was not a clean scan or a persistent production cluster. Local Bandit reported 0 HIGH, 1 MEDIUM, 14 LOW: B608 in stream_worker.py is a string-constructed SQL query whose only interpolated SQL fragment is selected between two fixed internal backend expressions; tenant, asset and cutoff are parameter-bound. Review and retain the finding rather than hiding it. No fresh image audit, registry scan, production cluster test or uninterrupted 24-hour pass is claimed in this handoff.

Local regression recheck initially imported an older editable checkout in the shared virtual environment (98 passed, 7 failed). The mismatch was confirmed by printing module paths; using this checkout's src in PYTHONPATH produced 7/7 passing durable-stream and soak tests plus 1/1 passing two-replica boot/inference regression. All previously failing tests passed on targeted rerun. This targeted run is not a full clean-install verification; a fresh venv is recommended.

## Freeze criteria

Keep the RC4 designation. Keep historical research reports immutable and link current evidence. Finish documentation CI before merging. Review the private video before sharing; it contains no narration/music. Confirm organizer eligibility and permission to share the demo before submitting. Resume bullets should describe work the candidate can personally explain. No industrial claim, new deployment or paid service is needed to use this as a placement project.
