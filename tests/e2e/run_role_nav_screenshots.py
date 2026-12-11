"""Playwright verification of 4-role desktop & mobile navigation, Access Denied UI, and sidebar screenshots."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parents[2]
SCREENSHOT_DIR = Path(
    r"C:\Users\RIFA\.gemini\antigravity\brain\3f236f26-2b01-4bde-bfe3-492997e4ec7b\e2e_screenshots"
)
SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)


def _wait_http(url: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as r:
                if r.status < 500:
                    return
        except Exception:
            time.sleep(0.3)
    raise RuntimeError(f"Timed out waiting for {url}")


def _login(page, username: str, pin: str) -> None:
    page.goto("http://127.0.0.1:3000/login", wait_until="domcontentloaded")
    page.locator("input[placeholder*='Username'], input").first.fill(username)
    page.locator("input[type='password']").fill(pin)
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url("http://127.0.0.1:3000/", timeout=15000)
    page.wait_for_selector("aside nav a", timeout=15000)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="tc_nav_e2e_") as td:
        env = dict(os.environ)
        env["E2E_DATA_DIR"] = td
        env["E2E_BACKEND"] = "sqlite"
        be = subprocess.Popen([sys.executable, "tests/e2e/isolated_e2e_backend.py"], cwd=str(REPO_ROOT), env=env)
        fe = subprocess.Popen(["npx.cmd", "next", "start", "-p", "3000"], cwd=str(REPO_ROOT / "web"), env=env)
        try:
            _wait_http("http://127.0.0.1:8000/health", 30.0)
            _wait_http("http://127.0.0.1:3000/login", 30.0)

            with sync_playwright() as p:
                browser = p.chromium.launch()
                try:
                    # 1. Admin desktop + mobile
                    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
                    page = ctx.new_page()
                    _login(page, "admin", "boss-pass")
                    links_adm = [a.inner_text().strip() for a in page.locator("aside nav a").all()]
                    assert any("Inbox" in l for l in links_adm), links_adm
                    assert any("Reports" in l for l in links_adm), links_adm
                    page.screenshot(path=str(SCREENSHOT_DIR / "nav_01_admin_sidebar.png"))
                    page.set_viewport_size({"width": 390, "height": 844})
                    assert page.locator("aside nav a", has_text="Inbox").count() >= 1
                    ctx.close()

                    # 2. Marketing Manager desktop + mobile
                    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
                    page = ctx.new_page()
                    _login(page, "mm_arun", "1111")
                    links_mm = [a.inner_text().strip() for a in page.locator("aside nav a").all()]
                    assert any("Inbox" in l for l in links_mm), links_mm
                    assert any("My Performance" in l for l in links_mm), links_mm
                    assert not any(l == "Reports" for l in links_mm), links_mm
                    page.screenshot(path=str(SCREENSHOT_DIR / "nav_02_mm_sidebar.png"))
                    page.set_viewport_size({"width": 390, "height": 844})
                    assert page.locator("aside nav a", has_text="My Performance").count() >= 1
                    ctx.close()

                    # 3. Branch Manager desktop + mobile + direct /inbox Access Denied
                    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
                    page = ctx.new_page()
                    _login(page, "bm_cochin", "2221")
                    links_bm = [a.inner_text().strip() for a in page.locator("aside nav a").all()]
                    assert not any("Inbox" in l for l in links_bm), links_bm
                    assert any("Branch Reports" in l for l in links_bm), links_bm
                    page.screenshot(path=str(SCREENSHOT_DIR / "nav_03_bm_sidebar.png"))
                    page.set_viewport_size({"width": 390, "height": 844})
                    assert page.locator("aside nav a", has_text="Inbox").count() == 0
                    page.goto("http://127.0.0.1:3000/inbox", wait_until="domcontentloaded")
                    page.wait_for_selector("text=WhatsApp Inbox Restricted", timeout=10000)
                    ctx.close()

                    # 4. Sales Executive desktop + mobile + direct /inbox & /reports Access Denied
                    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
                    page = ctx.new_page()
                    _login(page, "exec_rahul", "3331")
                    links_ex = [a.inner_text().strip() for a in page.locator("aside nav a").all()]
                    assert not any("Inbox" in l for l in links_ex), links_ex
                    assert not any("Reports" in l for l in links_ex), links_ex
                    assert any("My Performance" in l for l in links_ex), links_ex
                    page.screenshot(path=str(SCREENSHOT_DIR / "nav_04_exec_sidebar.png"))
                    page.set_viewport_size({"width": 390, "height": 844})
                    assert page.locator("aside nav a", has_text="Inbox").count() == 0
                    assert page.locator("aside nav a", has_text="Reports").count() == 0
                    page.goto("http://127.0.0.1:3000/inbox", wait_until="domcontentloaded")
                    page.wait_for_selector("text=WhatsApp Inbox Restricted", timeout=10000)
                    page.goto("http://127.0.0.1:3000/reports", wait_until="domcontentloaded")
                    page.wait_for_selector("text=Reports Restricted", timeout=10000)
                    ctx.close()
                finally:
                    browser.close()
            print("ROLE_NAV_SCREENSHOTS_OK")
            return 0
        finally:
            fe.terminate()
            be.terminate()
            fe.wait(timeout=10)
            be.wait(timeout=10)


if __name__ == "__main__":
    raise SystemExit(main())
