"""Phase 13 — Measure real uvicorn TCP HTTP POST /webhook/truechoice ack latency on PG 17.12."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import psycopg
from psycopg import sql

REPO_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = REPO_ROOT / ".env.postgres.dev"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def main() -> int:
    env_cfg = dict(
        l.split("=", 1) for l in ENV_FILE.read_text(encoding="utf-8").splitlines() if "=" in l and not l.strip().startswith("#")
    )
    port_pg = int(os.environ.get("POSTGRES_STAGING_PORT", "5440"))
    db_name = "tc_p13_http_ack_test"
    pg_admin = f"postgresql://{env_cfg['POSTGRES_DEV_USER']}:{env_cfg['POSTGRES_DEV_PASSWORD']}@127.0.0.1:{port_pg}/postgres"
    dsn = f"postgresql://{env_cfg['POSTGRES_DEV_USER']}:{env_cfg['POSTGRES_DEV_PASSWORD']}@127.0.0.1:{port_pg}/{db_name}"

    with psycopg.connect(pg_admin, autocommit=True) as conn:
        conn.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()", (db_name,))
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))

    from app.storage.pg_migrations import run_pg_v2_migrations

    run_pg_v2_migrations(dsn)
    http_port = _free_port()
    proc_env = dict(os.environ)
    proc_env["ENV"] = "development"
    proc_env["DATABASE_BACKEND"] = "postgresql"
    proc_env["DATABASE_URL"] = dsn
    proc_env["SESSION_SECRET"] = "p13-http-ack-secret-xyz"
    proc_env["TRUECHOICE_WHATSAPP_APP_SECRET"] = "p13-wa-app-sec"
    proc_env["TRUECHOICE_WHATSAPP_TOKEN"] = "p13-wa-tok"
    proc_env["TRUECHOICE_WHATSAPP_VERIFY_TOKEN"] = "p13-wa-ver"
    proc_env["TRUECHOICE_DASHBOARD_PASSWORD"] = "p13-dash-pw"
    proc_env["TRUECHOICE_WHATSAPP_PHONE_NUMBER_ID"] = "111111111111111"

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(http_port), "--log-level", "warning"],
        cwd=str(REPO_ROOT),
        env=proc_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        base = f"http://127.0.0.1:{http_port}"
        deadline = time.perf_counter() + 25.0
        while time.perf_counter() < deadline:
            try:
                r = httpx.get(f"{base}/health", timeout=1.0)
                if r.status_code == 200:
                    break
            except Exception:
                time.sleep(0.25)
        else:
            raise RuntimeError("uvicorn failed to start in time")

        latencies: list[float] = []
        wh_secret = b"p13-wa-app-sec"
        with httpx.Client(timeout=5.0) as client:
            for i in range(25):
                body = json.dumps({
                    "entry": [{
                        "changes": [{
                            "field": "messages",
                            "value": {
                                "metadata": {"phone_number_id": "111111111111111"},
                                "messages": [{
                                    "from": f"9198472{i:05d}",
                                    "id": f"wamid_p13_ack_{i}",
                                    "timestamp": "1765440000",
                                    "type": "text",
                                    "text": {"body": "Hi Fortuner"},
                                }],
                            },
                        }],
                    }],
                }).encode()
                sig = "sha256=" + hmac.new(wh_secret, body, hashlib.sha256).hexdigest()
                t0 = time.perf_counter()
                resp = client.post(f"{base}/webhook/truechoice", content=body, headers={"x-hub-signature-256": sig})
                ms = round((time.perf_counter() - t0) * 1000.0, 2)
                assert resp.status_code == 200, f"Unexpected {resp.status_code}: {resp.text}"
                latencies.append(ms)

        s = sorted(latencies)
        out = {
            "samples": len(s),
            "p50_ms": s[len(s) // 2],
            "p95_ms": s[min(len(s) - 1, int(0.95 * len(s)))],
            "max_ms": max(s),
            "min_ms": min(s),
        }
        print("HTTP_ACK_OK:", json.dumps(out))
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        with psycopg.connect(pg_admin, autocommit=True) as conn:
            conn.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()", (db_name,))
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))


if __name__ == "__main__":
    raise SystemExit(main())
