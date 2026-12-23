# MachinaSense-X v1.0 Architecture (`C195`)

> All diagrams reflect the actual implemented codebase in `src/machinasense/`, `migrations/postgres/`, `frontend/src/`, and `infra/`. No diagram implies unverified physical plant connectivity or cloud deployment.

## 1. System Context

```mermaid
flowchart LR
    OP["Operator / Reliability Engineer\n(Browser SPA)"] -->|"HTTPS / JWT RBAC\nread-only advisory"| API["MachinaSense-X Platform API\n(FastAPI v1.0.0-rc1)"]
    SENS["Read-Only Industrial Sources\nMQTT / OPC-UA / CSV / Replay"] -->|"TelemetryEnvelopeV2\nno write/actuation"| API
    API -->|"SQL / TimescaleDB\nor SQLite WAL"| DB[("Multi-Tenant Store\nMigrations 001-006")]
    API -->|"Verified SHA-256\nModel Bundle"| REG[("LocalModelRegistry\ncnn1d_uci447@1.1.0")]
    API -->|"/metrics scrape"| PROM["Prometheus + Grafana"]
    API -->|"Human-Approved JSON\nauto_work_order=false"| CMMS["External CMMS / EAM\n(Advisory Export Only)"]
```

## 2. Container Architecture (`infra/docker-compose.prod.yml`)

```mermaid
flowchart TB
    subgraph Compose["Docker Compose Production Profile (verified in CI 51316857242)"]
        WEB["React 18 / TypeScript / Vite SPA\n(11 views + Landing)"]
        API["api: uvicorn platform_api\nnon-root, /health, /ready, /metrics"]
        PG["postgres: timescale/timescaledb:2.17.2-pg16\nmigrations 001-006"]
        MQ["mosquitto: eclipse-mosquitto:2.0.20\nauth + ACL read-only topics"]
        PR["prometheus: scrapes /metrics"]
        GF["grafana: operational dashboard"]
    end
    WEB -->|"/v2/* REST + Bearer JWT"| API
    MQ -->|"read-only telemetry"| API
    API -->|"psycopg v3"| PG
    PR -->|"HTTP /metrics"| API
    GF --> PR
```

## 3. Component Architecture

```mermaid
flowchart TD
    API["serving/platform_api.py\nsecurity headers, X-Request-ID, 429/413, RBAC"]
    AUTH["serving/auth.py\nscrypt, HS256 JWT, persistent JTI revocation"]
    DISP["serving/platform_worker.py\nShardedTelemetryDispatcher (FIFO per asset)"]
    PIPE["serving/pipeline.py\n60s contract, watermark, per-asset locks"]
    DS["serving/diagnostic_service.py\nshared v1/v2 inference + L1 occlusion"]
    REL["reliability/policy.py & fault_lab.py\nReliabilityAwarePolicy, drift z-shift, shadow parity"]
    ADV["advisory/engine.py\ndeterministic SHA-256 maintenance advisory"]
    TWIN["digital_twin/asset_twin.py\nmeasured state vs heuristic sims"]
    GOV["governance/lifecycle.py\napproval-gated promotion"]
    OUT["serving/event_worker.py\nOutboxEventWorker (retry + DEAD_LETTER)"]
    REPO["storage/{repository,pg_repository}.py\nSQLite WAL / PostgreSQL"]

    API --> AUTH & DISP & PIPE & DS & REL & ADV & TWIN & GOV & REPO
    DISP --> PIPE --> DS --> REL --> REPO
    DS --> ADV --> REPO
    DS --> TWIN --> REPO
    REPO --> OUT
```

## 4. ML Inference Pipeline (`DiagnosticService`)

