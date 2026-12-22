"""HTTP API. Everything under /api requires a logged-in user, except /api/auth/login."""

from typing import Any

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from veille.api.auth_routes import router as auth_router
from veille.api.deps import csrf_guard, current_user, get_db
from veille.api.procedure_routes import router as procedure_router
from veille.api.search_routes import router as search_router
from veille.config import get_settings
from veille.db import get_engine
from veille.logging import configure_logging
from veille.models import ConnectorRun, ConnectorState, Notice, User

settings = get_settings()
configure_logging(settings.log_level, settings.log_json)
app = FastAPI(
    title="Veille marchés publics",
    version="0.2.0",
    dependencies=[Depends(csrf_guard)],
    # The interactive API docs expose the whole surface: only outside production.
    docs_url=None if settings.env == "prod" else "/api/docs",
    redoc_url=None,
    openapi_url=None if settings.env == "prod" else "/api/openapi.json",
)
app.include_router(auth_router)
app.include_router(search_router)
app.include_router(procedure_router)


@app.get("/health")
def health() -> JSONResponse:
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        return JSONResponse({"status": "error", "db": str(exc)}, status_code=503)
    return JSONResponse({"status": "ok"})


@app.get("/api/connectors")
def connectors(
    db: Session = Depends(get_db), _: User = Depends(current_user)
) -> list[dict[str, Any]]:
    last_run_ids = (
        select(func.max(ConnectorRun.id)).group_by(ConnectorRun.connector).scalar_subquery()
    )
    runs = db.scalars(select(ConnectorRun).where(ConnectorRun.id.in_(last_run_ids))).all()
    states = {s.connector: s.cursor for s in db.scalars(select(ConnectorState))}
    counts = dict(db.execute(select(Notice.source, func.count()).group_by(Notice.source)).all())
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


@app.get("/api/dashboard")
def dashboard_view(db: Session = Depends(get_db), _: User = Depends(current_user)):
    from veille.pipeline.health import dashboard

    return dashboard(db)
