# MachinaSense-X Architecture v4 (`v0.4.0-rc1` — Phase XVI Unified Core)

```mermaid
flowchart LR
    subgraph Ingress["Ingestion & Buffering"]
        TEL["TelemetryEnvelopeV2 (JSON / MQTT / OPC-UA / Replay)"]
        GW["IndustrialGateway (isolation, backpressure, clock skew)"]
        PIPE["TelemetryInferencePipeline (causal per-(tenant,asset) buffer)"]
        TEL --> GW --> PIPE
    end

    subgraph Core["Shared Inference Core (C151 / C157)"]
        REG["LocalModelRegistry (SHA-256 verified cnn1d_uci447@1.1.0)"]
        DS["DiagnosticService (scaler + antialias + QualityMonitor + TempScale + SelectivePolicy)"]
        OCC["Per-Sensor Mask Occlusion L1 (non-causal)"]
        REG --> DS --> OCC
    end

    subgraph Storage["Multi-Tenant Dual Storage (C131 / C132 / C152 / C158)"]
        REPO["PlatformRepository (WAL SQLite) / PostgresPlatformRepository (TimescaleDB)"]
        T1["telemetry_points + outbox_events (OutboxRepoProtocol)"]
        T2["diagnostics (SHA-256 record_digest + attribution_json)"]
        T3["alerts + alert_audit_log (actor, role, transition, note)"]
        REPO --- T1
        REPO --- T2
        REPO --- T3
    end

    subgraph API["FastAPI Serving Layer"]
        V1["v1 Advisory API (/v1/models, /v1/diagnose)"]
        V2["v2 Multi-Tenant Platform API (JWT/RBAC/OIDC-Ready + /metrics)"]
        EW["GET /v2/prognostics/trajectories (C156 fixed EW)"]
    end

    subgraph UI["Interfaces"]
        FE["React 18 + TS + Vite Command Center (8 Live Views, 4 Explicit Modes)"]
        ST["Streamlit Research Console (Preserved)"]
    end

    PIPE --> DS
    DS --> V1
    DS --> V2
    PIPE --> REPO
    V2 --> REPO
    EW --> V2
    V2 --> FE
    V1 --> ST
```

## Key Invariants
1. **Single source of truth for inference:** Both `/v1/diagnose` and `/v2/diagnose` (and `TelemetryInferencePipeline`) invoke `DiagnosticService` directly. Missing verified bundle returns explicit HTTP `503`.
2. **Causal & domain-safe:** Windows sort by `(device_time_s, sequence)` without future lookahead; non-hydraulic assets return explicit `UNSUPPORTED_ASSET_TYPE` (HTTP `400`); incomplete windows return `INSUFFICIENT_WINDOW`.
3. **Zero silent actuation:** `actuation_enabled=false` enforced across REST APIs, MQTT ACLs, OPC-UA adapters, DB `CHECK` constraints, and CMMS exports.
4. **Zero silent UI fallback:** `CONNECTED_LIVE`, `RECORDED_REPLAY`, `SIMULATED_DEMO`, and `OFFLINE_EXAMPLE` are explicit. Backend `401`/errors surface visibly instead of rendering static fixtures.
