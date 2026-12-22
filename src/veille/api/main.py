"""HTTP API. Everything under /api requires a logged-in user, except /api/auth/login."""

from typing import Any

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from veille.api.auth_routes import router as auth_router
from veille.api.deps import csrf_guard, current_user, get_db
from veille.api.explore_routes import router as explore_router
from veille.api.picks_routes import router as picks_router
from veille.api.procedure_routes import router as procedure_router
from veille.api.search_routes import router as search_router
from veille.api.user_routes import router as user_router
from veille.config import get_settings
from veille.db import get_engine
from veille.logging import configure_logging
from veille.models import ConnectorRun, ConnectorState, Notice, User

settings = get_settings()
configure_logging(settings.log_level, settings.log_json)
app = FastAPI(
    title="Tracking Market",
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
app.include_router(explore_router)
app.include_router(picks_router)
app.include_router(user_router)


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


@app.get("/api/referentials/cpv")
def cpv_lookup(q: str = "", limit: int = 20, _: User = Depends(current_user)):
    """CPV codes by code prefix or French label words (search editor autocomplete)."""
    from veille.parsers.common import normalize_org_name
    from veille.referentials import cpv_codes

    q = q.strip()
    if not q:
        return []
    codes = cpv_codes().values()
    if q.isdigit():
        hits = [c for c in codes if c.code.startswith(q)]
    else:
        words = normalize_org_name(q).split()
        hits = [c for c in codes if all(w in normalize_org_name(c.label_fr) for w in words)]
        hits.sort(key=lambda c: (len(c.code.rstrip("0")), c.code))
    return [{"code": c.code, "label": c.label_fr} for c in hits[: max(1, min(limit, 50))]]


@app.get("/api/referentials/zones")
def zones(db: Session = Depends(get_db), _: User = Depends(current_user)):
    regions = db.execute(text("SELECT code, name FROM regions ORDER BY name")).all()
    deps = db.execute(text("SELECT code, name, region_code FROM departments ORDER BY code")).all()
    return {
        "regions": [{"code": c, "name": n} for c, n in regions],
        "departments": [{"code": c, "name": n, "region_code": r} for c, n, r in deps],
    }
