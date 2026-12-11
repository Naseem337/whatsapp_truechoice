"""Phase 3 runtime authorization, tenant/branch/lead isolation, and WhatsApp isolation tests."""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.agent.confirmation import resolve_pending
from app.agent.tools import ToolContext, _hold_for_voice
from app.core.client_config import load_client_config
from app.dashboard.auth import Sessions, hash_pin
from app.dashboard.authz import CANONICAL_ROLES, UNRESOLVED_NUMBER_ID, AuthPolicy, normalize_role
from app.dashboard.exports import export_phone
from app.dashboard.inbox import InboxService, PermissionDeniedError
from app.dashboard.service import DashboardError, DashboardService
from app.storage.migrations_v2 import run_v2_migrations
from app.storage.migrations_v3 import run_v3_migrations
from app.storage.models import Message, PendingAction, Rating, StaffUser
from app.storage.sqlite_repo import SQLiteRepository
from app.storage.sqlite_repo_v2 import SchemaNotMigratedError
from app.whatsapp.client import MultiWhatsApp, WhatsAppError


def _now() -> datetime:
    return datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


def _setup_migrated_repo(tmp_path: Path) -> tuple[Path, SQLiteRepository]:
    db_path = tmp_path / "phase3.sqlite3"
    repo = SQLiteRepository(db_path, lead_key_secret="phase3-secret")
    now = _now()
    for cid in ("tenant_a", "tenant_b"):
        repo.save_staff(StaffUser(cid, "mm_1", "MM One", now, role="marketing_manager", pin_hash=hash_pin("1234"), showroom="BranchA", phone="+919000000001"))
        repo.save_staff(StaffUser(cid, "mm_2", "MM Two", now, role="marketing_manager", pin_hash=hash_pin("1234"), showroom="BranchB", phone="+919000000002"))
        repo.save_staff(StaffUser(cid, "bm_a", "BM A", now, role="branch_manager", pin_hash=hash_pin("1234"), showroom="BranchA"))
        repo.save_staff(StaffUser(cid, "bm_b", "BM B", now, role="branch_manager", pin_hash=hash_pin("1234"), showroom="BranchB"))
        repo.save_staff(StaffUser(cid, "bm_nobranch", "BM NoBranch", now, role="branch_manager", pin_hash=hash_pin("1234"), showroom=""))
        repo.save_staff(StaffUser(cid, "exec_a1", "Exec A1", now, role="sales_executive", pin_hash=hash_pin("1234"), showroom="BranchA"))
        repo.save_staff(StaffUser(cid, "exec_a2", "Exec A2", now, role="sales_executive", pin_hash=hash_pin("1234"), showroom="BranchA"))
        repo.save_staff(StaffUser(cid, "exec_b1", "Exec B1", now, role="sales_executive", pin_hash=hash_pin("1234"), showroom="BranchB"))
        repo.save_staff(StaffUser(cid, "disabled_u", "Disabled", now, role="sales_executive", pin_hash=hash_pin("1234"), showroom="BranchA", active=False))
    repo.close()

    run_v2_migrations(
        db_path,
        configured_branches={
            "tenant_a": [
                {"branch_id": "br_a", "name": "BranchA", "is_main": True},
                {"branch_id": "br_b", "name": "BranchB", "is_main": False},
            ],
            "tenant_b": [
                {"branch_id": "br_tb_a", "name": "BranchA", "is_main": True},
            ],
        },
        configured_numbers={
            "tenant_a": [
                {"number_id": "num_a1", "phone_number_id": "num_a1", "display_phone": "+919111111111", "showroom": "BranchA"},
                {"number_id": "num_a2", "phone_number_id": "num_a2", "display_phone": "+919222222222", "showroom": "BranchB"},
            ],
            "tenant_b": [
                {"number_id": "num_b1", "phone_number_id": "num_b1", "display_phone": "+919333333333", "showroom": "BranchA"},
            ],
        },
    )
    run_v3_migrations(db_path)
    repo = SQLiteRepository(db_path, lead_key_secret="phase3-secret")
    return db_path, repo


