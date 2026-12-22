"""Saved searches: CRUD, preview and results feed (spec §6, §7)."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from veille.api.deps import current_user, get_db
from veille.models import MatchFeedback, Procedure, SavedSearch, SearchMatch, User
from veille.pipeline.matching import SearchFilters, SearchKeywords, match_search, preview

router = APIRouter(prefix="/api/searches", tags=["searches"])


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


@router.get("/{search_id}/matches")
def search_matches(
    search_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
    sort: str = Query("score", pattern="^(score|deadline|published|amount)$"),
    include_gone: bool = False,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    _get(db, user, search_id)
    q = (
        select(SearchMatch, Procedure)
        .join(Procedure, Procedure.id == SearchMatch.procedure_id)
        .where(SearchMatch.search_id == search_id)
    )
    if not include_gone:
        q = q.where(SearchMatch.still_matches.is_(True))
    order = {
        "score": [SearchMatch.score.desc().nulls_last(), Procedure.deadline_at.asc().nulls_last()],
        "deadline": [Procedure.deadline_at.asc().nulls_last()],
        "published": [Procedure.first_published_at.desc().nulls_last()],
        "amount": [Procedure.estimated_value.desc().nulls_last()],
    }[sort]
    rows = db.execute(q.order_by(*order).limit(limit).offset(offset)).all()
    return {
        "items": [
            {
                **procedure_brief(p),
                "match_id": m.id,
                "first_matched_at": m.first_matched_at,
                "still_matches": m.still_matches,
                "prefilter": m.prefilter,
                "score": m.score,
                "summary": m.summary,
                "why": m.why,
                "red_flags": m.red_flags,
            }
            for m, p in rows
        ]
    }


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
