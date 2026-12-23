# MachinaSense-X Long-Duration Reliability & External Qualification (`C207`)

> **Honest Status:** **NO uninterrupted 24-hour (`86,400 s`) soak test has been completed (`C108` remains `PARTIAL`).** Earlier preflights (60 s, 180 s fault-injected, and 900.4 s) are preserved verbatim and are **never** represented as a 24-hour qualification run.

## 1. Recorded Actual Reliability Runs (Cumulative Evidence)

| Run | Duration | Events | Rate | Latency (p50 / p95 / p99) | Memory (RSS) | Integrity / Outcome |
|---|---:|---:|---:|---|---|---|
| Phase XI 2K soak | `3.609 s` | `2,000` | `554.1 ev/s` | `— / — / 15.03 ms` | `+4.22 MB` | `2,000/2,000` DB hash chain OK |
| `v0.3` idle preflight (`preflight_60s.json`) | `60.0 s` | `5,863` | `97.72 ev/s` | `— / — / 4.621 ms` | `+7.2 MB` | Hash chain OK |
| `Z13` fault-injected preflight (`preflight_180s_z13.json`) | `180.0 s` | `16,867` sent (`16,783` acc, `84` dup, `0` drop) | `93.71 ev/s` | `1.831 / 4.280 / 8.430 ms` | `40.03 → 48.38 MB` | `16,783/16,783` chain OK; `5/5` SLOs PASS |
| `F16` 15-min preflight (`preflight_900s.json`) | `900.406 s` | `67,346` (`0` drop) | `74.8 ev/s` | `1.569 / 7.003 / 73.12 ms` | `39.64 → 28.93 MB` | `67,346/67,346` chain OK (tail affected by concurrent disk extraction) |
| 1-hour attempt (`preflight_3600s_interrupted_note.json`) | `~1,230 s` (aborted) | — | — | — | — | Terminated by host restart (`exit 1073807364`) — **NOT counted** |
| **Phase XIX `C183` Resilience Suite** | `~18 s` | 8 fault scenarios | — | DB `503→200` `12.976 ms`; restart `622.43 ms` | — | **`8/8 PASS`** (corrupt model fail-closed, DLQ, FIFO, `429`/`413`) |
| **Phase XX `C205` Two-Process WAL Test** | `~12 s` | 40 concurrent writes (20 unique × 2 procs) | — | — | — | Exact `20` accepted / `20` dup across 2 live OS `uvicorn` procs; cross-process revocation `401` |

## 2. Reassessment of All 14 Open External Tickets (`C01–C150`)

| Ticket | Status | Exact Reason Remaining Open (Not Fabricated) |
|---|---|---|
| `C82` | **PARTIAL** | Live local Mosquitto `2.0.20` + OPC-UA loopback verified in CI; **no authorized plant PLC** |
| `C87` | **BLOCKED** | **No physical target edge device** (RPi ARM64 / Jetson / industrial IPC) attached |
| `C90` | **PARTIAL** | Gate `G9` awaits physical edge (`C87`) and plant PLC (`C82`) |
| `C100` | **PARTIAL** | Gate `G10` (`C01–C100` scope: `96 DONE / 3 PARTIAL / 1 BLOCKED`) |
| `C104` | **PARTIAL** | OPC-UA loopback verified; **no plant PLC X.509 mTLS** |
| `C107` | **PARTIAL** | Host Windows x86_64 benchmark only; **no physical ARM64/Jetson/IPC** |
| `C108` | **PARTIAL** | **`86,400 s` (24-hour) uninterrupted soak host not executed** (`is_24h_soak=false`) |
| `C110` | **PARTIAL** | Gate `G11` waits on `C104`, `C107`, `C108` |
| `C112` | **PARTIAL** | `XJTU-SY` dataset requires interactive cloud folder download (no unauthenticated direct URL) |
| `C120` | **PARTIAL** | Gate `G12` waits on `C112` + larger multi-GB foundation weights (`chronos-t5-small`+) |
| `C138` | **PARTIAL** | 5-service Docker Compose **IS** remotely verified (`51324872991`); **no live Kubernetes cluster** (local Docker Desktop daemon stopped on host) |
| `C139` | **PARTIAL** | **No authorized public cloud staging / TLS host** provisioned (cost/approval boundary) |
| `C140` | **PARTIAL** | Gate `G14` waits on live K8s (`C138`) & cloud staging (`C139`) |
| `C150` | **PARTIAL** | Gate `G15` (`C01–C150` scope: `136 DONE / 13 PARTIAL / 1 BLOCKED`) |