def test_four_roles_boss_compat_and_disabled_branch_manager(tmp_path: Path) -> None:
    assert CANONICAL_ROLES == frozenset({"admin", "marketing_manager", "branch_manager", "sales_executive"})
    assert normalize_role("boss") == "admin"
    assert normalize_role("sales_manager") == "branch_manager"
    assert normalize_role("crm") == ""

    _, repo = _setup_migrated_repo(tmp_path)
    try:
        # Branch Manager without valid branch is denied access
        bm_nob = repo.get_staff("tenant_a", "bm_nobranch")
        ctx_nob = AuthPolicy.context_from_user(bm_nob)
        assert ctx_nob.active is False
        assert AuthPolicy.can_access_branch(ctx_nob, "tenant_a", branch_id="br_a", branch_name="BranchA") is False

        # Disabled user is denied
        dis = repo.get_staff("tenant_a", "disabled_u")
        assert AuthPolicy.context_from_user(dis).is_valid is False

        # Legacy boss normalizes to admin within own tenant only
        boss_user = StaffUser("tenant_a", "admin", "Boss", _now(), role="boss")
        boss_ctx = AuthPolicy.context_from_user(boss_user)
        assert boss_ctx.is_admin is True
        assert AuthPolicy.can_access_tenant(boss_ctx, "tenant_a") is True
        assert AuthPolicy.can_access_tenant(boss_ctx, "tenant_b") is False
    finally:
        repo.close()


def test_session_auth_version_invalidation(tmp_path: Path) -> None:
    _, repo = _setup_migrated_repo(tmp_path)
    try:
        sessions = Sessions("super-secret-key")
        v1 = repo.get_auth_version("tenant_a", "exec_a1")
        token = sessions.make("tenant_a", "exec_a1", auth_version=v1)
        parsed = sessions.read_session(token, "tenant_a")
        assert parsed == ("exec_a1", v1)

        # Bumping auth_version (e.g., on role change/deactivation/reassignment) invalidates old token
        v2 = repo.bump_auth_version("tenant_a", "exec_a1")
        assert v2 == v1 + 1
        assert repo.get_auth_version("tenant_a", "exec_a1") != parsed[1]
    finally:
        repo.close()


