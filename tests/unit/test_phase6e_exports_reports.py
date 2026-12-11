from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

import openpyxl
from fastapi.testclient import TestClient

from app.core.client_config import load_client_config
from app.core.clock import FixedClock, in_call_hours, next_call_window
from app.dashboard.service import DashboardService
from app.main import create_app
from app.runtime import Runtime
from app.settings import SecretNotFound, get_settings
from app.storage.models import Customer, Rating, StaffUser
from app.storage.sqlite_repo import SQLiteRepository

NOW = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
CID = "truechoice"
CLIENTS_DIR = Path(__file__).resolve().parents[2] / "clients"


class _Secrets:
    def get(self, name: str) -> str:
        if name == "truechoice/dashboard_password":
            return "boss-pass"
        raise SecretNotFound(name)


def test_export_scoping_per_role_and_reports_access(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "p6e-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "p6e_scope.sqlite3", lead_key_secret="p6e-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6e-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "sm1", "Fariz", "1111", "Cochin", role="branch_manager")
        svc.add_salesman(boss, "bm_c", "Rajan", "2222", "Cochin", role="branch_manager")
        svc.add_salesman(boss, "se_c", "Anil", "3333", "Cochin", role="sales_executive")
        svc.add_salesman(boss, "se_p", "Binu", "4444", "Pattambi", role="sales_executive")

        p1, p2 = "+919877740001", "+919877740002"
        repo.save_customer(Customer(CID, p1, NOW, name="CochinLead"))
        repo.save_customer(Customer(CID, p2, NOW, name="PattambiLead"))
        repo.save_rating(Rating(CID, p1, NOW, temp="hot", reason="Creta", showroom="Cochin", stage="assigned", assigned_to="se_c"))
        repo.save_rating(Rating(CID, p2, NOW, temp="hot", reason="Swift", showroom="Pattambi", stage="assigned", assigned_to="se_p"))

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            # Executive exports only own leads and gets 403 on /reports
            assert client.post(f"/d/{CID}/login", data={"username": "se_c", "pin": "3333"}).status_code == 303
            csv_se = client.get(f"/d/{CID}/leads/export?format=csv&tab=hot").text
            assert "CochinLead" in csv_se and "PattambiLead" not in csv_se
            assert client.get(f"/d/{CID}/reports").status_code == 403
            assert client.get(f"/d/{CID}/reports/export?table=conversion_funnel").status_code == 403

            # Branch manager exports only own branch and gets 403 on /reports
            assert client.post(f"/d/{CID}/login", data={"username": "bm_c", "pin": "2222"}).status_code == 303
            csv_bm = client.get(f"/d/{CID}/pipeline/export?format=csv").text
            assert "CochinLead" in csv_bm and "PattambiLead" not in csv_bm
            assert client.get(f"/d/{CID}/reports").status_code == 403

            # Admin sees /reports and can export valid XLSX
            assert client.post(f"/d/{CID}/login", data={"username": "admin", "pin": "boss-pass"}).status_code == 303
            assert client.get(f"/d/{CID}/reports").status_code == 200
            xlsx_resp = client.get(f"/d/{CID}/leads/export?format=xlsx&tab=hot")
            assert xlsx_resp.status_code == 200
            wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.content))
            rows = list(wb.active.iter_rows(values_only=True))
            assert rows[0][0] == "Name"
            names = [r[0] for r in rows[1:]]
            assert "CochinLead" in names and "PattambiLead" in names
    finally:
        repo.close()


def test_export_phone_masking_by_role(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "p6e-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "p6e_mask.sqlite3", lead_key_secret="p6e-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6e-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "mm1", "Maya", "1111", "Cochin", role="marketing_manager")
        svc.add_salesman(boss, "bm_c", "Rajan", "2222", "Cochin", role="branch_manager")
        svc.add_salesman(boss, "se_c", "Anil", "3333", "Cochin", role="sales_executive")

        full_phone = "+919877740123"
        repo.save_customer(Customer(CID, full_phone, NOW, name="PhoneTest"))
        repo.save_rating(Rating(CID, full_phone, NOW, temp="hot", reason="Creta", showroom="Cochin", stage="assigned", assigned_to="se_c"))

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            # Executive & branch manager get masked phones
            assert client.post(f"/d/{CID}/login", data={"username": "se_c", "pin": "3333"}).status_code == 303
            se_csv = client.get(f"/d/{CID}/leads/export?format=csv&tab=hot").text
            assert full_phone not in se_csv and "******0123" in se_csv

            assert client.post(f"/d/{CID}/login", data={"username": "bm_c", "pin": "2222"}).status_code == 303
            bm_csv = client.get(f"/d/{CID}/leads/export?format=csv&tab=hot").text
            assert full_phone not in bm_csv and "******0123" in bm_csv

            # Marketing manager and boss get full phones
            assert client.post(f"/d/{CID}/login", data={"username": "mm1", "pin": "1111"}).status_code == 303
            mm_csv = client.get(f"/d/{CID}/leads/export?format=csv&tab=hot").text
            assert full_phone in mm_csv
    finally:
        repo.close()


