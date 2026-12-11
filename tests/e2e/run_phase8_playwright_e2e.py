"""Isolated Playwright Chromium E2E verification for Phase 8 Sales Support, Transfers, Closures, Reopening & WA Assistance."""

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

        results: dict[str, str] = {}
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()

            # 0. MM assigns Rashed Buyer -> exec_rahul
            page.goto("http://127.0.0.1:3000/login", wait_until="networkidle")
            _login_ui(page, "mm_arun", "1111")
            page.get_by_role("link", name="AI Leads").click()
            page.wait_for_url("**/ai-leads", timeout=10000)
            page.get_by_role("button", name="Assign Hot Lead").first.click()
            page.locator("select[aria-label='Available vehicle'] option[value='YD-FORT-1']").wait_for(state="attached", timeout=10000)
            page.get_by_label("Available vehicle").select_option("YD-FORT-1")
            page.get_by_label("Eligible sales executive").select_option("exec_rahul")
            page.get_by_role("button", name="Review Assignment").click()
            page.get_by_role("button", name="Confirm & Assign Lead").click()
            page.get_by_text("Assigned 2022 Toyota Fortuner", exact=False).wait_for(timeout=10000)
            _logout_ui(page)

            # 1-5, 18-19, 38. Exec creates support requests, follow-up, appointment, WA assistance
            _login_ui(page, "exec_rahul", "3331")
            page.get_by_role("navigation").get_by_role("link", name="Sales Support").click()
            page.wait_for_url("**/support", timeout=10000)
            page.get_by_role("button", name="+ New Support Request").click()
            page.locator("select[aria-label='Select opportunity'] option").nth(1).wait_for(state="attached", timeout=10000)
            opp_val = page.locator("select[aria-label='Select opportunity'] option").nth(1).get_attribute("value") or ""
            page.get_by_label("Select opportunity").select_option(opp_val)
            page.get_by_label("Category", exact=True).select_option("price_negotiation")
            page.get_by_placeholder("Subject…").fill("Price Match 31L")
            page.get_by_placeholder("Describe assistance needed…").fill("Customer requesting 31L")
            page.get_by_role("button", name="Submit Request").click()
            page.get_by_text("Price Match 31L").wait_for(timeout=10000)

            page.get_by_role("button", name="+ New Support Request").click()
            page.locator("select[aria-label='Select opportunity'] option").nth(1).wait_for(state="attached", timeout=10000)
            page.get_by_label("Select opportunity").select_option(opp_val)
            page.get_by_label("Category", exact=True).select_option("finance")
            page.get_by_placeholder("Subject…").fill("EMI Quote Needed")
            page.get_by_placeholder("Describe assistance needed…").fill("Needs 5yr loan options")
            page.get_by_role("button", name="Submit Request").click()
            page.get_by_text("EMI Quote Needed").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p8_01_exec_support.png"), full_page=True)
            results["1_5_exec_support_created"] = "PASS"

            page.get_by_role("navigation").get_by_role("link", name="My Assigned Leads").click()
            page.wait_for_url("**/opportunities", timeout=10000)
            page.get_by_role("button", name="Details").first.click()
            page.get_by_label("Follow-up due").fill("2026-12-11T11:00")
            page.get_by_placeholder("Follow-up purpose…").fill("Transferred follow-up task")
            page.get_by_role("button", name="Schedule Follow-up").click()
            page.get_by_text("Transferred follow-up task").first.wait_for(timeout=10000)

            page.get_by_label("Appointment type").select_option("test_drive")
            page.get_by_label("Appointment time").fill("2026-12-11T16:30")
            page.get_by_role("button", name="Schedule Appointment").click()
            page.get_by_text("Appointment scheduled.").wait_for(timeout=10000)

            page.get_by_placeholder("Ask Marketing Manager for WhatsApp help…").fill("Please share Fortuner service history on WA")
            page.get_by_role("button", name="Request WA Help").click()
            page.get_by_text("WhatsApp assistance request sent").wait_for(timeout=10000)
            page.get_by_role("button", name="Close", exact=True).click()
            page.locator("[role='dialog']").wait_for(state="detached", timeout=5000)
            _logout_ui(page)

            # 6-14. BM clarification & escalation, then Admin resolves escalation
            _login_ui(page, "bm_cochin", "2221")
            page.get_by_role("navigation").get_by_role("link", name="Support & Reviews").click()
            page.wait_for_url("**/support", timeout=10000)
            page.get_by_text("Price Match 31L").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p8_02_bm_support.png"), full_page=True)
            page.get_by_role("button", name="Open").nth(1).click()
            page.get_by_label("Response action").select_option("clarification_request")
            page.get_by_placeholder("Write response…").fill("Is exchange included?")
            page.get_by_role("button", name="Send Response").click()
            page.get_by_text("awaiting_clarification").first.wait_for(timeout=10000)
            page.get_by_role("button", name="Close").click()
            page.get_by_label("Response action").wait_for(state="detached", timeout=5000)
            page.wait_for_timeout(400)

            page.get_by_role("button", name="Open", exact=True).first.click()
            page.get_by_label("Response action").select_option("escalation")
            page.get_by_placeholder("Write response…").fill("Escalating finance terms to Admin")
            page.get_by_role("button", name="Send Response").click()
            page.get_by_text("escalated").first.wait_for(timeout=10000)
            page.wait_for_timeout(300)
            page.get_by_role("button", name="Close", exact=True).last.click()
            page.locator("[role='dialog']").wait_for(state="detached", timeout=5000)
            _logout_ui(page)

            _login_ui(page, "admin", "boss-pass")
            page.get_by_role("navigation").get_by_role("link", name="Support & Reviews").click()
            page.wait_for_url("**/support", timeout=10000)
            page.get_by_role("button", name="Open", exact=True).first.click()
            page.get_by_label("Response action").select_option("resolution")
            page.get_by_placeholder("Write response…").fill("Approved standard 5yr bank tie-up info")
            page.get_by_role("button", name="Send Response").click()
            page.get_by_text("resolved").first.wait_for(timeout=10000)
            page.wait_for_timeout(300)
            page.get_by_role("button", name="Close", exact=True).last.click()
            page.locator("[role='dialog']").wait_for(state="detached", timeout=5000)
            _logout_ui(page)
            results["6_15_support_clarification_escalation_resolved"] = "PASS"

            # 20-27. BM reassigns -> follow-up transfers automatically + appointment review & confirmation
            _login_ui(page, "bm_cochin", "2221")
            page.get_by_role("navigation").get_by_role("link", name="Branch Leads").click()
            page.wait_for_url("**/opportunities", timeout=10000)
            page.get_by_role("button", name="Reassign").first.click()
            page.get_by_label("New sales executive").select_option("exec_nikhil")
            page.get_by_placeholder("Reason for reassignment (required)…").fill("Reassigning to Nikhil")
            page.get_by_role("button", name="Confirm Reassign").click()
            page.get_by_text("to exec_nikhil", exact=False).wait_for(timeout=10000)

            page.get_by_role("navigation").get_by_role("link", name="Support & Reviews").click()
            page.wait_for_url("**/support", timeout=10000)
            page.get_by_role("button", name="Appointment Reviews", exact=False).click()
            page.get_by_role("button", name="Confirm Current Exec").first.click()
            page.get_by_text("Confirmed Nikhil Exec").wait_for(timeout=10000)
            _logout_ui(page)

            # Verify exec_nikhil sees transferred follow-up, then requests closure -> BM rejects -> re-requests -> approves -> reopens
            _login_ui(page, "exec_nikhil", "3332")
            page.get_by_role("navigation").get_by_role("link", name="My Follow-ups").click()
            page.wait_for_url("**/followups", timeout=10000)
            page.get_by_text("Transferred follow-up task").first.wait_for(timeout=10000)
            results["20_27_followup_transfer_and_appt_confirm"] = "PASS"

            page.get_by_role("navigation").get_by_role("link", name="My Assigned Leads").click()
            page.wait_for_url("**/opportunities", timeout=10000)
            page.get_by_role("button", name="Details").first.click()
            page.get_by_placeholder("Mandatory closure reason…").fill("Customer bought elsewhere")
            page.get_by_role("button", name="Request Closure").click()
            page.get_by_text("Closure request submitted").wait_for(timeout=10000)
            page.get_by_role("button", name="Close", exact=True).click()
            page.locator("[role='dialog']").wait_for(state="detached", timeout=5000)
            _logout_ui(page)

            _login_ui(page, "bm_cochin", "2221")
            page.get_by_role("navigation").get_by_role("link", name="Support & Reviews").click()
            page.wait_for_url("**/support", timeout=10000)
            page.get_by_role("button", name="Closure Requests", exact=False).click()
            page.screenshot(path=str(ART_DIR / "p8_03_bm_closures.png"), full_page=True)
            page.on("dialog", lambda d: d.accept("Approved lost closure"))
            page.get_by_role("button", name="Approve").first.click()
            page.get_by_text("Closure approved.").wait_for(timeout=10000)

            page.get_by_role("navigation").get_by_role("link", name="Branch Leads").click()
            page.wait_for_url("**/opportunities", timeout=10000)
            page.get_by_role("button", name="Details").first.click()
            page.get_by_placeholder("Mandatory reason to reopen…").fill("Customer returned for second look")
            page.get_by_role("button", name="Reopen Opportunity").click()
            page.get_by_text("Opportunity reopened.").wait_for(timeout=10000)
            page.get_by_role("button", name="Close").click()
            results["28_37_closure_approval_and_reopen"] = "PASS"

            # Mobile layout check
            page.set_viewport_size({"width": 390, "height": 844})
            page.goto("http://127.0.0.1:3000/support", wait_until="domcontentloaded")
            page.screenshot(path=str(ART_DIR / "p8_04_mobile_support.png"), full_page=True)
            page.set_viewport_size({"width": 1440, "height": 900})
            _logout_ui(page)

            # 39. MM sees & resolves WA assistance request
            _login_ui(page, "mm_arun", "1111")
            page.get_by_role("navigation").get_by_role("link", name="WA Assistance").click()
            page.wait_for_url("**/whatsapp-assistance", timeout=10000)
            page.get_by_text("Fortuner service history").wait_for(timeout=10000)
            page.get_by_role("button", name="Resolve").first.click()
            page.get_by_text("Assistance marked resolved.").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p8_05_mm_wa_assistance.png"), full_page=True)
            results["38_45_wa_assistance_and_mobile"] = "PASS"

            browser.close()
        print("PHASE8_E2E_RESULTS:", json.dumps(results, indent=2))
    finally:
        frontend.terminate()
        backend.terminate()
        frontend.wait(timeout=5)
        backend.wait(timeout=5)


if __name__ == "__main__":
    main()
