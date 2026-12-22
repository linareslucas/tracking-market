"""Worker process: APScheduler (Europe/Paris) enqueues jobs, a loop executes them.

Each job runs in isolation: an exception in one connector is recorded on the job and the
connector run, and the loop moves on.
"""

import os
import socket
import time
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import Engine

from veille.config import Settings
from veille.connectors import get_connector
from veille.logging import get_logger
from veille.pipeline.ingest import run_connector
from veille.storage import RawStore
from veille.worker import queue

log = get_logger(__name__)

# Default schedules (Europe/Paris). BOAMP publishes twice a day, TED once (OJ S, ~09:00 CET).
CONNECTOR_SCHEDULES: dict[str, str] = {
    "dummy": "0 */6 * * *",
    "boamp": "15 6,13,19 * * *",  # BOAMP publishes twice a day, 7/7
    "ted": "30 10,15 * * 1-5",  # OJ S issue available in the morning, Mon-Fri
}


def handle_run_connector(engine: Engine, settings: Settings, payload: dict[str, Any]) -> None:
    connector = get_connector(payload["connector"])
    backfill_from = None
    if days := payload.get("backfill_days"):
        backfill_from = date.today() - timedelta(days=int(days))
    result = run_connector(
        connector, engine, RawStore(settings.raw_storage_dir), backfill_from=backfill_from
    )
    if result.status == "failed":
        raise RuntimeError(f"connector {connector.name} failed (run {result.run_id})")
    if result.items_new:
        queue.enqueue(engine, "dedup", {})


def handle_dedup(engine: Engine, settings: Settings, payload: dict[str, Any]) -> None:
    from veille.pipeline.awards import build_notice_awards
    from veille.pipeline.dedup import run_dedup

    run_dedup(engine)
    build_notice_awards(engine)
    queue.enqueue(engine, "matching", {})
    queue.enqueue(engine, "sirene", {})


def handle_matching(engine: Engine, settings: Settings, payload: dict[str, Any]) -> None:
    from veille.pipeline.matching import run_matching

    run_matching(engine)
    queue.enqueue(engine, "qualify", {})


def handle_digest(engine: Engine, settings: Settings, payload: dict[str, Any]) -> None:
    from veille.digest.send import send_digests

    if not settings.smtp_host or not settings.mail_from:
        log.warning("digest.skipped", reason="SMTP not configured")
        return
    send_digests(engine, settings=settings)


def handle_alerts(engine: Engine, settings: Settings, payload: dict[str, Any]) -> None:
    from veille.pipeline.health import send_alerts

    if not settings.smtp_host or not settings.mail_from:
        log.warning("alerts.skipped", reason="SMTP not configured")
        return
    send_alerts(engine, settings=settings)


def handle_qualify(engine: Engine, settings: Settings, payload: dict[str, Any]) -> None:
    from veille.llm.qualify import run_qualification

    run_qualification(engine, settings=settings)
    queue.enqueue(engine, "picks", {})


def handle_picks(engine: Engine, settings: Settings, payload: dict[str, Any]) -> None:
    from veille.llm.picks import run_picks

    run_picks(engine, settings=settings)


def handle_agency_refresh(engine: Engine, settings: Settings, payload: dict[str, Any]) -> None:
    from veille.pipeline.agency import refresh_agency_site

    refresh_agency_site(engine, settings=settings)


def handle_sirene(engine: Engine, settings: Settings, payload: dict[str, Any]) -> None:
    from veille.pipeline.sirene import enrich_organizations

    enrich_organizations(engine, limit=int(payload.get("limit", 2000)))


def handle_decp(engine: Engine, settings: Settings, payload: dict[str, Any]) -> None:
    from veille.pipeline.decp import run_decp

    result = run_decp(engine)
    if result["status"] != "success":
        raise RuntimeError(f"DECP import failed: {result['error']}")


HANDLERS: dict[str, Callable[[Engine, Settings, dict[str, Any]], None]] = {
    "run_connector": handle_run_connector,
    "dedup": handle_dedup,
    "sirene": handle_sirene,
    "decp": handle_decp,
    "matching": handle_matching,
    "qualify": handle_qualify,
    "picks": handle_picks,
    "agency_refresh": handle_agency_refresh,
    "digest": handle_digest,
    "alerts": handle_alerts,
}


