"""Build `awards` rows from award notices (eForms results, BOAMP national titulaires)."""

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from veille.models import Award, Notice, NoticeProcedureLink
from veille.parsers.common import normalize_siret
from veille.pipeline.organizations import resolve_organization


def _date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def award_rows_for_notice(n: Notice) -> list[dict[str, Any]]:
    """Normalized award rows (without ids) from one award notice."""
    payload = n.payload_json or {}
    rows: list[dict[str, Any]] = []
    published = n.published_at.date() if n.published_at else None
    for a in payload.get("awards") or []:  # eForms
        if a.get("result_code") != "selec-w":
            continue
        names = a.get("winner_names") or [None]
        sirets = a.get("winner_sirets") or []
        for i, name in enumerate(names):
            amount = Decimal(a["amount"]) if a.get("amount") else None
            rows.append(
                {
                    "lot_key": a.get("lot_id"),
                    "supplier_name": name,
                    "supplier_siret": sirets[i] if i < len(sirets) else None,
                    # The lot amount is the joint amount of all its winners: keep it on the first.
                    "amount": amount if i == 0 else None,
                    "currency": a.get("currency") or n.currency,
                    "award_date": _date(a.get("award_date")) or published,
                    "extra": {
                        "tenders_received": a.get("tenders_received"),
                        "joint_award": len(names) > 1,
                    },
                }
            )
    if not rows and payload.get("titulaires"):  # BOAMP national schema
        amounts = payload.get("award_amounts") or []
        names = list(dict.fromkeys(t for t in payload["titulaires"] if t))
        for i, name in enumerate(names):
            rows.append(
                {
                    "lot_key": None,
                    "supplier_name": name,
                    "supplier_siret": None,
                    "amount": Decimal(amounts[i])
                    if i < len(amounts) and len(amounts) == len(names)
                    else None,
                    "currency": "EUR",
                    "award_date": published,
                    "extra": {},
                }
            )
    return rows


def build_notice_awards(engine: Engine) -> int:
    """(Re)build awards for every award notice linked to a procedure. Idempotent."""
    count = 0
    with Session(engine) as session:
        q = (
            select(Notice, NoticeProcedureLink.procedure_id)
            .join(NoticeProcedureLink, NoticeProcedureLink.notice_id == Notice.id)
            .where(
                NoticeProcedureLink.reverted_at.is_(None),
                Notice.notice_type.in_(("award", "modification")),
            )
        )
        for notice, procedure_id in session.execute(q).all():
            for i, row in enumerate(award_rows_for_notice(notice)):
                supplier_id = resolve_organization(
                    session, row["supplier_name"], row["supplier_siret"], kind="supplier"
                )
                key = f"{notice.source}:{notice.source_notice_id}:{row['lot_key'] or '-'}:{i}"
                values = {
                    **row,
                    "source": "notice",
                    "source_key": key,
                    "procedure_id": procedure_id,
                    "supplier_id": supplier_id,
                    "buyer_siret": normalize_siret(notice.buyer_siret_raw),
                    "cpv": notice.cpv_main,
                    "notice_id": notice.id,
                }
                stmt = pg_insert(Award).values(**values)
                session.execute(
                    stmt.on_conflict_do_update(
                        constraint="uq_awards_source_key",
                        set_={
                            k: stmt.excluded[k] for k in values if k not in ("source", "source_key")
                        },
                    )
                )
                count += 1
        session.commit()
    return count
