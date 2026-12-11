"""Stage 12.5 — Reproducible PostgreSQL Load, Concurrency, EXPLAIN ANALYZE & Endurance Benchmark."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import statistics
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
from app.dashboard.authz import AuthPolicy
from app.main import create_app
from app.providers.llm.mock import MockLLM
from app.runtime import Runtime
from app.settings import SecretResolver, get_settings
from app.storage.models import StaffUser, YardCar
from app.storage.pg_migrations import run_pg_v2_migrations
from app.storage.pg_pool import assert_safe_test_target
from app.storage.pg_repo import PostgresRepository
from app.whatsapp.client import MultiWhatsApp

REPO_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = REPO_ROOT / ".env.postgres.dev"
OUT_PATH = REPO_ROOT / "docs" / "phase12_5_benchmark_results.json"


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
        return "wamid-bench-out"

    def send_template(self, to: str, name: str, lang: str, params: list[str], header_image_id: str | None = None) -> str:
        return "wamid-bench-tpl"

    def mark_read(self, msg_id: str, *, typing: bool = False) -> bool:
        return True


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return round(s[idx], 2)


def _seed_messages(admin_dsn: str, total_msgs: int, offset: int = 0) -> None:
    t0 = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)
    with psycopg.connect(admin_dsn, autocommit=False) as conn:
        with conn.cursor() as cur:
            # Seed customers & conversations first if offset == 0
            if offset == 0:
                custs = [
                    ("truechoice", f"+9198470{i:05d}", (t0 + timedelta(seconds=i)).isoformat(), f"Bench Cust {i}", "en", 1, 0, "111111111111111")
                    for i in range(2000)
                ]
                cur.executemany(
                    "INSERT INTO customers (client_id, phone, created_at, name, language, consent, bot_paused, number_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    custs,
                )
                convs = [
                    ("truechoice", f"conv_bench_{i}", "111111111111111", "", f"+9198470{i:05d}", 0, (t0 + timedelta(seconds=i)).isoformat(), "resolved", t0.isoformat(), t0.isoformat())
                    for i in range(2000)
                ]
                cur.executemany(
                    "INSERT INTO whatsapp_conversations (client_id, conversation_id, number_id, customer_id, phone, bot_paused, last_inbound_at, attribution_status, created_at, updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    convs,
                )
            batch = []
            for idx in range(offset, total_msgs):
                c_idx = idx % 2000
                ts = (t0 + timedelta(seconds=idx)).isoformat()
                batch.append((
                    "truechoice", f"m_bench_{idx}", f"+9198470{c_idx:05d}",
                    "in" if idx % 2 == 0 else "out",
                    f"Benchmark message {idx} Fortuner Cochin",
                    ts, "whatsapp", "{}", "111111111111111", f"conv_bench_{c_idx}", "resolved",
                ))
                if len(batch) >= 5000:
                    cur.executemany(
                        "INSERT INTO messages (client_id, id, phone, direction, text, ts, source, meta, number_id, conversation_id, number_attribution_status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                        batch,
                    )
                    batch.clear()
            if batch:
                cur.executemany(
                    "INSERT INTO messages (client_id, id, phone, direction, text, ts, source, meta, number_id, conversation_id, number_attribution_status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    batch,
                )
        conn.commit()


def _run_explains(admin_dsn: str) -> dict[str, Any]:
    queries = {
        "messages_page": (
            "EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) "
            "SELECT * FROM messages WHERE client_id=%s AND phone=%s ORDER BY ts DESC LIMIT 50",
            ("truechoice", "+919847000010"),
        ),
        "conv_messages": (
            "EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) "
            "SELECT * FROM messages WHERE client_id=%s AND conversation_id=%s ORDER BY ts DESC LIMIT 50",
            ("truechoice", "conv_bench_10"),
        ),
        "opps_by_branch_status": (
            "EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) "
            "SELECT * FROM sales_opportunities WHERE client_id=%s AND branch_id=%s AND status=%s ORDER BY updated_at DESC LIMIT 25",
            ("truechoice", "br_cochin", "assigned"),
        ),
        "notifications_unread": (
            "EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) "
            "SELECT * FROM notifications WHERE client_id=%s AND recipient_employee_id=%s AND is_read=0 ORDER BY created_at DESC LIMIT 25",
            ("truechoice", "emp_ex1"),
        ),
    }
    out: dict[str, Any] = {}
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute("ANALYZE")
        for name, (q, params) in queries.items():
            lines = [r[0] for r in conn.execute(q, params).fetchall()]
            exec_line = next((l for l in lines if "Execution Time:" in l), "")
            uses_index = any(("Index Scan" in l or "Index Only Scan" in l or "Bitmap Index Scan" in l) for l in lines)
            out[name] = {"uses_index": uses_index, "execution_time": exec_line.strip(), "plan_head": lines[:5]}
    return out


def _run_load_level(app: Any, tok: str, concurrency: int, ops_per_worker: int, *, wh_secret: bytes) -> dict[str, Any]:
    latencies: list[float] = []
    ok = 0
    err = 0
    t_start = time.perf_counter()

    def _worker(wid: int) -> tuple[list[float], int, int]:
        local_lat: list[float] = []
        l_ok = 0
        l_err = 0
        with TestClient(app) as client:
            hdrs = {"Authorization": f"Bearer {tok}"}
            for step in range(ops_per_worker):
                t0 = time.perf_counter()
                kind = step % 5
                try:
                    if kind == 0:
                        r = client.get("/api/v1/truechoice/auth/me", headers=hdrs)
                    elif kind == 1:
                        r = client.get("/api/v1/truechoice/notifications/summary", headers=hdrs)
                    elif kind == 2:
                        r = client.get("/api/v1/truechoice/search?q=Bench", headers=hdrs)
                    elif kind == 3:
                        r = client.get("/api/v1/truechoice/analytics/overview", headers=hdrs)
                    else:
                        msg_id = f"wamid_load_{concurrency}_{wid}_{step}"
                        body = json.dumps({
                            "entry": [{"changes": [{"field": "messages", "value": {
                                "metadata": {"phone_number_id": "111111111111111"},
                                "messages": [{"from": f"9198470{(wid * 10 + step) % 2000:05d}", "id": msg_id, "timestamp": "1765440000", "type": "text", "text": {"body": "Hi Fortuner"}}],
                            }}]}]
                        }).encode()
                        sig = "sha256=" + hmac.new(wh_secret, body, hashlib.sha256).hexdigest()
                        r = client.post("/webhook/truechoice", content=body, headers={"x-hub-signature-256": sig})
                    if r.status_code < 400:
                        l_ok += 1
                    else:
                        l_err += 1
                except Exception:
                    l_err += 1
                local_lat.append((time.perf_counter() - t0) * 1000.0)
        return local_lat, l_ok, l_err

    with ThreadPoolExecutor(max_workers=concurrency) as ex:
        futs = [ex.submit(_worker, w) for w in range(concurrency)]
        for f in as_completed(futs):
            ll, lo, le = f.result()
            latencies.extend(ll)
            ok += lo
            err += le
    dur = time.perf_counter() - t_start
    total = ok + err
    return {
        "concurrency": concurrency,
        "total_ops": total,
        "ok": ok,
        "errors": err,
        "duration_s": round(dur, 3),
        "rps": round(total / max(dur, 0.001), 2),
        "p50_ms": _pct(latencies, 50),
        "p95_ms": _pct(latencies, 95),
        "p99_ms": _pct(latencies, 99),
    }


def main() -> None:
    db_name = "truechoice_s125_perf_test"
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

        os.environ["SESSION_SECRET"] = "s125-bench-sec-1234567890"
        get_settings.cache_clear()

        t0 = datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)
        repo = PostgresRepository(app_dsn, lead_key_secret="s125-bench-sec-1234567890", min_size=2, max_size=10)
        br = repo.ensure_branch("truechoice", "Cochin", is_main=True)
        repo.save_staff(StaffUser("truechoice", "admin", "Admin", t0, role="admin", pin_hash=hash_pin("boss-pass"), showroom="Cochin", employee_id="emp_adm", branch_id=br["branch_id"]))
        repo.save_yard_car(YardCar("truechoice", "YD-B-1", "Cochin", "Toyota", "Fortuner", 2022, "diesel", 3200000, "admin", t0, status="available"))

        # Stage 1: 10,000 messages
        t_seed10 = time.perf_counter()
        _seed_messages(admin_dsn, 10_000, 0)
        seed10_s = round(time.perf_counter() - t_seed10, 2)
        explain_10k = _run_explains(admin_dsn)

        # Stage 2: 100,000 messages
        t_seed100 = time.perf_counter()
        _seed_messages(admin_dsn, 100_000, 10_000)
        seed100_s = round(time.perf_counter() - t_seed100, 2)
        explain_100k = _run_explains(admin_dsn)

        cfg = load_client_config("truechoice", REPO_ROOT / "clients").model_copy(update={
            "whatsapp": load_client_config("truechoice", REPO_ROOT / "clients").whatsapp.model_copy(update={
                "phone_number_id": "111111111111111",
                "numbers": [WhatsAppNumber(label="Cochin WA", phone_number_id="111111111111111", showroom="Cochin")],
            })
        })
        rt = Runtime({"truechoice": cfg}, repo, _Secrets(), FixedClock(t0), llm=MockLLM([MockLLM.text("Available!") for _ in range(2000)]))
        rt.clients["truechoice"].whatsapp = MultiWhatsApp("111111111111111", {"111111111111111": _MockWA()})  # type: ignore[misc]
        app = create_app(rt)

        with TestClient(app) as client:
            tok = client.post("/api/v1/truechoice/auth/login", json={"username": "admin", "pin": "boss-pass"}).json()["token"]

        levels = []
        for conc, ops in ((1, 25), (5, 20), (10, 15), (25, 10), (50, 8)):
            levels.append(_run_load_level(app, tok, conc, ops, wh_secret=b"app-sec"))

        # Bounded endurance run (15s at 10 workers)
        endurance_start = time.perf_counter()
        endurance_rounds = []
        while time.perf_counter() - endurance_start < 15.0:
            endurance_rounds.append(_run_load_level(app, tok, 10, 10, wh_secret=b"app-sec"))
        endurance_dur = round(time.perf_counter() - endurance_start, 2)

        with psycopg.connect(admin_dsn) as conn:
            db_bytes = conn.execute("SELECT pg_database_size(current_database())").fetchone()[0]
            msg_count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            wh_count = conn.execute("SELECT COUNT(*) FROM inbound_webhook_events").fetchone()[0]

        pool_stats = repo._pool.pool.get_stats()
        repo.close()

        results = {
            "dataset": {"messages_seeded": 100_000, "messages_final": msg_count, "webhook_events": wh_count, "db_size_bytes": db_bytes, "seed10_s": seed10_s, "seed100_s": seed100_s},
            "explain_10k": explain_10k,
            "explain_100k": explain_100k,
            "progressive_load": levels,
            "endurance": {
                "duration_s": endurance_dur,
                "rounds": len(endurance_rounds),
                "total_ops": sum(r["total_ops"] for r in endurance_rounds),
                "total_errors": sum(r["errors"] for r in endurance_rounds),
                "avg_rps": round(statistics.mean(r["rps"] for r in endurance_rounds), 2),
                "max_p95_ms": max(r["p95_ms"] for r in endurance_rounds),
            },
            "pool_stats_after": pool_stats,
        }
        OUT_PATH.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print("BENCHMARK_OK:", json.dumps({k: v for k, v in results.items() if k in ("dataset", "progressive_load", "endurance")}, indent=2))
    finally:
        with psycopg.connect(pg_admin, autocommit=True) as conn:
            conn.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()", (db_name,))
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))


if __name__ == "__main__":
    main()
