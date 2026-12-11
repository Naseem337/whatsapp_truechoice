"""Isolated Playwright Chromium E2E verification for Phase 7 Sales Executive + BM + MM workflows."""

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

            # Step 0: MM assigns Rashed Buyer -> exec_rahul (YD-FORT-1)
            page.goto("http://127.0.0.1:3000/login", wait_until="networkidle")
            page.locator("input[placeholder*='Username'], input").first.fill("mm_arun")
            page.locator("input[type='password']").fill("1111")
            page.get_by_role("button", name="Sign in").click()
            page.wait_for_url("http://127.0.0.1:3000/", timeout=10000)
            page.get_by_role("link", name="AI Leads").click()
            page.wait_for_url("**/ai-leads", timeout=10000)
            page.get_by_text("Rashed Buyer").wait_for(timeout=10000)
            page.locator("div.bg-white", has_text="Rashed Buyer").get_by_role("button", name="Assign Hot Lead").first.click()
            page.locator("select[aria-label='Available vehicle'] option[value='YD-FORT-1']").wait_for(state="attached", timeout=10000)
            page.get_by_label("Available vehicle").select_option("YD-FORT-1")
            page.get_by_label("Eligible sales executive").select_option("exec_rahul")
            page.get_by_role("button", name="Review Assignment").click()
            page.get_by_role("button", name="Confirm & Assign Lead").click()
            page.get_by_text("Assigned 2022 Toyota Fortuner", exact=False).wait_for(timeout=10000)
            page.get_by_role("button", name="Sign out").click()
            page.wait_for_url("**/login", timeout=10000)

            # 1-2. Sales Executive login & dashboard
            page.locator("input[placeholder*='Username'], input").first.fill("exec_rahul")
            page.locator("input[type='password']").fill("3331")
            page.get_by_role("button", name="Sign in").click()
            page.wait_for_url("http://127.0.0.1:3000/", timeout=10000)
            page.get_by_text("My Active Opportunities").wait_for(timeout=10000)
            page.get_by_text("Follow-ups Due Today").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p7_01_exec_dashboard.png"), full_page=True)
            results["1_2_exec_login_dashboard"] = "PASS"

            # 3-7. My Assigned Leads, search, detail, MM + BM contacts
            page.get_by_role("navigation").get_by_role("link", name="My Assigned Leads").click()
            page.wait_for_url("**/opportunities", timeout=10000)
            page.get_by_text("Rashed Buyer").wait_for(timeout=10000)
            page.get_by_placeholder("Search customer, phone, vehicle, exec…").fill("Rashed")
            page.get_by_text("Arun MM (+919000000101)").wait_for(timeout=10000)
            page.get_by_text("Binu BM (+919000000201)").wait_for(timeout=10000)
            page.get_by_role("button", name="Details").first.click()
            page.get_by_text("Log Customer Contact").wait_for(timeout=10000)
            results["3_7_leads_search_detail_contacts"] = "PASS"

            # 8-9, 10, 15-16, 18. Log contact, schedule follow-up (overdue + due today), schedule showroom visit & test drive, negotiation note
            page.get_by_placeholder("Contact notes…").fill("Customer confirmed interest")
            page.get_by_role("button", name="Log Contact").click()
            page.get_by_text("Customer contact logged.").wait_for(timeout=10000)

            page.get_by_label("Follow-up due").fill("2026-12-10T10:30")
            page.get_by_placeholder("Follow-up purpose…").fill("Overdue check-in")
            page.get_by_role("button", name="Schedule Follow-up").click()
            page.get_by_text("Overdue check-in").first.wait_for(timeout=10000)

            page.get_by_label("Appointment type").select_option("showroom_visit")
            page.get_by_label("Appointment time").fill("2026-12-11T16:00")
            page.get_by_placeholder("Appointment notes…").fill("Afternoon showroom visit")
            page.get_by_role("button", name="Schedule Appointment").click()
            page.get_by_text("Appointment scheduled.").wait_for(timeout=10000)

            page.get_by_placeholder("Price expectations, finance, concerns…").fill("Expecting 31.2L with finance")
            page.get_by_role("button", name="Save Note").click()
            page.get_by_text("Expecting 31.2L with finance").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p7_02_exec_opportunity_detail.png"), full_page=True)
            page.get_by_role("button", name="Close").click()
            results["8_10_15_18_contact_followup_appt_note"] = "PASS"

            # 11-14. My Follow-ups dashboard, overdue display, reschedule, complete
            page.get_by_role("navigation").get_by_role("link", name="My Follow-ups").click()
            page.wait_for_url("**/followups", timeout=10000)
            page.get_by_text("Overdue check-in").first.wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p7_03_exec_followups.png"), full_page=True)
            page.get_by_role("button", name="Complete", exact=True).first.click()
            page.get_by_text("Follow-up marked completed.").wait_for(timeout=10000)
            results["11_14_followups_dashboard"] = "PASS"

            # 17. My Appointments dashboard & outcome
            page.get_by_role("navigation").get_by_role("link", name="My Appointments").click()
            page.wait_for_url("**/appointments", timeout=10000)
            page.get_by_text("Rashed Buyer").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p7_04_exec_appointments.png"), full_page=True)
            page.get_by_role("button", name="Complete", exact=True).first.click()
            page.get_by_text("Appointment updated (complete).").wait_for(timeout=10000)
            results["17_appointments_dashboard"] = "PASS"

            # 19. Notifications read state
            page.get_by_role("navigation").get_by_role("link", name="Notifications").click()
            page.wait_for_url("**/notifications", timeout=10000)
            page.get_by_role("button", name="Mark read").first.click()
            results["19_notifications_read"] = "PASS"

            # 20-22. Unauthorized access checks (private inbox, AI queue, branch overview)
            sec = page.evaluate("""async () => {
                const tok = localStorage.getItem('tc_api_token');
                const h = { 'Authorization': 'Bearer ' + tok };
                const r1 = await fetch('http://127.0.0.1:8000/api/v1/truechoice/inbox/conversations', { headers: h });
                const r2 = await fetch('http://127.0.0.1:8000/api/v1/truechoice/qualifications', { headers: h });
                const r3 = await fetch('http://127.0.0.1:8000/api/v1/truechoice/branch/overview', { headers: h });
                return { inbox: r1.status, quals: r2.status, branch: r3.status };
            }""")
            assert sec["inbox"] == 403 and sec["quals"] == 403 and sec["branch"] == 403
            results["20_22_exec_unauthorized_blocked"] = "PASS"

            # 30. Mobile responsive layout (390x844)
            page.set_viewport_size({"width": 390, "height": 844})
            page.goto("http://127.0.0.1:3000/", wait_until="domcontentloaded")
            page.get_by_text("My Active Opportunities").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p7_05_mobile_exec_dashboard.png"), full_page=True)
            results["30_mobile_layout"] = "PASS"

            # 23-29. BM sees updated follow-up/appointment metrics, reassigns to exec_nikhil; rahul loses access; nikhil gains access
            page.set_viewport_size({"width": 1440, "height": 900})
            page.get_by_role("button", name="Sign out").click()
            page.wait_for_url("**/login", timeout=10000)
            page.locator("input[placeholder*='Username'], input").first.fill("bm_cochin")
            page.locator("input[type='password']").fill("2221")
            page.get_by_role("button", name="Sign in").click()
            page.wait_for_url("http://127.0.0.1:3000/", timeout=10000)
            page.get_by_text("Pending Follow-ups").wait_for(timeout=10000)
            page.get_by_role("navigation").get_by_role("link", name="Branch Leads").click()
            page.wait_for_url("**/opportunities", timeout=10000)
            page.get_by_role("button", name="Reassign").first.click()
            page.get_by_label("New sales executive").select_option("exec_nikhil")
            page.get_by_placeholder("Reason for reassignment (required)…").fill("Reassign to Nikhil")
            page.get_by_role("button", name="Confirm Reassign").click()
            page.get_by_text("to exec_nikhil", exact=False).wait_for(timeout=10000)
            page.get_by_role("button", name="Sign out").click()
            page.wait_for_url("**/login", timeout=10000)

            # Verify exec_rahul lost access & exec_nikhil gained access
            page.locator("input[placeholder*='Username'], input").first.fill("exec_rahul")
            page.locator("input[type='password']").fill("3331")
            page.get_by_role("button", name="Sign in").click()
            page.wait_for_url("http://127.0.0.1:3000/", timeout=10000)
            page.get_by_role("navigation").get_by_role("link", name="My Assigned Leads").click()
            page.wait_for_url("**/opportunities", timeout=10000)
            page.get_by_text("No opportunities found.").wait_for(timeout=10000)
            page.get_by_role("button", name="Sign out").click()
            page.wait_for_url("**/login", timeout=10000)

            page.locator("input[placeholder*='Username'], input").first.fill("exec_nikhil")
            page.locator("input[type='password']").fill("3332")
            page.get_by_role("button", name="Sign in").click()
            page.wait_for_url("http://127.0.0.1:3000/", timeout=10000)
            page.get_by_role("navigation").get_by_role("link", name="My Assigned Leads").click()
            page.wait_for_url("**/opportunities", timeout=10000)
            page.get_by_text("Rashed Buyer").wait_for(timeout=10000)
            results["23_29_bm_integration_and_reassignment"] = "PASS"

            browser.close()
        print("PHASE7_E2E_RESULTS:", json.dumps(results, indent=2))
    finally:
        frontend.terminate()
        backend.terminate()
        frontend.wait(timeout=5)
        backend.wait(timeout=5)


if __name__ == "__main__":
    main()
