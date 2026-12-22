"""Procedure page and team workflow: status, assignee, favourite, comments, read marks."""

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from veille.api.deps import current_user, get_db
from veille.models import (
    PROCEDURE_STATUSES,
    Award,
    Comment,
    DecpContract,
    Favorite,
    Lot,
    Notice,
    NoticeProcedureLink,
    Organization,
    Procedure,
    ProcedureRead,
    ProcedureRelation,
    ProcedureSource,
    ProcedureState,
    SavedSearch,
    SearchMatch,
    User,
)
from veille.referentials import cpv_codes

router = APIRouter(prefix="/api", tags=["procedures"])

SOURCE_LABELS = {"boamp": "BOAMP", "ted": "TED (JOUE)", "decp": "DECP"}


def _proc(db: Session, procedure_id: int) -> Procedure:
    p = db.get(Procedure, procedure_id)
    if p is None or p.notice_count == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "procédure introuvable")
    if p.merged_into_id:
        p = db.get(Procedure, p.merged_into_id)
    return p


def _brief(p: Procedure) -> dict[str, Any]:
    return {
        "id": p.id,
        "title": p.canonical_title,
        "status": p.status,
        "deadline_at": p.deadline_at,
        "buyer": p.buyer_name,
    }


@router.get("/procedures/{procedure_id}")
def procedure_detail(
    procedure_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)
) -> dict[str, Any]:
    p = _proc(db, procedure_id)
    labels = cpv_codes()

    notices = db.execute(
        select(Notice, NoticeProcedureLink)
        .join(NoticeProcedureLink, NoticeProcedureLink.notice_id == Notice.id)
        .where(NoticeProcedureLink.procedure_id == p.id, NoticeProcedureLink.reverted_at.is_(None))
        .order_by(Notice.published_at, Notice.id)
    ).all()
    notice_list = []
    for n, link in notices:
        payload = n.payload_json or {}
        notice_list.append(
            {
                "id": n.id,
                "source": n.source,
                "source_label": SOURCE_LABELS.get(n.source, n.source),
                "source_notice_id": n.source_notice_id,
                "notice_type": n.notice_type,
                "published_at": n.published_at,
                "title": n.title,
                "url": n.url,
                "deadline_at": n.deadline_at,
                "estimated_value": n.estimated_value,
                "changes": payload.get("changes")
                or ([payload["rectif_info"]] if payload.get("rectif_info") else []),
                "award_outcome": payload.get("award_outcome"),
                "link_method": link.method,
            }
        )

    descriptions = list(dict.fromkeys(n.description for n, _ in notices if n.description))
    sources = db.scalars(select(ProcedureSource).where(ProcedureSource.procedure_id == p.id))
    lots = db.scalars(select(Lot).where(Lot.procedure_id == p.id).order_by(Lot.lot_key))
    earlier = db.execute(
        select(ProcedureRelation, Procedure)
        .join(Procedure, Procedure.id == ProcedureRelation.from_procedure_id)
        .where(ProcedureRelation.to_procedure_id == p.id, ProcedureRelation.removed_at.is_(None))
    ).all()
    later = db.execute(
        select(ProcedureRelation, Procedure)
        .join(Procedure, Procedure.id == ProcedureRelation.to_procedure_id)
        .where(ProcedureRelation.from_procedure_id == p.id, ProcedureRelation.removed_at.is_(None))
    ).all()
    state = db.get(ProcedureState, p.id)
    comments = db.execute(
        select(Comment, User.name)
        .outerjoin(User, User.id == Comment.user_id)
        .where(Comment.procedure_id == p.id, Comment.deleted_at.is_(None))
        .order_by(Comment.created_at)
    ).all()
    matches = db.execute(
        select(SearchMatch, SavedSearch)
        .join(SavedSearch, SavedSearch.id == SearchMatch.search_id)
        .where(
            SearchMatch.procedure_id == p.id,
            or_(SavedSearch.owner_id == user.id, SavedSearch.shared.is_(True)),
        )
        .order_by(SearchMatch.score.desc().nulls_last())
    ).all()
    awards = db.scalars(
        select(Award)
        .where(Award.procedure_id == p.id)
        .order_by(Award.award_date.desc().nulls_last())
        .limit(50)
    ).all()

    buyer = None
    if p.buyer_id:
        org = db.get(Organization, p.buyer_id)
        if org is not None:
            buyer = {
                "id": org.id,
                "name": org.name,
                "siret": org.siret,
                "city": org.city,
                "department": org.department,
                "legal_form": org.legal_form,
                "naf": org.naf,
                "past_contracts": buyer_history(db, org.siret) if org.siret else [],
                "procedure_count": db.scalar(
                    select(func.count()).select_from(Procedure).where(Procedure.buyer_id == org.id)
                ),
            }

    return {
        "id": p.id,
        "title": p.canonical_title,
        "description": "\n\n".join(descriptions) or None,
        "status": p.status,
        "deadline_at": p.deadline_at,
        "first_published_at": p.first_published_at,
        "last_updated_at": p.last_updated_at,
        "estimated_value": p.estimated_value,
        "currency": p.currency,
        "procedure_type": p.procedure_type,
        "contract_nature": p.contract_nature,
        "cpv": [
            {"code": c, "label": labels[c].label_fr if c in labels else None}
            for c in ([p.cpv_main] if p.cpv_main else [])
            + [c for c in p.cpv_all if c != p.cpv_main]
        ],
        "departments": p.departments,
        "url": p.url,
        "buyer_profile_url": p.buyer_profile_url,
        "version": p.version,
        "sources": [
            {
                "source": s.source,
                "label": SOURCE_LABELS.get(s.source, s.source),
                "first_published_at": s.first_published_at,
                "notice_count": s.notice_count,
            }
            for s in sources
        ],
        "notices": notice_list,
        "lots": [
            {
                "lot_key": lot.lot_key,
                "title": lot.title,
                "description": lot.description,
                "cpv_main": lot.cpv_main,
                "estimated_value": lot.estimated_value,
                "nature": lot.nature,
            }
            for lot in lots
        ],
        "relations": {
            "earlier": [{**_brief(q), "kind": r.kind} for r, q in earlier],
            "later": [{**_brief(q), "kind": r.kind} for r, q in later],
        },
        "state": {
            "status": state.status if state else "new",
            "assigned_to": state.assigned_to if state else None,
            "updated_at": state.updated_at if state else None,
        },
        "favorite": db.get(Favorite, (user.id, p.id)) is not None,
        "comments": [
            {
                "id": c.id,
                "author": name or "(compte supprimé)",
                "body": c.body,
                "created_at": c.created_at,
                "mine": c.user_id == user.id,
            }
            for c, name in comments
        ],
        "matches": [
            {
                "search_id": s.id,
                "search_name": s.name,
                "score": m.score,
                "summary": m.summary,
                "why": m.why,
                "red_flags": m.red_flags,
                "prefilter": m.prefilter,
                "still_matches": m.still_matches,
            }
            for m, s in matches
        ],
        "awards": [
            {
                "supplier_name": a.supplier_name,
                "supplier_siret": a.supplier_siret,
                "amount": a.amount,
                "award_date": a.award_date,
                "lot_key": a.lot_key,
                "duration_months": a.duration_months,
                "source": a.source,
            }
            for a in awards
        ],
        "buyer": buyer,
    }


