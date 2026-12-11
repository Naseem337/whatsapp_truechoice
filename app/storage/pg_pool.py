"""PostgreSQL connection pool, target isolation safeguards, and transaction helpers."""

from __future__ import annotations

from contextlib import contextmanager
import re
import threading
from typing import Any, Iterator
from urllib.parse import urlparse

import psycopg
from psycopg import errors as pg_errors
from psycopg.rows import dict_row, tuple_row
from psycopg_pool import ConnectionPool


class PgError(RuntimeError):
    """Base PostgreSQL repository/pool error."""


class PgConflictError(PgError):
    """Unique or serialization/deadlock conflict mapped safely without raw SQL."""


class PgConstraintError(PgError):
    """Foreign key, check, or not-null constraint violation."""


class UnsafeTargetError(ValueError):
    """Raised when a test/migration target is missing, ambiguous, or production-labelled."""


def redact_dsn(dsn: str) -> str:
    """Return DSN with password masked for safe logging."""
    return re.sub(r":([^:@/]+)@", ":***@", dsn or "")


def assert_safe_test_target(dsn: str, *, allow_destructive: bool = False) -> None:
    """Reject missing, ambiguous, or production-labelled PostgreSQL targets."""
    raw = (dsn or "").strip()
    if not raw:
        raise UnsafeTargetError("Target DATABASE_URL is required.")
    if not raw.startswith(("postgresql://", "postgres://")):
        raise UnsafeTargetError("Target DATABASE_URL must be a postgresql:// URI.")
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    db_name = (parsed.path or "").lstrip("/").lower()
    low = raw.lower()
    for forbidden in ("prod", "production", "railway.app", "render.com", "rds.amazonaws", "supabase", "neon.tech"):
        if forbidden in host or forbidden in db_name:
            raise UnsafeTargetError(f"Refusing production-labelled target ({forbidden}).")
    if allow_destructive:
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise UnsafeTargetError("Destructive test operations are restricted to localhost.")
        if not any(tag in db_name for tag in ("_test", "_dev", "test_", "dev_")):
            raise UnsafeTargetError(f"Destructive operation requires a *_test or *_dev database name, got {db_name!r}.")


class PgPoolManager:
    """Managed psycopg_pool wrapper with timeouts, UTC timezone, health checks, and safe rollback."""

    def __init__(
        self,
        dsn: str,
        *,
        min_size: int = 1,
        max_size: int = 5,
        connect_timeout: int = 10,
        acquire_timeout: float = 10.0,
        statement_timeout_ms: int = 15000,
        lock_timeout_ms: int = 5000,
        idle_in_tx_timeout_ms: int = 30000,
    ) -> None:
        if not (dsn or "").strip().startswith(("postgresql://", "postgres://")):
            raise UnsafeTargetError("Invalid PostgreSQL DSN.")
        self._dsn = dsn
        self._acquire_timeout = acquire_timeout
        opts = (
            f"-c timezone=UTC "
            f"-c statement_timeout={int(statement_timeout_ms)} "
            f"-c lock_timeout={int(lock_timeout_ms)} "
            f"-c idle_in_transaction_session_timeout={int(idle_in_tx_timeout_ms)}"
        )
        self._pool = ConnectionPool(
            conninfo=dsn,
            min_size=max(1, int(min_size)),
            max_size=max(int(min_size), int(max_size)),
            timeout=acquire_timeout,
            max_idle=300.0,
            max_lifetime=1800.0,
            check=ConnectionPool.check_connection,
            kwargs={
                "row_factory": dict_row,
                "connect_timeout": int(connect_timeout),
                "options": opts,
                "autocommit": False,
            },
            open=True,
        )

    @property
    def pool(self) -> ConnectionPool:
        return self._pool

    def ping(self) -> bool:
        with self._pool.connection(timeout=self._acquire_timeout) as conn:
            row = conn.execute("SELECT 1 AS ok").fetchone()
            return bool(row and row["ok"] == 1)

    @contextmanager
    def connection(self) -> Iterator[psycopg.Connection[Any]]:
        with self._pool.connection(timeout=self._acquire_timeout) as conn:
            yield conn

    @contextmanager
    def transaction(self, *, isolation_level: str | None = None) -> Iterator[psycopg.Connection[Any]]:
        with self._pool.connection(timeout=self._acquire_timeout) as conn:
            try:
                if isolation_level:
                    conn.execute(f"BEGIN ISOLATION LEVEL {isolation_level}")
                else:
                    conn.execute("BEGIN")
                yield conn
                conn.commit()
            except pg_errors.UniqueViolation as exc:
                conn.rollback()
                raise PgConflictError("Unique constraint conflict.") from exc
            except (pg_errors.SerializationFailure, pg_errors.DeadlockDetected, pg_errors.LockNotAvailable) as exc:
                conn.rollback()
                raise PgConflictError("Concurrent transaction conflict; please retry.") from exc
            except (pg_errors.ForeignKeyViolation, pg_errors.CheckViolation, pg_errors.NotNullViolation) as exc:
                conn.rollback()
                raise PgConstraintError("Database integrity constraint violated.") from exc
            except Exception:
                conn.rollback()
                raise

    def close(self) -> None:
        self._pool.close()


