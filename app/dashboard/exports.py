"""Streaming CSV & Excel (.xlsx) exports with formula-injection protection and audit logging."""

from __future__ import annotations

import csv
import io
import tempfile
from collections.abc import Callable, Iterable
from datetime import date, datetime
from typing import Any

import openpyxl
from fastapi.responses import StreamingResponse

from app.core.phone import mask_phone
from app.storage.models import StaffUser

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_cell(value: Any) -> Any:
    """Escape strings starting with = + - @ (or tab/CR) against Excel formula injection."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (int, float)):
        return value
    text = str(value)
    if text and (text[0] in _FORMULA_PREFIXES or text.lstrip()[:1] in _FORMULA_PREFIXES):
        return "'" + text
    return text


from app.dashboard.authz import AuthPolicy


def export_phone(phone: str, user: StaffUser) -> str:
    """Only admin/marketing_manager export full phone numbers; others get masked."""
    ctx = AuthPolicy.context_from_user(user)
    if AuthPolicy.can_export_full_phone(ctx, user.client_id):
        return phone
    return mask_phone(phone)


def stream_export_response(
    *,
    filename: str,
    fmt: str,
    headers: list[str],
    rows_iter: Iterable[list[Any]],
    on_complete: Callable[[int], None] | None = None,
) -> StreamingResponse:
    """Stream CSV or write-only XLSX without materializing all rows in memory."""
    clean_fmt = (fmt or "csv").strip().lower()
    if clean_fmt == "xlsx":
        return _stream_xlsx(filename, headers, rows_iter, on_complete)
    return _stream_csv(filename, headers, rows_iter, on_complete)


def _stream_csv(
    filename: str,
    headers: list[str],
    rows_iter: Iterable[list[Any]],
    on_complete: Callable[[int], None] | None,
) -> StreamingResponse:
    def _gen():
        buf = io.StringIO()
        writer = csv.writer(buf)
        # UTF-8 BOM so Excel opens Unicode (₹, Malayalam, etc.) cleanly
        yield "\ufeff".encode("utf-8")
        writer.writerow([sanitize_cell(h) for h in headers])
        yield buf.getvalue().encode("utf-8")
        buf.seek(0)
        buf.truncate(0)
        count = 0
        for row in rows_iter:
            writer.writerow([sanitize_cell(cell) for cell in row])
            yield buf.getvalue().encode("utf-8")
            buf.seek(0)
            buf.truncate(0)
            count += 1
        if on_complete is not None:
            on_complete(count)

    return StreamingResponse(
        _gen(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}.csv"'},
    )


def _stream_xlsx(
    filename: str,
    headers: list[str],
    rows_iter: Iterable[list[Any]],
    on_complete: Callable[[int], None] | None,
) -> StreamingResponse:
    # Build via openpyxl write_only=True backed by a SpooledTemporaryFile so large exports stream cleanly
    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet(title="Export")
    ws.append([sanitize_cell(h) for h in headers])
    count = 0
    for row in rows_iter:
        ws.append([sanitize_cell(cell) for cell in row])
        count += 1
    if on_complete is not None:
        on_complete(count)

    tmp = tempfile.SpooledTemporaryFile(max_size=1024 * 1024)
    wb.save(tmp)
    tmp.seek(0)

    def _gen():
        try:
            while True:
                chunk = tmp.read(65536)
                if not chunk:
                    break
                yield chunk
        finally:
            tmp.close()

    return StreamingResponse(
        _gen(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}.xlsx"'},
    )
