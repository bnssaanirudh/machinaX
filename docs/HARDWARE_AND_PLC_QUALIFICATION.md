# Physical Hardware, 24h Soak & Read-Only Plant PLC Qualification Protocol (Z14–Z16)

> **Safety Rule:** NEVER scan, probe, connect to, or issue commands to real industrial equipment without written operator authorization. All MachinaSense-X adapters are strictly **read-only** (`publish()` / `write_value()` / `call_method()` raise `PermissionError`).

## 1. Current Verified Scope vs Missing Prerequisites (`Z15` / `Z16`)
| Ticket | Status | Already Verified | Missing Prerequisite |
|---|---|---|---|
| `C87` | **`BLOCKED`** | Windows x86_64 host CPU (`host_or_emulation`), ONNX FP32 parity (`178.72 KB`, `p50=0.369 ms`), offline WAL restart | Authorized physical ARM64 RPi / Jetson / industrial IPC attached (thermal/power/sustained stream) |
| `C107` | **`PARTIAL`** | `hw_qualify.py` profiles + host benchmark (`phase11_hw_qual_host.json`) | Actual target hardware execution logs |
| `C82` | **`PARTIAL`** | Real `eclipse-mosquitto:2.0.20` CI ([`50803014419`](https://github.com/bnssaanirudh/machinaX/actions/runs/50803014419): auth, anon-reject, ACL publish-block) + encrypted X.509 OPC-UA loopback | Authorized plant PLC / mutual-TLS plant broker |
| `C104` | **`PARTIAL`** | Real `asyncua` TCP loopback + ephemeral X.509 `Basic256Sha256,SignAndEncrypt` + untrusted cert rejection (`test_w16_opcua_tls.py`) | Live authorized PLC endpoint, CA-signed mutual-TLS certificates & explicit node allowlist |
| `C108` | **`PARTIAL`** | `60.0 s` idle (`5,863` ev, `p99=4.621 ms`), `900.406 s` concurrent I/O (`67,346` ev, `p99=73.12 ms`), **`180.0 s` clean `Z13` fault-injected (`16,867` sent = `16,783` acc + `84` dup + `0` drop, `skew/OOO=17`, `malformed/tenant_rej=42`, steady `p99=8.430 ms`, `5/5` SLOs PASS)** | Uninterrupted **86,400 s (24-hour)** run on a dedicated authorized host (`3,600 s` attempt interrupted at ~`1,230 s` by host restart, see §2) |

## 2. Single Validated 24-Hour Soak Command (`Z14` — Owner Request)
Run on a **dedicated, uninterrupted Linux/Windows host** with `>= 4 GiB` free disk and **no competing extraction/build I/O**:
```bash
.venv/bin/python scripts/run_w18_preflight.py \
  --duration-s 86400 \
  --out artifacts/qualification/soak_24h_$(date -u +%Y%m%d)/soak_24h.json
```
*(PowerShell: replace `.venv/bin/python` with `.venv/Scripts/python.exe`.)*  
**Owner prerequisites:** Confirm dedicated host + 24h maintenance window (no reboot/sleep/OS update). Never claim 24h qualification from extrapolated or stitched runs.

## 3. Pre-Connection PLC Authorization Checklist (`Z16` — Site / OT Security Lead)
- [ ] Written change window & read-only scope signed by OT/plant owner
- [ ] Dedicated read-only service account & ACL (`read` only on explicit node IDs / topic prefixes)
- [ ] Pinned X.509 CA/server certificates delivered out-of-band (never committed to Git)
- [ ] Isolated unidirectional network path / DMZ verified; zero write permissions on PLC/broker
- [ ] Emergency stop / disconnect owner identified (MachinaSense-X never commands machinery)
