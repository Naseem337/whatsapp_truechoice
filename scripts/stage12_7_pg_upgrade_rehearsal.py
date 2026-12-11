"""Stage 12.7 — PostgreSQL 17.2 -> 17.12 Minor-Version Upgrade & Rollback Rehearsal."""

from __future__ import annotations

import json
import os
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from psycopg import sql

from app.storage.models import Customer, Message
from app.storage.pg_backup import (
    create_encrypted_pg_backup,
    ensure_backup_role,
    generate_backup_key,
    restore_encrypted_pg_backup,
)
from app.storage.pg_migrations import run_pg_v2_migrations
from app.storage.pg_pool import assert_safe_test_target
from app.storage.pg_repo import PostgresRepository

REPO_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = REPO_ROOT / ".env.postgres.dev"


def _load_env() -> dict[str, str]:
    out: dict[str, str] = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _dsn(port: int, db: str, user: str, pw: str) -> str:
    return f"postgresql://{user}:{pw}@127.0.0.1:{port}/{db}"


def _recreate_db(port: int, db: str, user: str, pw: str) -> str:
    target = _dsn(port, db, user, pw)
    assert_safe_test_target(target, allow_destructive=True)
    with psycopg.connect(_dsn(port, "postgres", user, pw), autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()",
            (db,),
        )
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db)))
    return target


def _drop_db(port: int, db: str, user: str, pw: str) -> None:
    try:
        with psycopg.connect(_dsn(port, "postgres", user, pw), autocommit=True) as conn:
            conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid <> pg_backend_pid()",
                (db,),
            )
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db)))
    except Exception:
        pass


