"""Staff website features under /api/v1/<client>/ that the old server-rendered dashboard had and the JSON API
lacked: CSV/Excel exports (more endpoints are added here as the old pages are retired)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from app.api.common import _api_current, _client, _require_marketing_or_boss
from app.dashboard.authz import normalize_role
from app.dashboard.exports import stream_export_response
from app.dashboard.service import DashboardService

router = APIRouter(prefix="/api/v1/{client_id}", tags=["api-v1-staff"])


def _filters(**kw: str) -> str:
    return ", ".join(f"{k}={v}" for k, v in kw.items() if v)


# --------------------------------------------------------------------------- exports


@router.get("/leads/export")
def leads_export(request: Request, client_id: str, format: str = "csv", tab: str = "hot",
                 showroom: str = "", assigned: str = "", ftype: str = "", q: str = ""):
    service, _, user = _api_current(request, client_id)
    if not (user.has_section("leads") or user.has_section("calls")):
        raise HTTPException(403, "Forbidden")
    f_str = _filters(tab=tab, showroom=showroom, assigned=assigned, ftype=ftype, q=q)
    return stream_export_response(
        filename=f"{client_id}-leads", fmt=format,
        headers=["Name", "Phone", "Temp", "Stage", "Reason", "Showroom", "Assigned", "Attempts", "Follow-up", "Created"],
        rows_iter=service.iter_leads_export(user, tab=tab, showroom=showroom, assigned_to=assigned,
                                            forward_type=ftype, q=q),
        on_complete=lambda n: service.record_export_audit(user, what="leads", fmt=format, filters=f_str, row_count=n),
    )


@router.get("/pipeline/export")
def pipeline_export(request: Request, client_id: str, format: str = "csv", showroom: str = ""):
    service, _, user = _api_current(request, client_id)
    if not (user.has_section("leads") or user.has_section("calls")):
        raise HTTPException(403, "Forbidden")
    f_str = _filters(showroom=showroom)
    return stream_export_response(
        filename=f"{client_id}-pipeline", fmt=format,
        headers=["Name", "Phone", "Column", "Stage", "Temp", "Reason", "Showroom", "Assigned", "Days in stage"],
        rows_iter=service.iter_pipeline_export(user, showroom=showroom),
        on_complete=lambda n: service.record_export_audit(user, what="pipeline", fmt=format, filters=f_str, row_count=n),
    )


@router.get("/stock/export")
def stock_export(request: Request, client_id: str, format: str = "csv", showroom: str = "", q: str = ""):
    service, _, user = _api_current(request, client_id)
    if not user.has_section("stock"):
        raise HTTPException(403, "Forbidden")
    try:
        cars = [c for c in _client(request, client_id).inventory.list_all_cars() if c.status == "available"]
    except Exception:
        cars = []
    if showroom:
        cars = [c for c in cars if c.location == showroom]
    needle = q.strip().lower()
    if needle:
        cars = [c for c in cars if needle in f"{c.id} {c.title} {c.color} {c.fuel} {c.location}".lower()]
    if normalize_role(user.role) in ("branch_manager", "sales_executive"):
        if not user.showroom:
            raise HTTPException(403, "Branch assignment required.")
        if showroom and showroom.strip().lower() != user.showroom.strip().lower():
            raise HTTPException(403, "Forbidden")
        cars = [c for c in cars if (c.location or "").strip().lower() == user.showroom.strip().lower()]
    f_str = _filters(showroom=showroom, q=q)
    return stream_export_response(
        filename=f"{client_id}-stock", fmt=format,
        headers=["ID", "Car", "Price", "KM", "Fuel", "Gearbox", "Owners", "Showroom"],
        rows_iter=([c.id, c.title, c.price, c.km, c.fuel, c.transmission or "", c.owners, c.location or ""]
                   for c in cars),
        on_complete=lambda n: service.record_export_audit(user, what="stock", fmt=format, filters=f_str, row_count=n),
    )


@router.get("/waiting-stock/export")
def waiting_stock_export(request: Request, client_id: str, format: str = "csv",
                         model: str = "", budget: str = "", showroom: str = ""):
    service, _, user = _api_current(request, client_id)
    _require_marketing_or_boss(user)
    budget_max = int(budget) if budget.strip().isdigit() else None
    f_str = _filters(model=model, budget=budget, showroom=showroom)
    return stream_export_response(
        filename=f"{client_id}-waiting-stock", fmt=format,
        headers=["Customer", "Phone", "Model", "Min year", "Max budget", "Fuel", "Branch", "Days waiting", "Expires"],
        rows_iter=service.iter_waiting_stock_export(user, model=model, budget_max=budget_max, showroom=showroom),
        on_complete=lambda n: service.record_export_audit(user, what="waiting_stock", fmt=format, filters=f_str,
                                                          row_count=n),
    )


@router.get("/auto-match-log/export")
def auto_match_log_export(request: Request, client_id: str, format: str = "csv",
                          date: str = "", status: str = "", showroom: str = ""):
    service, _, user = _api_current(request, client_id)
    _require_marketing_or_boss(user)
    f_str = _filters(date=date, status=status, showroom=showroom)
    return stream_export_response(
        filename=f"{client_id}-auto-match-log", fmt=format,
        headers=["Customer", "Phone", "Car ID", "Branch", "Sent at", "Status", "Delivered", "Read", "Replied",
                 "Reopened HOT", "Opted out", "Car Sold"],
        rows_iter=service.iter_auto_match_log_export(user, date_str=date, status=status, showroom=showroom),
        on_complete=lambda n: service.record_export_audit(user, what="auto_match_log", fmt=format, filters=f_str,
                                                          row_count=n),
    )


REPORT_TABLES = {
    "leads_source_score": ["Source", "Score", "Count"],
    "marketing_calls": ["Calls made", "Connected", "Connect rate %", "Avg first call (min)"],
    "conversion_funnel": ["Stage", "Count"],
    "sales_breakdown": ["Branch", "Executive", "Model", "Sold", "Revenue"],
    "lost_reasons": ["Reason", "Count"],
    "stock_aging": ["Car ID", "Branch", "Car", "Status", "Price", "Days in stock"],
    "auto_match_funnel": ["Step", "Count"],
}


@router.get("/reports/export")
def reports_export(request: Request, client_id: str, table: str = "leads_source_score",
                   format: str = "csv", date_from: str = "", date_to: str = ""):
    service, _, user = _api_current(request, client_id)
    if not DashboardService.can_view_reports(user):
        raise HTTPException(403, "Reports access is restricted to Admin.")
    if table not in REPORT_TABLES:
        raise HTTPException(400, "Unknown report table")
    data = service.reports_data(user, date_from=date_from, date_to=date_to)
    f_str = _filters(table=table, date_from=data["date_from"], date_to=data["date_to"])
    return stream_export_response(
        filename=f"{client_id}-report-{table}", fmt=format, headers=REPORT_TABLES[table],
        rows_iter=iter(data[table]),
        on_complete=lambda n: service.record_export_audit(user, what=f"report:{table}", fmt=format, filters=f_str,
                                                          row_count=n),
    )
