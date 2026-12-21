# Physical Hardware & Read-Only Plant PLC Qualification Protocol (F19 / F20)

> **Safety Rule:** NEVER scan, probe, connect to, or issue commands to real industrial equipment without written operator authorization. All MachinaSense-X adapters are strictly **read-only** (`publish()` / `write_value()` / `call_method()` raise `PermissionError`).

## 1. Current Verified Scope vs Missing Prerequisites
| Ticket | Status | Already Verified | Missing Prerequisite |
|---|---|---|---|
| `C87` | **`BLOCKED`** | Windows x86_64 host CPU (`host_or_emulation`), ONNX FP32 parity, offline WAL restart | Authorized physical ARM64 RPi / Jetson / industrial IPC attached (thermal/power/sustained stream) |
| `C107` | **`PARTIAL`** | `hw_qualify.py` profiles + host benchmark (`phase11_hw_qual_host.json`) | Actual target hardware execution logs |
| `C82` | **`PARTIAL`** | Real `eclipse-mosquitto:2.0.20` CI (`50760641070`: auth, anon-reject, ACL publish-block) + encrypted X.509 OPC-UA loopback | Authorized plant PLC / mutual-TLS plant broker |
| `C104` | **`PARTIAL`** | Real `asyncua` TCP loopback + ephemeral X.509 `Basic256Sha256,SignAndEncrypt` + untrusted cert rejection (`test_w16_opcua_tls.py`) | Live authorized PLC endpoint, CA-signed mutual-TLS certificates & explicit node allowlist |

## 2. Pre-Connection Authorization Checklist (Site / OT Security Lead)
- [ ] Written change window & read-only scope signed by OT/plant owner
- [ ] Dedicated read-only service account & ACL (`read` only on explicit node IDs / topic prefixes)
- [ ] Pinned X.509 CA/server certificates delivered out-of-band (never committed to Git)
- [ ] Isolated unidirectional network path / DMZ verified; zero write permissions on PLC/broker
- [ ] Emergency stop / disconnect owner identified (MachinaSense-X never commands machinery)