def test_canonical_sales_opportunities_scoping_and_assignment_security(tmp_path: Path) -> None:
    _, repo = _setup_migrated_repo(tmp_path)
    now = _now()
    try:
        mm1 = repo.get_staff("tenant_a", "mm_1")
        mm2 = repo.get_staff("tenant_a", "mm_2")
        bm_a = repo.get_staff("tenant_a", "bm_a")
        bm_b = repo.get_staff("tenant_a", "bm_b")
        exec_a1 = repo.get_staff("tenant_a", "exec_a1")
        exec_a2 = repo.get_staff("tenant_a", "exec_a2")

        ctx_mm1 = AuthPolicy.context_from_user(mm1)
        ctx_mm2 = AuthPolicy.context_from_user(mm2)
        ctx_bm_a = AuthPolicy.context_from_user(bm_a)
        ctx_bm_b = AuthPolicy.context_from_user(bm_b)
        ctx_exec_a1 = AuthPolicy.context_from_user(exec_a1)
        ctx_exec_a2 = AuthPolicy.context_from_user(exec_a2)

        # Same customer interested in two vehicles/branches -> two independent opportunities
        opp1 = repo.create_sales_opportunity(
            client_id="tenant_a",
            phone="+919800000010",
            source_number_id="num_a1",
            vehicle_id="CAR-A1",
            branch_id="br_a",
            original_mm_employee_id=mm1.employee_id,
            original_mm_name=mm1.name,
            original_mm_phone=mm1.phone or "",
            priority="hot",
            now=now,
        )
        opp2 = repo.create_sales_opportunity(
            client_id="tenant_a",
            phone="+919800000010",
            source_number_id="num_a1",
            vehicle_id="CAR-B1",
            branch_id="br_b",
            original_mm_employee_id=mm2.employee_id,
            original_mm_name=mm2.name,
            original_mm_phone=mm2.phone or "",
            priority="warm",
            now=now,
        )
        assert opp1["lead_id"] != opp2["lead_id"]

        # MM1 cannot assign Branch A lead to Branch B executive (cross-branch mismatch rejected)
        with pytest.raises(PermissionError):
            repo.assign_sales_opportunity(
                ctx_mm1,
                client_id="tenant_a",
                lead_id=opp1["lead_id"],
                vehicle_id="CAR-A1",
                target_exec_username="exec_b1",
                now=now,
            )

        # MM1 directly assigns Branch A lead to Exec A1
        assigned = repo.assign_sales_opportunity(
            ctx_mm1,
            client_id="tenant_a",
            lead_id=opp1["lead_id"],
            vehicle_id="CAR-A1",
            target_exec_username="exec_a1",
            reason="Hot Fortuner enquiry",
            now=now,
        )
        assert assigned["current_exec_employee_id"] == exec_a1.employee_id
        assert assigned["original_mm_employee_id"] == mm1.employee_id
        assert assigned["original_mm_phone"] == mm1.phone

        # Visibility checks:
        assert len(repo.list_sales_opportunities(ctx_mm1, "tenant_a")) == 1
        assert len(repo.list_sales_opportunities(ctx_mm2, "tenant_a")) == 1
        assert len(repo.list_sales_opportunities(ctx_bm_a, "tenant_a")) == 1
        assert repo.get_sales_opportunity("tenant_a", opp2["lead_id"], ctx=ctx_bm_a) is None
        assert repo.get_sales_opportunity("tenant_a", opp1["lead_id"], ctx=ctx_bm_b) is None
        assert len(repo.list_sales_opportunities(ctx_exec_a1, "tenant_a")) == 1
        # Same-branch exec_a2 cannot see exec_a1's lead
        assert len(repo.list_sales_opportunities(ctx_exec_a2, "tenant_a")) == 0
        assert repo.get_sales_opportunity("tenant_a", opp1["lead_id"], ctx=ctx_exec_a2) is None
        # Cross-tenant admin/user cannot see tenant_a lead
        admin_b = AuthPolicy.context_from_user(StaffUser("tenant_b", "admin", "Admin B", now, role="admin"))
        assert repo.get_sales_opportunity("tenant_a", opp1["lead_id"], ctx=admin_b) is None

        # Reassign from exec_a1 -> exec_a2 immediately revokes exec_a1 access while preserving attribution
        reassigned = repo.assign_sales_opportunity(
            ctx_bm_a,
            client_id="tenant_a",
            lead_id=opp1["lead_id"],
            vehicle_id="CAR-A1",
            target_exec_username="exec_a2",
            reason="Reassigned",
            now=now + timedelta(minutes=5),
        )
        assert reassigned["original_mm_employee_id"] == mm1.employee_id
        assert repo.get_sales_opportunity("tenant_a", opp1["lead_id"], ctx=ctx_exec_a1) is None
        assert repo.get_sales_opportunity("tenant_a", opp1["lead_id"], ctx=ctx_exec_a2) is not None
    finally:
        repo.close()


