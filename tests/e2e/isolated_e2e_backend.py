"""Isolated temporary V7 backend for Playwright E2E verification (Phase 5.1 + Phase 6)."""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg
from psycopg import sql
import uvicorn

from app.core.client_config import WhatsAppNumber, load_client_config
from app.core.clock import FixedClock
from app.dashboard.auth import hash_pin
from app.dashboard.authz import AuthPolicy
from app.main import create_app
from app.providers.llm.mock import MockLLM
from app.runtime import Runtime
from app.settings import SecretResolver, get_settings
from app.storage.migrations_v2 import run_v2_migrations
from app.storage.migrations_v3 import run_v3_migrations
from app.storage.migrations_v4 import run_v4_migrations
from app.storage.migrations_v5 import run_v5_migrations
from app.storage.migrations_v6 import run_v6_migrations
from app.storage.migrations_v7 import run_v7_migrations
from app.storage.migrations_v8 import run_v8_migrations
from app.storage.migrations_v9 import run_v9_migrations
from app.storage.migrations_v10 import run_v10_migrations
from app.storage.migrations_v11 import run_v11_migrations
from app.storage.migrations_v12 import run_v12_migrations
from app.storage.models import Customer, Enquiry, Requirement, StaffUser, YardCar
from app.storage.sqlite_repo import SQLiteRepository
from app.whatsapp.client import MultiWhatsApp
from app.whatsapp.parse import InboundMessage

CID = "truechoice"
NUM_A = "111111111111111"
NUM_B = "222222222222222"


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
        return "wamid-mock-txt"

    def send_template(self, to: str, name: str, lang: str, params: list[str], header_image_id: str | None = None) -> str:
        return "wamid-mock-tpl"

    def mark_read(self, msg_id: str, *, typing: bool = False) -> bool:
        return True


def _build_pg_e2e_repo(repo_root: Path) -> tuple[Any, str, int]:
    from app.storage.pg_migrations import run_pg_migrations
    from app.storage.pg_pool import assert_safe_test_target
    from app.storage.pg_repo import PostgresRepository

    env_file = repo_root / ".env.postgres.dev"
    env: dict[str, str] = {}
    for line in env_file.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()

    db_name = "truechoice_e2e_isolated_test"
    port = os.environ.get("POSTGRES_DEV_PORT") or env["POSTGRES_DEV_PORT"]
    pg_admin = f"postgresql://{env['POSTGRES_DEV_USER']}:{env['POSTGRES_DEV_PASSWORD']}@127.0.0.1:{port}/postgres"
    admin_dsn = f"postgresql://{env['POSTGRES_DEV_USER']}:{env['POSTGRES_DEV_PASSWORD']}@127.0.0.1:{port}/{db_name}"
    app_dsn = f"postgresql://{env['POSTGRES_APP_USER']}:{env['POSTGRES_APP_PASSWORD']}@127.0.0.1:{port}/{db_name}"
    assert_safe_test_target(admin_dsn, allow_destructive=True)
    with psycopg.connect(pg_admin, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
    run_pg_migrations(admin_dsn)
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        app_user = env["POSTGRES_APP_USER"]
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(app_user)))
        conn.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}").format(sql.Identifier(app_user)))
    repo = PostgresRepository(app_dsn, lead_key_secret="isolated-e2e-secret", min_size=1, max_size=5)
    return repo, f"postgresql://***@127.0.0.1:{port}/{db_name}", repo.schema_version()


