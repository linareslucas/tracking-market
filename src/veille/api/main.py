"""HTTP API (phase 0: health and connector status only)."""

from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from veille.config import get_settings
from veille.db import get_engine
from veille.logging import configure_logging
from veille.models import ConnectorRun, ConnectorState, Notice

settings = get_settings()
configure_logging(settings.log_level, settings.log_json)
app = FastAPI(title="Veille marchés publics", version="0.1.0")


@app.get("/health")
def health() -> JSONResponse:
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        return JSONResponse({"status": "error", "db": str(exc)}, status_code=503)
    return JSONResponse({"status": "ok"})


@app.get("/api/connectors")
def connectors() -> list[dict[str, Any]]:
    with Session(get_engine()) as session:
        last_run_ids = (
            select(func.max(ConnectorRun.id)).group_by(ConnectorRun.connector).scalar_subquery()
        )
        runs = session.scalars(select(ConnectorRun).where(ConnectorRun.id.in_(last_run_ids))).all()
        states = {s.connector: s.cursor for s in session.scalars(select(ConnectorState))}
        counts = dict(
            session.execute(select(Notice.source, func.count()).group_by(Notice.source)).all()
        )
        return [
            {
                "connector": r.connector,
                "last_run": {
                    "status": r.status,
                    "started_at": r.started_at,
                    "ended_at": r.ended_at,
                    "items_fetched": r.items_fetched,
                    "items_new": r.items_new,
                    "items_failed": r.items_failed,
                },
                "cursor": states.get(r.connector),
                "notices": counts.get(r.connector, 0),
            }
            for r in runs
        ]