def test_whatsapp_inbox_period_isolation_and_unresolved_admin_only(tmp_path: Path) -> None:
    db_path, repo = _setup_migrated_repo(tmp_path)
    t0 = _now()
    t1 = t0 + timedelta(hours=1)
    t2 = t0 + timedelta(hours=2)
    try:
        admin = repo.get_staff("tenant_a", "mm_1")  # used only to look up emp id
        mm1 = repo.get_staff("tenant_a", "mm_1")
        mm2 = repo.get_staff("tenant_a", "mm_2")
        bm_a = repo.get_staff("tenant_a", "bm_a")
        exec_a1 = repo.get_staff("tenant_a", "exec_a1")

        # Assign num_a1 to mm_1 at t0
        repo.assign_whatsapp_number(
            "tenant_a", "num_a1", employee_id=mm1.employee_id, username="mm_1",
            authorized_by_employee_id="emp_admin", at=t0,
        )
        # Add messages in period 1 (t0 + 10m) and an unresolved historical message
        repo.add_message(Message("tenant_a", "+919800000020", "in", "Period 1 msg", t0 + timedelta(minutes=10), id="m_p1", number_id="num_a1"))
        repo.add_message(Message("tenant_a", "+919800000020", "in", "Unresolved legacy", t0 + timedelta(minutes=15), id="m_unres", number_id=UNRESOLVED_NUMBER_ID, number_attribution_status="unresolved"))

        # Reassign num_a1 from mm_1 -> mm_2 at t1 (no historical handover)
        repo.assign_whatsapp_number(
            "tenant_a", "num_a1", employee_id=mm2.employee_id, username="mm_2",
            authorized_by_employee_id="emp_admin", allow_historical_handover=False, at=t1,
        )
        repo.add_message(Message("tenant_a", "+919800000020", "in", "Period 2 msg", t2, id="m_p2", number_id="num_a1"))

        ctx_mm1 = AuthPolicy.context_from_user(mm1, assigned_number_ids=repo.get_assigned_number_ids("tenant_a", employee_id=mm1.employee_id))
        ctx_mm2 = AuthPolicy.context_from_user(mm2, assigned_number_ids=repo.get_assigned_number_ids("tenant_a", employee_id=mm2.employee_id))
        ctx_bm = AuthPolicy.context_from_user(bm_a)
        ctx_exec = AuthPolicy.context_from_user(exec_a1)
        ctx_admin = AuthPolicy.context_from_user(StaffUser("tenant_a", "admin", "Admin", t0, role="admin"))

        periods = repo.list_whatsapp_assignment_periods("tenant_a", "num_a1")
        m_p1 = {"client_id": "tenant_a", "number_id": "num_a1", "ts": (t0 + timedelta(minutes=10)).isoformat(), "number_attribution_status": "resolved"}
        m_p2 = {"client_id": "tenant_a", "number_id": "num_a1", "ts": t2.isoformat(), "number_attribution_status": "resolved"}
        m_unres = {"client_id": "tenant_a", "number_id": UNRESOLVED_NUMBER_ID, "ts": (t0 + timedelta(minutes=15)).isoformat(), "number_attribution_status": "unresolved"}

        # mm_1 revoked; mm_2 sees only Period 2; Admin sees all including unresolved; BM & Exec see none
        assert AuthPolicy.can_access_whatsapp_inbox(ctx_mm1, "tenant_a", "num_a1") is False
        assert AuthPolicy.can_access_message(ctx_mm1, "tenant_a", m_p1, assignment_periods=periods) is False
        assert AuthPolicy.can_access_message(ctx_mm2, "tenant_a", m_p1, assignment_periods=periods) is False
        assert AuthPolicy.can_access_message(ctx_mm2, "tenant_a", m_p2, assignment_periods=periods) is True
        assert AuthPolicy.can_access_message(ctx_mm2, "tenant_a", m_unres, assignment_periods=periods) is False
        assert AuthPolicy.can_access_message(ctx_admin, "tenant_a", m_unres, assignment_periods=periods) is True
        assert AuthPolicy.can_access_whatsapp_inbox(ctx_bm, "tenant_a", "num_a1") is False
        assert AuthPolicy.can_access_whatsapp_inbox(ctx_exec, "tenant_a", "num_a1") is False

        # AI list_messages scoped by number_id excludes unresolved and other numbers
        repo.add_message(Message("tenant_a", "+919800000020", "in", "Number A2 msg", t2, id="m_a2", number_id="num_a2"))
        a1_msgs = repo.list_messages("tenant_a", "+919800000020", number_id="num_a1")
        assert [m.text for m in a1_msgs] == ["Period 1 msg", "Period 2 msg"]
    finally:
        repo.close()


