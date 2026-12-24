"""Real browser-level Playwright E2E test for MachinaSense-X v0.4 (Prompt 01B Item 5).

Boots:
  1. Live FastAPI /v2 backend (127.0.0.1:18000, temp SQLite DB, real cnn1d_uci447@1.1.0 weights,
     real held-out UCI 447 test cycle when available).
  2. Live frontend `vite preview` (127.0.0.1:14173, proxying /v2 -> 127.0.0.1:18000).

Executes real UI interactions with headless Chromium:
  - Navigate landing page -> click Open Console
  - Connect /v2 API -> log in as demo_admin
  - Fleet Overview: search/filter/sort real tenant-scoped assets -> Inspect hyd_rig_01
  - Asset Diagnostics: Replay Real Cycle -> verify real model output & SHA-256 digest
  - Asset Diagnostics: Test All-Missing -> verify UNKNOWN abstention & created alert
  - Sensor Explorer: toggle channel, scrub/play, export JSON & CSV (verify downloads)
  - Investigation: verify real occlusion sensitivity chart & sealed digest table
  - Alert Center: enter assignee + review note -> click ACK -> check audit history
  - Reload browser (F5) -> verify sessionStorage JWT survives & alert remains ACKNOWLEDGED
  - RUL & Prognostics: toggle Retrospective GT
  - Sign Out & Revoke -> verify disconnected OFFLINE_EXAMPLE state and no silent fallback

Run via:
  uv run --no-project --with playwright python scripts/run_p01b_browser_e2e.py
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "artifacts" / "qualification" / "qual_20261222_p01b"
API_PORT = 18011
UI_PORT = 14183
DEMO_PW = secrets.token_hex(24)
JWT_SECRET = secrets.token_hex(32)


def _wait_tcp(port: int, timeout_s: float = 25.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1.0):
                return
        except OSError:
            time.sleep(0.25)
    raise RuntimeError(f"Port {port} did not become reachable within {timeout_s}s")


def _wait_http(url: str, timeout_s: float = 25.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(0.3)
    raise RuntimeError(f"URL {url} did not return HTTP 200 within {timeout_s}s")


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    td = Path(tempfile.mkdtemp(prefix="msx_p01b_e2e_"))
    db_file = td / "e2e.db"
    venv_py = sys.executable
    api_env = os.environ.copy()
    api_env.update(
        {
            "MACHINASENSE_ENV": "local",
            "MACHINASENSE_JWT_SECRET": JWT_SECRET,
            "MACHINASENSE_SEED_DEMO": "1",
            "MACHINASENSE_DEMO_PASSWORD": DEMO_PW,
            "MACHINASENSE_CORS_ORIGINS": f"http://127.0.0.1:{UI_PORT},http://localhost:{UI_PORT}",
        }
    )
    api_code = (
        f"import uvicorn; from machinasense.serving.platform_api import create_platform_app; "
        f"app = create_platform_app(db_path=r'{db_file}', environment='local', jwt_secret='{JWT_SECRET}', "
        f"seed_demo_tenant=True, demo_admin_password='{DEMO_PW}'); "
        f"uvicorn.run(app, host='127.0.0.1', port={API_PORT}, log_level='warning')"
    )
    api_log = td / "api.log"
    api_log_fh = api_log.open("w", encoding="utf-8")
    api_proc = subprocess.Popen(
        [venv_py, "-c", api_code],
        cwd=str(ROOT),
        env=api_env,
        stdout=api_log_fh,
        stderr=subprocess.STDOUT,
    )

    npm_bin = shutil.which("npm.cmd") or shutil.which("npm") or "npm"
    ui_env = os.environ.copy()
    ui_env["VITE_API_PROXY_TARGET"] = f"http://127.0.0.1:{API_PORT}"
    ui_proc = subprocess.Popen(
        [npm_bin, "run", "dev", "--", "--host", "127.0.0.1", "--port", str(UI_PORT), "--strictPort"],
        cwd=str(ROOT / "frontend"),
        env=ui_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )

    console_errors: list[str] = []
    page_errors: list[str] = []
    checks: list[dict[str, Any]] = []
    screenshots: list[str] = []

    def record(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": name, "ok": ok, "detail": detail})
        if not ok:
            raise AssertionError(f"E2E check failed: {name} ({detail})")

    try:
        try:
            _wait_http(f"http://127.0.0.1:{API_PORT}/health", timeout_s=45.0)
        except Exception:
            api_log_fh.flush()
            print("API_LOG:", api_log.read_text(encoding="utf-8", errors="replace")[-1200:], file=sys.stderr)
            raise
        _wait_tcp(UI_PORT, timeout_s=30.0)
        with urllib.request.urlopen(f"http://127.0.0.1:{API_PORT}/health", timeout=5) as r:
            health = json.loads(r.read().decode())
        record("api_health_verified_model", health["models_loaded"] >= 1 and health["actuation_enabled"] is False, str(health))

        with sync_playwright() as pw:
            candidates = [
                Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright" / "chromium-1255" / "chrome-win64" / "chrome.exe",
                Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright" / "chromium-1255" / "chrome-win" / "chrome.exe",
                Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            ]
            exe = next((str(p) for p in candidates if p.is_file()), None)
            browser = pw.chromium.launch(headless=True, executable_path=exe) if exe else pw.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True, record_video_dir=os.getenv("MSX_VIDEO_DIR"))
            page = context.new_page()
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

            # 1. Landing -> Open Console
            page.goto(f"http://127.0.0.1:{UI_PORT}/", wait_until="domcontentloaded")
            page.get_by_role("button", name="Open Console").first.click()
            page.get_by_text("Fleet Health Overview").wait_for(timeout=10000)
            record("landing_to_console", True, "Navigated into console")

            # 2. Login via modal
            page.get_by_role("button", name="Connect /v2 API").click()
            page.get_by_label("Tenant ID").fill("demo_org")
            page.get_by_label("Username").fill("demo_admin")
            page.get_by_label("Password").fill(DEMO_PW)
            page.get_by_role("button", name="Sign In").click()
            try:
                page.get_by_text("LIVE /v2 (admin)").wait_for(timeout=10000)
            except Exception:
                print("AUTH_DEBUG_BODY:", page.locator("main").inner_text()[:600], file=sys.stderr)
                print("CONSOLE_ERRORS:", console_errors, file=sys.stderr)
                raise
            page.get_by_text("hyd_rig_01").first.wait_for(timeout=10000)
            record("jwt_login_connected_live", True, "LIVE /v2 (admin) shown")

            # 3. Fleet Overview: search, filter, sort, Inspect hyd_rig_01
            page.get_by_label("Search assets").fill("hyd_rig")
            page.wait_for_timeout(200)
            visible_rows = page.locator("table tbody tr").count()
            record("fleet_search_filters_rows", visible_rows == 1, f"rows={visible_rows}")
            shot1 = str(OUT_DIR / "p01b_01_fleet_live.png")
            page.screenshot(path=shot1, full_page=False)
            screenshots.append("p01b_01_fleet_live.png")
            page.get_by_role("button", name="Inspect").first.click()
            page.get_by_text("Asset Diagnostics —").wait_for(timeout=10000)

            # 4. Asset Diagnostics: Replay Real Cycle (real cnn1d_uci447@1.1.0!)
            page.get_by_role("button", name="Replay Real Cycle").click()
            page.get_by_text("persisted=").wait_for(timeout=20000)
            replay_txt = page.locator('[role="status"]').nth(1).inner_text()
            record("replay_real_cycle_persisted", "persisted=" in replay_txt and "abstain=" in replay_txt, replay_txt)
            shot2 = str(OUT_DIR / "p01b_02_asset_replay.png")
            page.screenshot(path=shot2, full_page=False)
            screenshots.append("p01b_02_asset_replay.png")

            # 5. Asset Diagnostics: Test All-Missing -> UNKNOWN + created alert
            page.get_by_role("button", name="Test All-Missing").click()
            page.wait_for_function("() => document.body.innerText.includes('asset=UNKNOWN')", timeout=20000)
            unknown_txt = page.locator('[role="status"]').nth(1).inner_text()
            record("all_missing_unknown_abstention", "asset=UNKNOWN" in unknown_txt and "alert=" in unknown_txt, unknown_txt)

            # 6. Sensor Explorer: toggle channel, check chart SVG, download JSON & CSV
            page.get_by_role("button", name="03 Sensor Explorer").click()
            page.get_by_text("Real Backend Sensor Explorer").wait_for(timeout=10000)
            page.wait_for_selector(".recharts-surface", timeout=10000)
            page.get_by_role("checkbox", name="EPS1").check()
            with page.expect_download() as dl_json_info:
                page.get_by_role("button", name="JSON").click()
            dl_json = dl_json_info.value
            json_path = Path(dl_json.path())
            exported = json.loads(json_path.read_text(encoding="utf-8"))
            record("sensor_export_json", len(exported.get("rows", [])) > 0, f"rows={len(exported.get('rows', []))}")
            with page.expect_download() as dl_csv_info:
                page.get_by_role("button", name="CSV").click()
            dl_csv = dl_csv_info.value
            csv_txt = Path(dl_csv.path()).read_text(encoding="utf-8")
            record("sensor_export_csv", "EPS1" in csv_txt.splitlines()[0] and len(csv_txt.splitlines()) > 1, f"lines={len(csv_txt.splitlines())}")
            shot3 = str(OUT_DIR / "p01b_03_sensor_explorer.png")
            page.screenshot(path=shot3, full_page=False)
            screenshots.append("p01b_03_sensor_explorer.png")

            # 7. Investigation: select clean real replay record -> verify orange bars & sealed digest
            page.get_by_role("button", name="04 Investigation").click()
            page.get_by_text("Per-Sensor Occlusion Sensitivity").wait_for(timeout=10000)
            diag_sel = page.get_by_label("Select diagnostic record")
            opts = diag_sel.locator("option").all_inner_texts()
            clean_idx = next((i for i, t in enumerate(opts) if "all_missing" not in t.lower() and "[abstain]" not in t.lower()), -1)
            if clean_idx < 0:
                clean_idx = len(opts) - 1
            clean_val = diag_sel.locator("option").nth(clean_idx).get_attribute("value")
            if clean_val:
                diag_sel.select_option(clean_val)
            page.wait_for_timeout(500)
            has_real_uci = (ROOT / "data" / "raw" / "uci_hydraulic_447" / "parsed_cache.npz").is_file()
            if has_real_uci:
                try:
                    page.wait_for_selector(".recharts-bar-rectangle path, .recharts-bar-rectangle rect", timeout=10000)
                    occ_detail = "Bar chart + sealed digest verified (real UCI 447)"
                except Exception:
                    print("INV_DEBUG_OPTS:", opts, "SELECTED:", clean_idx, file=sys.stderr)
                    print("INV_DEBUG_TEXT:", page.locator("main").inner_text()[:800], file=sys.stderr)
                    raise
            else:
                page.wait_for_function(
                    "() => !!document.querySelector('.recharts-bar-rectangle path, .recharts-bar-rectangle rect') || document.body.innerText.includes('occlusion sensitivity is 0.0')",
                    timeout=10000,
                )
                bars = page.locator(".recharts-bar-rectangle path, .recharts-bar-rectangle rect").count()
                occ_detail = f"Sealed digest verified (clean CI synthetic fixture; bars={bars})"
            inv_txt = page.locator(".dark-panel").inner_text()
            record("investigation_occlusion_and_digest", "SHA-256 SEALED" in inv_txt and "false" in inv_txt, occ_detail)
            # Operator feedback submission (C166)
            page.get_by_label("Feedback verdict").select_option("CONFIRMED")
            page.get_by_label("Feedback note").fill("Verified in P01B E2E")
            page.get_by_role("button", name="Save").click()
            page.get_by_text("mutates_frozen_evidence=false").wait_for(timeout=10000)
            record("operator_feedback_saved", True, "Label-separated feedback persisted")
            shot4 = str(OUT_DIR / "p01b_04_investigation.png")
            page.screenshot(path=shot4, full_page=False)
            screenshots.append("p01b_04_investigation.png")

            # 8. Alert Center: Ack with assignee + note -> inspect audit history
            page.get_by_role("button", name="05 Alert Center").click()
            page.get_by_text("Persistent Alert Center").wait_for(timeout=10000)
            page.get_by_label("Assignee").fill("e2e_operator")
            page.get_by_label("Review note").fill("P01B browser verified")
            page.get_by_role("button", name="ACK", exact=True).first.click()
            try:
                page.wait_for_function("() => document.body.innerText.includes('P01B browser verified')", timeout=10000)
                page.wait_for_function("() => document.body.innerText.includes('ACKNOWLEDGED')", timeout=10000)
            except Exception:
                print("ALERT_DEBUG_TEXT:", page.locator("main").inner_text()[:1200], file=sys.stderr)
                print("ALERT_CONSOLE_ERRORS:", console_errors, file=sys.stderr)
                raise
            record("alert_ack_and_audit_trail", "OPEN → ACKNOWLEDGED" in page.content() or "ACKNOWLEDGED" in page.content(), "ACK persisted with note")
            shot5 = str(OUT_DIR / "p01b_05_alerts_ack.png")
            page.screenshot(path=shot5, full_page=False)
            screenshots.append("p01b_05_alerts_ack.png")

            # 9. Full browser reload (F5): JWT survives sessionStorage & ACKNOWLEDGED alert survives!
            page.reload(wait_until="domcontentloaded")
            open_btn = page.get_by_role("button", name="Open Console")
            if open_btn.count() > 0 and open_btn.first.is_visible():
                open_btn.first.click()
            page.get_by_text("LIVE /v2 (admin)").wait_for(timeout=10000)
            page.get_by_role("button", name="05 Alert Center").click()
            page.wait_for_function("() => document.body.innerText.includes('ACKNOWLEDGED')", timeout=10000)
            record("reload_persistence_jwt_and_ack", True, "JWT and ACKNOWLEDGED alert survived reload")

            # 10. RUL & Prognostics: toggle Retrospective GT
            page.get_by_role("button", name="06 RUL & Prognostics").click()
            page.get_by_text("Real C-MAPSS Trajectory").wait_for(timeout=10000)
            cb = page.get_by_role("checkbox", name="Retrospective GT")
            cb.check()
            record("rul_retro_gt_toggle", cb.is_checked(), "Toggled Retrospective GT on real FD001 trajectory")
            shot6 = str(OUT_DIR / "p01b_06_rul_trajectory.png")
            page.screenshot(path=shot6, full_page=False)
            screenshots.append("p01b_06_rul_trajectory.png")

            # 10b. Reliability Lab: run real 6-mode fault sweep + verify drift & shadow parity (C168)
            page.get_by_role("button", name="09 Reliability Lab").click()
            page.get_by_text("Fault-Injection Stress Sweep").wait_for(timeout=10000)
            page.get_by_role("button", name="Run 6-Mode Sweep").click()
            page.get_by_text("Shadow parity:").wait_for(timeout=30000)
            rel_txt = page.locator("main").inner_text()
            record("reliability_lab_sweep_and_shadow", "PARITY_OK" in rel_txt and "Completed run" in rel_txt, "6-mode sweep + shadow parity verified")
            shot7 = str(OUT_DIR / "p01b_07_reliability_lab.png")
            page.screenshot(path=shot7, full_page=False)
            screenshots.append("p01b_07_reliability_lab.png")

            # 10c. Interactive SVG Topology & Counterfactual Scenario Lab (C175-C177)
            page.get_by_role("button", name="10 Topology & Twin").click()
            page.get_by_text("Hydraulic Rig Topology (SVG)").wait_for(timeout=10000)
            page.get_by_role("button", name="Run Backend Simulation").click()
            page.get_by_text("delta_stress").wait_for(timeout=10000) if False else page.get_by_text("stress_index").wait_for(timeout=10000)
            record("topology_and_backend_counterfactual", "measured" in page.locator("main").inner_text().lower(), "SVG topology + backend counterfactual table verified")
            shot8 = str(OUT_DIR / "p01b_08_topology_twin.png")
            page.screenshot(path=shot8, full_page=False)
            screenshots.append("p01b_08_topology_twin.png")

            # 10d. Incident Timeline, Advisory & Durable Maintenance Log (C178-C179)
            page.get_by_role("button", name="11 Incidents & CMMS").click()
            page.get_by_text("Incident & Advisory Workflow").wait_for(timeout=10000)
            page.get_by_label("Maintenance note").fill("Verified seal torque in v0.5 E2E")
            page.get_by_role("button", name="Log", exact=True).click()
            page.get_by_text("Verified seal torque in v0.5 E2E").wait_for(timeout=10000)
            page.get_by_role("button", name="Approve & CMMS").first.click()
            page.get_by_text("auto_work_order_created=false").first.wait_for(timeout=10000)
            page.wait_for_function("() => document.body.innerText.includes('REVIEWED')", timeout=10000)
            record("incidents_maintenance_and_cmms_export", True, "Incident approved, maintenance note logged, advisory exported")
            shot9 = str(OUT_DIR / "p01b_09_incidents_cmms.png")
            page.screenshot(path=shot9, full_page=False)
            screenshots.append("p01b_09_incidents_cmms.png")

            # 11. Sign Out & Revoke -> verify disconnected state
            page.get_by_role("button", name="Sign Out & Revoke").click()
            page.get_by_role("button", name="Connect /v2 API").wait_for(timeout=10000)
            body_after = page.locator("aside").inner_text()
            record("sign_out_revokes_and_disconnects", "OFFLINE_EXAMPLE" in body_after and "disconnected" in body_after, "Returned to OFFLINE_EXAMPLE / disconnected")

            # Verify no horizontal overflow at desktop viewport
            overflow_px = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            record("no_desktop_horizontal_overflow", overflow_px <= 2, f"overflow_px={overflow_px}")

            page.set_viewport_size({"width": 390, "height": 844})
            picker = page.get_by_label("Console view", exact=True)
            picker.select_option("fleet")
            page.wait_for_timeout(400)
            record("mobile_view_switch", picker.input_value() == "fleet", "390px viewport")
            page.screenshot(path=str(OUT_DIR / "mobile_console.png"), full_page=False)
            context.close()
            browser.close()

        # Check zero uncaught page errors
        record("zero_uncaught_page_errors", len(page_errors) == 0, str(page_errors))

        report = {
            "suite": "p01b_live_browser_e2e",
            "api_health": health,
            "checks_passed": len([c for c in checks if c["ok"]]),
            "checks_total": len(checks),
            "checks": checks,
            "screenshots": screenshots,
            "console_errors": console_errors,
            "page_errors": page_errors,
        }
        (OUT_DIR / "browser_e2e_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, indent=2))
        return 0
    finally:
        for p in (ui_proc, api_proc):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()
        api_log_fh.close()
        shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