def main() -> int:
    env = _load_env()
    user = env["POSTGRES_DEV_USER"]
    pw = env["POSTGRES_DEV_PASSWORD"]
    dev_port = int(env.get("POSTGRES_DEV_PORT", "5439"))
    stg_port = int(os.environ.get("POSTGRES_STAGING_PORT", "5440"))

    src_db = "tc_s127_upg_src_test"
    dst_db = "tc_s127_upg_dst_test"
    rb_db = "tc_s127_upg_rb_test"
    bak_dir = REPO_ROOT / "data" / "_s127_tmp_upgrade_bak"
    bak_dir.mkdir(parents=True, exist_ok=True)
    bak_key = generate_backup_key()

    try:
        # 1. Pre-upgrade state on 17.2
        src_dsn = _recreate_db(dev_port, src_db, user, pw)
        run_pg_v2_migrations(src_dsn)
        ensure_backup_role(src_dsn, role_name="tc_backup_role", password="tc_bak_stg_pw")
        t0 = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)
        src_repo = PostgresRepository(src_dsn, lead_key_secret="s127-upg-sec", min_size=1, max_size=3)
        try:
            src_repo.save_customer(Customer("truechoice", "+919847033333", t0, name="PreUpgrade Customer"))
            src_repo.add_message(
                Message(
                    client_id="truechoice",
                    id="wamid_upg_1",
                    phone="+919847033333",
                    direction="in",
                    text="Swift enquiry",
                    ts=t0,
                    source="whatsapp",
                )
            )
        finally:
            src_repo.close()

        with psycopg.connect(src_dsn) as conn:
            pre_ver = str(conn.execute("SHOW server_version").fetchone()[0])
            pre_size = int(conn.execute("SELECT pg_database_size(current_database())").fetchone()[0])
            pre_tables = int(
                conn.execute("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='public'").fetchone()[0]
            )
            pre_indexes = int(conn.execute("SELECT COUNT(*) FROM pg_indexes WHERE schemaname='public'").fetchone()[0])
            pre_constraints = int(
                conn.execute("SELECT COUNT(*) FROM information_schema.table_constraints WHERE constraint_schema='public'").fetchone()[0]
            )
            pre_migs = conn.execute("SELECT version, name, checksum FROM pg_schema_migrations ORDER BY version").fetchall()

        t_bak0 = time.perf_counter()
        manifest = create_encrypted_pg_backup(
            src_dsn,
            bak_dir,
            encryption_key=bak_key,
            container_name="truechoice-postgres-dev",
            environment="staging-upgrade",
        )
        bak_ms = round((time.perf_counter() - t_bak0) * 1000, 2)

        # 2. Logical upgrade onto 17.12 staging container
        dst_dsn = _recreate_db(stg_port, dst_db, user, pw)
        ensure_backup_role(dst_dsn, role_name="tc_backup_role", password="tc_bak_stg_pw")
        t_upg0 = time.perf_counter()
        res_upg = restore_encrypted_pg_backup(
            manifest["path"],
            dst_dsn,
            encryption_key=bak_key,
            allow_destructive=True,
            current_app_dsn=src_dsn,
            container_name="truechoice-postgres-staging",
        )
        upg_ms = round((time.perf_counter() - t_upg0) * 1000, 2)

        # Create restricted tc_app_runtime on staging and verify privileges
        with psycopg.connect(dst_dsn, autocommit=True) as conn:
            exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname='tc_app_runtime'").fetchone()
            if not exists:
                conn.execute("CREATE ROLE tc_app_runtime WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD 'tc_rt_stg_pw'")
            conn.execute("GRANT USAGE ON SCHEMA public TO tc_app_runtime")
            conn.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO tc_app_runtime")
            conn.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO tc_app_runtime")

        rt_dsn = _dsn(stg_port, dst_db, "tc_app_runtime", "tc_rt_stg_pw")
        with psycopg.connect(rt_dsn) as rconn:
            post_ver = str(rconn.execute("SHOW server_version").fetchone()[0])
            post_tables = int(
                rconn.execute("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='public'").fetchone()[0]
            )
            post_indexes = int(rconn.execute("SELECT COUNT(*) FROM pg_indexes WHERE schemaname='public'").fetchone()[0])
            post_constraints = int(
                rconn.execute("SELECT COUNT(*) FROM information_schema.table_constraints WHERE constraint_schema='public'").fetchone()[0]
            )
            post_migs = rconn.execute("SELECT version, name, checksum FROM pg_schema_migrations ORDER BY version").fetchall()
            # Runtime role must NOT be allowed to DDL
            ddl_blocked = False
            try:
                rconn.execute("CREATE TABLE tc_illegal_ddl (id INT)")
            except psycopg.errors.InsufficientPrivilege:
                ddl_blocked = True
                rconn.rollback()
            assert ddl_blocked, "tc_app_runtime should not be able to CREATE TABLE"

        # Verify PostgresRepository works via tc_app_runtime on 17.12
        rt_repo = PostgresRepository(rt_dsn, lead_key_secret="s127-upg-sec", min_size=1, max_size=3)
        try:
            assert rt_repo.ping() is True
            assert rt_repo.get_customer("truechoice", "+919847033333").name == "PreUpgrade Customer"
            rt_repo.save_customer(Customer("truechoice", "+919847044444", t0, name="PostUpgrade 17.12 Write"))
            assert rt_repo.get_customer("truechoice", "+919847044444").name == "PostUpgrade 17.12 Write"
        finally:
            rt_repo.close()

        # Verify encrypted backup works on 17.12 staging
        post_bak = create_encrypted_pg_backup(
            _dsn(stg_port, dst_db, "tc_backup_role", "tc_bak_stg_pw"),
            bak_dir / "post1712",
            encryption_key=bak_key,
            container_name="truechoice-postgres-staging",
            environment="staging-17.12",
        )

        # 3. Rollback rehearsal:
        # Path A (Pre-write failure): preserved 17.2 source still intact with 1 customer
        src_repo_check = PostgresRepository(src_dsn, lead_key_secret="s127-upg-sec", min_size=1, max_size=2)
        try:
            assert src_repo_check.get_customer("truechoice", "+919847033333").name == "PreUpgrade Customer"
            assert src_repo_check.get_customer("truechoice", "+919847044444") is None
        finally:
            src_repo_check.close()

        # Path B (Post-write recovery): restore verified 17.12 backup (preserving PostUpgrade 17.12 Write) into clean target
        rb_dsn = _recreate_db(stg_port, rb_db, user, pw)
        t_rb0 = time.perf_counter()
        rb_res = restore_encrypted_pg_backup(
            post_bak["path"],
            rb_dsn,
            encryption_key=bak_key,
            allow_destructive=True,
            current_app_dsn=dst_dsn,
            container_name="truechoice-postgres-staging",
        )
        rb_ms = round((time.perf_counter() - t_rb0) * 1000, 2)
        rb_repo = PostgresRepository(rb_dsn, lead_key_secret="s127-upg-sec", min_size=1, max_size=2)
        try:
            assert rb_repo.get_customer("truechoice", "+919847044444").name == "PostUpgrade 17.12 Write"
        finally:
            rb_repo.close()

        out = {
            "measured_at": datetime.now(timezone.utc).isoformat(),
            "pre_upgrade_version": pre_ver,
            "post_upgrade_version": post_ver,
            "pre_size_bytes": pre_size,
            "pre_tables": pre_tables,
            "post_tables": post_tables,
            "pre_indexes": pre_indexes,
            "post_indexes": post_indexes,
            "pre_constraints": pre_constraints,
            "post_constraints": post_constraints,
            "migration_checksums_match": pre_migs == post_migs,
            "pre_upgrade_backup_ms": bak_ms,
            "logical_upgrade_restore_ms": upg_ms,
            "post_write_rollback_restore_ms": rb_ms,
            "runtime_role_ddl_blocked": ddl_blocked,
            "restore_ok": res_upg["ok"],
            "rollback_ok": rb_res["ok"],
        }
        (REPO_ROOT / "docs" / "phase12_7_pg_upgrade_metrics.json").write_text(
            json.dumps(out, indent=2) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(out, indent=2))
        return 0
    finally:
        _drop_db(dev_port, src_db, user, pw)
        _drop_db(stg_port, dst_db, user, pw)
        _drop_db(stg_port, rb_db, user, pw)
        import shutil

        shutil.rmtree(bak_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
