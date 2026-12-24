# RC4 correctness hotfix (migration 009)

Base: dd4b203a9f8826cb9455ba7f07e2268829fb3953. This patch keeps the RC4 label and existing task register; it does not imply industrial qualification.

## Implemented
- The drift scaler is selected using the sealed prediction's model ID, not the mutable active pointer.
- Ordinary single and batch telemetry ingestion stage known hydraulic channels in durable SQL pending rows in the same transaction as raw event/outbox insertion. Direct UI replay persistence does not stage stream rows. The processing path acquires a unique worker lease, reconstructs a bounded snapshot, and passes its token to the **actual** diagnostic commit.
- The fenced diagnostic transaction validates owner, expiry, fencing token, and unchanged pending snapshot; writes diagnostic, asset status, alert and audit; advances the watermark and acknowledges pending rows together. A race, duplicate, or expired lease returns a retryable conflict without partial diagnostic effects. The PostgreSQL write uses a dedicated connection; SQLite uses an immediate transaction. Synthetic/mixed-source windows are labeled synthetic.
- A committed causal cut is final: in-tolerance late arrivals after it remain raw historical telemetry and are not queued; older events are rejected. The bounded latest-per-channel snapshot retains raw history for stale or over-capacity samples; the window evidence reports overflow. An arrival within the cut before commit invalidates that snapshot and requires retry. Local diagnostic counters describe only that process, not global totals.
- PostgreSQL deduplicates using the stable event/outbox key before the time-series insert, including retries with changed ingest timestamp (Timescale's primary key includes ingest time). This assumes outbox event identity records remain retained.
- Shared sliding-window admission for /v2 across replicas uses a SQL transaction, a hashed peer IP and expiring rows; probe endpoints keep their local limiter so they remain available during database failure. Trusted reverse proxy configuration and gateway-level volumetric protection remain deployment responsibilities. The shared store adds request overhead; historical benchmarks are not hotfix benchmarks.
- The batch API rejects cross-asset inference batches, validates tenant and asset before writing, and distinctly counts rejected telemetry.

## Verification
- Local full offline suite: **101 passed, 1 skipped** (ONNX binary absent in fresh checkout). Ruff and mypy pass.
- Existing two-OS-process model promotion regression now splits a stream across replicas, terminates replica A, completes from B and verifies safe synthetic provenance, full sample count and no second diagnostic.
- New rollback, late-arrival retry, expired same-owner lease and shared rate-limit tests pass locally.
- Live PostgreSQL/TimescaleDB CI extended to apply migration 009 and exercise actual cross-repository stream reconstruction, changed-ingest-time duplicate rejection, fenced persistence and shared rate limiting. Remote results must be checked on the hotfix commit before merging.
- Application soak smoke: 15.0 seconds, 7 cycles, 952 accepted events, zero failures and SQLite integrity check OK. First runner preflight stopped due to an incorrect assumption that late duplicates must always be counted as duplicates; corrected to permit the documented late-event rejection contract. See the smoke summary in artifacts.
- A 24-hour synthetic application-level SQLite soak is now possible with `python scripts/run_rc4_application_soak.py --out <new-dir>`. It records durable heartbeats, checks model digests, persistence, duplicate rejection and periodic app restart, refreshes credentials, and refuses to qualify an interrupted heartbeat gap. This is not a plant, PostgreSQL, live network or physical hardware soak. Do not mark the original 24-hour qualification complete without verifying its full acceptance criteria.
- Full deployed three-model ensemble blocked CV, 5% risk target, hardware, authorized PLC access, external datasets, live K8s, artifact registry container scanning, public staging and organizer eligibility remain unresolved. No external ticket status has been inflated.

## Operational boundaries
The database-backed processing path provides at-least-once delivery and idempotent fenced writes, not distributed exactly-once. Stream windows are request-triggered (not a continuously scheduled fleet worker), and pending staging requires an operational retention/processing policy for inactive assets. This patch does not make legacy direct diagnostic/replay paths multi-step transactional or validate cluster-wide performance.