class _DualRow(dict):
    """Row mapping that supports both sqlite3.Row column-name and positional index access.

    Stores the raw positional tuple separately so queries with duplicate/unnamed
    columns (e.g. multiple ``SUM(...)`` expressions) preserve every column index.
    """

    def __init__(self, cols: list[str], vals: tuple[Any, ...]) -> None:
        super().__init__(zip(cols, vals))
        self._values = vals

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, (int, slice)):
            return self._values[key]
        return super().__getitem__(key)


_JSON_EXTRACT_RE = re.compile(
    r"json_extract\(\s*([a-zA-Z_][a-zA-Z0-9_.]*)\s*,\s*'\$\.([a-zA-Z0-9_]+)'\s*\)",
    re.IGNORECASE,
)
_ROWID_RE = re.compile(r"\b([a-zA-Z_][a-zA-Z0-9_]*\.)?rowid\b", re.IGNORECASE)
_BEGIN_IMMEDIATE_RE = re.compile(r"\bBEGIN\s+IMMEDIATE\b", re.IGNORECASE)


def _translate_outside_literals(segment: str, *, escape_percent: bool) -> str:
    """Translate SQLite syntax to PostgreSQL for a non-quoted SQL segment."""
    out = _BEGIN_IMMEDIATE_RE.sub("BEGIN", segment)

    def _sub_rowid(m: re.Match[str]) -> str:
        prefix = m.group(1) or ""
        return f"((({prefix}ctid::text::point)[0])::bigint * 65536 + (({prefix}ctid::text::point)[1])::bigint)"

    out = _ROWID_RE.sub(_sub_rowid, out)
    if escape_percent:
        out = out.replace("%", "%%")
    out = out.replace("?", "%s")
    return out


def translate_sqlite_sql_to_pg(sql: str, *, has_params: bool = False) -> str:
    """Translate SQLite SQL (qmark placeholders, BEGIN IMMEDIATE, rowid, json_extract) to PostgreSQL.

    Single-quoted string literals, double-quoted identifiers, and SQL comments are preserved
    verbatim (only literal '%' is escaped to '%%' when parameters are supplied).
    """
    sql = _JSON_EXTRACT_RE.sub(r"(NULLIF(\1, '')::jsonb ->> '\2')", sql)
    parts: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        # Single-quoted string literal
        if ch == "'":
            if buf:
                parts.append(_translate_outside_literals("".join(buf), escape_percent=has_params))
                buf.clear()
            j = i + 1
            while j < n:
                if sql[j] == "'" and j + 1 < n and sql[j + 1] == "'":
                    j += 2
                    continue
                if sql[j] == "'":
                    j += 1
                    break
                j += 1
            lit = sql[i:j]
            parts.append(lit.replace("%", "%%") if has_params else lit)
            i = j
            continue
        # Double-quoted identifier
        if ch == '"':
            if buf:
                parts.append(_translate_outside_literals("".join(buf), escape_percent=has_params))
                buf.clear()
            j = i + 1
            while j < n:
                if sql[j] == '"' and j + 1 < n and sql[j + 1] == '"':
                    j += 2
                    continue
                if sql[j] == '"':
                    j += 1
                    break
                j += 1
            ident = sql[i:j]
            parts.append(ident.replace("%", "%%") if has_params else ident)
            i = j
            continue
        # Line comment --
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            if buf:
                parts.append(_translate_outside_literals("".join(buf), escape_percent=has_params))
                buf.clear()
            j = sql.find("\n", i + 2)
            j = n if j == -1 else j + 1
            cmt = sql[i:j]
            parts.append(cmt.replace("%", "%%") if has_params else cmt)
            i = j
            continue
        # Block comment /* ... */
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            if buf:
                parts.append(_translate_outside_literals("".join(buf), escape_percent=has_params))
                buf.clear()
            j = sql.find("*/", i + 2)
            j = n if j == -1 else j + 2
            cmt = sql[i:j]
            parts.append(cmt.replace("%", "%%") if has_params else cmt)
            i = j
            continue
        buf.append(ch)
        i += 1
    if buf:
        parts.append(_translate_outside_literals("".join(buf), escape_percent=has_params))
    return "".join(parts)


