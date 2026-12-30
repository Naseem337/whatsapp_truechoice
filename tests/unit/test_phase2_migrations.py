"""Phase 2 database and safe migration tests (Section 14 acceptance suite)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app.storage.migrations_v2 import (
    MIGRATION_VERSION,
    UNRESOLVED_NUMBER_ID,
    backup_and_verify,
    run_v2_migrations,
)
from app.storage.sqlite_repo import SQLiteRepository


def _seed_legacy_db(db_path: Path) -> None:
    """Create a representative legacy database using SQLiteRepository + rich legacy data."""
    repo = SQLiteRepository(db_path, lead_key_secret="test-secret-phase2")
    repo.close()

    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")

        # 1 & 16. Legacy customers, including overlapping phone across two tenants
        conn.execute(
            """
            INSERT INTO customers (
                client_id, phone, created_at, name, language, consent,
                bot_paused, paused_at, paused_reason, last_inbound_at, number_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "truechoice",
                "919800000001",
                "2026-11-01T09:00:00Z",
                "Rafi",
                "ml",
                1,
                1,
                "2026-12-01T10:00:00Z",
                "staff_reply",
                "2026-12-01T10:00:00Z",
                "num_101",
            ),
        )
        conn.execute(
            """
            INSERT INTO customers (
                client_id, phone, created_at, name, language, consent, bot_paused, number_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "other_dealer",
                "919800000001",
                "2026-11-05T09:00:00Z",
                "Rafi Other Tenant",
                "en",
                0,
                0,
                "num_other_1",
            ),
        )

        # 5, 6, 7, 8, 9. Messages: valid, missing, conflicting, malformed JSON, retired number
        messages = [
            # Valid number_id
            ("truechoice", "m1", "919800000001", "inbound", "Hi Fortuner", "2026-12-01T09:00:00Z", "whatsapp", json.dumps({"number_id": "num_101"})),
            # Same customer contacting a second WhatsApp number (scenario 2)
            ("truechoice", "m2", "919800000001", "inbound", "Hi Creta", "2026-12-01T09:30:00Z", "whatsapp", json.dumps({"number_id": "num_102"})),
            # Missing number_id (scenario 6)
            ("truechoice", "m3", "919800000001", "outbound", "Legacy msg without number", "2026-11-15T09:00:00Z", "whatsapp", json.dumps({})),
            # Conflicting number_id metadata (scenario 7)
            ("truechoice", "m4", "919800000001", "inbound", "Conflicting meta", "2026-12-01T09:45:00Z", "whatsapp", json.dumps({"number_id": "num_101", "display_number_id": "num_102"})),
            # Malformed JSON metadata (scenario 8)
            ("truechoice", "m5", "919800000001", "inbound", "Corrupt meta", "2026-11-20T09:00:00Z", "whatsapp", "{bad-json"),
            # Retired WhatsApp number (scenario 9)
            ("truechoice", "m6", "919800000001", "inbound", "Old retired number", "2026-10-01T09:00:00Z", "whatsapp", json.dumps({"number_id": "num_retired_999"})),
            # Other tenant overlapping phone (scenario 16)
            ("other_dealer", "m7", "919800000001", "inbound", "Tenant 2 message", "2026-12-01T11:00:00Z", "whatsapp", json.dumps({"number_id": "num_other_1"})),
        ]
        for row in messages:
            conn.execute(
                "INSERT INTO messages (client_id, id, phone, direction, text, ts, source, meta) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                row,
            )

        # 10 & 11. Staff users: sales_manager with valid branch, sales_manager without branch, boss, marketing_manager, sales_executive
        staff = [
            ("truechoice", "admin_boss", "Boss Admin", "boss", "pinhash1", "", 1, "2026-10-01T00:00:00Z", "919000000000"),
            ("truechoice", "sm_valid", "SM Valid", "sales_manager", "pinhash2", "Makkaraparamba", 1, "2026-10-01T00:00:00Z", "919000000001"),
            ("truechoice", "sm_nobranch", "SM NoBranch", "sales_manager", "pinhash3", "", 1, "2026-10-01T00:00:00Z", "919000000002"),
            ("truechoice", "mm_1", "MM One", "marketing_manager", "pinhash4", "Makkaraparamba", 1, "2026-10-01T00:00:00Z", "919000000003"),
            ("truechoice", "exec_1", "Exec One", "sales_executive", "pinhash5", "Makkaraparamba", 1, "2026-10-01T00:00:00Z", "919000000004"),
            ("truechoice", "exec_cochin", "Exec Cochin", "sales_executive", "pinhash6", "Cochin", 1, "2026-10-01T00:00:00Z", "919000000005"),
        ]
        for row in staff:
            conn.execute(
                """
                INSERT INTO staff_users (client_id, username, name, role, pin_hash, showroom, active, created_at, phone)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                row,
            )

        # 12, 13, 14. Legacy ratings with forwarded_by, accepted_by, assigned_to, and sold status
        conn.execute(
            """
            INSERT INTO ratings (
                client_id, phone, lead_key, temp, reason, source, stage, showroom, assigned_to,
                accepted_by, accepted_at, forwarded_by, forwarded_at,
                sold_car_id, sale_id, created_at, updated_at, updated_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "truechoice",
                "919800000001",
                "lk_rafi_1",
                "hot",
                "Interested in Fortuner",
                "whatsapp",
                "sold",
                "Makkaraparamba",
                "exec_1",
                "sm_valid",
                "2026-11-10T09:30:00Z",
                "mm_1",
                "2026-11-10T09:00:00Z",
                "CAR-1",
                "sale_legacy_1",
                "2026-11-01T09:00:00Z",
                "2026-11-25T15:00:00Z",
                "exec_1",
            ),
        )

        # 19. Existing pending_actions, enquiries, requirements, alerts
        conn.execute(
            "INSERT INTO pending_actions (client_id, phone, tool, args, created_at) VALUES (?, ?, ?, ?, ?)",
            ("truechoice", "919800000001", "visit_confirm", json.dumps({"car": "Fortuner"}), "2026-12-01T09:05:00Z"),
        )
        conn.execute(
            "INSERT INTO enquiries (client_id, id, phone, created_at, name, interest, notes, status, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("truechoice", "enq_1", "919800000001", "2026-12-01T09:05:00Z", "Rafi", "Toyota Fortuner", "Test drive", "open", "whatsapp"),
        )
        conn.execute(
            "INSERT INTO requirements (client_id, id, phone, created_at, expires_at, make, model, budget_max, fuel, status, source, unanswered_alerts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("truechoice", "req_1", "919800000001", "2026-12-01T09:05:00Z", "2027-03-01T09:05:00Z", "Toyota", "Fortuner", 3000000, "Diesel", "active", "whatsapp", 0),
        )
        conn.execute(
            "INSERT INTO alerts (client_id, phone, car_id, requirement_id, kind, created_at, status) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("truechoice", "919800000001", "CAR-1", "req_1", "auto_match", "2026-12-01T09:10:00Z", "sent"),
        )
        conn.commit()


def test_phase2_migration_full_scenarios_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.sqlite3"
    _seed_legacy_db(db_path)

    configured_branches = {
        "truechoice": [
            {"branch_id": "br_makkaraparamba", "name": "Makkaraparamba", "is_main": True},
            {"branch_id": "br_cochin", "name": "Cochin", "is_main": False},
        ],
        "other_dealer": [
            {"branch_id": "br_main", "name": "Main", "is_main": True},
        ],
    }
    configured_numbers = {
        "truechoice": [
            {"number_id": "num_101", "display_phone": "+919645846463", "branch_name": "Makkaraparamba", "assigned_username": "mm_1"},
            {"number_id": "num_102", "display_phone": "+919645846481", "branch_name": "Cochin", "assigned_username": ""},
        ],
        "other_dealer": [
            {"number_id": "num_other_1", "display_phone": "+919999999999", "branch_name": "Main", "assigned_username": ""},
        ],
    }

    # Backup before migration (Section 13)
    backup_info = backup_and_verify(db_path, tmp_path / "backups")
    assert backup_info["integrity"] == "ok"
    assert "messages" in backup_info["table_counts"]
    assert Path(backup_info["backup_path"]).exists()

    # Run migration
    report = run_v2_migrations(
        db_path,
        configured_numbers=configured_numbers,
        configured_branches=configured_branches,
    )
    assert report.version == MIGRATION_VERSION
    assert report.already_applied is False
    assert report.before_message_count == 7
    assert report.after_message_count == 7

    # Scenario 20: Repeated migration execution is idempotent
    report2 = run_v2_migrations(
        db_path,
        configured_numbers=configured_numbers,
        configured_branches=configured_branches,
    )
    assert report2.already_applied is True
    assert report2.before_message_count == 7
    assert report2.after_message_count == 7

    with sqlite3.connect(str(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")

        # Verify schema_migrations recorded
        mig_rows = conn.execute("SELECT version, name FROM schema_migrations").fetchall()
        assert len(mig_rows) == 1
        assert mig_rows[0]["version"] == MIGRATION_VERSION

        # Verify no messages lost and attribution status is fail-closed
        msgs = conn.execute(
            "SELECT text, number_id, conversation_id, number_attribution_status FROM messages WHERE client_id='truechoice' ORDER BY id"
        ).fetchall()
        assert len(msgs) == 6
        by_text = {r["text"]: dict(r) for r in msgs}

        # Valid number_id (scenario 5) + second number (scenario 2)
        assert by_text["Hi Fortuner"]["number_id"] == "num_101"
        assert by_text["Hi Fortuner"]["number_attribution_status"] == "resolved"
        assert by_text["Hi Creta"]["number_id"] == "num_102"
        assert by_text["Hi Creta"]["number_attribution_status"] == "resolved"
        assert by_text["Hi Fortuner"]["conversation_id"] != by_text["Hi Creta"]["conversation_id"]

        # Missing / conflicting / malformed / retired -> unresolved or quarantined (scenarios 6, 7, 8, 9)
        assert by_text["Legacy msg without number"]["number_id"] == UNRESOLVED_NUMBER_ID
        assert by_text["Legacy msg without number"]["number_attribution_status"] == "unresolved"

        assert by_text["Corrupt meta"]["number_id"] == UNRESOLVED_NUMBER_ID
        assert by_text["Corrupt meta"]["number_attribution_status"] == "unresolved"

        assert by_text["Conflicting meta"]["number_attribution_status"] in ("conflicting", "unresolved")
        assert by_text["Old retired number"]["number_attribution_status"] in ("retired_number", "unresolved")

        # Unresolved conversations get a 'retired' placeholder account, so no conversation is orphaned
        # (Postgres enforces the foreign key) and the placeholder can never be used to send.
        placeholder = conn.execute(
            "SELECT status FROM whatsapp_accounts WHERE client_id='truechoice' AND number_id=?",
            (UNRESOLVED_NUMBER_ID,),
        ).fetchone()
        assert placeholder is not None and placeholder["status"] == "retired"
        assert conn.execute(
            """SELECT COUNT(*) FROM whatsapp_conversations c LEFT JOIN whatsapp_accounts a
               ON a.client_id=c.client_id AND a.number_id=c.number_id WHERE a.number_id IS NULL"""
        ).fetchone()[0] == 0

        # Verify two independent conversations for the same customer on two numbers (scenario 2)
        convs = conn.execute(
            "SELECT number_id, conversation_id FROM whatsapp_conversations WHERE client_id='truechoice' AND phone='919800000001'"
        ).fetchall()
        conv_nums = {r["number_id"] for r in convs}
        assert "num_101" in conv_nums
        assert "num_102" in conv_nums

        # Verify role consolidation (scenarios 10 & 11)
        boss = conn.execute("SELECT role, active FROM staff_users WHERE client_id='truechoice' AND username='admin_boss'").fetchone()
        assert boss["role"] == "admin"
        assert boss["active"] == 1

        sm_valid = conn.execute(
            "SELECT role, active, branch_id, requires_branch_assignment FROM staff_users WHERE client_id='truechoice' AND username='sm_valid'"
        ).fetchone()
        assert sm_valid["role"] == "branch_manager"
        assert sm_valid["active"] == 1
        assert sm_valid["branch_id"] == "br_makkaraparamba"
        assert sm_valid["requires_branch_assignment"] == 0

        sm_nob = conn.execute(
            "SELECT role, active, branch_id, requires_branch_assignment FROM staff_users WHERE client_id='truechoice' AND username='sm_nobranch'"
        ).fetchone()
        assert sm_nob["role"] == "branch_manager"
        assert sm_nob["active"] == 0
        assert sm_nob["requires_branch_assignment"] == 1

        # Verify legacy lead migrated to sales_opportunities preserving attribution (scenarios 12, 13, 14)
        opps = conn.execute(
            "SELECT * FROM sales_opportunities WHERE client_id='truechoice' AND phone='919800000001'"
        ).fetchall()
        assert len(opps) == 1
        opp = opps[0]
        mm_emp = conn.execute(
            "SELECT employee_id FROM staff_users WHERE client_id='truechoice' AND username='mm_1'"
        ).fetchone()["employee_id"]
        exec_emp = conn.execute(
            "SELECT employee_id FROM staff_users WHERE client_id='truechoice' AND username='exec_1'"
        ).fetchone()["employee_id"]
        exec_cochin_emp = conn.execute(
            "SELECT employee_id FROM staff_users WHERE client_id='truechoice' AND username='exec_cochin'"
        ).fetchone()["employee_id"]
        assert opp["original_mm_employee_id"] == mm_emp
        assert opp["forwarding_mm_employee_id"] == mm_emp
        assert opp["current_exec_employee_id"] == exec_emp
        assert opp["status"] == "converted_sold"

        # Verify historical lead_assignments row was created
        la_rows = conn.execute(
            "SELECT * FROM lead_assignments WHERE client_id='truechoice' AND lead_id=?",
            (opp["lead_id"],),
        ).fetchall()
        assert len(la_rows) == 1
        assert la_rows[0]["to_exec_employee_id"] == exec_emp

        # Scenarios 3, 4, 15: Multiple sales opportunities for the same customer across vehicles/branches
        conn.execute(
            """
            INSERT INTO sales_opportunities (
                client_id, lead_id, customer_id, phone,
                source_number_id, vehicle_id, original_branch_id, branch_id,
                original_mm_employee_id, forwarding_mm_employee_id, current_exec_employee_id,
                priority, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "truechoice",
                "lead_rafi_creta",
                opp["customer_id"],
                "919800000001",
                "num_102",
                "CAR-COCHIN-2",
                "br_cochin",
                "br_cochin",
                mm_emp,
                mm_emp,
                exec_cochin_emp,
                "hot",
                "assigned",
                "2026-12-02T10:00:00Z",
                "2026-12-02T10:00:00Z",
            ),
        )
        all_rafi_opps = conn.execute(
            "SELECT lead_id, branch_id, vehicle_id FROM sales_opportunities WHERE client_id='truechoice' AND phone='919800000001'"
        ).fetchall()
        assert len(all_rafi_opps) == 2

        # Scenario 16: Multi-tenant isolation — cross-tenant FK relationship rejected
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO sales_support_requests (
                    client_id, request_id, lead_id, branch_id, executive_employee_id,
                    question, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "other_dealer",
                    "req_cross_tenant",
                    opp["lead_id"],  # belongs to truechoice, not other_dealer
                    "br_main",
                    exec_emp,
                    "Cross tenant test",
                    "open",
                    "2026-12-02T11:00:00Z",
                ),
            )

        # Scenarios 17 & 18: WhatsApp number assignment periods isolate historical messages
        conn.execute(
            """
            INSERT INTO whatsapp_number_assignments (
                client_id, assignment_id, number_id, employee_id, username,
                authorized_by_employee_id, started_at, ended_at, allow_historical_handover
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "truechoice",
                "assign_p1",
                "num_101",
                mm_emp,
                "mm_1",
                "emp_boss",
                "2026-11-01T00:00:00Z",
                "2026-12-01T12:00:00Z",
                0,
            ),
        )
        conn.execute(
            """
            INSERT INTO whatsapp_number_assignments (
                client_id, assignment_id, number_id, employee_id, username,
                authorized_by_employee_id, started_at, ended_at, allow_historical_handover
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "truechoice",
                "assign_p2",
                "num_101",
                "emp_mm_2",
                "mm_2",
                "emp_boss",
                "2026-12-01T12:00:00Z",
                None,
                0,
            ),
        )
        periods = conn.execute(
            "SELECT assignment_id, username FROM whatsapp_number_assignments WHERE client_id='truechoice' AND number_id='num_101' ORDER BY started_at"
        ).fetchall()
        assert [p["username"] for p in periods] == ["mm_1", "mm_2"]

        # Section 9: Duplicate incentive entitlement for same sale_id + entitlement_type rejected
        sm_emp = conn.execute(
            "SELECT employee_id FROM staff_users WHERE client_id='truechoice' AND username='sm_valid'"
        ).fetchone()["employee_id"]
        conn.execute(
            """
            INSERT INTO sales_conversions (
                client_id, sale_id, lead_id, vehicle_id, branch_id,
                converting_exec_employee_id, submitted_by_employee_id, verified_by_employee_id,
                final_sale_value_paise, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "truechoice",
                "sale_1",
                opp["lead_id"],
                "CAR-1",
                "br_makkaraparamba",
                exec_emp,
                exec_emp,
                sm_emp,
                285000000,
                "verified",
                "2026-12-02T12:00:00Z",
            ),
        )
        conn.execute(
            """
            INSERT INTO incentive_transactions (
                client_id, txn_id, sale_id, lead_id, entitlement_type,
                beneficiary_employee_id, beneficiary_role, amount_paise, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "truechoice",
                "inc_1",
                "sale_1",
                opp["lead_id"],
                "marketing_manager",
                mm_emp,
                "marketing_manager",
                500000,
                "pending_approval",
                "2026-12-02T12:05:00Z",
            ),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO incentive_transactions (
                    client_id, txn_id, sale_id, lead_id, entitlement_type,
                    beneficiary_employee_id, beneficiary_role, amount_paise, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "truechoice",
                    "inc_2_dup",
                    "sale_1",
                    opp["lead_id"],
                    "marketing_manager",
                    "emp_mm_2",
                    "marketing_manager",
                    500000,
                    "pending_approval",
                    "2026-12-02T12:06:00Z",
                ),
            )


def test_phase2_migration_transactional_rollback_on_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "rollback.sqlite3"
    _seed_legacy_db(db_path)

    import app.storage.migrations_v2 as m2

    def _boom(*args, **kwargs):
        raise RuntimeError("simulated mid-migration failure")

    monkeypatch.setattr(m2, "_add_v2_columns_and_indexes", _boom)

    with pytest.raises(RuntimeError, match="simulated mid-migration failure"):
        run_v2_migrations(db_path)

    with sqlite3.connect(str(db_path)) as conn:
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        # schema_migrations and new v2 tables must NOT be partially committed
        assert "schema_migrations" not in tables
        assert "sales_opportunities" not in tables
        # Legacy data remains intact
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 7
