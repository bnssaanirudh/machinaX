# MachinaSense-X Platform Architecture v2 (`v0.2.0`)

```mermaid
flowchart TB
    subgraph Edge["Industrial Edge & Read-Only Connectivity (Phase XI & XV)"]
        MQTT["MQTT Sub (paho-mqtt, ACL read-only)"]
        OPC["OPC-UA Sub (asyncua, allowlist read-only)"]
        SIM["Fleet Simulator (synthetic_fleet)"]
        GW["IndustrialGateway (isolation, backpressure, clock skew)"]
        AGENT["OfflineEdgeAgent (WAL SQLite queue + idempotent sync)"]
        MQTT --> GW
        OPC --> GW
        SIM --> GW
        GW --> AGENT
    end

    subgraph Core["AI Research & Inference Core (Stages I-X & Phase XII)"]
        ENV["TelemetryEnvelopeV2 (JSON Schema 2.0.0)"]
        MOD["Classical (LR/RF/HGB/XGB) + Neural (CNN/GRU/TCN/InceptionTime/Transformer/Adaptive)"]
        CAL["Cal-Only Temp Scale + Conformal + Selective UNKNOWN Gate"]
        EW["Longitudinal Early Warning (C-MAPSS only)"]
        ONNX["ONNX Runtime FP32 / INT8 & PyTorch FP32"]
        ENV --> MOD --> CAL --> ONNX
        ENV --> EW
    end

    subgraph Platform["Production Multi-Tenant Backend (Phase XIV)"]
        API["FastAPI v1 (Advisory) + v2 (Multi-Tenant JWT/RBAC/OIDC-Ready)"]
        PG["PostgreSQL + TimescaleDB (SQLite edge fallback)"]
        WK["OutboxEventWorker (Retries + Dead-Letter)"]
        GOV["ModelGovernanceWorkflow (Human Approval Required)"]
        CMMS["CMMS Advisory Export (Human Review Gate)"]
        OBS["Prometheus /metrics + Structured Logs + Grafana"]
        API --> PG --> WK
        API --> GOV
        API --> CMMS
        API --> OBS
    end

    subgraph UI["Interfaces (Phase XIII)"]
        REACT["React 18 + TypeScript + Vite Fleet Dashboard (frontend/)"]
        ST["Streamlit Diagnostic & Research Console (app/dashboard.py)"]
    end

    AGENT --> ENV
    ONNX --> API
    API --> REACT
    API --> ST
```

## Key Architectural Guarantees
1. **Strictly read-only:** Protocol adapters, DB constraints (`CHECK(read_only=1)`), and CMMS exports (`auto_work_order_created=false`) structurally prevent equipment actuation.
2. **Strict state separation:** Measured lab-rig state, simulated fleet/digital-twin state, synthetic tabular data (AI4I), and simulated engine trajectories (NASA C-MAPSS) are tagged and never conflated.
3. **Human-in-the-loop governance:** Automated production model promotion and unreviewed CMMS exports are rejected with HTTP `403`.
4. **Dual storage parity:** Standalone edge deployments use WAL SQLite (`PlatformRepository` + `SQLiteAuditStore`), while production multi-tenant stacks use `migrations/postgres/` (vanilla PG + automatic TimescaleDB hypertable upgrade).