def test_whatsapp_pending_actions_and_concurrent_multi_number_routing(tmp_path: Path) -> None:
    _, repo = _setup_migrated_repo(tmp_path)
    now = _now()
    try:
        # Pending actions & conversation pause isolated per number_id for same phone
        cfg = load_client_config("truechoice", Path("clients"))
        cfg = cfg.model_copy(update={"client_id": "tenant_a"})
        ctx1 = ToolContext(cfg, repo, MagicMock(), "+919800000030", now, number_id="num_a1")
        ctx2 = ToolContext(cfg, repo, MagicMock(), "+919800000030", now, number_id="num_a2")

        _hold_for_voice(ctx1, "save_enquiry", {"interest": "Fortuner"})
        _hold_for_voice(ctx2, "save_enquiry", {"interest": "Creta"})

        p1 = repo.get_pending_action("tenant_a", "+919800000030", number_id="num_a1")
        p2 = repo.get_pending_action("tenant_a", "+919800000030", number_id="num_a2")
        assert p1 and p1.args["interest"] == "Fortuner"
        assert p2 and p2.args["interest"] == "Creta"

        # Independent conversation bot_paused state
        repo.set_conversation_paused("tenant_a", "num_a1", "+919800000030", True, now, reason="staff_reply")
        c1 = repo.get_or_create_conversation("tenant_a", "num_a1", "+919800000030", now)
        c2 = repo.get_or_create_conversation("tenant_a", "num_a2", "+919800000030", now)
        assert c1["bot_paused"] == 1
        assert c2["bot_paused"] == 0

        # MultiWhatsApp rejects unknown/missing number_id and isolates concurrent threads
        c_a1 = MagicMock()
        c_a1.send_text.side_effect = lambda to, text: "wamid_a1"
        c_a2 = MagicMock()
        c_a2.send_text.side_effect = lambda to, text: "wamid_a2"
        mwa = MultiWhatsApp("num_a1", {"num_a1": c_a1, "num_a2": c_a2})

        with pytest.raises(WhatsAppError):
            with mwa.use("unknown_num"):
                pass
        with pytest.raises(WhatsAppError):
            with mwa.use(""):
                pass

        def _send(nid: str) -> str:
            with mwa.use(nid):
                return mwa.send_text("+919800000030", f"hello from {nid}")

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(_send, ["num_a1", "num_a2", "num_a1", "num_a2"]))
        assert results == ["wamid_a1", "wamid_a2", "wamid_a1", "wamid_a2"]
    finally:
        repo.close()


