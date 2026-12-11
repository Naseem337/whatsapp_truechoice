"""Isolated Playwright Chromium E2E verification for Phase 9A Canonical Sale Workflow."""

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


def _api_post(token: str, path: str, payload: dict) -> dict:
    req = urllib.request.Request(
        f"http://127.0.0.1:8000/api/v1/truechoice{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10.0) as r:
        return json.loads(r.read().decode("utf-8"))


def main() -> None:
    py_exe = str(REPO_ROOT / ".venv" / "Scripts" / "python.exe")
    backend = subprocess.Popen([py_exe, BACKEND_SCRIPT], cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    frontend = subprocess.Popen(["cmd", "/c", "npx next start -p 3000"], cwd=str(REPO_ROOT / "web"), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        _wait_http("http://127.0.0.1:8000/health", 30.0)
        _wait_http("http://127.0.0.1:3000/login", 30.0)

        # Login as Admin via API to seed a second hot lead assignment cleanly
        admin_tok = json.loads(
            urllib.request.urlopen(
                urllib.request.Request(
                    "http://127.0.0.1:8000/api/v1/truechoice/auth/login",
                    data=json.dumps({"username": "admin", "pin": "boss-pass"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
            ).read().decode("utf-8")
        )["token"]

        results: dict[str, str] = {}
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()

            # 1. MM assigns Rashed Buyer (YD-FORT-1) -> exec_rahul via UI, and Anitha Warm (YD-CITY-5) -> exec_nikhil
            page.goto("http://127.0.0.1:3000/login", wait_until="networkidle")
            _login_ui(page, "mm_arun", "1111")
            page.get_by_role("link", name="AI Leads").click()
            page.wait_for_url("**/ai-leads", timeout=10000)
            page.locator("div.bg-white", has_text="Rashed Buyer").get_by_role("button", name="Assign Hot Lead").first.click()
            page.locator("select[aria-label='Available vehicle'] option[value='YD-FORT-1']").wait_for(state="attached", timeout=10000)
            page.get_by_label("Available vehicle").select_option("YD-FORT-1")
            page.get_by_label("Eligible sales executive").select_option("exec_rahul")
            page.get_by_role("button", name="Review Assignment").click()
            page.get_by_role("button", name="Confirm & Assign Lead").click()
            page.get_by_text("Assigned 2022 Toyota Fortuner", exact=False).wait_for(timeout=10000)
            results["01_mm_assign_first"] = "PASS"

            # Assign second lead Anitha Warm (+919847022222) -> exec_nikhil on YD-CITY-5
            _api_post(
                admin_tok,
                "/opportunities/assign-hot",
                {
                    "phone": "+919847022222",
                    "source_number_id": "111111111111111",
                    "vehicle_id": "YD-CITY-5",
                    "target_exec_username": "exec_nikhil",
                    "requirements_text": "City ZX",
                    "conversation_summary": "Interested in City",
                },
            )
            _logout_ui(page)

            # 2. Exec Rahul opens My Assigned Leads, opens Rashed Buyer detail, clicks Submit Sale, replaces YD-FORT-1 -> YD-CITY-5
            _login_ui(page, "exec_rahul", "5555" if False else "3331")
            page.get_by_role("navigation").get_by_role("link", name="My Assigned Leads").click()
            page.wait_for_url("**/opportunities", timeout=10000)
            page.get_by_role("button", name="Details").first.click()
            page.get_by_role("button", name="Submit Sale").click()
            page.locator("select[aria-label='Sold vehicle'] option[value='YD-CITY-5']").wait_for(state="attached", timeout=10000)
            page.get_by_label("Sold vehicle").select_option("YD-CITY-5")
            page.get_by_placeholder("Why did customer buy a different vehicle?").fill("Customer preferred Honda City")
            page.get_by_label("Sale date").fill("2026-12-10")
            page.screenshot(path=str(ART_DIR / "p9a_01_exec_submit_sale.png"), full_page=True)
            page.get_by_role("button", name="Confirm Submit Sale").click()
            page.get_by_text("Sale submitted!").wait_for(timeout=10000)
            page.get_by_role("button", name="Close").first.click()
            results["02_exec_submit_sale_replacement"] = "PASS"
            _logout_ui(page)

            # 3. Exec Nikhil logs in -> sees Vehicle Unavailable on Anitha Warm's opportunity
            _login_ui(page, "exec_nikhil", "3332")
            page.get_by_role("link", name="My Assigned Leads").click()
            page.wait_for_url("**/opportunities", timeout=10000)
            page.get_by_text("Vehicle Unavailable").first.wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p9a_02_exec_vehicle_unavailable.png"), full_page=True)
            results["03_other_opp_vehicle_unavailable"] = "PASS"
            _logout_ui(page)

            # 4. Admin logs in -> Sales Oversight (read-only: NO Verify Sale or Reject button)
            _login_ui(page, "admin", "boss-pass")
            page.get_by_role("link", name="Sales Oversight").click()
            page.wait_for_url("**/sales", timeout=10000)
            page.get_by_text("Rashed Buyer").first.wait_for(timeout=10000)
            assert page.get_by_role("button", name="Verify Sale").count() == 0
            assert page.get_by_role("button", name="Reject").count() == 0
            page.screenshot(path=str(ART_DIR / "p9a_03_admin_read_only.png"), full_page=True)
            results["04_admin_read_only_no_verify"] = "PASS"
            _logout_ui(page)

            # 5. BM Cochin logs in -> Sale Verification -> Rejects sale with mandatory reason
            _login_ui(page, "bm_cochin", "2221")
            page.get_by_role("link", name="Sale Verification").click()
            page.wait_for_url("**/sales", timeout=10000)
            page.get_by_role("button", name="Reject").first.click()
            page.get_by_label("Rejection reason").fill("Check invoice date")
            page.screenshot(path=str(ART_DIR / "p9a_04_bm_reject.png"), full_page=True)
            page.get_by_role("button", name="Confirm Reject").click()
            page.get_by_text("Rejection reason: Check invoice date").first.wait_for(timeout=10000)
            results["05_bm_reject_sale"] = "PASS"
            _logout_ui(page)

            # 6. Exec Rahul logs in -> My Sales -> Correct & Resubmit (v2)
            _login_ui(page, "exec_rahul", "3331")
            page.get_by_role("link", name="My Sales").click()
            page.wait_for_url("**/sales", timeout=10000)
            page.get_by_role("button", name="Correct & Resubmit").first.click()
            page.locator("input[type='number']").fill("1150000")
            page.screenshot(path=str(ART_DIR / "p9a_05_exec_resubmit.png"), full_page=True)
            page.get_by_role("button", name="Resubmit Sale").click()
            page.get_by_text("resubmitted for Branch Manager verification").wait_for(timeout=10000)
            results["06_exec_resubmit_v2"] = "PASS"
            _logout_ui(page)

            # 7. BM Cochin logs in -> verifies v2 -> views Details (v1 + v2 + vehicle replacement history)
            _login_ui(page, "bm_cochin", "2221")
            page.get_by_role("link", name="Sale Verification").click()
            page.wait_for_url("**/sales", timeout=10000)
            page.get_by_role("button", name="Verify Sale").first.click()
            page.get_by_text("Immutable").first.wait_for(timeout=10000)
            page.get_by_role("button", name="Details").first.click()
            page.get_by_text("Submission Version History (2)").wait_for(timeout=10000)
            page.get_by_text("Vehicle Replacement History").wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p9a_06_bm_verified.png"), full_page=True)
            page.get_by_role("button", name="Close").first.click()
            results["07_bm_verify_v2_and_history"] = "PASS"
            _logout_ui(page)

            # 8. MM Arun logs in -> Forwarded Sales -> sees verified attribution
            _login_ui(page, "mm_arun", "1111")
            page.get_by_role("link", name="Forwarded Sales").click()
            page.wait_for_url("**/sales", timeout=10000)
            page.get_by_text("Rashed Buyer").first.wait_for(timeout=10000)
            page.get_by_text("verified").first.wait_for(timeout=10000)
            page.screenshot(path=str(ART_DIR / "p9a_07_mm_attribution.png"), full_page=True)
            results["08_mm_forwarded_sales_attribution"] = "PASS"

            browser.close()
        print("PHASE9A_PLAYWRIGHT_RESULTS:", json.dumps(results, indent=2))
    finally:
        backend.terminate()
        frontend.terminate()
        backend.wait(timeout=5)
        frontend.wait(timeout=5)


if __name__ == "__main__":
    main()