class _PgCursor:
    """sqlite3.Cursor-compatible wrapper over fetched PostgreSQL rows."""

    def __init__(self, rows: list[_DualRow], rowcount: int = 0) -> None:
        self._rows = rows
        self._pos = 0
        self.rowcount = rowcount
        self.lastrowid = 0

    def fetchone(self) -> _DualRow | None:
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchall(self) -> list[_DualRow]:
        if self._pos == 0:
            self._pos = len(self._rows)
            return self._rows
        rest = self._rows[self._pos :]
        self._pos = len(self._rows)
        return rest

    def __iter__(self) -> Iterator[_DualRow]:
        return iter(self.fetchall())


class PgConnectionAdapter:
    """sqlite3.Connection-compatible adapter backed by PgPoolManager.

    - Pins a pool connection per thread across explicit BEGIN / implicit write transactions
      until commit() or rollback().
    - Releases read-only single-statement queries immediately back to the pool.
    """

    def __init__(self, pool_mgr: PgPoolManager) -> None:
        self._pool_mgr = pool_mgr
        self._local = threading.local()

    def _pinned_ctx(self) -> Any:
        return getattr(self._local, "ctx", None)

    def _pinned_conn(self) -> psycopg.Connection[Any] | None:
        return getattr(self._local, "conn", None)

    def _pin(self) -> psycopg.Connection[Any]:
        conn = self._pinned_conn()
        if conn is not None:
            return conn
        ctx = self._pool_mgr.connection()
        conn = ctx.__enter__()
        self._local.ctx = ctx
        self._local.conn = conn
        return conn

    def _unpin(self, exc_type: Any = None, exc_val: Any = None, exc_tb: Any = None) -> None:
        ctx = self._pinned_ctx()
        self._local.ctx = None
        self._local.conn = None
        if ctx is not None:
            ctx.__exit__(exc_type, exc_val, exc_tb)

    def _is_read_only(self, sql: str) -> bool:
        stripped = sql.lstrip()
        upper = stripped[:16].upper()
        return upper.startswith("SELECT") or upper.startswith("WITH ")

    def _exec_on_conn(
        self,
        conn: psycopg.Connection[Any],
        pg_sql: str,
        params: Any,
    ) -> _PgCursor:
        try:
            with conn.cursor(row_factory=tuple_row) as cur:
                cur.execute(pg_sql, params)
                rowcount = cur.rowcount if cur.rowcount is not None else 0
                if cur.description is not None:
                    cols = [d.name for d in cur.description]
                    rows = [_DualRow(cols, tuple(r)) for r in cur.fetchall()]
                else:
                    rows = []
                return _PgCursor(rows, rowcount=rowcount)
        except pg_errors.UniqueViolation as exc:
            raise PgConflictError("Unique constraint conflict.") from exc
        except (pg_errors.SerializationFailure, pg_errors.DeadlockDetected, pg_errors.LockNotAvailable) as exc:
            raise PgConflictError("Concurrent transaction conflict; please retry.") from exc
        except (pg_errors.ForeignKeyViolation, pg_errors.CheckViolation, pg_errors.NotNullViolation) as exc:
            raise PgConstraintError("Database integrity constraint violated.") from exc

    def execute(self, sql: str, params: Any = None) -> _PgCursor:
        has_params = params is not None
        pg_sql = translate_sqlite_sql_to_pg(sql, has_params=has_params)
        pinned = self._pinned_conn()
        if pinned is not None:
            return self._exec_on_conn(pinned, pg_sql, params)
        if self._is_read_only(pg_sql):
            with self._pool_mgr.connection() as conn:
                return self._exec_on_conn(conn, pg_sql, params)
        # Write or BEGIN statement: pin a connection for the transaction
        conn = self._pin()
        try:
            return self._exec_on_conn(conn, pg_sql, params)
        except Exception:
            try:
                conn.rollback()
            finally:
                self._unpin()
            raise

    def executemany(self, sql: str, seq_of_params: Any) -> _PgCursor:
        items = list(seq_of_params)
        if not items:
            return _PgCursor([], rowcount=0)
        pg_sql = translate_sqlite_sql_to_pg(sql, has_params=True)
        conn = self._pin()
        try:
            with conn.cursor() as cur:
                cur.executemany(pg_sql, items)
                return _PgCursor([], rowcount=cur.rowcount or 0)
        except pg_errors.UniqueViolation as exc:
            conn.rollback()
            self._unpin()
            raise PgConflictError("Unique constraint conflict.") from exc
        except Exception:
            try:
                conn.rollback()
            finally:
                self._unpin()
            raise

    def commit(self) -> None:
        conn = self._pinned_conn()
        if conn is None:
            return
        try:
            conn.commit()
        finally:
            self._unpin()

    def rollback(self) -> None:
        conn = self._pinned_conn()
        if conn is None:
            return
        try:
            conn.rollback()
        finally:
            self._unpin()

    def close(self) -> None:
        self._unpin()

    def __enter__(self) -> "PgConnectionAdapter":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if exc_type is not None:
            self.rollback()
        else:
            self.commit()

