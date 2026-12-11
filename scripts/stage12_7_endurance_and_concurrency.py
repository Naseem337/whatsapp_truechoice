"""Stage 12.7 — Progressive Concurrency (1/5/10/25) & 30-Minute Sustained Endurance on PG 17.12."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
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
from app.storage.pg_backup import create_encrypted_pg_backup, generate_backup_key
from app.storage.pg_migrations import run_pg_v2_migrations
from app.storage.pg_pool import assert_safe_test_target
from app.storage.pg_repo import PostgresRepository
from app.whatsapp.client import MultiWhatsApp

REPO_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = REPO_ROOT / ".env.postgres.dev"
OUT_PATH = REPO_ROOT / "docs" / "phase12_7_endurance_results.json"


def _load_dev_env() -> dict[str, str]:
    out: dict[str, str] = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _dsns(db_name: str) -> tuple[str, str]:
    env = _load_dev_env()
    port = os.environ.get("POSTGRES_STAGING_PORT", "5440")
    pg_admin = f"postgresql://{env['POSTGRES_DEV_USER']}:{env['POSTGRES_DEV_PASSWORD']}@127.0.0.1:{port}/postgres"
    admin_dsn = f"postgresql://{env['POSTGRES_DEV_USER']}:{env['POSTGRES_DEV_PASSWORD']}@127.0.0.1:{port}/{db_name}"
    return pg_admin, admin_dsn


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
    idx = min(len(s) - 1, max(0, int((p / 100.0) * len(s))))
    return round(s[idx], 2)


def _run_mixed_workers(
    app: Any,
    tok: str,
    wh_secret: bytes,
    workers: int,
    duration_s: float,
    tag: str,
) -> dict[str, Any]:
    lat_by_op: dict[str, list[float]] = {
        "auth_me": [],
        "notifications": [],
        "search": [],
        "overview": [],
        "webhook": [],
    }
    all_lat: list[float] = []
    ok = 0
    err = 0

    def _worker(wid: int) -> tuple[dict[str, list[float]], list[float], int, int]:
        local_by_op: dict[str, list[float]] = {k: [] for k in lat_by_op}
        ll: list[float] = []
        lok = 0
        lerr = 0
        step = 0
        t0 = time.perf_counter()
        with TestClient(app) as c:
            hdrs = {"Authorization": f"Bearer {tok}"}
            while time.perf_counter() - t0 < duration_s:
                t_op = time.perf_counter()
                k = step % 5
                op_name = ("auth_me", "notifications", "search", "overview", "webhook")[k]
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
                        mid = f"wamid_{tag}_{wid}_{step}"
                        body = json.dumps(
                            {
                                "entry": [
                                    {
                                        "changes": [
                                            {
                                                "field": "messages",
                                                "value": {
                                                    "metadata": {"phone_number_id": "111111111111111"},
                                                    "messages": [
                                                        {
                                                            "from": f"9198471{(wid * 100 + step) % 500:05d}",
                                                            "id": mid,
                                                            "timestamp": "1765440000",
                                                            "type": "text",
                                                            "text": {"body": "Hi Fortuner"},
                                                        }
                                                    ],
                                                },
                                            }
                                        ]
                                    }
                                ]
                            }
                        ).encode()
                        sig = "sha256=" + hmac.new(wh_secret, body, hashlib.sha256).hexdigest()
                        r = c.post("/webhook/truechoice", content=body, headers={"x-hub-signature-256": sig})
                    if r.status_code < 400:
                        lok += 1
                    else:
                        lerr += 1
                except Exception:
                    lerr += 1
                ms = (time.perf_counter() - t_op) * 1000.0
                ll.append(ms)
                local_by_op[op_name].append(ms)
                step += 1
                time.sleep(0.05)
        return local_by_op, ll, lok, lerr

    t_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_worker, w) for w in range(workers)]
        for f in as_completed(futs):
            lbo, ll, lo, le = f.result()
            for k, v in lbo.items():
                lat_by_op[k].extend(v)
            all_lat.extend(ll)
            ok += lo
            err += le
    elapsed = round(time.perf_counter() - t_start, 2)
    per_op = {
        k: {
            "count": len(v),
            "p50_ms": _pct(v, 50),
            "p95_ms": _pct(v, 95),
            "p99_ms": _pct(v, 99),
            "max_ms": round(max(v), 2) if v else 0.0,
        }
        for k, v in lat_by_op.items()
    }
    return {
        "workers": workers,
        "duration_s": elapsed,
        "ops": ok + err,
        "ok": ok,
        "errors": err,
        "error_rate_pct": round((err / max(1, ok + err)) * 100.0, 3),
        "rps": round((ok + err) / max(elapsed, 0.01), 2),
        "p50_ms": _pct(all_lat, 50),
        "p95_ms": _pct(all_lat, 95),
        "p99_ms": _pct(all_lat, 99),
        "per_op": per_op,
    }


def main() -> int:
    db_name = "tc_s127_endurance_test"
    pg_admin, admin_dsn = _dsns(db_name)
    assert_safe_test_target(admin_dsn, allow_destructive=True)
    with psycopg.connect(pg_admin, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))

    bak_dir = REPO_ROOT / "data" / "_s127_endurance_bak"
    bak_dir.mkdir(parents=True, exist_ok=True)
    bak_key = generate_backup_key()
    endurance_seconds = float(os.environ.get("ENDURANCE_SECONDS", "1800"))  # 30 continuous minutes default

    try:
        run_pg_v2_migrations(admin_dsn)
        with psycopg.connect(admin_dsn) as conn:
            pg_ver = str(conn.execute("SHOW server_version").fetchone()[0])

        os.environ["DATABASE_BACKEND"] = "postgresql"
        os.environ["DATABASE_URL"] = admin_dsn
        os.environ["SESSION_SECRET"] = "s127-endurance-secret-key"
        get_settings.cache_clear()

        now = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)
        repo = PostgresRepository(admin_dsn, lead_key_secret="s127-end-lead-sec", min_size=2, max_size=20)
        br = repo.ensure_branch("truechoice", "Makkaraparamba", is_main=True)
        repo.save_staff(StaffUser("truechoice", "boss", "Boss", now, role="admin", pin_hash=hash_pin("1234"), showroom="Makkaraparamba", employee_id="emp_boss", branch_id=br["branch_id"]))
        repo.save_yard_car(YardCar("truechoice", "YD-END-1", "Makkaraparamba", "Toyota", "Fortuner", 2022, "diesel", 3200000, "boss", now, status="available"))

        cfg = load_client_config("truechoice", REPO_ROOT / "clients").model_copy(
            update={
                "whatsapp": load_client_config("truechoice", REPO_ROOT / "clients").whatsapp.model_copy(
                    update={
                        "phone_number_id": "111111111111111",
                        "numbers": [WhatsAppNumber(label="Main WA", phone_number_id="111111111111111", showroom="Makkaraparamba")],
                    }
                )
            }
        )
        rt = Runtime(
            {"truechoice": cfg},
            repo,
            _Secrets(),
            FixedClock(now),
            llm=MockLLM([MockLLM.text("Available!") for _ in range(50000)]),
        )
        rt.clients["truechoice"].whatsapp = MultiWhatsApp("111111111111111", {"111111111111111": _MockWA()})  # type: ignore[misc]
        app = create_app(rt)
        wh_secret = b"app-sec"

        with TestClient(app) as c:
            tok = c.post("/api/v1/truechoice/auth/login", json={"username": "boss", "pin": "1234"}).json()["token"]

        # 1. Progressive Concurrency (1, 5, 10, 25 workers)
        progressive: list[dict[str, Any]] = []
        for w in (1, 5, 10, 25):
            res_w = _run_mixed_workers(app, tok, wh_secret, w, 12.0, f"p{w}")
            run_jobs_once(rt)
            pstats = repo._pool.pool.get_stats()
            res_w["pool_size"] = pstats.get("pool_size")
            res_w["pool_available"] = pstats.get("pool_available")
            res_w["requests_waiting"] = pstats.get("requests_waiting")
            progressive.append(res_w)

        # 2. Sustained 30-Minute Continuous Endurance (8 workers, 180s intervals)
        interval_s = 180.0
        intervals: list[dict[str, Any]] = []
        t_start = time.perf_counter()
        idx = 0
        backup_during_load: dict[str, Any] | None = None
        while time.perf_counter() - t_start < endurance_seconds:
            idx += 1
            remaining = endurance_seconds - (time.perf_counter() - t_start)
            dur = min(interval_s, max(1.0, remaining))
            res_i = _run_mixed_workers(app, tok, wh_secret, 8, dur, f"e{idx}")
            run_jobs_once(rt)
            if idx == 2 and backup_during_load is None:
                t_b0 = time.perf_counter()
                bak_res = create_encrypted_pg_backup(
                    admin_dsn, bak_dir, encryption_key=bak_key, container_name="truechoice-postgres-staging", environment="staging-endurance"
                )
                backup_during_load = {
                    "duration_ms": round((time.perf_counter() - t_b0) * 1000, 2),
                    "size_bytes": bak_res["size_bytes"],
                    "verified": bak_res["verification_status"],
                }
            with psycopg.connect(admin_dsn) as conn:
                db_bytes = conn.execute("SELECT pg_database_size(current_database())").fetchone()[0]
                pg_conns = conn.execute("SELECT COUNT(*) FROM pg_stat_activity WHERE datname=%s", (db_name,)).fetchone()[0]
                q_pending = conn.execute("SELECT COUNT(*) FROM inbound_webhook_events WHERE status='pending'").fetchone()[0]
            pstats = repo._pool.pool.get_stats()
            res_i["interval"] = idx
            res_i["db_size_bytes"] = db_bytes
            res_i["pg_connections"] = pg_conns
            res_i["queue_pending"] = q_pending
            res_i["pool_size"] = pstats.get("pool_size")
            res_i["pool_available"] = pstats.get("pool_available")
            res_i["requests_waiting"] = pstats.get("requests_waiting")
            intervals.append(res_i)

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
            "measured_at": datetime.now(timezone.utc).isoformat(),
            "pg_server_version": pg_ver,
            "progressive_concurrency": progressive,
            "endurance_duration_s": total_dur,
            "endurance_workers": 8,
            "intervals": intervals,
            "total_ops": sum(x["ops"] for x in intervals),
            "total_errors": sum(x["errors"] for x in intervals),
            "backup_during_load": backup_during_load,
            "reconciliation": recon,
        }
        OUT_PATH.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        print(
            "STAGE12_7_ENDURANCE_OK:",
            json.dumps(
                {
                    "pg_server_version": pg_ver,
                    "endurance_duration_s": total_dur,
                    "total_ops": summary["total_ops"],
                    "total_errors": summary["total_errors"],
                    "reconciliation": recon,
                },
                indent=2,
            ),
        )
        return 0
    finally:
        shutil.rmtree(bak_dir, ignore_errors=True)
        with psycopg.connect(pg_admin, autocommit=True) as conn:
            conn.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()", (db_name,))
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))


if __name__ == "__main__":
    raise SystemExit(main())
