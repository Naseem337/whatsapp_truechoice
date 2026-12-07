from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from app.core.clock import FixedClock
from app.dashboard.service import DashboardService
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretNotFound, get_settings
from app.storage.models import Rating
from app.storage.sqlite_repo import SQLiteRepository

NOW = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
CID = "truechoice"
CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"


class _Secrets:
    def get(self, name: str) -> str:
        if name == "truechoice/dashboard_password":
            return "boss-pass"
        raise SecretNotFound(name)


def test_lead_key_migration_backfills_and_is_idempotent(tmp_path: Path):
    db_path = tmp_path / "legacy.sqlite3"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE ratings (
            client_id TEXT NOT NULL,
            phone TEXT NOT NULL,
            temp TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'auto',
            showroom TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT,
            updated_by TEXT,
            PRIMARY KEY (client_id, phone)
        );
        """
    )
    conn.execute(
        "INSERT INTO ratings (client_id, phone, temp, created_at) VALUES (?, ?, 'hot', ?)",
        (CID, "+919876543210", NOW.isoformat()),
    )
    conn.execute(
        "INSERT INTO ratings (client_id, phone, temp, created_at) VALUES (?, ?, 'warm', ?)",
        (CID, "+919876543211", NOW.isoformat()),
    )
    conn.commit()
    conn.close()

    repo = SQLiteRepository(db_path)
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "mig-secret")
        expected_key = svc.key("+919876543210")

        # Second backfill run is a safe no-op
        assert repo.backfill_rating_keys(CID, svc.key) == 0

        # _rating_for uses get_rating_by_key and matches the known phone
        found = svc._rating_for(expected_key)
        assert found is not None and found.phone == "+919876543210"
        by_key = repo.get_rating_by_key(CID, expected_key)
        assert by_key is not None and by_key.phone == "+919876543210"
    finally:
        repo.close()


def test_5000_leads_page_loads_with_bounded_queries(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "scale-test-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "scale.sqlite3")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "scale-test-secret")
        with repo._lock:
            rows = [
                (
                    CID,
                    f"+9198000{i:05d}",
                    ("hot", "warm", "cold")[i % 3],
                    f"Model {i}",
                    "auto",
                    "Cochin",
                    (NOW - timedelta(minutes=i)).isoformat(),
                    None,
                    None,
                    None,
                    "new",
                    None,
                    None,
                    None,
                    None,
                    "",
                    "",
                    None,
                    None,
                    svc.key(f"+9198000{i:05d}"),
                )
                for i in range(5000)
            ]
            repo._connection.executemany(
                """INSERT INTO ratings (
                    client_id, phone, temp, reason, source, showroom, created_at, updated_at,
                    updated_by, assigned_to, stage, follow_up_at, last_call_at,
                    forwarded_at, forwarded_by, forward_note, forward_type,
                    accepted_by, accepted_at, lead_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                rows,
            )
            repo._connection.commit()

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            assert client.post(f"/d/{CID}/login", data={"username": "admin", "pin": "boss-pass"}).status_code == 303

            queries: list[str] = []
            repo._connection.set_trace_callback(queries.append)
            try:
                res = client.get(f"/d/{CID}/leads?tab=hot&page=2")
            finally:
                repo._connection.set_trace_callback(None)

            assert res.status_code == 200
            assert len(queries) <= 20, f"Expected bounded queries, ran {len(queries)}: {queries}"

            # Search across ALL 5,000 leads for a hot lead that would sit on page 3 (index 30 -> 10th hot item -> page 1/2/3)
            target_phone = f"+9198000{90:05d}"  # hot (90 % 3 == 0), created 90 mins ago -> page 3
            repo.save_rating(
                Rating(CID, target_phone, NOW - timedelta(minutes=90), temp="hot", reason="UniqueNeedle Creta", showroom="Cochin", lead_key=svc.key(target_phone))
            )
            search_res = client.get(f"/d/{CID}/leads?tab=hot&q=UniqueNeedle")
            assert search_res.status_code == 200
            assert "UniqueNeedle Creta" in search_res.text
            assert "Page 1 of 1" in search_res.text

            # Searching literal '%' must NOT act as a wildcard returning all 5,000 leads
            pct_res = client.get(f"/d/{CID}/leads?tab=hot&q=%25")
            assert pct_res.status_code == 200
            assert "UniqueNeedle Creta" not in pct_res.text
    finally:
        repo.close()


def test_secret_rotation_recomputes_lead_keys(tmp_path: Path):
    repo = SQLiteRepository(tmp_path / "rotate.sqlite3")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc_old = DashboardService(cfg, repo, FixedClock(NOW), "old-secret")
        phone = "+919811122299"
        repo.save_rating(Rating(CID, phone, NOW, temp="hot", reason="Swift", lead_key=svc_old.key(phone)))

        svc_new = DashboardService(cfg, repo, FixedClock(NOW), "new-secret")
        new_key = svc_new.key(phone)
        assert new_key != svc_old.key(phone)
        found = svc_new._rating_for(new_key)
        assert found is not None and found.phone == phone
    finally:
        repo.close()


def test_sidebar_counts_matches_python_groups_for_mixed_dataset(tmp_path: Path):
    from app.storage.models import StaffUser

    repo = SQLiteRepository(tmp_path / "parity.sqlite3")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "parity-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "sm1", "Fariz", "1111", "Cochin", role="sales_manager")
        svc.add_salesman(boss, "bm1", "Rajan", "2222", "Pattambi", role="branch_manager")
        svc.add_salesman(boss, "se1", "Anil", "3333", "Cochin", role="sales_executive")

        rows = [
            Rating(CID, "+919800000001", NOW, temp="hot", stage="new", showroom="Cochin", lead_key=svc.key("+919800000001")),
            Rating(CID, "+919800000002", NOW, temp="warm", stage="follow_up", follow_up_at=NOW - timedelta(days=1), showroom="Pattambi", lead_key=svc.key("+919800000002")),
            Rating(CID, "+919800000003", NOW, temp="cold", stage="follow_up", follow_up_at=NOW, showroom="Cochin", forwarded_at=NOW, lead_key=svc.key("+919800000003")),
            Rating(CID, "+919800000004", NOW, temp="hot", stage="assigned", assigned_to="se1", showroom="Cochin", forwarded_at=NOW, lead_key=svc.key("+919800000004")),
            Rating(CID, "+919800000005", NOW, temp="warm", stage="converted", assigned_to="sm1", showroom="Pattambi", lead_key=svc.key("+919800000005")),
            Rating(CID, "+919800000006", NOW, temp="hot", stage="sold", showroom="Cochin", lead_key=svc.key("+919800000006")),
            Rating(CID, "+919800000007", NOW, temp="cold", stage="lost", showroom="Pattambi", lead_key=svc.key("+919800000007")),
        ]
        for r in rows:
            repo.save_rating(r)

        for actor in (boss, repo.get_staff(CID, "sm1"), repo.get_staff(CID, "bm1"), repo.get_staff(CID, "se1")):
            assert actor is not None
            groups, _, today = svc._groups(actor)
            expected = svc._counts(groups, today)
            actual = svc.sidebar_counts(actor)
            assert actual == expected, f"Mismatch for {actor.role}: {actual} != {expected}"
    finally:
        repo.close()