```mermaid
flowchart LR
    RAW["17-Channel Hydraulic Cycle\n(native rates, 60 s)"] --> RES["Antialias Resampling\n(<=240 pt)"]
    RES --> SC["Train-Only ChannelScaler\n(per-channel z-score + mask)"]
    SC --> QM["QualityMonitor\n(missingness, clip, flatline)"]
    SC --> NN["CNN1D Multi-Head\n(weights_only=True, SHA-256 checked)"]
    NN --> CAL["TemperatureCalibrator\n(disjoint cal_ids)"]
    CAL & QM --> SEL["SelectivePolicy + Drift Gate\nNORMAL / WATCH / DEGRADED / UNKNOWN"]
    SC & NN --> OCC["17-Ch L1 Occlusion\n(causal_claim=false)"]
    QM & SEL & OCC --> SEAL["PredictionRecord.sealed()\ncanonical SHA-256 digest"]
```

## 5. Telemetry Ingestion Sequence

```mermaid
sequenceDiagram
    participant S as Telemetry Source
    participant D as ShardedTelemetryDispatcher
    participant P as TelemetryInferencePipeline
    participant R as PlatformRepository
    participant M as DiagnosticService
    S->>D: TelemetryEnvelopeV2 (tenant, asset, seq)
    D->>D: sha256(tenant:asset) % n_workers (bounded queue)
    alt Queue full
        D-->>S: backpressure_rejected (HTTP 429 / metric)
    else Accepted
        D->>P: FIFO delivery for (tenant, asset)
        P->>P: check future-skew, watermark & duplicate seq
        P->>R: insert_telemetry_idempotent()
        opt Complete 60s window
            P->>M: diagnose() + per_channel quality BEFORE .sealed()
            M-->>P: PredictionRecord + occlusion attribution
            P->>R: save diagnostic + update asset + advisory alert + twin sync
        end
    end
```

## 6. Incident & Human-Approved Maintenance Lifecycle

```mermaid
stateDiagram-v2
    [*] --> DIAGNOSTIC_SEALED: Cycle inference completed
    DIAGNOSTIC_SEALED --> ALERT_OPEN: Policy threshold / UNKNOWN triggered
    DIAGNOSTIC_SEALED --> INCIDENT_OPEN: Operator creates incident
    ALERT_OPEN --> ACKNOWLEDGED: Operator ACK + note (audit logged)
    INCIDENT_OPEN --> REVIEWED: reliability_engineer explicit human_approved=true
    REVIEWED --> CMMS_EXPORTED: Advisory JSON export (auto_work_order_created=false)
    REVIEWED --> [*]
    CMMS_EXPORTED --> [*]
```

## 7. Authentication, RBAC & Tenant Isolation Flow

```mermaid
flowchart LR
    C["Client"] -->|"POST /v2/auth/login"| V["scrypt password verify"]
    V -->|"valid"| T["Issue HS256 JWT (jti, exp, tenant_id, role)"]
    C -->|"Bearer JWT"| MW["security_headers + rate_limit + X-Request-ID"]
    MW --> CHK{"Verify signature, exp,\n& revoked_tokens table"}
    CHK -->|"invalid/revoked"| E401["HTTP 401"]
    CHK -->|"valid"| RBAC{"ROLE_RANK >= min_role\n& tenant_id match"}
    RBAC -->|"denied"| E403["HTTP 403"]
    RBAC -->|"allowed"| H["Tenant-Scoped Handler"]
```

## 8. Database ER Diagram (`migrations/postgres/001–006`)

```mermaid
erDiagram
    ORGANIZATIONS ||--o{ USERS : has
    ORGANIZATIONS ||--o{ ASSETS : owns
    ASSETS ||--o{ DEVICES : binds_readonly
    ASSETS ||--o{ TELEMETRY_POINTS : emits
    ASSETS ||--o{ DIAGNOSTICS : produces
    DIAGNOSTICS ||--o{ OPERATOR_FEEDBACK : receives
    ASSETS ||--o{ ALERTS : raises
    ALERTS ||--o{ ALERT_AUDIT_LOG : records
    ASSETS ||--|| DIGITAL_TWINS : mirrors
    ASSETS ||--o{ INCIDENT_REPORTS : tracks
    ASSETS ||--o{ MAINTENANCE_RECORDS : logs
    ORGANIZATIONS ||--o{ OUTBOX_EVENTS : queues
    ORGANIZATIONS ||--o{ RELIABILITY_EXPERIMENTS : stores
```