def main() -> None:
    backend = (os.environ.get("E2E_BACKEND") or "sqlite").strip().lower()
    if backend not in ("sqlite", "postgresql"):
        raise ValueError(f"Unsupported E2E_BACKEND={backend!r}")
    tmp_dir = Path(tempfile.mkdtemp(prefix="tc_e2e_"))
    db_path = tmp_dir / "isolated_e2e.sqlite3"
    os.environ["SESSION_SECRET"] = "isolated-e2e-secret"
    os.environ["TRUECHOICE_INVENTORY_ADAPTER"] = "mock"
    get_settings.cache_clear()

    now = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
    if backend == "postgresql":
        repo, sanitized_db, schema_ver = _build_pg_e2e_repo(Path(__file__).resolve().parents[2])
    else:
        repo = SQLiteRepository(db_path, lead_key_secret="isolated-e2e-secret")
        sanitized_db = f"sqlite:///{db_path}"
        schema_ver = 12

    repo.save_staff(StaffUser(CID, "admin", "Admin", now, role="admin", pin_hash=hash_pin("boss-pass"), showroom="Makkaraparamba"))
    repo.save_staff(StaffUser(CID, "mm_arun", "Arun MM", now, role="marketing_manager", pin_hash=hash_pin("1111"), showroom="Makkaraparamba", phone="+919000000101"))
    repo.save_staff(StaffUser(CID, "mm_maya", "Maya MM", now, role="marketing_manager", pin_hash=hash_pin("1112"), showroom="Makkaraparamba", phone="+919000000102"))
    repo.save_staff(StaffUser(CID, "bm_cochin", "Binu BM", now, role="branch_manager", pin_hash=hash_pin("2221"), showroom="Cochin", phone="+919000000201"))
    repo.save_staff(StaffUser(CID, "bm_calicut", "Kiran BM", now, role="branch_manager", pin_hash=hash_pin("2222"), showroom="Calicut", phone="+919000000202"))
    repo.save_staff(StaffUser(CID, "exec_rahul", "Rahul Exec", now, role="sales_executive", pin_hash=hash_pin("3331"), showroom="Cochin", phone="+919000000301"))
    repo.save_staff(StaffUser(CID, "exec_nikhil", "Nikhil Exec", now, role="sales_executive", pin_hash=hash_pin("3332"), showroom="Cochin", phone="+919000000302"))
    repo.save_staff(StaffUser(CID, "exec_calicut", "Saju Exec", now, role="sales_executive", pin_hash=hash_pin("3333"), showroom="Calicut", phone="+919000000303"))

    if backend == "sqlite":
        repo.close()
        run_v2_migrations(db_path)
        run_v3_migrations(db_path)
        run_v4_migrations(db_path)
        run_v5_migrations(db_path)
        run_v6_migrations(db_path)
        run_v7_migrations(db_path)
        run_v8_migrations(db_path)
        run_v9_migrations(db_path)
        run_v10_migrations(db_path)
        run_v11_migrations(db_path)
        run_v12_migrations(db_path)
        repo = SQLiteRepository(db_path, lead_key_secret="isolated-e2e-secret")

    with repo._lock:
        for nid, label in ((NUM_A, "Cochin WA"), (NUM_B, "Calicut WA")):
            repo._connection.execute(
                """INSERT INTO whatsapp_accounts (
                    client_id, number_id, phone_number_id, display_phone, label, branch_id, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, '', 'active', ?, ?) ON CONFLICT (client_id, number_id) DO NOTHING""",
                (CID, nid, nid, nid, label, now.isoformat(), now.isoformat()),
            )
        repo._connection.commit()

    print(
        "E2E_BACKEND_IDENTITY:",
        json.dumps({
            "selected_backend": backend,
            "repository_type": type(repo).__name__,
            "sanitized_db": sanitized_db,
            "schema_version": schema_ver,
            "app_instance_id": uuid.uuid4().hex[:12],
        }),
        flush=True,
    )

    admin_ctx = AuthPolicy.context_from_user(StaffUser(CID, "admin", "Admin", now, role="admin"))
    repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_A, "mm_arun", at=now)
    repo.assign_whatsapp_number_strict(admin_ctx, CID, NUM_B, "mm_maya", at=now)

    repo.save_yard_car(YardCar(CID, "YD-FORT-1", "Cochin", "Toyota", "Fortuner", 2022, "diesel", 3200000, "admin", now, variant="4x4 AT", status="available"))
    repo.save_yard_car(YardCar(CID, "YD-CITY-5", "Cochin", "Honda", "City", 2022, "petrol", 1150000, "admin", now, variant="ZX CVT", status="available"))
    repo.save_yard_car(YardCar(CID, "YD-CRETA-2", "Calicut", "Hyundai", "Creta", 2023, "petrol", 1550000, "admin", now, variant="SX", status="available"))
    repo.save_yard_car(YardCar(CID, "YD-RES-3", "Cochin", "Maruti", "Swift", 2022, "petrol", 650000, "admin", now, status="reserved"))
    repo.save_yard_car(YardCar(CID, "YD-SOLD-4", "Cochin", "Tata", "Nexon", 2021, "petrol", 850000, "admin", now, status="sold"))

    p1 = "+919847011111"
    p2 = "+919847022222"
    p3 = "+919847033333"
    repo.save_customer(Customer(CID, p1, now, name="Rashed Buyer", consent=True, last_inbound_at=now))
    repo.save_customer(Customer(CID, p2, now, name="Anitha Warm", consent=True, last_inbound_at=now))
    repo.save_customer(Customer(CID, p3, now, name="Kiran Cold", consent=True, last_inbound_at=now))
    repo.create_requirement(Requirement(CID, p1, now, now + timedelta(days=30), make="Toyota", model="Fortuner", budget_max=3500000, fuel="diesel", number_id=NUM_A))
    repo.create_enquiry(Enquiry(CID, p1, now, name="Rashed Buyer", interest="callback for Fortuner", budget=3500000, number_id=NUM_A))

    cfg = load_client_config(CID, Path("clients")).model_copy(update={
        "whatsapp": load_client_config(CID, Path("clients")).whatsapp.model_copy(update={
            "phone_number_id": NUM_A,
            "numbers": [
                WhatsAppNumber(label="Cochin WA", phone_number_id=NUM_A, showroom="Cochin"),
                WhatsAppNumber(label="Calicut WA", phone_number_id=NUM_B, showroom="Calicut"),
            ],
        })
    })
    multi_wa = MultiWhatsApp(NUM_A, {NUM_A: _MockWA(), NUM_B: _MockWA()})
    llm = MockLLM([MockLLM.text("Hello! Let me help you.") for _ in range(10)])
    rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(now), llm=llm)
    rt.clients[CID].whatsapp = multi_wa  # type: ignore[misc]
    router = rt.clients[CID].router

    with multi_wa.use(NUM_A):
        router.handle(InboundMessage("m-hot", p1, "text", now, "Need Fortuner today urgent", number_id=NUM_A))
        router.handle(InboundMessage("m-warm", p2, "text", now + timedelta(seconds=2), "Looking next month", number_id=NUM_A))
    with multi_wa.use(NUM_B):
        router.handle(InboundMessage("m-cold", p3, "text", now + timedelta(seconds=3), "Hi", number_id=NUM_B))

    app = create_app(rt)
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")


if __name__ == "__main__":
    main()
