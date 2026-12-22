"""Saved searches: CRUD, preview and results feed (spec §6, §7)."""

import csv
import io
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, aliased

from veille.api.deps import current_user, get_db
from veille.models import (
    AgencyFit,
    Favorite,
    MatchFeedback,
    Procedure,
    ProcedureRead,
    ProcedureState,
    SavedSearch,
    SearchMatch,
    User,
)
from veille.pipeline.matching import SearchFilters, SearchKeywords, match_search, preview

router = APIRouter(prefix="/api/searches", tags=["searches"])
PARIS = ZoneInfo("Europe/Paris")


class SearchIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    shared: bool = True
    active: bool = True
    nl_description: str | None = Field(default=None, max_length=4000)
    filters: SearchFilters = Field(default_factory=SearchFilters)
    keywords: SearchKeywords = Field(default_factory=SearchKeywords)


def search_out(s: SavedSearch) -> dict[str, Any]:
    return {
        "id": s.id,
        "owner_id": s.owner_id,
        "name": s.name,
        "shared": s.shared,
        "active": s.active,
        "nl_description": s.nl_description,
        "filters": s.filters,
        "keywords": s.keywords,
        "version": s.version,
        "last_matched_at": s.last_matched_at,
    }


def _visible(user: User):
    return or_(SavedSearch.owner_id == user.id, SavedSearch.shared.is_(True))


def _get(db: Session, user: User, search_id: int, *, write: bool = False) -> SavedSearch:
    s = db.get(SavedSearch, search_id)
    if s is None or not (s.owner_id == user.id or s.shared):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "recherche introuvable")
    if write and s.owner_id != user.id and not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "seul le propriétaire peut la modifier")
    return s


@router.get("")
def list_searches(db: Session = Depends(get_db), user: User = Depends(current_user)):
    rows = db.scalars(select(SavedSearch).where(_visible(user)).order_by(SavedSearch.name))
    return [search_out(s) for s in rows]


@router.post("", status_code=201)
def create_search(
    body: SearchIn, db: Session = Depends(get_db), user: User = Depends(current_user)
) -> dict[str, Any]:
    s = SavedSearch(
        owner_id=user.id,
        name=body.name,
        shared=body.shared,
        active=body.active,
        nl_description=body.nl_description,
        filters=body.filters.model_dump(mode="json"),
        keywords=body.keywords.model_dump(mode="json"),
    )
    db.add(s)
    db.flush()
    if s.active:
        match_search(db, s)
    return search_out(s)


@router.put("/{search_id}")
def update_search(
    search_id: int,
    body: SearchIn,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    s = _get(db, user, search_id, write=True)
    new_filters = body.filters.model_dump(mode="json")
    new_keywords = body.keywords.model_dump(mode="json")
    criteria_changed = (
        new_filters != s.filters
        or new_keywords != s.keywords
        or body.nl_description != s.nl_description
    )
    s.name, s.shared, s.active = body.name, body.shared, body.active
    s.nl_description, s.filters, s.keywords = body.nl_description, new_filters, new_keywords
    if criteria_changed:
        s.version += 1  # invalidates cached LLM qualifications
    db.flush()
    if s.active:
        match_search(db, s)
    return search_out(s)


@router.delete("/{search_id}", status_code=204)
def delete_search(
    search_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)
) -> None:
    db.delete(_get(db, user, search_id, write=True))


@router.post("/preview")
def preview_search(
    body: SearchIn, db: Session = Depends(get_db), _: User = Depends(current_user)
) -> dict[str, Any]:
    ids = preview(
        db, body.filters.model_dump(mode="json"), body.keywords.model_dump(mode="json"), limit=200
    )
    procs = db.scalars(select(Procedure).where(Procedure.id.in_(ids))).all()
    by_id = {p.id: p for p in procs}
    return {
        "count": len(ids),
        "sample": [procedure_brief(by_id[i]) for i in ids[:30] if i in by_id],
    }


def procedure_brief(p: Procedure) -> dict[str, Any]:
    return {
        "id": p.id,
        "title": p.canonical_title,
        "buyer": p.buyer_name,
        "status": p.status,
        "deadline_at": p.deadline_at,
        "estimated_value": p.estimated_value,
        "departments": p.departments,
        "cpv_main": p.cpv_main,
        "url": p.url,
    }


def _feed_query(
    db: Session,
    user: User,
    search_id: int,
    *,
    sort: str,
    include_gone: bool,
    unread_only: bool,
    min_score: int | None,
    hide_no_go: bool,
):
    read = aliased(ProcedureRead)
    q = (
        select(
            SearchMatch,
            Procedure,
            ProcedureState.status,
            read.read_version,
            Favorite.procedure_id.label("fav"),
            MatchFeedback.relevant,
        )
        .join(Procedure, Procedure.id == SearchMatch.procedure_id)
        .outerjoin(ProcedureState, ProcedureState.procedure_id == Procedure.id)
        .outerjoin(read, (read.procedure_id == Procedure.id) & (read.user_id == user.id))
        .outerjoin(
            Favorite, (Favorite.procedure_id == Procedure.id) & (Favorite.user_id == user.id)
        )
        .outerjoin(
            MatchFeedback,
            (MatchFeedback.procedure_id == Procedure.id)
            & (MatchFeedback.search_id == search_id)
            & (MatchFeedback.user_id == user.id),
        )
        .where(SearchMatch.search_id == search_id)
    )
    if not include_gone:
        q = q.where(SearchMatch.still_matches.is_(True))
    if unread_only:
        q = q.where(or_(read.read_version.is_(None), read.read_version < Procedure.version))
    if min_score is not None:
        q = q.where(SearchMatch.score >= min_score)
    if hide_no_go:
        q = q.where(or_(ProcedureState.status.is_(None), ProcedureState.status != "no_go"))
    order = {
        "score": [SearchMatch.score.desc().nulls_last(), Procedure.deadline_at.asc().nulls_last()],
        "deadline": [Procedure.deadline_at.asc().nulls_last()],
        "published": [Procedure.first_published_at.desc().nulls_last()],
        "amount": [Procedure.estimated_value.desc().nulls_last()],
    }[sort]
    return q.order_by(*order, Procedure.id)


