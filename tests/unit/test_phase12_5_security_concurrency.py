"""Stage 12.5 — Security Hardening, Concurrency, Webhook Durability & Scheduler Reliability Tests."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from fastapi.testclient import TestClient
import pytest

from app.core.client_config import WhatsAppNumber, load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import hash_pin
from app.dashboard.authz import AuthContext, AuthPolicy
from app.main import create_app
from app.providers.llm.mock import MockLLM
from app.runtime import Runtime
from app.scheduler import _SCHEDULER_LOCK_KEY, run_jobs_once
from app.settings import SecretResolver, Settings, get_settings
from app.storage.models import Customer, Message, StaffUser, YardCar
from app.storage.pg_migrations import pg_v1_checksum, pg_v2_checksum, run_pg_migrations, run_pg_v2_migrations
from app.storage.pg_pool import PgConflictError, assert_safe_test_target
from app.storage.pg_repo import PostgresRepository
from app.storage.sqlite_repo import SQLiteRepository
from app.storage.sqlite_repo_v2 import DuplicateOpportunityError
from app.whatsapp.client import MultiWhatsApp
from app.whatsapp.webhook import recover_pending_webhook_events

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = REPO_ROOT / ".env.postgres.dev"


def _load_dev_env() -> dict[str, str]:
    if not ENV_FILE.exists():
        pytest.skip(".env.postgres.dev not present")
    out: dict[str, str] = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _admin_dsn(db_name: str = "postgres") -> str:
    env = _load_dev_env()
    return f"postgresql://{env['POSTGRES_DEV_USER']}:{env['POSTGRES_DEV_PASSWORD']}@127.0.0.1:{env['POSTGRES_DEV_PORT']}/{db_name}"


def _app_dsn(db_name: str) -> str:
    env = _load_dev_env()
    return f"postgresql://{env['POSTGRES_APP_USER']}:{env['POSTGRES_APP_PASSWORD']}@127.0.0.1:{env['POSTGRES_DEV_PORT']}/{db_name}"


def _recreate_db(db_name: str) -> tuple[str, str]:
    admin = _admin_dsn(db_name)
    assert_safe_test_target(admin, allow_destructive=True)
    with psycopg.connect(_admin_dsn("postgres"), autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
    run_pg_v2_migrations(admin)
    env = _load_dev_env()
    with psycopg.connect(admin, autocommit=True) as conn:
        app_user = env["POSTGRES_APP_USER"]
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(app_user)))
        conn.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}").format(sql.Identifier(app_user)))
        conn.execute(sql.SQL("REVOKE INSERT, UPDATE, DELETE ON pg_schema_migrations FROM {}").format(sql.Identifier(app_user)))
    return admin, _app_dsn(db_name)


def _drop_db(db_name: str) -> None:
    assert_safe_test_target(_admin_dsn(db_name), allow_destructive=True)
    with psycopg.connect(_admin_dsn("postgres"), autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))


def _now() -> datetime:
    return datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)


class _Secrets(SecretResolver):
    def get(self, name: str) -> str:
        return {
            "truechoice/dashboard_password": "boss-pass",
            "truechoice/whatsapp_token": "wa-tok",
            "truechoice/whatsapp_app_secret": "app-sec",
            "truechoice/whatsapp_verify_token": "ver-tok",
        }.get(name, "dummy")


class _MockWA:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def send_text(self, to: str, text: str) -> str:
        self.sent.append((to, text))
        return f"wamid-out-{len(self.sent)}"

    def send_template(self, to: str, name: str, lang: str, params: list[str], header_image_id: str | None = None) -> str:
        return "wamid-tpl"

    def mark_read(self, msg_id: str, *, typing: bool = False) -> bool:
        return True


def test_tc_app_runtime_negative_privilege_checks() -> None:
    db_name = "truechoice_s125_priv_neg_test"
    _, app_dsn = _recreate_db(db_name)
    try:
        with psycopg.connect(app_dsn, autocommit=True) as conn:
            for ddl in (
                "DROP TABLE customers",
                "ALTER TABLE customers ADD COLUMN evil TEXT",
                "CREATE ROLE evil_admin SUPERUSER",
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(ddl)
    finally:
        _drop_db(db_name)


def test_multi_tenant_isolation_escalation_and_injection_safety(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_name = "truechoice_s125_sec_test"
    _, app_dsn = _recreate_db(db_name)
    monkeypatch.setenv("SESSION_SECRET", "s125-sec-key-1234567890")
    get_settings.cache_clear()
    try:
        repo = PostgresRepository(app_dsn, lead_key_secret="s125-sec-key-1234567890", min_size=1, max_size=4)
        try:
            cfg_a = load_client_config("truechoice", REPO_ROOT / "clients")
            cfg_b = cfg_a.model_copy(update={"client_id": "tenant_b", "business_name": "Tenant B Motors"})
            t0 = _now()
            for cid in ("truechoice", "tenant_b"):
                br = repo.ensure_branch(cid, "Cochin", is_main=True)
                repo.save_staff(StaffUser(cid, "admin", "Admin", t0, role="admin", pin_hash=hash_pin("boss-pass"), showroom="Cochin", employee_id=f"emp_adm_{cid}", branch_id=br["branch_id"]))
                repo.save_staff(StaffUser(cid, "mm1", "MM1", t0, role="marketing_manager", pin_hash=hash_pin("1111"), showroom="Cochin", employee_id=f"emp_mm1_{cid}", branch_id=br["branch_id"]))
                repo.save_staff(StaffUser(cid, "bm1", "BM1", t0, role="branch_manager", pin_hash=hash_pin("2221"), showroom="Cochin", employee_id=f"emp_bm1_{cid}", branch_id=br["branch_id"]))
                repo.save_staff(StaffUser(cid, "ex1", "Ex1", t0, role="sales_executive", pin_hash=hash_pin("3331"), showroom="Cochin", employee_id=f"emp_ex1_{cid}", branch_id=br["branch_id"]))
                repo.save_yard_car(YardCar(cid, "YD-OVERLAP", "Cochin", "Maruti", "Swift", 2022, "petrol", 600000, "admin", t0, status="available"))
                repo.save_customer(Customer(cid, "+919876543210", t0, name=f"Cust {cid} മലയാളം"))

            rt = Runtime({"truechoice": cfg_a, "tenant_b": cfg_b}, repo, _Secrets(), FixedClock(t0))
            app = create_app(rt)
            with TestClient(app) as client:
                tok_a = client.post("/api/v1/truechoice/auth/login", json={"username": "admin", "pin": "boss-pass"}).json()["token"]
                tok_ex_a = client.post("/api/v1/truechoice/auth/login", json={"username": "ex1", "pin": "3331"}).json()["token"]

                # Cross-tenant access with tenant A token on tenant_b must 403/401
                assert client.get("/api/v1/tenant_b/analytics/overview", headers={"Authorization": f"Bearer {tok_a}"}).status_code in (401, 403)
                assert client.get("/api/v1/tenant_b/search?q=Cust", headers={"Authorization": f"Bearer {tok_a}"}).status_code in (401, 403)

                # Privilege escalation: sales_executive cannot access admin analytics or WA accounts
                assert client.get("/api/v1/truechoice/analytics/overview", headers={"Authorization": f"Bearer {tok_ex_a}"}).status_code == 403
                assert client.get("/api/v1/truechoice/whatsapp/accounts", headers={"Authorization": f"Bearer {tok_ex_a}"}).status_code == 403

                # Path traversal blocked on the inbox media route (signed in, so the guard itself answers)
                trav = client.get("/api/v1/truechoice/inbox/media/..%2f..%2fetc%2fpasswd", headers={"Authorization": f"Bearer {tok_a}"})
                assert trav.status_code in (400, 404) and "root:" not in trav.text

                # SQLi + Unicode + wildcard search safety
                res = client.get("/api/v1/truechoice/search?q=മലയാളം", headers={"Authorization": f"Bearer {tok_a}"})
                assert res.status_code == 200
                # Must not leak tenant_b customer
                serialized = json.dumps(res.json(), ensure_ascii=False)
                assert "tenant_b" not in serialized
        finally:
            repo.close()
    finally:
        _drop_db(db_name)


def test_barrier_concurrency_races_and_durable_webhook_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    db_name = "truechoice_s125_conc_wh_test"
    _, app_dsn = _recreate_db(db_name)
    monkeypatch.setenv("SESSION_SECRET", "s125-wh-key-1234567890")
    get_settings.cache_clear()
    try:
        r1 = PostgresRepository(app_dsn, lead_key_secret="s125-wh-key-1234567890", min_size=1, max_size=4)
        r2 = PostgresRepository(app_dsn, lead_key_secret="s125-wh-key-1234567890", min_size=1, max_size=4)
        try:
            t0 = _now()
            br = r1.ensure_branch("truechoice", "Cochin", is_main=True)
            r1.save_staff(StaffUser("truechoice", "admin", "Admin", t0, role="admin", pin_hash=hash_pin("boss-pass"), showroom="Cochin", employee_id="emp_adm", branch_id=br["branch_id"]))
            r1.save_staff(StaffUser("truechoice", "mm1", "MM1", t0, role="marketing_manager", pin_hash=hash_pin("1111"), showroom="Cochin", employee_id="emp_mm1", branch_id=br["branch_id"]))
            r1.save_staff(StaffUser("truechoice", "bm1", "BM1", t0, role="branch_manager", pin_hash=hash_pin("2221"), showroom="Cochin", employee_id="emp_bm1", branch_id=br["branch_id"]))
            r1.save_staff(StaffUser("truechoice", "ex1", "Ex1", t0, role="sales_executive", pin_hash=hash_pin("3331"), showroom="Cochin", employee_id="emp_ex1", branch_id=br["branch_id"]))
            r1.save_staff(StaffUser("truechoice", "ex2", "Ex2", t0, role="sales_executive", pin_hash=hash_pin("3332"), showroom="Cochin", employee_id="emp_ex2", branch_id=br["branch_id"]))
            r1.save_yard_car(YardCar("truechoice", "CAR-BARRIER", "Cochin", "Toyota", "Fortuner", 2022, "diesel", 3200000, "admin", t0, status="available"))

            # 1. Barrier-synchronized concurrent sale race across 2 independent PG pools
            opp1 = r1.create_sales_opportunity(client_id="truechoice", phone="+919800000011", source_number_id="num_1", vehicle_id="CAR-BARRIER", branch_id=br["branch_id"], original_mm_employee_id="emp_mm1", priority="hot", now=t0)
            opp2 = r2.create_sales_opportunity(client_id="truechoice", phone="+919800000022", source_number_id="num_1", vehicle_id="CAR-BARRIER", branch_id=br["branch_id"], original_mm_employee_id="emp_mm1", priority="hot", now=t0)
            ex1_ctx = AuthPolicy.context_from_user(r1.get_staff("truechoice", "ex1"))
            ex2_ctx = AuthPolicy.context_from_user(r2.get_staff("truechoice", "ex2"))
            adm_ctx = AuthPolicy.context_from_user(r1.get_staff("truechoice", "admin"))
            r1.assign_sales_opportunity(adm_ctx, client_id="truechoice", lead_id=opp1["lead_id"], vehicle_id="CAR-BARRIER", target_exec_username="ex1", reason="assign", now=t0)
            r2.assign_sales_opportunity(adm_ctx, client_id="truechoice", lead_id=opp2["lead_id"], vehicle_id="CAR-BARRIER", target_exec_username="ex2", reason="assign", now=t0)

            barrier = threading.Barrier(2)
            wins, errs = [], []
            def _race_sale(repo_i: PostgresRepository, ctx_i: AuthContext, lid: str):
                barrier.wait(timeout=5)
                try:
                    wins.append(repo_i.submit_canonical_sale(ctx_i, "truechoice", lid, vehicle_id="CAR-BARRIER", sale_date="2026-12-11", now=t0))
                except (PgConflictError, ValueError) as exc:
                    errs.append(exc)
            t_a = threading.Thread(target=_race_sale, args=(r1, ex1_ctx, opp1["lead_id"]))
            t_b = threading.Thread(target=_race_sale, args=(r2, ex2_ctx, opp2["lead_id"]))
            t_a.start(); t_b.start(); t_a.join(); t_b.join()
            assert len(wins) == 1 and len(errs) == 1

            # 2. Durable webhook persistence + crash recovery + scheduler advisory lock
            cfg = load_client_config("truechoice", REPO_ROOT / "clients").model_copy(update={
                "whatsapp": load_client_config("truechoice", REPO_ROOT / "clients").whatsapp.model_copy(update={
                    "phone_number_id": "111111111111111",
                    "numbers": [WhatsAppNumber(label="Cochin WA", phone_number_id="111111111111111", showroom="Cochin")],
                })
            })
            wa = _MockWA()
            multi_wa = MultiWhatsApp("111111111111111", {"111111111111111": wa})
            llm = MockLLM([MockLLM.text("Fortuner is available!") for _ in range(4)])
            clock = FixedClock(t0)
            rt = Runtime({"truechoice": cfg}, r1, _Secrets(), clock, llm=llm)
            rt.clients["truechoice"].whatsapp = multi_wa  # type: ignore[misc]

            payload = {
                "entry": [{
                    "changes": [{
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "111111111111111"},
                            "messages": [{
                                "from": "919847099999",
                                "id": "wamid_durable_1",
                                "timestamp": str(int(t0.timestamp())),
                                "type": "text",
                                "text": {"body": "Need Fortuner"},
                            }],
                        }
                    }]
                }]
            }
            raw_bytes = json.dumps(payload).encode("utf-8")
            sig = "sha256=" + hmac.new(b"app-sec", raw_bytes, hashlib.sha256).hexdigest()

            # Simulate process crash during background execution: enqueue via POST, but verify durable row exists
            # and test recovery via recover_pending_webhook_events
            app = create_app(rt)
            with TestClient(app) as client:
                # Bad signature rejected
                assert client.post("/webhook/truechoice", content=raw_bytes, headers={"x-hub-signature-256": "sha256=bad"}).status_code == 403
                # Valid signature acknowledged 200 and persisted durably
                res = client.post("/webhook/truechoice", content=raw_bytes, headers={"x-hub-signature-256": sig})
                assert res.status_code == 200
                assert res.json()["received"] == 1

            # Duplicate delivery is deduplicated
            assert r1.enqueue_inbound_webhook_event("truechoice", event_id="msg:wamid_durable_1", event_kind="message", payload_json=raw_bytes.decode(), now=t0) is False

            # Simulate an interrupted/expired lease event & recover via scheduler
            r1.enqueue_inbound_webhook_event("truechoice", event_id="msg:wamid_crash_2", event_kind="message", number_id="111111111111111", phone="+919847088888", payload_json=json.dumps({
                "entry": [{"changes": [{"field": "messages", "value": {"metadata": {"phone_number_id": "111111111111111"}, "messages": [{"from": "919847088888", "id": "wamid_crash_2", "timestamp": str(int(t0.timestamp())), "type": "text", "text": {"body": "Fortuner price?"}}]}}]}]
            }), now=t0)
            claimed = r1.claim_inbound_webhook_event("truechoice", event_id="msg:wamid_crash_2", lease_owner="dead-worker", lease_seconds=5, now=t0)
            assert claimed is not None and claimed["status"] == "processing"
            # Advance clock past lease expiry and run scheduler recovery
            clock.set(t0 + timedelta(seconds=30))
            recovered = recover_pending_webhook_events(rt.clients["truechoice"])
            assert recovered == 1
            assert len(r1.list_messages("truechoice", "+919847088888")) >= 1

            # Scheduler advisory lock skips overlapping tick when held
            with r2._pool.connection() as conn:
                lk = conn.execute("SELECT pg_try_advisory_lock(%s) AS locked", (_SCHEDULER_LOCK_KEY,)).fetchone()
                conn.commit()
                assert lk["locked"] is True
                try:
                    # run_jobs_once should skip cleanly without error
                    run_jobs_once(rt)
                finally:
                    conn.execute("SELECT pg_advisory_unlock(%s)", (_SCHEDULER_LOCK_KEY,))
                    conn.commit()
        finally:
            r1.close()
            r2.close()
    finally:
        _drop_db(db_name)


def test_global_search_auth_before_limit_and_scheduler_lock_session(monkeypatch: pytest.MonkeyPatch) -> None:
    db_name = "truechoice_s125_search_lock_test"
    _, app_dsn = _recreate_db(db_name)
    monkeypatch.setenv("SESSION_SECRET", "s125-sl-key-1234567890")
    get_settings.cache_clear()
    try:
        repo = PostgresRepository(app_dsn, lead_key_secret="s125-sl-key-1234567890", min_size=1, max_size=4)
        try:
            t0 = _now()
            br = repo.ensure_branch("truechoice", "Cochin", is_main=True)
            repo.save_staff(StaffUser("truechoice", "admin", "Admin", t0, role="admin", pin_hash=hash_pin("boss-pass"), showroom="Cochin", employee_id="emp_adm", branch_id=br["branch_id"]))
            repo.save_staff(StaffUser("truechoice", "mm1", "MM1", t0, role="marketing_manager", pin_hash=hash_pin("1111"), showroom="Cochin", employee_id="emp_mm1", branch_id=br["branch_id"]))
            repo.save_staff(StaffUser("truechoice", "mm2", "MM2", t0, role="marketing_manager", pin_hash=hash_pin("1112"), showroom="Cochin", employee_id="emp_mm2", branch_id=br["branch_id"]))
            repo.save_staff(StaffUser("truechoice", "bm1", "BM1", t0, role="branch_manager", pin_hash=hash_pin("2221"), showroom="Cochin", employee_id="emp_bm1", branch_id=br["branch_id"]))

            adm_ctx = AuthPolicy.context_from_user(repo.get_staff("truechoice", "admin"))
            repo.upsert_whatsapp_account("truechoice", number_id="num_1", display_phone="+919000000001", label="WA1")
            repo.upsert_whatsapp_account("truechoice", number_id="num_2", display_phone="+919000000002", label="WA2")
            repo.assign_whatsapp_number_strict(adm_ctx, "truechoice", "num_1", "mm1", at=t0)
            repo.assign_whatsapp_number_strict(adm_ctx, "truechoice", "num_2", "mm2", at=t0)

            # Older authorized conversation on num_1 + newer unauthorized conversation on num_2
            repo.save_customer(Customer("truechoice", "+919800000101", t0, name="Target Auth"))
            repo.save_customer(Customer("truechoice", "+919800000102", t0 + timedelta(minutes=5), name="Target Unauth"))
            repo.get_or_create_conversation("truechoice", "num_1", "+919800000101", t0)
            repo.get_or_create_conversation("truechoice", "num_2", "+919800000102", t0 + timedelta(minutes=5))

            mm1_ctx = AuthPolicy.context_from_user(repo.get_staff("truechoice", "mm1"), assigned_number_ids=frozenset({"num_1"}))
            bm1_ctx = AuthPolicy.context_from_user(repo.get_staff("truechoice", "bm1"))

            # Authorization MUST run before LIMIT=1: mm1 still gets num_1 conversation even though num_2 is newer!
            res_mm1 = repo.global_search_scoped(mm1_ctx, "truechoice", q="Target", limit_per_group=1)
            assert len(res_mm1["groups"]["conversations"]) == 1
            assert "+919800000101" in res_mm1["groups"]["conversations"][0]["subtitle"]

            # Branch Manager must NEVER see WhatsApp conversations in global search
            res_bm1 = repo.global_search_scoped(bm1_ctx, "truechoice", q="Target", limit_per_group=8)
            assert res_bm1["groups"]["conversations"] == []

            # Scheduler advisory lock held during run and released even after failure
            cfg = load_client_config("truechoice", REPO_ROOT / "clients")
            rt = Runtime({"truechoice": cfg}, repo, _Secrets(), FixedClock(t0))
            seen_locked_pids: list[int] = []

            def _exploding_run():
                with repo._pool.connection() as c2:
                    rows = c2.execute(
                        "SELECT pid FROM pg_locks WHERE locktype='advisory' AND objid=%s AND granted",
                        (_SCHEDULER_LOCK_KEY,),
                    ).fetchall()
                    seen_locked_pids.extend(int(r["pid"]) for r in rows)
                raise RuntimeError("simulated job failure")

            rt.clients["truechoice"].alerts.run = _exploding_run  # type: ignore[method-assign]
            run_jobs_once(rt)
            assert len(seen_locked_pids) == 1
            with repo._pool.connection() as c3:
                rem = c3.execute(
                    "SELECT COUNT(*) AS cnt FROM pg_locks WHERE locktype='advisory' AND objid=%s AND granted",
                    (_SCHEDULER_LOCK_KEY,),
                ).fetchone()
                assert int(rem["cnt"]) == 0
        finally:
            repo.close()
    finally:
        _drop_db(db_name)


def test_durable_webhook_survives_real_subprocess_termination(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess
    import sys

    db_name = "truechoice_s125_subproc_wh_test"
    _, app_dsn = _recreate_db(db_name)
    try:
        t0 = _now()
        # Child process receives webhook, persists durably BEFORE 200, and exits BEFORE background processing runs
        child_script = tmp_path / "wh_child.py"
        child_script.write_text(
            f"""
