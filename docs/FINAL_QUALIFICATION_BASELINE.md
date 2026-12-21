# MachinaSense-X Final Qualification Baseline (W01)

**Audit Timestamp (UTC):** `2026-12-21T06:21:00Z`  
**Local Full Branch / HEAD:** `feat/machinasense-x-v1` @ `5701959` (contains local-only confidential IP dossiers — never inspect/publish)  
**Public Sanitized Branch / HEAD:** `public-main` → `origin/main` @ `8234031d3c93c50cbdc3d6c182da8305e3f1bbf5` (`283` files)  
**Latest Verified Remote CI:** [Run `50729355607`](https://github.com/bnssaanirudh/machinaX/actions/runs/50729355607) — `completed / success` (13/13 steps)

## 1. Environment & External Constraint Snapshot
- **OS / CPU / Disk:** Windows 11 Build `26300`, `AMD64`, 12 logical CPUs, 15.65 GiB RAM, no GPU.
- **Docker Daemon:** **Stopped** (`dockerDesktopLinuxEngine` pipe absent) — blocks live container tests (`C103` Mosquitto container, `C131`/`C132` live Postgres/TimescaleDB, `C138` prod Compose boot).
- **Physical Hardware / Plant / Cloud:** No physical ARM64/Jetson/Linux IPC (`C87`), no authorized PLC (`C104`), no cloud staging authorization/budget (`C139`), no 24-hour soak window (`C108`).

## 2. Exact Baseline Ticket Counts (Reconciled from `docs/task_register.json`)
- **C01–C60:** `60 DONE`
- **C01–C100:** `96 DONE`, `3 PARTIAL` (`C82`, `C90`, `C100`), `1 BLOCKED` (`C87`)
- **C101–C150:** `34 DONE`, `16 PARTIAL`
- **C01–C150 (total):** `130 DONE`, `19 PARTIAL`, `1 BLOCKED`, `0 TODO`

## 3. Real Defects Found at W01 (To Fix in W03–W48)
1. **`G10.md` mixed scope header vs counts:** Header says `C01–C100` while table prints `C01–C150` totals (`130/19/1`). Must report `C01–C100` (`96/3/1`) strictly separate from `C01–C150`!
2. **`G10.md`/`G10.json` stale NASA note:** Still lists `"official NASA archive hash cross-check"` unresolved despite `C36`/`C42`/`C102`/`G4` `PASS` (`13/13 EXACT_BYTE_MATCH`).
3. **`G13.json` stale chunk note:** Still references single `592.7 kB` bundle instead of Round 6 split (`index.js 26.16 kB`, `vendor-icons 13.98 kB`, `vendor-recharts 554.73 kB`).
4. **`platform_api.py` backend wiring gap (W05):** `PostgresPlatformRepository` is not yet wired into `create_platform_app()` via an explicit backend factory, and production mode does not fail closed on missing `MACHINASENSE_DATABASE_URL`.
5. **`pg_dump`/`pg_restore` literal placeholder bug (W11):** `pg_dump_command()` / `pg_restore_command()` emit literal `$MACHINASENSE_DATABASE_URL` strings instead of reading env safely via `os.environ` / subprocess args without exposing secrets in shell strings.
6. **`C104` X.509 cert/trust test gap (W16):** Prior `asyncua` loopback test used unencrypted loopback; needs real ephemeral X.509 certificate generation & cert/trust validation test.
7. **`C117` negative finding honest comparison (W29):** `v2` (`0.2999` shifted) fixed its own context penalty vs `v2_no_context` (`0.2982`), but still trails `v1_no_context` (`0.3552`) and `fusion_quality_gated_v1.3` (`0.8021`) — test train-only normalized robust context & higher-capacity matched training.
8. **Untracked prompt file:** `MachinaSense-X_Next_Stage_Master_Prompt.md` preserved untouched in working directory.
