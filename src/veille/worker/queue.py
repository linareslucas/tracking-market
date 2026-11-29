"""Minimal persistent job queue in PostgreSQL (SELECT ... FOR UPDATE SKIP LOCKED)."""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from veille.models import Job


def enqueue(
    engine: Engine,
    kind: str,
    payload: dict[str, Any] | None = None,
    *,
    run_at: datetime | None = None,
    max_attempts: int = 3,
    dedupe: bool = True,
) -> int | None:
    """Add a job. With `dedupe`, skip if an identical job is already pending or running."""
    payload = payload or {}
    with Session(engine) as session:
        if dedupe:
            exists = session.scalar(
                select(Job.id).where(
                    Job.kind == kind,
                    Job.payload == payload,
                    Job.status.in_(("pending", "running")),
                )
            )
            if exists:
                return None
        job = Job(
            kind=kind,
            payload=payload,
            run_at=run_at or datetime.now(UTC),
            max_attempts=max_attempts,
        )
        session.add(job)
        session.commit()
        return job.id


def claim(engine: Engine, worker_id: str) -> Job | None:
    """Atomically take the oldest due pending job."""
    with Session(engine) as session:
        row = session.execute(
            text(
                """
                UPDATE jobs SET status = 'running', locked_by = :worker, locked_at = now(),
                       attempts = attempts + 1, updated_at = now()
                WHERE id = (
                    SELECT id FROM jobs
                    WHERE status = 'pending' AND run_at <= now()
                    ORDER BY run_at, id
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1
                )
                RETURNING id
                """
            ),
            {"worker": worker_id},
        ).first()
        session.commit()
        return session.get(Job, row.id) if row else None


def complete(engine: Engine, job_id: int) -> None:
    with Session(engine) as session:
        job = session.get(Job, job_id)
        job.status = "done"
        job.locked_by = None
        session.commit()


def fail(engine: Engine, job_id: int, error: str) -> None:
    """Record an error; retry with exponential backoff until max_attempts is reached."""
    with Session(engine) as session:
        job = session.get(Job, job_id)
        job.last_error = error[:10_000]
        job.locked_by = None
        if job.attempts >= job.max_attempts:
            job.status = "failed"
        else:
            job.status = "pending"
            job.run_at = datetime.now(UTC) + timedelta(minutes=2**job.attempts)
        session.commit()


def requeue_stale(engine: Engine, older_than: timedelta = timedelta(hours=2)) -> int:
    """Release jobs left 'running' by a crashed worker."""
    with Session(engine) as session:
        res = session.execute(
            text(
                "UPDATE jobs SET status='pending', locked_by=NULL "
                "WHERE status='running' AND locked_at < now() - :age"
            ),
            {"age": older_than},
        )
        session.commit()
        return res.rowcount


def close_interrupted_runs(engine: Engine, older_than: timedelta = timedelta(hours=6)) -> int:
    """Connector runs left 'running' by a crashed process are marked 'interrupted'."""
    with Session(engine) as session:
        res = session.execute(
            text(
                "UPDATE connector_runs SET status='interrupted', ended_at=now(), "
                "error_log=coalesce(error_log, '') || 'process stopped before the end of the run' "
                "WHERE status='running' AND started_at < now() - :age"
            ),
            {"age": older_than},
        )
        session.commit()
        return res.rowcount