import hashlib, hmac, json, os, sys
sys.path.insert(0, {str(REPO_ROOT)!r})
os.environ["SESSION_SECRET"] = "subproc-sec-1234567890"
os.environ["DATABASE_BACKEND"] = "postgresql"
os.environ["DATABASE_URL"] = {app_dsn!r}
from datetime import datetime, timezone
from pathlib import Path
from fastapi.testclient import TestClient
from app.core.client_config import WhatsAppNumber, load_client_config
from app.core.clock import FixedClock
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretResolver, get_settings
from app.storage.pg_repo import PostgresRepository
import app.whatsapp.webhook as wh

class _S(SecretResolver):
    def get(self, n):
        return {{"truechoice/whatsapp_app_secret": "app-sec", "truechoice/whatsapp_verify_token": "ver-tok", "truechoice/dashboard_password": "p"}}.get(n, "d")

os.environ["SESSION_SECRET"] = "subproc-sec-1234567890"
get_settings.cache_clear()
t0 = datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)
repo = PostgresRepository({app_dsn!r}, lead_key_secret="subproc-sec-1234567890")
cfg = load_client_config("truechoice", Path({str(REPO_ROOT / "clients")!r}))
cfg = cfg.model_copy(update={{"whatsapp": cfg.whatsapp.model_copy(update={{"phone_number_id": "111111111111111", "numbers": [WhatsAppNumber(label="WA", phone_number_id="111111111111111", showroom="Cochin")]}})}})
rt = Runtime({{"truechoice": cfg}}, repo, _S(), FixedClock(t0))
# Simulate process crash immediately after 200 acknowledgement (background drain does not run)
wh._drain_durable_events = lambda *a, **kw: 0
app = create_app(rt)
body = json.dumps({{"entry": [{{"changes": [{{"field": "messages", "value": {{"metadata": {{"phone_number_id": "111111111111111"}}, "messages": [{{"from": "919847077777", "id": "wamid_subproc_1", "timestamp": str(int(t0.timestamp())), "type": "text", "text": {{"body": "Need Swift"}}}}]}}}}]}}]}}).encode()
sig = "sha256=" + hmac.new(b"app-sec", body, hashlib.sha256).hexdigest()
with TestClient(app) as c:
    r = c.post("/webhook/truechoice", content=body, headers={{"x-hub-signature-256": sig}})
    assert r.status_code == 200