def test_export_formula_injection_escaping(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "p6e-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "p6e_inj.sqlite3", lead_key_secret="p6e-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6e-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "sm1", "Fariz", "1111", "Cochin", role="branch_manager")

        for idx, payload in enumerate(("=CMD()|'/C calc'!A0", "+SUM(1,2)", "-1+1", "@SUM(A1)"), 1):
            p = f"+91987774020{idx}"
            repo.save_customer(Customer(CID, p, NOW, name=payload))
            repo.save_rating(Rating(CID, p, NOW, temp="hot", reason=payload, showroom="Cochin", stage="assigned"))

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            assert client.post(f"/d/{CID}/login", data={"username": "sm1", "pin": "1111"}).status_code == 303
            csv_txt = client.get(f"/d/{CID}/leads/export?format=csv&tab=hot").text
            assert "'=CMD()" in csv_txt
            assert "'+SUM(1,2)" in csv_txt
            assert "'-1+1" in csv_txt
            assert "'@SUM(A1)" in csv_txt

            xlsx_resp = client.get(f"/d/{CID}/leads/export?format=xlsx&tab=hot")
            wb = openpyxl.load_workbook(io.BytesIO(xlsx_resp.content))
            vals = [r[0] for r in list(wb.active.iter_rows(values_only=True))[1:]]
            assert all(str(v).startswith("'") for v in vals)
    finally:
        repo.close()


def test_export_audit_log_written_and_visible_to_boss(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "p6e-secret")
    get_settings.cache_clear()

    repo = SQLiteRepository(tmp_path / "p6e_audit.sqlite3", lead_key_secret="p6e-secret")
    try:
        cfg = load_client_config(CID, CLIENTS_DIR)
        svc = DashboardService(cfg, repo, FixedClock(NOW), "p6e-secret")
        boss = StaffUser(CID, "admin", "Boss", NOW, role="admin")
        svc.add_salesman(boss, "sm1", "Fariz", "1111", "Cochin", role="branch_manager")

        p = "+919877740301"
        repo.save_customer(Customer(CID, p, NOW, name="AuditLead"))
        repo.save_rating(Rating(CID, p, NOW, temp="hot", reason="Creta", showroom="Cochin"))

        rt = Runtime({CID: cfg}, repo, _Secrets(), FixedClock(NOW))
        with TestClient(create_app(rt), follow_redirects=False) as client:
            assert client.post(f"/d/{CID}/login", data={"username": "sm1", "pin": "1111"}).status_code == 303
            assert client.get(f"/d/{CID}/leads/export?format=csv&tab=hot&showroom=Cochin").status_code == 200
            sm_rep = client.get(f"/d/{CID}/reports").text
            assert "Export Audit Log" not in sm_rep

            logs = repo.list_export_audit_logs(CID)
            assert len(logs) == 1
            assert logs[0]["username"] == "sm1"
            assert logs[0]["what"] == "leads"
            assert logs[0]["fmt"] == "csv"
            assert logs[0]["row_count"] == 1
            assert "showroom=Cochin" in logs[0]["filters"]

            # Boss sees Export Audit Log on /reports
            assert client.post(f"/d/{CID}/login", data={"username": "admin", "pin": "boss-pass"}).status_code == 303
            boss_rep = client.get(f"/d/{CID}/reports").text
            assert "Export Audit Log" in boss_rep
            assert "sm1" in boss_rep
    finally:
        repo.close()


def test_call_hours_holidays_skipped():
    # Monday 2026-12-07 10:00 UTC = 15:30 IST; mark 2026-12-07 as a holiday
    hol = ["2026-12-07"]
    assert not in_call_hours(NOW, "09:30", "19:00", "Asia/Kolkata", (0, 1, 2, 3, 4, 5), hol)
    nxt = next_call_window(NOW, "09:30", "19:00", "Asia/Kolkata", (0, 1, 2, 3, 4, 5), hol)
    # Next opening is Tuesday 2026-12-08 09:30 IST = 04:00 UTC
    assert nxt == datetime(2026, 12, 8, 4, 0, tzinfo=timezone.utc)