def run_one(engine: Engine, settings: Settings, worker_id: str) -> bool:
    """Claim and execute a single job. Returns False if the queue was empty."""
    job = queue.claim(engine, worker_id)
    if job is None:
        return False
    bound = log.bind(job_id=job.id, kind=job.kind)
    try:
        HANDLERS[job.kind](engine, settings, job.payload)
    except Exception as exc:
        bound.error("job.failed", error=str(exc), attempts=job.attempts)
        queue.fail(engine, job.id, f"{type(exc).__name__}: {exc}")
    else:
        queue.complete(engine, job.id)
        bound.info("job.done")
    return True


def _close_expired(engine: Engine) -> None:
    from veille.pipeline.dedup import close_expired

    log.info("procedures.closed_expired", count=close_expired(engine))


def build_scheduler(engine: Engine, settings: Settings) -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone=settings.timezone)
    for name in settings.enabled_connector_list:
        cron = CONNECTOR_SCHEDULES.get(name)
        if cron is None:
            log.warning("scheduler.no_schedule", connector=name)
            continue
        scheduler.add_job(
            queue.enqueue,
            CronTrigger.from_crontab(cron, timezone=settings.timezone),
            args=[engine, "run_connector", {"connector": name}],
            id=f"connector:{name}",
            replace_existing=True,
            misfire_grace_time=3600,
            coalesce=True,
        )
    # Digests: checked hourly; each user receives theirs at their hour (default 07:00),
    # or at the next run if the worker was down. Qualification is refreshed just before 07:00.
    scheduler.add_job(
        queue.enqueue,
        CronTrigger.from_crontab("1 * * * *", timezone=settings.timezone),
        args=[engine, "digest", {}],
        id="digest",
        replace_existing=True,
        misfire_grace_time=1800,
        coalesce=True,
    )
    scheduler.add_job(
        queue.enqueue,
        CronTrigger.from_crontab("40 6 * * *", timezone=settings.timezone),
        args=[engine, "matching", {}],
        id="matching_before_digest",
        replace_existing=True,
        misfire_grace_time=1800,
        coalesce=True,
    )
    scheduler.add_job(
        _close_expired,
        CronTrigger.from_crontab("20 0 * * *", timezone=settings.timezone),
        args=[engine],
        id="close_expired",
        replace_existing=True,
        misfire_grace_time=7200,
        coalesce=True,
    )
    # The agency's site changes rarely: read again once a week.
    scheduler.add_job(
        queue.enqueue,
        CronTrigger.from_crontab("0 4 * * sun", timezone=settings.timezone),
        args=[engine, "agency_refresh", {}],
        id="agency_refresh",
        replace_existing=True,
        misfire_grace_time=7200,
        coalesce=True,
    )
    # Connector health check, once a day after the morning collections (spec §8).
    scheduler.add_job(
        queue.enqueue,
        CronTrigger.from_crontab("15 12 * * *", timezone=settings.timezone),
        args=[engine, "alerts", {}],
        id="alerts",
        replace_existing=True,
        misfire_grace_time=3600,
        coalesce=True,
    )
    # DECP consolidated file is refreshed around 06:00 Paris.
    scheduler.add_job(
        queue.enqueue,
        CronTrigger.from_crontab("45 7 * * *", timezone=settings.timezone),
        args=[engine, "decp", {}],
        id="decp",
        replace_existing=True,
        misfire_grace_time=3600,
        coalesce=True,
    )
    scheduler.add_job(
        queue.requeue_stale, "interval", minutes=15, args=[engine], id="requeue_stale"
    )
    scheduler.add_job(
        queue.close_interrupted_runs,
        "interval",
        minutes=30,
        args=[engine],
        id="close_interrupted_runs",
    )
    return scheduler


def serve(engine: Engine, settings: Settings, poll_seconds: float = 5.0) -> None:
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    queue.close_interrupted_runs(engine)
    scheduler = build_scheduler(engine, settings)
    scheduler.start()
    log.info("worker.start", worker_id=worker_id, connectors=settings.enabled_connector_list)
    try:
        while True:
            if not run_one(engine, settings, worker_id):
                time.sleep(poll_seconds)
    finally:
        scheduler.shutdown(wait=False)
