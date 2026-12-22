"""Sélection du jour: the procedures the AI finds the agency best placed to win."""

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from veille.api.deps import current_user, get_db
from veille.api.search_routes import procedure_brief
from veille.config import get_settings
from veille.llm.qualify import paris_today
from veille.models import AgencyDocument, DailyPick, Favorite, Procedure, ProcedureState, User
from veille.pipeline.agency import past_contracts

router = APIRouter(prefix="/api/picks", tags=["picks"])
HISTORY = timedelta(days=14)


@router.get("")
def daily_picks(
    db: Session = Depends(get_db), user: User = Depends(current_user)
) -> dict[str, Any]:
    today = paris_today()
    rows = db.execute(
        select(DailyPick, Procedure, ProcedureState.status, Favorite.procedure_id)
        .join(Procedure, Procedure.id == DailyPick.procedure_id)
        .outerjoin(ProcedureState, ProcedureState.procedure_id == Procedure.id)
        .outerjoin(
            Favorite, (Favorite.procedure_id == Procedure.id) & (Favorite.user_id == user.id)
        )
        .where(DailyPick.day >= today - HISTORY)
        .order_by(DailyPick.day.desc(), DailyPick.rank)
    ).all()
    # Early in the morning, yesterday's choice stays on display until today's is ready.
    day = rows[0][0].day if rows else None
    current, previous, seen = [], [], set()
    for pick, proc, team_status, fav in rows:
        if proc.id in seen:
            continue
        seen.add(proc.id)
        item = {
            **procedure_brief(proc),
            "day": pick.day,
            "rank": pick.rank,
            "score": pick.score,
            "why": pick.why,
            "strengths": pick.strengths,
            "watch": pick.watch,
            "evidence": pick.evidence,
            "team_status": team_status or "new",
            "favorite": fav is not None,
        }
        if pick.day == day:
            current.append(item)
        elif proc.status == "open" and team_status != "no_go":
            previous.append(item)
    counts = dict(
        db.execute(select(AgencyDocument.kind, func.count()).group_by(AgencyDocument.kind)).all()
    )
    return {
        "day": day,
        "is_today": day == today,
        "picks": current,
        "previous": previous,
        "knowledge": {
            "projects": counts.get("project", 0),
            "contracts": len(past_contracts(db, get_settings().agency_siren)),
        },
    }
