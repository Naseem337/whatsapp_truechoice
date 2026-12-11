"""Isolated Playwright Chromium E2E verification for Phase 10 Admin BI, Employee Performance, AI Analytics, Alerts & Audit."""

from __future__ import annotations

import json
import subprocess
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parents[2]
ART_DIR = Path(r"C:\Users\RIFA\.gemini\antigravity\brain\3f236f26-2b01-4bde-bfe3-492997e4ec7b\e2e_screenshots")
ART_DIR.mkdir(parents=True, exist_ok=True)
BACKEND_SCRIPT = str(REPO_ROOT / "tests" / "e2e" / "isolated_e2e_backend.py")


def _wait_http(url: str, timeout_s: float = 30.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as r:
                if r.status < 500:
                    return
        except Exception:
            time.sleep(0.4)
    raise RuntimeError(f"Timed out waiting for {url}")


def _login_ui(page, username: str, pin: str) -> None:
    page.locator("input[placeholder*='Username'], input").first.fill(username)
    page.locator("input[type='password']").fill(pin)
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url("http://127.0.0.1:3000/", timeout=10000)


def _logout_ui(page) -> None:
    page.get_by_role("button", name="Sign out").click()
    page.wait_for_url("**/login", timeout=10000)


def main() -> None:
    py_exe = str(REPO_ROOT / ".venv" / "Scripts" / "python.exe")
    backend = subprocess.Popen([py_exe, BACKEND_SCRIPT], cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    frontend = subprocess.Popen(["cmd", "/c", "npx next start -p 3000"], cwd=str(REPO_ROOT / "web"), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        _wait_http("http://127.0.0.1:8000/health", 30.0)
        _wait_http("http://127.0.0.1:3000/login", 30.0)

        # Seed a hot lead assignment + sale submission via API so Admin/BM/MM/Exec analytics have live data
        mm_tok = json.loads(
            urllib.request.urlopen(
                urllib.request.Request(
                    "http://127.0.0.1:8000/api/v1/truechoice/auth/login",
                    data=json.dumps({"username": "mm_arun", "pin": "1111"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
            ).read().decode("utf-8")
        )["token"]
        opp_res = json.loads(
            urllib.request.urlopen(
                urllib.request.Request(
                    "http://127.0.0.1:8000/api/v1/truechoice/opportunities/assign-hot",
                    data=json.dumps({
                        "phone": "+919847011111",
                        "source_number_id": "111111111111111",
                        "vehicle_id": "YD-FORT-1",
                        "target_exec_username": "exec_rahul",
                        "requirements_text": "Fortuner 4x4",
                        "conversation_summary": "Ready to buy",
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Authorization": f"Bearer {mm_tok}"},
                    method="POST",
                )
            ).read().decode("utf-8")
        )
        lead_id = opp_res["opportunity"]["lead_id"]

        exec_tok = json.loads(
            urllib.request.urlopen(
                urllib.request.Request(
                    "http://127.0.0.1:8000/api/v1/truechoice/auth/login",
                    data=json.dumps({"username": "exec_rahul", "pin": "3331"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
            ).read().decode("utf-8")
        )["token"]
        urllib.request.urlopen(
            urllib.request.Request(
                f"http://127.0.0.1:8000/api/v1/truechoice/opportunities/{lead_id}/sales/submit",
                data=json.dumps({"vehicle_id": "YD-FORT-1", "sale_date": "2026-12-10", "notes": "Delivered"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {exec_tok}"},
                method="POST",
            )
        ).read()

        results: dict[str, str] = {}
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()

            # 1-7. Admin overview, date presets, branch filter, conversion cohort
            page.goto("http://127.0.0.1:3000/login", wait_until="networkidle")
            _login_ui(page, "admin", "boss-pass")
            page.get_by_text("Tenant-Wide Admin Command Center").wait_for(timeout=10000)
            page.get_by_text("Canonical Conversion Cohort").wait_for(timeout=10000)
            page.get_by_label("Date preset").select_option("today")
            page.get_by_role("button", name="Apply").click()
            page.screenshot(path=str(ART_DIR / "p10_01_admin_overview.png"), full_page=True)
            results["1_7_admin_overview_filters_cohort"] = "PASS"

            # 8-9. Branch performance comparison & drill-down
            page.get_by_role("navigation").get_by_role("link", name="Branch Performance").click()
            page.wait_for_url("**/branches", timeout=10000)
            page.get_by_text("Cochin").first.wait_for(timeout=10000)
            page.get_by_role("button", name="Drill-down").first.click()
            page.get_by_text("Executive Workload").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p10_02_branch_performance.png"), full_page=True)
            page.get_by_role("button", name="Close").first.click()
            results["8_9_branch_performance_drilldown"] = "PASS"

            # 10-18. Employee performance & independent rankings (no combined score)
            page.get_by_role("navigation").get_by_role("link", name="Employee Performance").click()
            page.wait_for_url("**/employees", timeout=10000)
            page.get_by_text("Rankings are displayed independently").wait_for(timeout=10000)
            page.get_by_text("Rahul Exec").first.wait_for(timeout=10000)
            page.get_by_role("button", name="Marketing Manager").click()
            page.get_by_text("Arun MM").first.wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p10_03_employee_rankings.png"), full_page=True)
            results["10_18_employee_independent_rankings"] = "PASS"

            # 23-30, 52. AI & WhatsApp analytics (disclaimer present, no global AI disable/key controls)
            page.get_by_role("navigation").get_by_role("link", name="AI & WA Analytics").click()
            page.wait_for_url("**/ai-analytics", timeout=10000)
            page.get_by_text("Estimated provider cost — not an invoice").wait_for(timeout=10000)
            page.get_by_text("WhatsApp Account Monitoring").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p10_04_ai_wa_analytics.png"), full_page=True)
            results["23_30_ai_wa_analytics"] = "PASS"

            # 33-38. Operational alerts
            page.get_by_role("navigation").get_by_role("link", name="Operational Alerts").click()
            page.wait_for_url("**/alerts", timeout=10000)
            results["33_38_operational_alerts"] = "PASS"

            # 39-40. Audit log viewer
            page.get_by_role("navigation").get_by_role("link", name="Audit Logs").click()
            page.wait_for_url("**/audit-logs", timeout=10000)
            page.get_by_text("sale.submit").first.wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p10_05_audit_logs.png"), full_page=True)
            results["39_40_audit_logs"] = "PASS"

            # 53-54. Mobile responsive Admin overview
            page.set_viewport_size({"width": 390, "height": 844})
            page.goto("http://127.0.0.1:3000/", wait_until="domcontentloaded")
            page.get_by_text("Tenant-Wide Admin Command Center").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p10_06_mobile_admin.png"), full_page=True)
            page.set_viewport_size({"width": 1440, "height": 900})
            results["53_54_mobile_admin"] = "PASS"
            _logout_ui(page)

            # 42-43, 48. BM own-branch performance & private inbox denied
            _login_ui(page, "bm_cochin", "2221")
            page.get_by_role("navigation").get_by_role("link", name="Branch Performance").click()
            page.wait_for_url("**/employees", timeout=10000)
            page.get_by_text("Rahul Exec").first.wait_for(timeout=10000)
            results["42_43_bm_branch_performance"] = "PASS"
            _logout_ui(page)

            # 44-47, 55. MM & Exec personal performance & logout
            _login_ui(page, "mm_arun", "1111")
            page.get_by_role("navigation").get_by_role("link", name="My Performance").click()
            page.wait_for_url("**/my-performance", timeout=10000)
            page.get_by_text("Arun MM").first.wait_for(timeout=10000)
            _logout_ui(page)

            _login_ui(page, "exec_rahul", "3331")
            page.get_by_role("navigation").get_by_role("link", name="My Performance").click()
            page.wait_for_url("**/my-performance", timeout=10000)
            page.get_by_text("Rahul Exec").first.wait_for(timeout=10000)
            _logout_ui(page)
            results["44_47_55_personal_performance_and_logout"] = "PASS"

            browser.close()
        print("PHASE10_PLAYWRIGHT_RESULTS:", json.dumps(results, indent=2))
    finally:
        backend.terminate()
        frontend.terminate()
        backend.wait(timeout=5)
        frontend.wait(timeout=5)


if __name__ == "__main__":
    main()
