"""Search engine page: free-text search over all procedures."""

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from veille.api.deps import current_user, get_db
from veille.api.search_routes import procedure_brief
from veille.models import Favorite, Procedure, ProcedureState, User
from veille.pipeline.explore import explore

router = APIRouter(prefix="/api/explore", tags=["explore"])


@router.get("")
def explore_procedures(
    q: str = Query(min_length=1, max_length=300),
    scope: str = Query("open", pattern="^(open|all)$"),
    region: list[str] = Query(default=[], max_length=30),
    sort: str = Query("relevance", pattern="^(relevance|published|deadline|amount)$"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0, le=10_000),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    found = explore(
        db, q, open_only=scope == "open", regions=region, sort=sort, limit=limit, offset=offset
    )
    ids = found.pop("ids")
    rows = db.execute(
        select(Procedure, ProcedureState.status, Favorite.procedure_id)
        .outerjoin(ProcedureState, ProcedureState.procedure_id == Procedure.id)
        .outerjoin(
            Favorite, (Favorite.procedure_id == Procedure.id) & (Favorite.user_id == user.id)
        )
        .where(Procedure.id.in_(ids))
    ).all()
    items = {
        p.id: {
            **procedure_brief(p),
            "first_published_at": p.first_published_at,
            "excerpt": (p.description or "")[:600],
            "team_status": team_status or "new",
            "favorite": favorite is not None,
        }
        for p, team_status, favorite in rows
    }
    return {**found, "items": [items[i] for i in ids if i in items]}
