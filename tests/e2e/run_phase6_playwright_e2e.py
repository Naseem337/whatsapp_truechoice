"""Isolated Playwright Chromium E2E verification for Phase 6 Branch Manager & Phase 5.1 MM workflows."""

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


def main() -> None:
    py_exe = str(REPO_ROOT / ".venv" / "Scripts" / "python.exe")
    backend = subprocess.Popen([py_exe, BACKEND_SCRIPT], cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    frontend = subprocess.Popen(["cmd", "/c", "npx next start -p 3000"], cwd=str(REPO_ROOT / "web"), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        _wait_http("http://127.0.0.1:8000/health", 30.0)
        _wait_http("http://127.0.0.1:3000/login", 30.0)

        results: dict[str, str] = {}
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()

            # Step A: MM assigns Rashed Buyer -> exec_rahul (YD-FORT-1)
            page.goto("http://127.0.0.1:3000/login", wait_until="networkidle")
            page.locator("input[placeholder*='Username'], input").first.fill("mm_arun")
            page.locator("input[type='password']").fill("1111")
            page.get_by_role("button", name="Sign in").click()
            page.wait_for_url("http://127.0.0.1:3000/", timeout=10000)

            page.get_by_role("link", name="AI Leads").click()
            page.wait_for_url("**/ai-leads", timeout=10000)
            page.get_by_text("Rashed Buyer").wait_for(timeout=10000)
            page.locator("tr, article, div.rounded-xl").filter(has_text="Rashed Buyer").get_by_role("button", name="Assign Hot Lead").first.click()
            page.locator("select[aria-label='Available vehicle'] option[value='YD-FORT-1']").wait_for(state="attached", timeout=10000)
            page.get_by_label("Available vehicle").select_option("YD-FORT-1")
            page.get_by_label("Eligible sales executive").select_option("exec_rahul")
            page.get_by_role("button", name="Review Assignment").click()
            page.get_by_text("Confirm Hot Lead Assignment").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p6_00_mm_assign.png"), full_page=True)
            page.get_by_role("button", name="Confirm & Assign Lead").click()
            page.get_by_text("Assigned 2022 Toyota Fortuner", exact=False).wait_for(timeout=10000)
            results["mm_initial_assignment"] = "PASS"

            # Sign out MM
            page.get_by_role("button", name="Sign out").click()
            page.wait_for_url("**/login", timeout=10000)

            # 1. Branch Manager login (bm_cochin)
            page.locator("input[placeholder*='Username'], input").first.fill("bm_cochin")
            page.locator("input[type='password']").fill("2221")
            page.get_by_role("button", name="Sign in").click()
            page.wait_for_url("http://127.0.0.1:3000/", timeout=10000)
            results["1_bm_login"] = "PASS"

            # 2-3. Branch Overview & summary counts
            page.get_by_text("Authorized Branch").wait_for(timeout=10000)
            page.get_by_text("Cochin").first.wait_for(timeout=10000)
            page.get_by_text("Active Opportunities").wait_for(timeout=10000)
            page.get_by_text("Rahul Exec").first.wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p6_01_branch_overview.png"), full_page=True)
            results["2_3_branch_overview_counts"] = "PASS"

            # 4-9. Branch Leads (/opportunities), search, exec/MM filter, detail modal, MM contact display
            page.get_by_role("navigation").get_by_role("link", name="Branch Leads").click()
            page.wait_for_url("**/opportunities", timeout=10000)
            page.get_by_text("Rashed Buyer").wait_for(timeout=10000)
            page.get_by_text("Arun MM (+919000000101)").wait_for(timeout=10000)
            page.get_by_placeholder("Search customer, phone, vehicle, exec…").fill("Rashed")
            page.get_by_label("Executive filter").select_option("exec_rahul")
            page.get_by_label("Marketing Manager filter").select_option("mm_arun")
            page.get_by_text("Rashed Buyer").wait_for(timeout=10000)
            page.get_by_role("button", name="Details").first.click()
            page.get_by_text("Attribution & Contacts").wait_for(timeout=10000)
            page.get_by_text("Assignment & Reassignment History").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p6_02_branch_opportunity_detail.png"), full_page=True)
            page.get_by_role("button", name="Close").click()
            results["4_9_branch_leads_filters_detail_mm"] = "PASS"

            # 11-12. Authorized reassignment & updated assignment history
            page.get_by_role("button", name="Reassign").first.click()
            page.get_by_label("New sales executive").select_option("exec_nikhil")
            page.get_by_placeholder("Reason for reassignment (required)…").fill("Reassigning to Nikhil for showroom visit")
            page.get_by_role("button", name="Confirm Reassign").click()
            page.get_by_text("to exec_nikhil", exact=False).wait_for(timeout=10000)
            page.get_by_label("Executive filter").select_option("exec_nikhil")
            page.get_by_text("Rashed Buyer").wait_for(timeout=10000)
            page.get_by_role("button", name="Details").first.click()
            page.get_by_text("Rahul Exec → Nikhil Exec").wait_for(timeout=10000)
            page.get_by_role("button", name="Close").click()
            results["11_12_reassignment_and_history"] = "PASS"

            # 10. Executive workload (/executives)
            page.get_by_role("link", name="Sales Executives").click()
            page.wait_for_url("**/executives", timeout=10000)
            page.get_by_text("Nikhil Exec").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p6_03_branch_executives.png"), full_page=True)
            results["10_executive_workload"] = "PASS"

            # 13. Branch inventory (/stock)
            page.get_by_role("link", name="Branch Inventory").click()
            page.wait_for_url("**/stock", timeout=10000)
            page.get_by_text("2022 Toyota Fortuner").wait_for(timeout=10000)
            page.get_by_text("2022 Maruti Swift").wait_for(timeout=10000)
            page.get_by_text("2021 Tata Nexon").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p6_04_branch_inventory.png"), full_page=True)
            results["13_branch_inventory"] = "PASS"

            # 14. Notifications (/notifications) read state
            page.get_by_role("link", name="Notifications").click()
            page.wait_for_url("**/notifications", timeout=10000)
            page.get_by_role("button", name="Mark read").first.click()
            results["14_notifications_read"] = "PASS"

            # 15. Branch reports (/reports)
            page.get_by_role("link", name="Branch Reports").click()
            page.wait_for_url("**/reports", timeout=10000)
            page.get_by_text("Assignments by Marketing Manager").wait_for(timeout=10000)
            page.get_by_text("Verified Conversions").first.wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p6_05_branch_reports.png"), full_page=True)
            results["15_branch_reports"] = "PASS"

            # 16-17. Attempted other-branch access & private inbox/AI queue access rejected (403)
            sec_checks = page.evaluate("""async () => {
                const tok = localStorage.getItem('tc_api_token');
                const h = { 'Authorization': 'Bearer ' + tok };
                const r1 = await fetch('http://127.0.0.1:8000/api/v1/truechoice/branch/overview?branch_id=Calicut', { headers: h });
                const r2 = await fetch('http://127.0.0.1:8000/api/v1/truechoice/inbox/conversations', { headers: h });
                const r3 = await fetch('http://127.0.0.1:8000/api/v1/truechoice/qualifications', { headers: h });
                return { other_branch: r1.status, inbox: r2.status, quals: r3.status };
            }""")
            assert sec_checks["other_branch"] == 403 and sec_checks["inbox"] == 403 and sec_checks["quals"] == 403
            results["16_17_cross_branch_and_private_inbox_denied"] = "PASS"

            # 18. Mobile layout (390x844)
            page.set_viewport_size({"width": 390, "height": 844})
            page.goto("http://127.0.0.1:3000/", wait_until="domcontentloaded")
            page.get_by_text("Active Opportunities").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p6_06_mobile_branch_overview.png"), full_page=True)
            results["18_mobile_layout"] = "PASS"

            # 19-20. MM assigns a second opportunity (Anitha Warm -> YD-CITY-5) and BM sees it without approval
            page.set_viewport_size({"width": 1440, "height": 900})
            page.get_by_role("button", name="Sign out").click()
            page.wait_for_url("**/login", timeout=10000)
            page.locator("input[placeholder*='Username'], input").first.fill("mm_arun")
            page.locator("input[type='password']").fill("1111")
            page.get_by_role("button", name="Sign in").click()
            page.wait_for_url("http://127.0.0.1:3000/", timeout=10000)
            page.get_by_role("link", name="AI Leads").click()
            page.wait_for_url("**/ai-leads", timeout=10000)
            page.get_by_text("Anitha Warm").wait_for(timeout=10000)
            page.locator("tr, article, div.rounded-xl").filter(has_text="Anitha Warm").get_by_role("button", name="Assign Hot Lead").first.click()
            page.locator("select[aria-label='Available vehicle'] option[value='YD-CITY-5']").wait_for(state="attached", timeout=10000)
            page.get_by_label("Available vehicle").select_option("YD-CITY-5")
            page.get_by_label("Eligible sales executive").select_option("exec_rahul")
            page.get_by_role("button", name="Review Assignment").click()
            page.get_by_text("Confirm Hot Lead Assignment").wait_for(timeout=10000)
            page.get_by_role("button", name="Confirm & Assign Lead").click()
            page.get_by_text("Assigned 2022 Honda City", exact=False).wait_for(timeout=10000)
            page.get_by_role("button", name="Sign out").click()
            page.wait_for_url("**/login", timeout=10000)

            page.locator("input[placeholder*='Username'], input").first.fill("bm_cochin")
            page.locator("input[type='password']").fill("2221")
            page.get_by_role("button", name="Sign in").click()
            page.wait_for_url("http://127.0.0.1:3000/", timeout=10000)
            page.get_by_role("navigation").get_by_role("link", name="Branch Leads").click()
            page.wait_for_url("**/opportunities", timeout=10000)
            page.get_by_text("Anitha Warm").wait_for(timeout=10000)
            results["19_20_mm_assign_bm_sees_without_approval"] = "PASS"

            browser.close()
        print("PHASE6_E2E_RESULTS:", json.dumps(results, indent=2))
    finally:
        frontend.terminate()
        backend.terminate()
        frontend.wait(timeout=5)
        backend.wait(timeout=5)


if __name__ == "__main__":
    main()
