from sqlalchemy.orm import Session

from veille.config import Settings
from veille.models import Job
from veille.worker import queue
from veille.worker.runner import run_one


def test_enqueue_dedupes_and_claim_is_exclusive(db):
    a = queue.enqueue(db, "run_connector", {"connector": "dummy"})
    assert a is not None
    assert queue.enqueue(db, "run_connector", {"connector": "dummy"}) is None
    job = queue.claim(db, "w1")
    assert job.id == a and job.status == "running" and job.attempts == 1
    assert queue.claim(db, "w2") is None


def test_failed_job_is_retried_then_marked_failed(db):
    job_id = queue.enqueue(db, "run_connector", {"connector": "nope"}, max_attempts=2)
    settings = Settings()
    assert run_one(db, settings, "w")  # unknown connector -> KeyError -> retry scheduled
    with Session(db) as s:
        job = s.get(Job, job_id)
        assert job.status == "pending" and "unknown connector" in job.last_error
        job.run_at = job.created_at  # make it due now
        s.commit()
    assert run_one(db, settings, "w")
    with Session(db) as s:
        assert s.get(Job, job_id).status == "failed"


def test_worker_runs_dummy_connector_job(db, tmp_path):
    queue.enqueue(db, "run_connector", {"connector": "dummy"})
    settings = Settings(raw_storage_dir=tmp_path)
    assert run_one(db, settings, "w")  # connector run, which queues a dedup job
    assert run_one(db, settings, "w")  # dedup + awards, which queues SIRENE enrichment
    with Session(db) as s:
        jobs = {j.kind: j.status for j in s.query(Job)}
    # The SIRENE job would call the real API: only check that it was queued.
    assert jobs == {
        "run_connector": "done",
        "dedup": "done",
        "matching": "pending",
        "sirene": "pending",
    }


def test_close_interrupted_runs(db):
    from datetime import UTC, datetime, timedelta

    from veille.models import ConnectorRun

    with Session(db) as s:
        s.add(
            ConnectorRun(
                connector="decp",
                status="running",
                started_at=datetime.now(UTC) - timedelta(hours=7),
            )
        )
        s.add(ConnectorRun(connector="boamp", status="running"))
        s.commit()
    assert queue.close_interrupted_runs(db) == 1
    with Session(db) as s:
        statuses = {r.connector: r.status for r in s.query(ConnectorRun)}
    assert statuses == {"decp": "interrupted", "boamp": "running"}