def _feed_item(row) -> dict[str, Any]:
    m, p, team_status, read_version, fav, relevant = row
    return {
        **procedure_brief(p),
        "match_id": m.id,
        "first_matched_at": m.first_matched_at,
        "first_published_at": p.first_published_at,
        "still_matches": m.still_matches,
        "prefilter": m.prefilter,
        "score": m.score,
        "summary": m.summary,
        "why": m.why,
        "red_flags": m.red_flags,
        "team_status": team_status or "new",
        "unread": read_version is None or read_version < p.version,
        "favorite": fav is not None,
        "feedback": relevant,
    }


@router.get("/{search_id}/matches")
def search_matches(
    search_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
    sort: str = Query("score", pattern="^(score|deadline|published|amount)$"),
    include_gone: bool = False,
    unread_only: bool = False,
    min_score: int | None = Query(None, ge=0, le=100),
    hide_no_go: bool = True,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    _get(db, user, search_id)
    q = _feed_query(
        db,
        user,
        search_id,
        sort=sort,
        include_gone=include_gone,
        unread_only=unread_only,
        min_score=min_score,
        hide_no_go=hide_no_go,
    )
    total = db.scalar(select(func.count()).select_from(q.order_by(None).subquery()))
    rows = db.execute(q.limit(limit).offset(offset)).all()
    return {"total": total, "items": [_feed_item(r) for r in rows]}


@router.get("/{search_id}/featured")
def featured_match(
    search_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)
) -> dict[str, Any]:
    """À la une: the result that suits both the search and the agency best (AI ratings)."""
    _get(db, user, search_id)
    q = _feed_query(
        db,
        user,
        search_id,
        sort="score",
        include_gone=False,
        unread_only=False,
        min_score=50,
        hide_no_go=True,
    )
    row = db.execute(
        q.add_columns(AgencyFit.fit, AgencyFit.reason)
        .outerjoin(AgencyFit, AgencyFit.procedure_id == Procedure.id)
        .where(
            Procedure.status == "open",
            or_(
                Procedure.deadline_at.is_(None),
                Procedure.deadline_at > func.now() + text("interval '2 days'"),
            ),
        )
        .order_by(None)
        .order_by(
            (SearchMatch.score + func.coalesce(AgencyFit.fit, 0)).desc(),
            SearchMatch.score.desc(),
            Procedure.id,
        )
        .limit(1)
    ).first()
    if row is None:
        return {"item": None}
    *base, fit, reason = row
    return {"item": {**_feed_item(base), "fit": fit, "fit_reason": reason}}


CSV_COLUMNS = [
    ("score", "Score IA"),
    ("title", "Objet"),
    ("buyer", "Acheteur"),
    ("departments", "Départements"),
    ("estimated_value", "Montant estimé (€)"),
    ("deadline_at", "Date limite"),
    ("team_status", "Statut équipe"),
    ("summary", "Résumé IA"),
    ("why", "Pourquoi"),
    ("red_flags", "Alertes"),
    ("url", "Lien"),
]


@router.get("/{search_id}/export.csv")
def export_csv(
    search_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
    sort: str = Query("score", pattern="^(score|deadline|published|amount)$"),
) -> Response:
    """CSV for Excel (spec §7): UTF-8 with BOM and ';' separator, French dates."""
    search = _get(db, user, search_id)
    q = _feed_query(
        db,
        user,
        search_id,
        sort=sort,
        include_gone=False,
        unread_only=False,
        min_score=None,
        hide_no_go=False,
    )
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow([label for _, label in CSV_COLUMNS])
    for row in db.execute(q).all():
        item = _feed_item(row)
        values = []
        for key, _ in CSV_COLUMNS:
            v = item.get(key)
            if key == "deadline_at" and v is not None:
                v = v.astimezone(PARIS).strftime("%d/%m/%Y %H:%M")
            elif key in ("departments", "red_flags"):
                v = ", ".join(v or [])
            elif key == "estimated_value" and v is not None:
                v = str(v).replace(".", ",")
            values.append("" if v is None else v)
        writer.writerow(values)
    filename = "veille-" + "".join(c if c.isalnum() else "-" for c in search.name.lower())[:40]
    return Response(
        content="\ufeff" + buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}.csv"'},
    )


class FeedbackIn(BaseModel):
    relevant: bool
    note: str | None = Field(default=None, max_length=1000)


@router.put("/{search_id}/matches/{procedure_id}/feedback")
def put_feedback(
    search_id: int,
    procedure_id: int,
    body: FeedbackIn,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """'Pertinent / non pertinent' (spec §6.3). Reused as examples in the LLM prompt."""
    _get(db, user, search_id)
    exists = db.scalar(
        select(SearchMatch.id).where(
            SearchMatch.search_id == search_id, SearchMatch.procedure_id == procedure_id
        )
    )
    if exists is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "résultat introuvable")
    stmt = pg_insert(MatchFeedback).values(
        user_id=user.id,
        search_id=search_id,
        procedure_id=procedure_id,
        relevant=body.relevant,
        note=body.note,
    )
    db.execute(
        stmt.on_conflict_do_update(
            constraint="uq_match_feedback_key",
            set_={"relevant": body.relevant, "note": body.note, "created_at": func.now()},
        )
    )
    return {"search_id": search_id, "procedure_id": procedure_id, **body.model_dump()}
