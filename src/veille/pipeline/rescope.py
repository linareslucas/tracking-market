"""Re-apply the current scope rule to stored notices (no download, no re-parse).

Notices leaving the scope are detached from their procedure (traced, non-blocking revert);
notices entering it are linked by the next dedup run.
"""

from typing import Any

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from veille.connectors.base import NormalizedLot, NormalizedNotice
from veille.logging import get_logger
from veille.models import Notice, NoticeProcedureLink
from veille.pipeline.dedup import revert_link_for_reevaluation
from veille.pipeline.scope import decide_scope

log = get_logger(__name__)


def _as_normalized(n: Notice) -> NormalizedNotice:
    payload: dict[str, Any] = n.payload_json or {}
    return NormalizedNotice(
        source_notice_id=n.source_notice_id,
        notice_type=n.notice_type,
        contract_nature=n.contract_nature or [],
        contract_nature_additional=payload.get("contract_nature_additional") or [],
        cpv_main=n.cpv_main,
        lots=[
            NormalizedLot(lot_key=str(lot.get("lot_key") or i), nature=lot.get("nature"))
            for i, lot in enumerate(n.lots_json or [])
        ],
    )


def rescope(engine: Engine, *, batch: int = 2000) -> dict[str, int]:
    stats = {"checked": 0, "now_excluded": 0, "now_included": 0, "detached": 0}
    with Session(engine) as session:
        last_id = 0
        while True:
            notices = session.scalars(
                select(Notice).where(Notice.id > last_id).order_by(Notice.id).limit(batch)
            ).all()
            if not notices:
                break
            for n in notices:
                last_id = n.id
                stats["checked"] += 1
                decision = decide_scope(_as_normalized(n))
                rule_changed = (n.payload_json or {}).get("_scope_rule") != decision.rule
                if (
                    n.in_scope == decision.in_scope
                    and n.excluded_reason == decision.excluded_reason
                    and not rule_changed
                ):
                    continue
                was_in_scope = n.in_scope
                n.in_scope = decision.in_scope
                n.excluded_reason = decision.excluded_reason
                n.payload_json = {**(n.payload_json or {}), "_scope_rule": decision.rule}
                if was_in_scope and not decision.in_scope:
                    stats["now_excluded"] += 1
                    linked = session.scalar(
                        select(NoticeProcedureLink.id).where(
                            NoticeProcedureLink.notice_id == n.id,
                            NoticeProcedureLink.reverted_at.is_(None),
                        )
                    )
                    if linked:
                        revert_link_for_reevaluation(session, n.id, "out of scope after rescope")
                        stats["detached"] += 1
                elif not was_in_scope and decision.in_scope:
                    stats["now_included"] += 1
            session.commit()
    log.info("rescope.done", **stats)
    return stats
