"""Isolated Playwright Chromium E2E verification for Phase 11 Unified Frontend, Global Search, Notifications & Session Security."""

from __future__ import annotations

import json
import subprocess
import time
import urllib.error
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
    page.get_by_role("button", name="Sign out").first.click()
    page.wait_for_url("**/login", timeout=10000)


def _api_json(url: str, *, method: str = "GET", token: str = "", body: dict | None = None):
    hdrs = {}
    data = None
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    if body is not None:
        hdrs["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=10.0) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def main() -> None:
    py_exe = str(REPO_ROOT / ".venv" / "Scripts" / "python.exe")
    backend = subprocess.Popen([py_exe, BACKEND_SCRIPT], cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    frontend = subprocess.Popen(["cmd", "/c", "npx next start -p 3000"], cwd=str(REPO_ROOT / "web"), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        _wait_http("http://127.0.0.1:8000/health", 30.0)
        _wait_http("http://127.0.0.1:3000/login", 30.0)

        # Seed a hot lead assignment so all 4 roles have live records to search & verify
        _, mm_login = _api_json(
            "http://127.0.0.1:8000/api/v1/truechoice/auth/login",
            method="POST",
            body={"username": "mm_arun", "pin": "1111"},
        )
        mm_tok = mm_login["token"]
        _api_json(
            "http://127.0.0.1:8000/api/v1/truechoice/opportunities/assign-hot",
            method="POST",
            token=mm_tok,
            body={
                "phone": "+919847011111",
                "source_number_id": "111111111111111",
                "vehicle_id": "YD-FORT-1",
                "target_exec_username": "exec_rahul",
                "requirements_text": "Phase 11 Fortuner 4x4 search test",
                "conversation_summary": "Ready for test drive",
                "notes": "Phase 11 seeded assignment",
            },
        )

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()

            # 1. Admin Unified Shell + Global Search + Notification Indicator + Logout Revocation
            page.goto("http://127.0.0.1:3000/login", wait_until="networkidle")
            _login_ui(page, "admin", "boss-pass")
            page.wait_for_selector("input[aria-label='Global search']", timeout=10000)
            page.wait_for_selector("a[aria-label='Notification alerts']", timeout=10000)
            search_box = page.locator("input[aria-label='Global search']")
            search_box.fill("Fortuner")
            page.wait_for_selector("div[aria-label='Global search results']", timeout=10000)
            page.locator("div[aria-label='Global search results']").get_by_text("Fortuner").first.wait_for(timeout=10000)
            results_text = page.locator("div[aria-label='Global search results']").inner_text()
            assert "Fortuner" in results_text, f"Expected Fortuner in search results, got: {results_text}"
            page.screenshot(path=str(ART_DIR / "p11_01_admin_search.png"), full_page=True)

            # Capture token, sign out via UI, verify server-side revocation (401)
            admin_tok = page.evaluate("localStorage.getItem('tc_api_token')")
            assert admin_tok
            _logout_ui(page)
            try:
                _api_json("http://127.0.0.1:8000/api/v1/truechoice/auth/me", token=admin_tok)
                raise AssertionError("Revoked token was unexpectedly accepted!")
            except urllib.error.HTTPError as exc:
                assert exc.code == 401, f"Expected 401 after logout, got {exc.code}"

            # 2. Marketing Manager Global Search Scoping
            _login_ui(page, "mm_arun", "1111")
            page.locator("input[aria-label='Global search']").fill("Fortuner")
            page.wait_for_selector("div[aria-label='Global search results']", timeout=10000)
            page.wait_for_timeout(500)
            page.screenshot(path=str(ART_DIR / "p11_02_mm_search_scoped.png"), full_page=True)
            _logout_ui(page)

            # 3. Branch Manager Unified Shell + Notifications Center
            _login_ui(page, "bm_cochin", "2221")
            page.locator("input[aria-label='Global search']").fill("Fortuner")
            page.wait_for_selector("div[aria-label='Global search results']", timeout=10000)
            page.wait_for_timeout(500)
            bm_res = page.locator("div[aria-label='Global search results']").inner_text()
            assert "CONVERSATIONS" not in bm_res.upper(), "BM must never see WA conversations in search!"
            page.screenshot(path=str(ART_DIR / "p11_03_bm_shell.png"), full_page=True)
            page.locator("a[aria-label='Notification alerts']").click()
            page.wait_for_url("**/notifications", timeout=10000)
            page.wait_for_timeout(400)
            page.screenshot(path=str(ART_DIR / "p11_05_notifications.png"), full_page=True)
            _logout_ui(page)

            # 4. Sales Executive Mobile Responsive Shell & Scoped Search
            page.set_viewport_size({"width": 390, "height": 844})
            _login_ui(page, "exec_rahul", "3331")
            page.wait_for_selector("input[aria-label='Global search']", timeout=10000)
            page.locator("input[aria-label='Global search']").fill("Fortuner")
            page.wait_for_selector("div[aria-label='Global search results']", timeout=10000)
            page.wait_for_timeout(500)
            page.screenshot(path=str(ART_DIR / "p11_04_exec_mobile.png"), full_page=True)

            browser.close()
        print("PHASE11_PLAYWRIGHT_E2E_OK")
    finally:
        frontend.terminate()
        backend.terminate()
        try:
            frontend.wait(timeout=5)
            backend.wait(timeout=5)
        except Exception:
            frontend.kill()
            backend.kill()


if __name__ == "__main__":
    main()