## 9. Deployment Architecture (Verified vs Config-Only)

```mermaid
flowchart TB
    subgraph Verified["Remotely Verified (GitHub Actions CI)"]
        GHA1["Standard CI: Ruff, mypy, pytest, SHA-256 bundle,\nDocker build, frontend build, Playwright E2E"]
        GHA2["Live Service CI: TimescaleDB 001-006, pg_dump/restore,\nMosquitto 2.0.20 auth/ACL, 5-service Compose boot"]
    end
    subgraph ConfigOnly["Config-Only / Not Remotely Deployed"]
        K8S["infra/k8s/*.yaml\n(static manifests validated; no live cluster)"]
        CLOUD["Cloud Staging / TLS Ingress (C139)\n(awaiting owner authorization)"]
        EDGE["Physical RPi / Jetson / Plant PLC (C87/C104/C107)\n(hardware not attached)"]
    end
```

## 10. Failure Recovery Flow (`C183` Verified)

```mermaid
flowchart TD
    F1["DB Outage"] --> R1["/ready returns HTTP 503; recovers to 200 (13 ms in local test)"]
    F2["Corrupt Model Weights"] --> R2["SHA-256 check fails closed (CorruptBundleError / 503); zero mock output"]
    F3["All-Missing Sensors"] --> R3["QualityMonitor forces UNKNOWN abstention + advisory alert"]
    F4["Outbox Handler Error"] --> R4["Exponential backoff retry -> DEAD_LETTER after max attempts"]
    F5["Queue Saturation"] --> R5["ShardedTelemetryDispatcher rejects newest (backpressure metric), bounded RAM"]
    F6["Service Restart"] --> R6["SQLite WAL / PostgreSQL preserves JWT revocations, diagnostics, alerts, twins, incidents"]
```

## Architecture Decision Records (ADRs)

| ADR | Decision | Alternatives Rejected | Trade-off |
|---|---|---|---|
| **ADR-001** | Keep SQLite WAL for standalone edge + PostgreSQL/TimescaleDB for production behind one repository interface | Postgres-only (breaks zero-setup offline demos & edge nodes) | Slight dual-SQL maintenance cost; mitigated by shared live CI tests (`001`–`006`) |
| **ADR-002** | Retain `.gitattributes` `artifacts/registry/** -text` for immutable `cnn1d_uci447@1.1.0` | Rewriting historical hashes to LF (breaks audit provenance) | Historical bytes preserved verbatim; future bundles use canonical LF JSON |
| **ADR-003** | In-process `ShardedTelemetryDispatcher` (consistent hash on `tenant:asset`) | External Kafka/RabbitMQ cluster (unnecessary ops cost for current target) | Single-node memory bound; multi-replica deployment requires asset-partitioned routing or advisory locks |
| **ADR-004** | Shared `DiagnosticService` for v1 and v2 APIs | Separate inference microservices (risks preprocessing/calibration skew) | Eliminates drift between APIs; couples API process CPU to PyTorch inference |
| **ADR-005** | Deterministic rule-based `advisory/engine.py` (no autonomous LLM policy) | LLM-driven safety decisions (hallucination & audit liability) | Zero hallucinated repairs; narrative prose is templated rather than free-form |
| **ADR-006** | 2D interactive SVG hydraulic topology (`TopologyTwinView.tsx`) | Three.js/WebGL 3D twin (large bundle, GPU dependency) | Fast load & accessible keyboard/DOM inspection; schematic rather than photorealistic |
| **ADR-007** | Keep classical LR alongside CNN1D; abstain instead of forcing coverage | Dropping classical baselines or weakening thresholds | Honest benchmark reporting reveals LR beats CNN1D on clean UCI 447 (`0.840` vs `0.692` at `<=240 pt`) |
| **ADR-008** | Strict fail-closed `actuation_enabled=false`, `auto_work_order_created=false` | Automated PLC write-back or auto-dispatched maintenance tickets | Safe operator-advisory posture; requires human confirmation step |