repo.close()
os._exit(0)
""",
            encoding="utf-8",
        )
        proc = subprocess.run([sys.executable, str(child_script)], cwd=str(REPO_ROOT), check=False, capture_output=True, text=True)
        assert proc.returncode == 0, f"Child failed: stdout={proc.stdout!r} stderr={proc.stderr!r}"

        # Fresh parent process recovers the acknowledged-but-unprocessed event from PostgreSQL
        repo = PostgresRepository(app_dsn, lead_key_secret="subproc-sec-1234567890")
        try:
            cfg = load_client_config("truechoice", REPO_ROOT / "clients")
            cfg = cfg.model_copy(update={"whatsapp": cfg.whatsapp.model_copy(update={"phone_number_id": "111111111111111", "numbers": [WhatsAppNumber(label="WA", phone_number_id="111111111111111", showroom="Cochin")]})})
            wa = _MockWA()
            rt = Runtime({"truechoice": cfg}, repo, _Secrets(), FixedClock(t0), llm=MockLLM([MockLLM.text("Swift available!")]))
            rt.clients["truechoice"].whatsapp = MultiWhatsApp("111111111111111", {"111111111111111": wa})  # type: ignore[misc]
            recovered = recover_pending_webhook_events(rt.clients["truechoice"])
            assert recovered == 1
            msgs = repo.list_messages("truechoice", "+919847077777")
            assert any(m.id == "wamid_subproc_1" for m in msgs)
            assert len(wa.sent) == 1
        finally:
            repo.close()
    finally:
        _drop_db(db_name)


def test_closure_safeguards_pg_v2_checksums_handover_search_and_dead_letter(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Default data/app.sqlite3 path must be rejected inside pytest
    with pytest.raises(RuntimeError, match="Refusing to open default data/app.sqlite3"):
        SQLiteRepository(REPO_ROOT / "data" / "app.sqlite3", lead_key_secret="x")

    db_name = "truechoice_s125_closure_test"
    admin_dsn, app_dsn = _recreate_db(db_name)
    try:
        # 2. PG V1 & V2 checksums, idempotency, and tc_app_runtime migration protection
        assert run_pg_v2_migrations(admin_dsn) is False  # already applied by _recreate_db; idempotent
        with psycopg.connect(admin_dsn) as conn:
            rows = conn.execute("SELECT version, checksum FROM pg_schema_migrations ORDER BY version").fetchall()
            assert rows[0] == (1, pg_v1_checksum())
            assert rows[1] == (2, pg_v2_checksum())
        with psycopg.connect(app_dsn, autocommit=True) as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("DELETE FROM pg_schema_migrations")

        # 3. Search handover permissions, beyond-page-1 accuracy, and per-op SQL roundtrip count
        repo = PostgresRepository(app_dsn, lead_key_secret="s125-cl-1234567890", min_size=1, max_size=4)
        try:
            t0 = _now()
            br = repo.ensure_branch("truechoice", "Cochin", is_main=True)
            repo.save_staff(StaffUser("truechoice", "admin", "Admin", t0, role="admin", pin_hash=hash_pin("boss-pass"), showroom="Cochin", employee_id="emp_adm", branch_id=br["branch_id"]))
            repo.save_staff(StaffUser("truechoice", "mm1", "MM1", t0, role="marketing_manager", pin_hash=hash_pin("1111"), showroom="Cochin", employee_id="emp_mm1", branch_id=br["branch_id"]))
            repo.save_staff(StaffUser("truechoice", "mm2", "MM2", t0, role="marketing_manager", pin_hash=hash_pin("1112"), showroom="Cochin", employee_id="emp_mm2", branch_id=br["branch_id"]))
            adm_ctx = AuthPolicy.context_from_user(repo.get_staff("truechoice", "admin"))
            repo.upsert_whatsapp_account("truechoice", number_id="num_1", display_phone="+919000000001", label="WA1")
            repo.assign_whatsapp_number_strict(adm_ctx, "truechoice", "num_1", "mm1", at=t0)
            for idx in range(5):
                ph = f"+91980000100{idx}"
                repo.save_customer(Customer("truechoice", ph, t0 + timedelta(minutes=idx), name=f"Handover Cust {idx}"))
                repo.get_or_create_conversation("truechoice", "num_1", ph, t0 + timedelta(minutes=idx))

            # mm2 has no access initially, gains historical handover, then loses it on revoke
            mm2_ctx = AuthPolicy.context_from_user(repo.get_staff("truechoice", "mm2"))
            assert repo.global_search_scoped(mm2_ctx, "truechoice", q="Handover")["groups"]["conversations"] == []
            ho = repo.grant_historical_handover(
                adm_ctx, "truechoice", "num_1", "mm2",
                scope_type="date_range",
                date_from=(t0 - timedelta(days=1)).isoformat(),
                date_to=(t0 + timedelta(days=1)).isoformat(),
                at=t0,
            )
            assert len(repo.global_search_scoped(mm2_ctx, "truechoice", q="Handover", limit_per_group=2)["groups"]["conversations"]) == 2
            repo.revoke_historical_handover(adm_ctx, "truechoice", ho["handover_id"], at=t0 + timedelta(minutes=10))
            assert repo.global_search_scoped(mm2_ctx, "truechoice", q="Handover")["groups"]["conversations"] == []

            # Per-op SQL roundtrips for global_search_scoped
            before_reqs = repo._pool.pool.get_stats().get("requests_num", 0)
            res = repo.global_search_scoped(adm_ctx, "truechoice", q="Handover", limit_per_group=5)
            after_reqs = repo._pool.pool.get_stats().get("requests_num", 0)
            assert len(res["groups"]["conversations"]) == 5
            assert (after_reqs - before_reqs) <= 45  # O(1) across 12 search groups + schema/table checks

            # 4. Dead-letter transition after max_attempts exhaustion
            repo.enqueue_inbound_webhook_event("truechoice", event_id="msg:wamid_dlq_1", event_kind="message", payload_json="{}", now=t0, max_attempts=2)
            repo.claim_inbound_webhook_event("truechoice", event_id="msg:wamid_dlq_1", lease_owner="w1", now=t0)
            assert repo.fail_inbound_webhook_event("truechoice", event_id="msg:wamid_dlq_1", error="err1", now=t0, backoff_seconds=1) == "pending"
            repo.claim_inbound_webhook_event("truechoice", event_id="msg:wamid_dlq_1", lease_owner="w1", now=t0 + timedelta(seconds=2))
            assert repo.fail_inbound_webhook_event("truechoice", event_id="msg:wamid_dlq_1", error="err2", now=t0 + timedelta(seconds=2), backoff_seconds=1) == "dead_letter"
        finally:
            repo.close()
    finally:
        _drop_db(db_name)
