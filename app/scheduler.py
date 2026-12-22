"""Background jobs inside the web process (Railway: one always-on container, no separate cron).

Every `ALERTS_EVERY_MINUTES` (0 = off, the local default) each client gets:
  - an alert run (it enforces its own send window, daily caps and dedupe, so running it
    often only makes alerts faster, never more frequent per customer);
  - the 24 h auto-resume sweep for paused chats.
Runs in a daemon thread; a failing job is logged and retried on the next tick.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from app.runtime import Runtime
from app.settings import get_settings
from app.storage.backup import run_daily_backup

log = logging.getLogger(__name__)


_SCHEDULER_LOCK_KEY = 918273645


def run_jobs_once(runtime: Runtime) -> None:
    pool_mgr = getattr(runtime.repo, "_pool", None)
    if pool_mgr is not None and hasattr(pool_mgr, "connection"):
        with pool_mgr.connection() as conn:
            row = conn.execute("SELECT pg_try_advisory_lock(%s) AS locked", (_SCHEDULER_LOCK_KEY,)).fetchone()
            conn.commit()
            if not row or not row.get("locked"):
                log.info("Skipping overlapping scheduler tick (PostgreSQL advisory lock held elsewhere)")
                return
            try:
                _run_jobs_once_inner(runtime)
            finally:
                try:
                    conn.execute("SELECT pg_advisory_unlock(%s)", (_SCHEDULER_LOCK_KEY,))
                    conn.commit()
                except Exception:
                    pass
        return
    _run_jobs_once_inner(runtime)


def _run_jobs_once_inner(runtime: Runtime) -> None:
    from app.whatsapp.webhook import recover_pending_webhook_events

    for client_id, client in runtime.clients.items():
        try:
            recovered = recover_pending_webhook_events(client)
            if recovered:
                log.info("Recovered %d durable webhook event(s) for %s", recovered, client_id)
        except Exception:
            log.exception("Durable webhook recovery for %s crashed", client_id)
        try:
            report = client.alerts.run()
            if report.aborted or report.sent or report.failed:
                log.info("Alerts for %s: sent %d, failed %d%s", client_id, report.sent, report.failed,
                         f", ABORTED: {report.aborted}" if report.aborted else "")
        except Exception:
            log.exception("Alert run for %s crashed", client_id)
        try:
            resumed = client.handoff.auto_resume_all()
            if resumed:
                log.info("Auto-resumed %d paused chat(s) for %s", resumed, client_id)
        except Exception:
            log.exception("Auto-resume sweep for %s crashed", client_id)
        try:
            retries_sent = client.alerts.process_call_retries()
            if retries_sent:
                log.info("Sent %d tried-calling message(s) for %s", retries_sent, client_id)
        except Exception:
            log.exception("Call retry sweep for %s crashed", client_id)
        try:
            expired_res = client.repo.expire_reserved_yard_cars(client_id, client.clock.now())
            if expired_res:
                log.info("Expired %d reserved yard car(s) for %s", expired_res, client_id)
        except Exception:
            log.exception("Yard car reservation expiry for %s crashed", client_id)
        try:
            rem_fn = getattr(client.repo, "generate_due_internal_reminders", None)
            if rem_fn is not None:
                rem_cnt = rem_fn(client_id, now=client.clock.now())
                if rem_cnt:
                    log.info("Generated %d internal reminder notification(s) for %s", rem_cnt, client_id)
        except Exception:
            log.exception("Internal reminder sweep for %s crashed", client_id)
        try:
            eval_fn = getattr(client.repo, "evaluate_operational_alerts", None)
            if eval_fn is not None:
                alert_res = eval_fn(client_id, now=client.clock.now())
                if alert_res.get("created") or alert_res.get("resolved"):
                    log.info("Operational alerts for %s: %s", client_id, alert_res)
        except Exception:
            log.exception("Operational alert sweep for %s crashed", client_id)
    try:
        import os

        settings = get_settings()
        if (
            not os.environ.get("PYTEST_CURRENT_TEST")
            and settings.database_backend == "sqlite"
            and settings.storage_backend == "sqlite"
            and settings.sqlite_path
            and settings.sqlite_path.exists()
        ):
            # Next to the database: on Railway that's the /data volume, while DATA_DIR is unset there and
            # defaults to the container's own disk, which every deploy wipes (backups were lost, 2026-12-22).
            backed_up = run_daily_backup(settings.sqlite_path, settings.sqlite_path.parent, keep_days=14)
            if backed_up is not None:
                log.info("Daily SQLite backup created at %s", backed_up)
        elif (
            not os.environ.get("PYTEST_CURRENT_TEST")
            and settings.database_backend == "postgresql"
            and settings.database_url
        ):
            import json
            from datetime import datetime, timezone
            from app.storage.pg_backup import create_encrypted_pg_backup

            pg_bak_dir = settings.data_dir / "pg_backups"
            latest_file = pg_bak_dir / "latest_backup.json"
            today_str = datetime.now(timezone.utc).date().isoformat()
            already_today = False
            if latest_file.exists():
                try:
                    meta = json.loads(latest_file.read_text(encoding="utf-8"))
                    already_today = str(meta.get("created_at") or "").startswith(today_str)
                except Exception:
                    already_today = False
            if not already_today:
                enc_key = os.environ.get("BACKUP_ENCRYPTION_KEY") or settings.session_secret
                res = create_encrypted_pg_backup(
                    settings.database_url, pg_bak_dir, encryption_key=enc_key, keep_days=14
                )
                log.info("Daily encrypted PostgreSQL backup created: %s", res.get("backup_file"))
    except Exception:
        log.exception("Daily SQLite backup failed")


STOCK_REFRESH_SECONDS = 240  # under the 5-minute stock cache, so the copy a reply reads is never out of date


def keep_stock_fresh(runtime: Runtime, stop: threading.Event, every_s: float = STOCK_REFRESH_SECONDS) -> None:
    """Download each client's stock list now and then every few minutes, so a customer's message never waits for
    it (live 2026-12-22: the first message after the cache ran out waited 1.4-6.5 s for the Carlet list)."""
    failing: set[str] = set()
    while True:
        for client_id, client in runtime.clients.items():
            try:
                client.inventory.refresh()
            except Exception as exc:  # logged once; the adapter keeps serving its last copy meanwhile
                if client_id not in failing:
                    log.warning("Stock list for %s can't be loaded, will keep trying: %s", client_id, exc)
                failing.add(client_id)
            else:
                if client_id in failing:
                    log.info("Stock list for %s loads again", client_id)
                failing.discard(client_id)
        if stop.wait(every_s):
            return


def start_background_jobs(runtime: Runtime, every_minutes: int) -> Callable[[], None]:
    """Start the loop; returns a function that stops it."""
    stop = threading.Event()

    def loop() -> None:
        if stop.wait(60):  # first run a minute after start, once the server is up
            return
        while True:
            run_jobs_once(runtime)
            if stop.wait(every_minutes * 60):
                return

    if every_minutes > 0:
        threading.Thread(target=loop, name="background-jobs", daemon=True).start()
        threading.Thread(target=keep_stock_fresh, args=(runtime, stop), name="stock-refresh", daemon=True).start()
        log.info("Background jobs every %d min (alerts, auto-resume); stock list refreshed every %d s",
                 every_minutes, STOCK_REFRESH_SECONDS)
    return stop.set
