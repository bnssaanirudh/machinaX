# Synthetic application endurance checkpoint — 24 December 2026

**Result: verified partial endurance checkpoint. Full 24-hour qualification remains open.**

Collected using the local TestClient application with real model inference, synthetic telemetry and SQLite, on the development workstation. Data was read through a read-only SQLite transaction, with the raw database and full heartbeat logs retained privately.

| Metric | Verified checkpoint |
|---|---:|
| Elapsed time | 5 h 12 min 3 s |
| Completed diagnostic cycles | 313 |
| Synthetic readings persisted | 42568 |
| Prediction record digests independently recomputed and matched | 313/313 |
| Completed restart boundaries with subsequent successful cycle | 5 |
| SQLite integrity check | ok |
| Heartbeat gaps over 180 s | 0 |
| Maximum heartbeat interval | 74.406 s |
| Mean cycle latency | 356.62 ms |
| Median cycle latency | 297 ms |
| 95th percentile cycle latency (empirical lower rank) | 672 ms |
| Median observed RSS | 106.03 MB |
| Peak observed RSS | 337.61 MB |

Evidence: [aggregate checkpoint JSON](../artifacts/qualification/rc4_endurance_checkpoint_20261224.json). The heartbeat-prefix SHA-256 identifies the complete line-delimited log prefix inspected. The verifier recomputed stored prediction digests, matched all checkpoint records, counted raw synthetic events, and checked continuity. This is a snapshot, since the runner did not yet have a terminal summary when sampled.

## Scope and placement use

The owner has chosen to prioritize a private demonstration and placement readiness. A continuous 24-hour application run is deferred as a future qualification milestone, not a portfolio requirement. This checkpoint supports a claim of over five hours of synthetic application endurance, five exercised restart boundaries and independently verified persisted results. It does not establish plant reliability, 24-hour continuous uptime, live-network throughput, PostgreSQL endurance, industrial certification, or field-model generalization.

Suggested resume wording: "Validated an industrial condition-monitoring prototype in a five-hour synthetic endurance run, processing 42,568 sensor readings across 313 diagnostic cycles, verifying stored prediction digests and five application restart recoveries."

Retain the RC4 release designation and existing qualification register. No external hosting or data sharing was required.

