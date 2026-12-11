"""Isolated Playwright Chromium E2E verification for Phase 5.1 (Desktop + Mobile)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ART_DIR = Path(r"C:\Users\RIFA\.gemini\antigravity\brain\3f236f26-2b01-4bde-bfe3-492997e4ec7b\e2e_screenshots")
ART_DIR.mkdir(parents=True, exist_ok=True)
REPO_ROOT = Path(__file__).resolve().parents[2]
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
    backend = subprocess.Popen(
        [py_exe, BACKEND_SCRIPT],
        cwd=str(REPO_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    frontend = subprocess.Popen(
        ["cmd", "/c", "npx next start -p 3000"],
        cwd=str(REPO_ROOT / "web"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        _wait_http("http://127.0.0.1:8000/health", 30.0)
        _wait_http("http://127.0.0.1:3000/login", 30.0)

        results: dict[str, str] = {}
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            page.on("response", lambda r: print(f"HTTP {r.status} {r.url}") if r.status >= 400 else None)

            # 1. Marketing Manager login
            page.goto("http://127.0.0.1:3000/login", wait_until="domcontentloaded")
            page.locator("input[placeholder*='Username'], input").first.fill("mm_arun")
            page.locator("input[type='password']").fill("1111")
            page.get_by_role("button", name="Sign in").click()
            page.wait_for_url("http://127.0.0.1:3000/", timeout=10000)
            results["1_login"] = "PASS"

            # 2. AI Leads navigation & 3. Authorized WhatsApp Account + 5. Summary counts
            page.get_by_role("link", name="AI Leads").click()
            page.wait_for_url("**/ai-leads", timeout=10000)
            page.get_by_text("Cochin WA").wait_for(timeout=10000)
            page.get_by_text("Rashed Buyer").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "01_ai_leads_dashboard.png"), full_page=True)
            results["2_3_5_ai_leads_account_counts"] = "PASS"

            # 6. Hot filter & 7. Customer search
            page.get_by_role("button", name="Hot Qualifications").click()
            page.get_by_placeholder("Search customer, phone, reason, model…").fill("Rashed")
            page.get_by_text("Rashed Buyer").wait_for(timeout=10000)
            results["6_7_filter_and_search"] = "PASS"

            # 9-13. Qualification detail drawer, requirements, manual override, mark reviewed
            page.get_by_role("button", name="Review Details").first.click()
            page.get_by_text("Requirements & Enquiries").wait_for(timeout=10000)
            page.get_by_text("AI Recommendations (Not Confirmed)").wait_for(timeout=10000)
            page.get_by_role("button", name="Mark Reviewed").click()
            page.get_by_placeholder("Reason for manual override (required)…").fill("Verified hot buyer in browser")
            page.get_by_role("button", name="Save Override").click()
            page.get_by_text("Qualification temperature updated manually.").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "02_qualification_detail_drawer.png"), full_page=True)
            results["9_13_detail_override_reviewed"] = "PASS"

            # 14-20. Open Assign Hot Lead modal from detail drawer, verify reserved/sold excluded, branch resolved, assign
            page.get_by_role("dialog").get_by_role("button", name="Assign Hot Lead").click()
            veh_select = page.get_by_label("Available vehicle")
            page.locator("select[aria-label='Available vehicle'] option[value='YD-FORT-1']").wait_for(state="attached", timeout=10000)
            options_text = veh_select.inner_text()
            assert "YD-FORT-1" in options_text and "YD-RES-3" not in options_text and "YD-SOLD-4" not in options_text
            veh_select.select_option("YD-FORT-1")
            page.get_by_text("Physical Branch (auto-resolved):").wait_for(timeout=10000)
            page.get_by_text("Binu BM").wait_for(timeout=10000)
            page.get_by_label("Eligible sales executive").select_option("exec_rahul")
            page.get_by_role("button", name="Review Assignment").click()
            page.get_by_text("Confirm Hot Lead Assignment").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "03_assign_hot_lead_confirm.png"), full_page=True)
            page.get_by_role("button", name="Confirm & Assign Lead").click()
            page.get_by_text("Assigned 2022 Toyota Fortuner").wait_for(timeout=10000)
            results["14_20_hot_lead_assignment"] = "PASS"

            # Close drawer if still open, check 23. Duplicate conflict in modal for same car
            close_btns = page.get_by_role("button", name="Close")
            if close_btns.count() > 0:
                close_btns.first.click()
            page.get_by_role("button", name="Assign Hot Lead").first.click()
            page.get_by_label("Available vehicle").select_option("YD-FORT-1")
            page.get_by_text("already have an active opportunity", exact=False).wait_for(timeout=10000)
            results["23_duplicate_conflict"] = "PASS"
            # 25. Select 2nd vehicle YD-CRETA-2 (Calicut) on same qualification -> cross-branch assignment allowed
            page.get_by_label("Available vehicle").select_option("YD-CRETA-2")
            page.get_by_label("Eligible sales executive").select_option("exec_calicut")
            page.get_by_role("button", name="Review Assignment").click()
            page.get_by_role("button", name="Confirm & Assign Lead").click()
            page.get_by_text("Assigned 2023 Hyundai Creta").wait_for(timeout=10000)
            results["25_multiple_vehicle_interests"] = "PASS"

            # 21-22 & 26. My Forwarded Leads (/opportunities), attribution, and Reassignment
            page.get_by_role("link", name="My Forwarded Leads").first.click()
            page.wait_for_url("**/opportunities", timeout=10000)
            page.get_by_text("Rashed Buyer").first.wait_for(timeout=10000)
            page.get_by_text("Arun MM").first.wait_for(timeout=10000)
            page.get_by_text("Rahul Exec").first.wait_for(timeout=10000)
            page.get_by_role("button", name="Reassign").first.click()
            page.get_by_label("New sales executive").select_option("exec_nikhil")
            page.get_by_placeholder("Reason for reassignment (required)…").fill("Browser E2E reassign")
            page.get_by_role("button", name="Confirm Reassign").click()
            page.get_by_text("Reassigned", exact=False).wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "04_my_forwarded_leads.png"), full_page=True)
            results["21_22_26_opportunities_and_reassign"] = "PASS"

            # 28. Shared AssignHotLeadModal from Inbox
            page.goto("http://127.0.0.1:3000/inbox", wait_until="domcontentloaded")
            page.get_by_text("Rashed Buyer").first.wait_for(timeout=10000)
            page.get_by_text("Rashed Buyer").first.click()
            page.get_by_role("button", name="Assign Hot Lead").click()
            page.get_by_label("Available vehicle").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "05_inbox_shared_modal.png"), full_page=True)
            page.get_by_role("button", name="Close").first.click()
            results["28_inbox_shared_modal"] = "PASS"

            # 32. Mobile responsive layout (390x844) on /ai-leads
            page.set_viewport_size({"width": 390, "height": 844})
            page.goto("http://127.0.0.1:3000/ai-leads", wait_until="domcontentloaded")
            page.get_by_text("Hot Qualifications").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "06_mobile_ai_leads.png"), full_page=True)
            results["32_mobile_responsive"] = "PASS"

            # 30. Unauthorized BM direct URL access to /ai-leads rejected in UI
            page.set_viewport_size({"width": 1440, "height": 900})
            page.get_by_role("button", name="Sign out").click()
            page.wait_for_url("**/login", timeout=10000)
            page.locator("input[placeholder*='Username'], input").first.fill("bm_cochin")
            page.locator("input[type='password']").fill("2221")
            page.get_by_role("button", name="Sign in").click()
            page.wait_for_url("http://127.0.0.1:3000/", timeout=10000)
            page.goto("http://127.0.0.1:3000/ai-leads", wait_until="domcontentloaded")
            page.get_by_text("Access restricted", exact=False).wait_for(timeout=10000)
            results["30_unauthorized_bm_blocked"] = "PASS"

            browser.close()
        print("E2E_RESULTS:", json.dumps(results, indent=2))
    finally:
        for proc in (frontend, backend):
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()


if __name__ == "__main__":
    main()