def buyer_history(db: Session, siret: str, limit: int = 15) -> list[dict[str, Any]]:
    """Recent awarded contracts of this buyer (DECP), for the 'acheteur' panel."""
    rows = db.scalars(
        select(DecpContract)
        .where(DecpContract.buyer_siret == siret)
        .order_by(DecpContract.notified_at.desc().nulls_last())
        .limit(limit)
    ).all()
    return [
        {
            "object": r.object,
            "supplier_name": r.supplier_name,
            "amount": r.amount,
            "notified_at": r.notified_at,
            "duration_months": r.duration_months,
            "estimated_end_date": r.estimated_end_date,
            "cpv": r.cpv,
        }
        for r in rows
    ]


class StateIn(BaseModel):
    status: str = Field(pattern="^(" + "|".join(PROCEDURE_STATUSES) + ")$")
    assigned_to: int | None = None


@router.put("/procedures/{procedure_id}/state")
def put_state(
    procedure_id: int,
    body: StateIn,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    p = _proc(db, procedure_id)
    if body.assigned_to is not None and db.get(User, body.assigned_to) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "utilisateur inconnu")
    stmt = pg_insert(ProcedureState).values(
        procedure_id=p.id, status=body.status, assigned_to=body.assigned_to, updated_by=user.id
    )
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=["procedure_id"],
            set_={
                "status": body.status,
                "assigned_to": body.assigned_to,
                "updated_by": user.id,
                "updated_at": func.now(),
            },
        )
    )
    return {"procedure_id": p.id, "status": body.status, "assigned_to": body.assigned_to}


