"""Stage 12.5 — 5-Minute Sustained Endurance & Post-Load Reconciliation Benchmark."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from fastapi.testclient import TestClient

from app.core.client_config import WhatsAppNumber, load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import hash_pin
from app.main import create_app
from app.providers.llm.mock import MockLLM
from app.runtime import Runtime
from app.scheduler import run_jobs_once
from app.settings import SecretResolver, get_settings
from app.storage.models import StaffUser, YardCar
from app.storage.pg_migrations import run_pg_v2_migrations
from app.storage.pg_pool import assert_safe_test_target
from app.storage.pg_repo import PostgresRepository
from app.whatsapp.client import MultiWhatsApp

REPO_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = REPO_ROOT / ".env.postgres.dev"
OUT_PATH = REPO_ROOT / "docs" / "phase12_5_endurance_results.json"


def _load_dev_env() -> dict[str, str]:
    out: dict[str, str] = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _dsns(db_name: str) -> tuple[str, str, str]:
    env = _load_dev_env()
    port = env["POSTGRES_DEV_PORT"]
    pg_admin = f"postgresql://{env['POSTGRES_DEV_USER']}:{env['POSTGRES_DEV_PASSWORD']}@127.0.0.1:{port}/postgres"
    admin_dsn = f"postgresql://{env['POSTGRES_DEV_USER']}:{env['POSTGRES_DEV_PASSWORD']}@127.0.0.1:{port}/{db_name}"
    app_dsn = f"postgresql://{env['POSTGRES_APP_USER']}:{env['POSTGRES_APP_PASSWORD']}@127.0.0.1:{port}/{db_name}"
    return pg_admin, admin_dsn, app_dsn


class _Secrets(SecretResolver):
    def get(self, name: str) -> str:
        return {
            "truechoice/dashboard_password": "boss-pass",
            "truechoice/whatsapp_token": "wa-tok",
            "truechoice/whatsapp_app_secret": "app-sec",
            "truechoice/whatsapp_verify_token": "ver-tok",
        }.get(name, "dummy")


class _MockWA:
    def send_text(self, to: str, text: str) -> str:
        return "wamid-end-out"

    def send_template(self, to: str, name: str, lang: str, params: list[str], header_image_id: str | None = None) -> str:
        return "wamid-end-tpl"

    def mark_read(self, msg_id: str, *, typing: bool = False) -> bool:
        return True


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return round(s[idx], 2)


def main() -> None:
    duration_target_s = int(os.environ.get("ENDURANCE_SECONDS", "300"))
    interval_s = 60
    db_name = "truechoice_s125_endurance_test"
    pg_admin, admin_dsn, app_dsn = _dsns(db_name)
    assert_safe_test_target(admin_dsn, allow_destructive=True)
    with psycopg.connect(pg_admin, autocommit=True) as conn:
        conn.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()", (db_name,))
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))

    try:
        run_pg_v2_migrations(admin_dsn)
        env = _load_dev_env()
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(env["POSTGRES_APP_USER"])))
            conn.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}").format(sql.Identifier(env["POSTGRES_APP_USER"])))
            conn.execute(sql.SQL("REVOKE INSERT, UPDATE, DELETE ON pg_schema_migrations FROM {}").format(sql.Identifier(env["POSTGRES_APP_USER"])))

        os.environ["SESSION_SECRET"] = "s125-endurance-sec-1234567890"
        get_settings.cache_clear()

        t0 = datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)
        repo = PostgresRepository(app_dsn, lead_key_secret="s125-endurance-sec-1234567890", min_size=2, max_size=10)
        br = repo.ensure_branch("truechoice", "Cochin", is_main=True)
        repo.save_staff(StaffUser("truechoice", "admin", "Admin", t0, role="admin", pin_hash=hash_pin("boss-pass"), showroom="Cochin", employee_id="emp_adm", branch_id=br["branch_id"]))
        repo.save_yard_car(YardCar("truechoice", "YD-E-1", "Cochin", "Toyota", "Fortuner", 2022, "diesel", 3200000, "admin", t0, status="available"))

        cfg = load_client_config("truechoice", REPO_ROOT / "clients").model_copy(update={
            "whatsapp": load_client_config("truechoice", REPO_ROOT / "clients").whatsapp.model_copy(update={
                "phone_number_id": "111111111111111",
                "numbers": [WhatsAppNumber(label="Cochin WA", phone_number_id="111111111111111", showroom="Cochin")],
            })
        })
        rt = Runtime({"truechoice": cfg}, repo, _Secrets(), FixedClock(t0), llm=MockLLM([MockLLM.text("Available!") for _ in range(5000)]))
        rt.clients["truechoice"].whatsapp = MultiWhatsApp("111111111111111", {"111111111111111": _MockWA()})  # type: ignore[misc]
        app = create_app(rt)

        with TestClient(app) as client:
            tok = client.post("/api/v1/truechoice/auth/login", json={"username": "admin", "pin": "boss-pass"}).json()["token"]

        intervals: list[dict[str, Any]] = []
        t_start = time.perf_counter()
        wh_secret = b"app-sec"
        interval_idx = 0
        while time.perf_counter() - t_start < duration_target_s:
            interval_idx += 1
            i_start = time.perf_counter()
            lat: list[float] = []
            ok = 0
            err = 0

            def _worker(wid: int) -> tuple[list[float], int, int]:
                ll: list[float] = []
                lok = 0
                lerr = 0
                step = 0
                with TestClient(app) as c:
                    hdrs = {"Authorization": f"Bearer {tok}"}
                    while time.perf_counter() - i_start < interval_s and time.perf_counter() - t_start < duration_target_s:
                        t_op = time.perf_counter()
                        k = step % 5
                        try:
                            if k == 0:
                                r = c.get("/api/v1/truechoice/auth/me", headers=hdrs)
                            elif k == 1:
                                r = c.get("/api/v1/truechoice/notifications/summary", headers=hdrs)
                            elif k == 2:
                                r = c.get("/api/v1/truechoice/search?q=Fortuner", headers=hdrs)
                            elif k == 3:
                                r = c.get("/api/v1/truechoice/analytics/overview", headers=hdrs)
                            else:
                                mid = f"wamid_end_{interval_idx}_{wid}_{step}"
                                body = json.dumps({"entry": [{"changes": [{"field": "messages", "value": {"metadata": {"phone_number_id": "111111111111111"}, "messages": [{"from": f"9198471{(wid * 100 + step) % 500:05d}", "id": mid, "timestamp": "1765440000", "type": "text", "text": {"body": "Hi Fortuner"}}]}}]}]}).encode()
                                sig = "sha256=" + hmac.new(wh_secret, body, hashlib.sha256).hexdigest()
                                r = c.post("/webhook/truechoice", content=body, headers={"x-hub-signature-256": sig})
                            if r.status_code < 400:
                                lok += 1
                            else:
                                lerr += 1
                        except Exception:
                            lerr += 1
                        ll.append((time.perf_counter() - t_op) * 1000.0)
                        step += 1
                        time.sleep(0.05)
                return ll, lok, lerr

            with ThreadPoolExecutor(max_workers=8) as ex:
                futs = [ex.submit(_worker, w) for w in range(8)]
                for f in as_completed(futs):
                    ll, lo, le = f.result()
                    lat.extend(ll)
                    ok += lo
                    err += le

            run_jobs_once(rt)
            with psycopg.connect(admin_dsn) as conn:
                db_bytes = conn.execute("SELECT pg_database_size(current_database())").fetchone()[0]
                pg_conns = conn.execute("SELECT COUNT(*) FROM pg_stat_activity WHERE datname=%s", (db_name,)).fetchone()[0]
                q_pending = conn.execute("SELECT COUNT(*) FROM inbound_webhook_events WHERE status='pending'").fetchone()[0]

            pstats = repo._pool.pool.get_stats()
            i_dur = round(time.perf_counter() - i_start, 2)
            intervals.append({
                "interval": interval_idx,
                "duration_s": i_dur,
                "ops": ok + err,
                "ok": ok,
                "errors": err,
                "rps": round((ok + err) / max(i_dur, 0.01), 2),
                "p50_ms": _pct(lat, 50),
                "p95_ms": _pct(lat, 95),
                "p99_ms": _pct(lat, 99),
                "db_size_bytes": db_bytes,
                "pg_connections": pg_conns,
                "queue_pending": q_pending,
                "pool_size": pstats.get("pool_size"),
                "pool_available": pstats.get("pool_available"),
                "requests_waiting": pstats.get("requests_waiting"),
            })

        total_dur = round(time.perf_counter() - t_start, 2)
        with psycopg.connect(admin_dsn) as conn:
            recon = {
                "webhook_total": conn.execute("SELECT COUNT(*) FROM inbound_webhook_events").fetchone()[0],
                "webhook_processed": conn.execute("SELECT COUNT(*) FROM inbound_webhook_events WHERE status='processed'").fetchone()[0],
                "webhook_pending": conn.execute("SELECT COUNT(*) FROM inbound_webhook_events WHERE status='pending'").fetchone()[0],
                "webhook_dead_letter": conn.execute("SELECT COUNT(*) FROM inbound_webhook_events WHERE status='dead_letter'").fetchone()[0],
                "messages_total": conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0],
                "active_claims": conn.execute("SELECT COUNT(*) FROM inventory_sale_claims WHERE claim_status='active'").fetchone()[0],
                "notifications_total": conn.execute("SELECT COUNT(*) FROM notifications").fetchone()[0],
            }
        repo.close()

        summary = {
            "duration_s": total_dur,
            "workers": 8,
            "intervals": intervals,
            "total_ops": sum(x["ops"] for x in intervals),
            "total_errors": sum(x["errors"] for x in intervals),
            "reconciliation": recon,
        }
        OUT_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print("ENDURANCE_OK:", json.dumps({"duration_s": total_dur, "total_ops": summary["total_ops"], "total_errors": summary["total_errors"], "reconciliation": recon}, indent=2))
    finally:
        with psycopg.connect(pg_admin, autocommit=True) as conn:
            conn.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()", (db_name,))
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))


if __name__ == "__main__":
    main()