def test_unmigrated_db_fails_closed_and_inventory_sale_tx_uniqueness(tmp_path: Path) -> None:
    unmigrated_path = tmp_path / "unmigrated.sqlite3"
    unmig_repo = SQLiteRepository(unmigrated_path, lead_key_secret="sec")
    try:
        assert unmig_repo.has_v2_schema() is False
        with pytest.raises(SchemaNotMigratedError):
            unmig_repo.require_v2_schema()
        # Verify foreign keys pragma is enabled on runtime connection
        fk = unmig_repo._connection.execute("PRAGMA foreign_keys").fetchone()[0]
        assert fk == 1
    finally:
        unmig_repo.close()

    # Section 17: Duplicate inventory_sale_ref across two leads rejected
    db_path, repo = _setup_migrated_repo(tmp_path)
    now = _now()
    try:
        opp1 = repo.create_sales_opportunity(client_id="tenant_a", phone="+919800000040", branch_id="br_a", now=now)
        opp2 = repo.create_sales_opportunity(client_id="tenant_a", phone="+919800000041", branch_id="br_a", now=now)
        repo._connection.execute(
            """INSERT INTO sales_conversions (
                client_id, sale_id, lead_id, vehicle_id, branch_id,
                final_sale_value_paise, status, created_at, inventory_sale_ref
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ("tenant_a", "sale_1", opp1["lead_id"], "CAR-1", "br_a", 100000000, "verified", now.isoformat(), "invtx_car1_cycle1"),
        )
        with pytest.raises(sqlite3.IntegrityError):
            repo._connection.execute(
                """INSERT INTO sales_conversions (
                    client_id, sale_id, lead_id, vehicle_id, branch_id,
                    final_sale_value_paise, status, created_at, inventory_sale_ref
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                ("tenant_a", "sale_2", opp2["lead_id"], "CAR-1", "br_a", 100000000, "pending_verification", now.isoformat(), "invtx_car1_cycle1"),
            )
    finally:
        repo.close()


def test_exports_and_service_four_role_enforcement(tmp_path: Path) -> None:
    _, repo = _setup_migrated_repo(tmp_path)
    now = _now()
    try:
        admin = StaffUser("tenant_a", "admin", "Admin", now, role="admin")
        mm1 = repo.get_staff("tenant_a", "mm_1")
        bm_a = repo.get_staff("tenant_a", "bm_a")
        exec_a1 = repo.get_staff("tenant_a", "exec_a1")

        assert export_phone("+919847012345", admin) == "+919847012345"
        assert export_phone("+919847012345", mm1) == "+919847012345"
        assert export_phone("+919847012345", bm_a) != "+919847012345"
        assert export_phone("+919847012345", exec_a1) != "+919847012345"

        # DashboardService rejects creating/updating to sales_manager role
        cfg = load_client_config("truechoice", Path("clients"))
        cfg = cfg.model_copy(update={"client_id": "tenant_a"})
        svc = DashboardService(cfg, repo, MagicMock(now=lambda: now), "secret")
        with pytest.raises(DashboardError, match="consolidated"):
            svc.add_salesman(admin, "sm_new", "New SM", "1234", "BranchA", role="sales_manager")
        with pytest.raises(DashboardError, match="consolidated"):
            svc.update_role(admin, "bm_a", "sales_manager", "BranchA")
    finally:
        repo.close()


def test_historical_handover_and_v3_migration_safety(tmp_path: Path) -> None:
    # v3 refuses to run if v2 has not been applied
    raw_db = tmp_path / "no_v2.sqlite3"
    r_raw = SQLiteRepository(raw_db)
    r_raw.close()
    with pytest.raises(RuntimeError, match="Migration v2 must be applied"):
        run_v3_migrations(raw_db)

    # Normal startup must NOT auto-add auth_version to unmigrated staff_users
    with sqlite3.connect(str(raw_db)) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(staff_users)").fetchall()}
        assert "auth_version" not in cols

    db_path, repo = _setup_migrated_repo(tmp_path)
    t0 = _now()
    t1 = t0 + timedelta(hours=1)
    t2 = t0 + timedelta(hours=2)
    try:
        # v3 idempotent re-run returns False
        assert run_v3_migrations(db_path) is False
        assert repo.has_v3_schema() is True

        mm1 = repo.get_staff("tenant_a", "mm_1")
        mm2 = repo.get_staff("tenant_a", "mm_2")
        repo.assign_whatsapp_number(
            "tenant_a", "num_a1", employee_id=mm1.employee_id, username="mm_1",
            authorized_by_employee_id="emp_admin", at=t0,
        )
        # Reassign WITH explicit allow_historical_handover=True
        repo.assign_whatsapp_number(
            "tenant_a", "num_a1", employee_id=mm2.employee_id, username="mm_2",
            authorized_by_employee_id="emp_admin", allow_historical_handover=True, at=t1,
        )
        periods = repo.list_whatsapp_assignment_periods("tenant_a", "num_a1")
        ctx_mm2 = AuthPolicy.context_from_user(mm2, assigned_number_ids=repo.get_assigned_number_ids("tenant_a", employee_id=mm2.employee_id))
        m_p1 = {"client_id": "tenant_a", "number_id": "num_a1", "ts": (t0 + timedelta(minutes=10)).isoformat(), "number_attribution_status": "resolved"}
        # Explicit handover allows mm_2 to access Period 1 message
        assert AuthPolicy.can_access_message(ctx_mm2, "tenant_a", m_p1, assignment_periods=periods) is True
    finally:
        repo.close()


def test_duplicate_sale_verification_and_branch_authorization(tmp_path: Path) -> None:
    _, repo = _setup_migrated_repo(tmp_path)
    now = _now()
    try:
        mm1 = repo.get_staff("tenant_a", "mm_1")
        bm_a = repo.get_staff("tenant_a", "bm_a")
        bm_b = repo.get_staff("tenant_a", "bm_b")
        exec_a1 = repo.get_staff("tenant_a", "exec_a1")

        ctx_mm1 = AuthPolicy.context_from_user(mm1)
        ctx_bm_a = AuthPolicy.context_from_user(bm_a)
        ctx_bm_b = AuthPolicy.context_from_user(bm_b)
        ctx_exec_a1 = AuthPolicy.context_from_user(exec_a1)

        opp1 = repo.create_sales_opportunity(client_id="tenant_a", phone="+919800000051", branch_id="br_a", now=now)
        opp2 = repo.create_sales_opportunity(client_id="tenant_a", phone="+919800000052", branch_id="br_a", now=now)
        repo.assign_sales_opportunity(ctx_mm1, client_id="tenant_a", lead_id=opp1["lead_id"], vehicle_id="CAR-1", target_exec_username="exec_a1", now=now)
        repo.assign_sales_opportunity(ctx_mm1, client_id="tenant_a", lead_id=opp2["lead_id"], vehicle_id="CAR-1", target_exec_username="exec_a1", now=now)

        # Empty inventory_sale_ref is rejected
        with pytest.raises(ValueError, match="inventory_sale_ref"):
            repo.submit_sale_conversion(ctx_exec_a1, client_id="tenant_a", lead_id=opp1["lead_id"], vehicle_id="CAR-1", inventory_sale_ref="", final_sale_value_paise=100000000, now=now)

        sale1 = repo.submit_sale_conversion(ctx_exec_a1, client_id="tenant_a", lead_id=opp1["lead_id"], vehicle_id="CAR-1", inventory_sale_ref="invtx_car1_c1", final_sale_value_paise=100000000, now=now)
        # Second lead claiming the same inventory_sale_ref is rejected at DB level
        with pytest.raises(sqlite3.IntegrityError):
            repo.submit_sale_conversion(ctx_exec_a1, client_id="tenant_a", lead_id=opp2["lead_id"], vehicle_id="CAR-1", inventory_sale_ref="invtx_car1_c1", final_sale_value_paise=100000000, now=now)

        # Cross-branch BM cannot verify Branch A sale
        with pytest.raises(PermissionError):
            repo.verify_sale_conversion(ctx_bm_b, client_id="tenant_a", sale_id=sale1["sale_id"], now=now)

        # Branch A BM verifies sale; repeated verification is rejected
        verified = repo.verify_sale_conversion(ctx_bm_a, client_id="tenant_a", sale_id=sale1["sale_id"], now=now)
        assert verified["status"] == "verified"
        with pytest.raises(ValueError, match="already verified"):
            repo.verify_sale_conversion(ctx_bm_a, client_id="tenant_a", sale_id=sale1["sale_id"], now=now)
    finally:
        repo.close()