@router.put("/procedures/{procedure_id}/favorite", status_code=204)
def add_favorite(
    procedure_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)
) -> None:
    p = _proc(db, procedure_id)
    db.execute(
        pg_insert(Favorite).values(user_id=user.id, procedure_id=p.id).on_conflict_do_nothing()
    )


@router.delete("/procedures/{procedure_id}/favorite", status_code=204)
def remove_favorite(
    procedure_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)
) -> None:
    db.execute(
        delete(Favorite).where(Favorite.user_id == user.id, Favorite.procedure_id == procedure_id)
    )


class ReadIn(BaseModel):
    read: bool = True


@router.put("/procedures/{procedure_id}/read")
def put_read(
    procedure_id: int,
    body: ReadIn,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    p = _proc(db, procedure_id)
    if body.read:
        stmt = pg_insert(ProcedureRead).values(
            user_id=user.id, procedure_id=p.id, read_version=p.version
        )
        db.execute(
            stmt.on_conflict_do_update(
                index_elements=["user_id", "procedure_id"],
                set_={"read_version": p.version, "read_at": func.now()},
            )
        )
    else:
        db.execute(
            delete(ProcedureRead).where(
                ProcedureRead.user_id == user.id, ProcedureRead.procedure_id == p.id
            )
        )
    return {"procedure_id": p.id, "read": body.read}


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


@router.post("/procedures/{procedure_id}/comments", status_code=201)
def add_comment(
    procedure_id: int,
    body: CommentIn,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    p = _proc(db, procedure_id)
    c = Comment(procedure_id=p.id, user_id=user.id, body=body.body.strip())
    db.add(c)
    db.flush()
    return {
        "id": c.id,
        "author": user.name,
        "body": c.body,
        "created_at": c.created_at,
        "mine": True,
    }


@router.delete("/comments/{comment_id}", status_code=204)
def delete_comment(
    comment_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)
) -> None:
    c = db.get(Comment, comment_id)
    if c is None or c.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "commentaire introuvable")
    if c.user_id != user.id and not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "seul l'auteur peut le supprimer")
    c.deleted_at = datetime.now(UTC)


@router.get("/pipeline")
def pipeline(db: Session = Depends(get_db), user: User = Depends(current_user)) -> dict[str, Any]:
    """Kanban (spec §7): every procedure the team gave a status, grouped by status."""
    rows = db.execute(
        select(ProcedureState, Procedure, User.name)
        .join(Procedure, Procedure.id == ProcedureState.procedure_id)
        .outerjoin(User, User.id == ProcedureState.assigned_to)
        .where(ProcedureState.status != "new")
        .order_by(Procedure.deadline_at.asc().nulls_last())
    ).all()
    columns: dict[str, list[dict[str, Any]]] = {s: [] for s in PROCEDURE_STATUSES if s != "new"}
    for st, p, assignee in rows:
        columns.setdefault(st.status, []).append(
            {
                **_brief(p),
                "estimated_value": p.estimated_value,
                "assignee": assignee,
                "assigned_to": st.assigned_to,
                "updated_at": st.updated_at,
            }
        )
    return {"columns": columns}


@router.get("/users")
def list_users(db: Session = Depends(get_db), _: User = Depends(current_user)):
    return [
        {"id": u.id, "name": u.name}
        for u in db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.name))
    ]
