"""Multi-source deduplication: notices → procedures (spec §5).

1. Exact identifiers: eForms ContractFolderID (shared by BOAMP JOUE and TED), source ids, eForms
   notice UUID, and the ids a notice points to (BOAMP `annonce_lie` / initial notice, eForms
   changed-notice UUID). Two procedures sharing an identifier are merged (traced).
2. Otherwise fuzzy matching against procedures of the same buyer (SIRET or name trigrams), scored
   on title trigram similarity, CPV, deadline. High scores are linked automatically, middle
   scores create a new procedure plus a "to review" candidate.
3. Every link stores method, score and reason, and can be reverted (`unlink_notice`).
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from veille.logging import get_logger
from veille.models import (
    DedupCandidate,
    Lot,
    Notice,
    NoticeProcedureLink,
    Procedure,
    ProcedureIdentifier,
    ProcedureRelation,
    ProcedureSource,
)
from veille.parsers.common import normalize_org_name, normalize_siret
from veille.pipeline.organizations import resolve_organization

log = get_logger(__name__)

AUTO_LINK_SCORE = 0.85
REVIEW_SCORE = 0.65
MIN_BUYER_SCORE = 0.6
MIN_TITLE_SIM = 0.3
RELAUNCH_GAP_DAYS = 14
RENEWAL_MIN_GAP_DAYS = 180
WEIGHTS = {"title": 0.45, "buyer": 0.25, "deadline": 0.15, "cpv": 0.15}
SOURCE_PRIORITY = {"boamp": 0, "ted": 1}  # French-language source first for display fields


# --- identifiers ---------------------------------------------------------------------------


def own_identifiers(n: Notice) -> list[tuple[str, str]]:
    ids = []
    if n.procedure_identifier:
        ids.append(("eforms_cfid", n.procedure_identifier.strip().lower()))
    ids.append((f"{n.source}_id", n.source_notice_id))
    uuid = (n.payload_json or {}).get("notice_uuid")
    if uuid:
        ids.append(("eforms_notice_uuid", str(uuid).strip().lower()))
    return ids


def referenced_identifiers(n: Notice) -> list[tuple[str, str]]:
    refs = [(f"{n.source}_id", x) for x in n.related_notice_ids or [] if x != n.source_notice_id]
    changed = (n.payload_json or {}).get("changed_notice_uuid")
    if changed:
        refs.append(("eforms_notice_uuid", str(changed).strip().lower()))
    return refs


# --- fuzzy scoring -------------------------------------------------------------------------


@dataclass
class FuzzyMatch:
    procedure_id: int
    score: float
    features: dict[str, Any] = field(default_factory=dict)


def _deadline_score(a: datetime | None, b: datetime | None) -> float:
    if a is None or b is None:
        return 0.5
    days = abs((a - b).total_seconds()) / 86400
    if days < 1:
        return 1.0
    if days <= 3:
        return 0.7
    return 0.0


def _cpv_score(a: str | None, b: str | None) -> float:
    if not a or not b:
        return 0.5
    if a == b:
        return 1.0
    if a[:3] == b[:3]:
        return 0.8
    if a[:2] == b[:2]:
        return 0.6
    return 0.0


def score_candidate(
    title_sim: float, buyer_score: float, deadline_score: float, cpv_score: float
) -> float:
    return round(
        WEIGHTS["title"] * title_sim
        + WEIGHTS["buyer"] * buyer_score
        + WEIGHTS["deadline"] * deadline_score
        + WEIGHTS["cpv"] * cpv_score,
        4,
    )


def find_fuzzy(session: Session, n: Notice) -> FuzzyMatch | None:
    if not n.title:
        return None
    siret = normalize_siret(n.buyer_siret_raw)
    buyer_norm = normalize_org_name(n.buyer_name_raw)
    if not siret and not buyer_norm:
        return None
    pub = n.published_at or datetime.now(UTC)
    # Buyer first (indexed: SIRET, or organization name trigrams), then title similarity on
    # that small candidate set. Filtering on titles first is far too slow on generic titles.
    rows = session.execute(
        text(
            """
            WITH buyers AS (
                SELECT id FROM organizations WHERE :siret <> '' AND siret = :siret
                UNION
                SELECT id FROM organizations
                WHERE :norm <> '' AND kind IN ('buyer', 'both')
                  AND normalized_name % :norm
                  AND similarity(normalized_name, :norm) >= :min_buyer
            )
            SELECT p.id, p.buyer_siret, p.buyer_name, p.deadline_at, p.cpv_main,
                   (SELECT max(n2.published_at) FROM notices n2
                    JOIN notice_procedure_links l2 ON l2.notice_id = n2.id
                         AND l2.reverted_at IS NULL
                    WHERE l2.procedure_id = p.id AND n2.notice_type = 'contract_notice')
                       AS last_call_at,
                   similarity(p.canonical_title, :title) AS title_sim,
                   EXISTS (SELECT 1 FROM procedure_identifiers i
                           WHERE i.procedure_id = p.id AND i.scheme = 'eforms_cfid'
                             AND i.value <> :cfid) AS other_cfid
            FROM procedures p
            WHERE p.merged_into_id IS NULL
              -- a procedure with a buyer SIRET always points to that SIRET's organization
              AND p.buyer_id IN (SELECT id FROM buyers)
              AND coalesce(p.first_published_at, p.created_at) BETWEEN :start AND :end
              AND similarity(p.canonical_title, :title) >= :min_title
            ORDER BY title_sim DESC
            LIMIT 20
            """
        ),
        {
            "title": n.title,
            "siret": siret or "",
            "norm": buyer_norm,
            "min_buyer": MIN_BUYER_SCORE,
            "min_title": MIN_TITLE_SIM,
            "cfid": (n.procedure_identifier or "").lower(),
            "start": pub - timedelta(days=400),
            "end": pub + timedelta(days=30),
        },
    ).all()
    best: FuzzyMatch | None = None
    for row in rows:
        # A different ContractFolderID is proof of a different procedure.
        if n.procedure_identifier and row.other_cfid:
            continue
        if siret and row.buyer_siret:
            buyer_score = 1.0 if siret == row.buyer_siret else 0.0
        else:
            buyer_score = _name_similarity(session, buyer_norm, normalize_org_name(row.buyer_name))
        if buyer_score < MIN_BUYER_SCORE:
            continue
        features = {
            "title_sim": round(float(row.title_sim), 4),
            "buyer": round(buyer_score, 4),
            "deadline": _deadline_score(n.deadline_at, row.deadline_at),
            "cpv": _cpv_score(n.cpv_main, row.cpv_main),
        }
        score = score_candidate(
            features["title_sim"], features["buyer"], features["deadline"], features["cpv"]
        )
        # Two initial calls for tenders far apart are usually a relaunch (new procedure after
        # an unsuccessful one): never auto-link, send to the review queue instead.
        if (
            n.notice_type == "contract_notice"
            and row.last_call_at is not None
            and n.published_at is not None
            and abs((n.published_at - row.last_call_at).days) > RELAUNCH_GAP_DAYS
        ):
            features["possible_relaunch"] = True
            score = min(score, AUTO_LINK_SCORE - 0.001)
        if best is None or score > best.score:
            best = FuzzyMatch(row.id, score, features)
    return best


def _name_similarity(session: Session, a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return float(session.scalar(select(func.similarity(a, b))) or 0.0)


# --- linking -------------------------------------------------------------------------------


@dataclass
class DedupStats:
    processed: int = 0
    exact: int = 0
    related: int = 0
    fuzzy: int = 0
    new: int = 0
    review: int = 0
    merged: int = 0
    relaunch: int = 0


def _find_procedures(session: Session, ids: list[tuple[str, str]]) -> dict[int, list[str]]:
    if not ids:
        return {}
    clauses = " OR ".join(f"(i.scheme = :s{k} AND i.value = :v{k})" for k in range(len(ids)))
    params: dict[str, Any] = {}
    for k, (scheme, value) in enumerate(ids):
        params[f"s{k}"], params[f"v{k}"] = scheme, value
    rows = session.execute(
        text(
            "SELECT coalesce(p.merged_into_id, p.id) AS pid, i.scheme "
            "FROM procedure_identifiers i "
            f"JOIN procedures p ON p.id = i.procedure_id WHERE {clauses}"
        ),
        params,
    ).all()
    found: dict[int, list[str]] = defaultdict(list)
    for pid, scheme in rows:
        found[pid].append(scheme)
    return found


def _register_identifiers(
    session: Session, procedure_id: int, notice_id: int, ids: list[tuple[str, str]]
) -> None:
    for scheme, value in ids:
        session.execute(
            pg_insert(ProcedureIdentifier)
            .values(
                procedure_id=procedure_id, scheme=scheme, value=value, source_notice_id=notice_id
            )
            .on_conflict_do_nothing(constraint="uq_procedure_identifiers_key")
        )


def _link(
    session: Session,
    notice: Notice,
    procedure_id: int,
    method: str,
    score: float | None,
    reason: dict[str, Any],
) -> None:
    session.add(
        NoticeProcedureLink(
            notice_id=notice.id,
            procedure_id=procedure_id,
            method=method,
            score=score,
            reason=reason,
        )
    )


def merge_procedures(session: Session, target_id: int, other_id: int, reason: str) -> None:
    """Move every active link and identifier of `other` to `target` (traced, reversible)."""
    if target_id == other_id:
        return
    now = datetime.now(UTC)
    links = session.scalars(
        select(NoticeProcedureLink).where(
            NoticeProcedureLink.procedure_id == other_id, NoticeProcedureLink.reverted_at.is_(None)
        )
    ).all()
    for link in links:
        link.reverted_at = now
        link.reverted_reason = f"merged into {target_id}: {reason}"
        session.flush()
        session.add(
            NoticeProcedureLink(
                notice_id=link.notice_id,
                procedure_id=target_id,
                method="merge",
                score=link.score,
                reason={"from_procedure": other_id, "why": reason, "previous_method": link.method},
            )
        )
    session.execute(
        update(ProcedureIdentifier)
        .where(ProcedureIdentifier.procedure_id == other_id)
        .values(procedure_id=target_id)
    )
    session.execute(
        update(Procedure)
        .where(Procedure.id == other_id)
        .values(merged_into_id=target_id, notice_count=0)
    )
    session.execute(
        update(DedupCandidate)
        .where(DedupCandidate.procedure_id == other_id)
        .values(procedure_id=target_id)
    )


def unlink_notice(session: Session, notice_id: int, reason: str) -> int | None:
    """Manually revert a notice's active link. The notice gets a new procedure on the next run
    and is never automatically re-linked to the procedure it was detached from."""
    reason = reason if reason.startswith("manual:") else f"manual: {reason}"
    link = session.scalar(
        select(NoticeProcedureLink).where(
            NoticeProcedureLink.notice_id == notice_id, NoticeProcedureLink.reverted_at.is_(None)
        )
    )
    if link is None:
        return None
    link.reverted_at = datetime.now(UTC)
    link.reverted_reason = reason
    session.execute(
        ProcedureIdentifier.__table__.delete().where(
            ProcedureIdentifier.source_notice_id == notice_id
        )
    )
    session.flush()
    recompute_procedure(session, link.procedure_id)
    return link.procedure_id


def revert_link_for_reevaluation(session: Session, notice_id: int, rule: str) -> None:
    """Revert an automatic link so the notice is re-evaluated by the current rules on the next
    run (unlike a manual unlink, the procedure is not blocked)."""
    link = session.scalar(
        select(NoticeProcedureLink).where(
            NoticeProcedureLink.notice_id == notice_id, NoticeProcedureLink.reverted_at.is_(None)
        )
    )
    if link is None:
        return
    link.reverted_at = datetime.now(UTC)
    link.reverted_reason = f"rule: {rule}"
    session.execute(
        ProcedureIdentifier.__table__.delete().where(
            ProcedureIdentifier.source_notice_id == notice_id
        )
    )
    session.flush()
    recompute_procedure(session, link.procedure_id, bump_version=True)


def link_notice(session: Session, notice: Notice, stats: DedupStats) -> int:
    own, refs = own_identifiers(notice), referenced_identifiers(notice)
    # Procedures this notice was manually detached from must never be re-linked automatically.
    blocked = set(
        session.scalars(
            select(NoticeProcedureLink.procedure_id).where(
                NoticeProcedureLink.notice_id == notice.id,
                NoticeProcedureLink.reverted_reason.like("manual:%"),
            )
        )
    )
    by_own = {k: v for k, v in _find_procedures(session, own).items() if k not in blocked}
    by_ref = {k: v for k, v in _find_procedures(session, refs).items() if k not in blocked}
    candidates = sorted(set(by_own) | set(by_ref))

    if candidates:
        target = candidates[0]
        for other in candidates[1:]:
            merge_procedures(
                session,
                target,
                other,
                f"shared identifiers via notice {notice.source}:{notice.source_notice_id}",
            )
            stats.merged += 1
        if target in by_own:
            method, reason = "exact_id", {"schemes": sorted(set(by_own[target]))}
            stats.exact += 1
        else:
            method, reason = "related_notice", {"schemes": sorted(set(by_ref.get(target, [])))}
            stats.related += 1
        _link(session, notice, target, method, 1.0, reason)
    else:
        match = find_fuzzy(session, notice)
        if match and match.procedure_id in blocked:
            match = None
        if match and match.score >= AUTO_LINK_SCORE:
            target = match.procedure_id
            _link(session, notice, target, "fuzzy", match.score, match.features)
            stats.fuzzy += 1
        else:
            proc = Procedure(status="open", notice_count=0, version=0)
            session.add(proc)
            session.flush()
            target = proc.id
            _link(session, notice, target, "new", None, {})
            stats.new += 1
            if match and match.score >= REVIEW_SCORE and match.features.get("possible_relaunch"):
                # Decision 2026-11-30: a relaunch is its own procedure, linked to the first one.
                add_relation(session, match.procedure_id, target, match.score, match.features)
                stats.relaunch += 1
            elif match and match.score >= REVIEW_SCORE:
                session.execute(
                    pg_insert(DedupCandidate)
                    .values(
                        notice_id=notice.id,
                        procedure_id=match.procedure_id,
                        score=match.score,
                        features=match.features,
                    )
                    .on_conflict_do_nothing(constraint="uq_dedup_candidates_pair")
                )
                stats.review += 1
    _register_identifiers(session, target, notice.id, own)
    return target


def add_relation(
    session: Session,
    earlier_id: int,
    later_id: int,
    score: float | None,
    features: dict[str, Any],
    method: str = "auto",
) -> str:
    """Link a later call to an earlier procedure: 'renewal' if the earlier one was awarded,
    else 'relaunch'. The earlier procedure is recomputed (status, version) so followers see it."""
    earlier = session.get(Procedure, earlier_id)
    later_published = session.scalar(
        select(func.min(Notice.published_at))
        .join(NoticeProcedureLink, NoticeProcedureLink.notice_id == Notice.id)
        .where(
            NoticeProcedureLink.procedure_id == later_id, NoticeProcedureLink.reverted_at.is_(None)
        )
    )
    gap_days = None
    if earlier is not None and earlier.first_published_at and later_published:
        gap_days = (later_published - earlier.first_published_at).days
    # A new call soon after an award is usually a relaunch of unsuccessful lots, not a renewal.
    is_renewal = (
        earlier is not None
        and earlier.status == "awarded"
        and gap_days is not None
        and gap_days >= RENEWAL_MIN_GAP_DAYS
    )
    kind = "renewal" if is_renewal else "relaunch"
    features = {**features, "gap_days": gap_days}
    session.execute(
        pg_insert(ProcedureRelation)
        .values(
            from_procedure_id=earlier_id,
            to_procedure_id=later_id,
            kind=kind,
            method=method,
            score=score,
            features=features,
        )
        .on_conflict_do_nothing(constraint="uq_procedure_relations_pair")
    )
    session.flush()
    recompute_procedure(session, earlier_id, bump_version=True)
    return kind


def convert_relaunch_candidates(session: Session) -> int:
    """Turn pending review candidates flagged as possible relaunches into relations."""
    converted = 0
    candidates = session.scalars(
        select(DedupCandidate).where(
            DedupCandidate.status == "pending",
            DedupCandidate.features["possible_relaunch"].astext == "true",
        )
    ).all()
    for cand in candidates:
        later_id = session.scalar(
            select(NoticeProcedureLink.procedure_id).where(
                NoticeProcedureLink.notice_id == cand.notice_id,
                NoticeProcedureLink.reverted_at.is_(None),
            )
        )
        if later_id is None or later_id == cand.procedure_id:
            continue
        add_relation(session, cand.procedure_id, later_id, cand.score, cand.features)
        cand.status = "converted_to_relation"
        cand.reviewed_by = "rule: relaunch"
        cand.reviewed_at = datetime.now(UTC)
        converted += 1
    return converted


def run_dedup(engine: Engine, *, batch: int = 500, limit: int | None = None) -> DedupStats:
    """Link every in-scope notice that has no active link yet, oldest first."""
    stats = DedupStats()
    with Session(engine) as session:
        stats.relaunch += convert_relaunch_candidates(session)
        session.commit()
        while True:
            linked = select(NoticeProcedureLink.notice_id).where(
                NoticeProcedureLink.reverted_at.is_(None)
            )
            notices = session.scalars(
                select(Notice)
                .where(Notice.in_scope.is_(True), Notice.id.not_in(linked))
                .order_by(Notice.published_at.asc().nulls_last(), Notice.id)
                .limit(batch)
            ).all()
            if not notices:
                break
            for notice in notices:
                target = link_notice(session, notice, stats)
                session.flush()
                # Recompute right away so the next notices can fuzzy-match on its title/buyer.
                recompute_procedure(session, target, bump_version=True)
                session.flush()
                stats.processed += 1
            session.commit()
            if limit and stats.processed >= limit:
                break
    log.info("dedup.done", **stats.__dict__)
    return stats


# --- aggregates ----------------------------------------------------------------------------

CALL_TYPES = ("contract_notice", "corrigendum", "pin")


def _display_order(n: Notice) -> tuple:
    return (SOURCE_PRIORITY.get(n.source, 9), n.published_at or datetime.max.replace(tzinfo=UTC))


def recompute_procedure(session: Session, procedure_id: int, *, bump_version: bool = False) -> None:
    proc = session.get(Procedure, procedure_id)
    if proc is None:
        return
    notices = session.scalars(
        select(Notice)
        .join(NoticeProcedureLink, NoticeProcedureLink.notice_id == Notice.id)
        .where(
            NoticeProcedureLink.procedure_id == procedure_id,
            NoticeProcedureLink.reverted_at.is_(None),
        )
    ).all()
    session.execute(
        ProcedureSource.__table__.delete().where(ProcedureSource.procedure_id == procedure_id)
    )
    if not notices:
        proc.notice_count = 0
        proc.status = "empty"
        return

    by_date = sorted(
        notices, key=lambda n: (n.published_at or datetime.min.replace(tzinfo=UTC), n.id)
    )
    calls = [n for n in notices if n.notice_type in ("contract_notice", "pin")]
    title_src = min(calls or notices, key=_display_order)
    proc.canonical_title = title_src.title
    proc.description = next(
        (n.description for n in sorted(calls or notices, key=_display_order) if n.description), None
    )

    sirets = [s for n in by_date if (s := normalize_siret(n.buyer_siret_raw))]
    proc.buyer_siret = sirets[0] if sirets else None
    proc.buyer_name = next(
        (n.buyer_name_raw for n in sorted(notices, key=_display_order) if n.buyer_name_raw), None
    )
    buyer_info: dict[str, Any] = next(
        (
            n.payload_json["buyer"]
            for n in by_date
            if isinstance((n.payload_json or {}).get("buyer"), dict)
        ),
        {},
    )
    proc.buyer_id = resolve_organization(
        session,
        proc.buyer_name,
        proc.buyer_siret,
        kind="buyer",
        postcode=buyer_info.get("postcode"),
        city=buyer_info.get("city"),
    )

    # Deadline and value: the most recent notice that states one (corrigenda change them).
    with_deadline = [n for n in by_date if n.deadline_at and n.notice_type in CALL_TYPES]
    proc.deadline_at = with_deadline[-1].deadline_at if with_deadline else None
    with_value = [
        n for n in by_date if n.estimated_value is not None and n.notice_type in CALL_TYPES
    ]
    if with_value:
        proc.estimated_value, proc.currency = (
            with_value[-1].estimated_value,
            with_value[-1].currency,
        )
    proc.procedure_type = next((n.procedure_type for n in by_date if n.procedure_type), None)
    proc.cpv_main = next(
        (n.cpv_main for n in sorted(calls or notices, key=_display_order) if n.cpv_main), None
    )
    cpvs: set[str] = set()
    for n in notices:
        cpvs.update([c for c in [n.cpv_main, *n.cpv_additional] if c])
        cpvs.update(lot.get("cpv_main") for lot in n.lots_json or [] if lot.get("cpv_main"))
    proc.cpv_all = sorted(cpvs)
    proc.nuts_codes = sorted({c for n in notices for c in n.nuts_codes})
    proc.departments = sorted({d for n in notices for d in n.departments})
    proc.contract_nature = sorted({c for n in notices for c in n.contract_nature})
    proc.url = min(notices, key=_display_order).url
    proc.buyer_profile_url = next(
        (
            n.payload_json.get("buyer_profile_url")
            for n in by_date
            if (n.payload_json or {}).get("buyer_profile_url")
        ),
        None,
    )
    proc.first_seen_at = min(n.created_at for n in notices)
    proc.first_published_at = by_date[0].published_at
    proc.last_updated_at = max(n.published_at or n.created_at for n in notices)
    proc.status = _status(notices, proc.deadline_at)
    relaunched = session.scalar(
        select(ProcedureRelation.id).where(
            ProcedureRelation.from_procedure_id == procedure_id,
            ProcedureRelation.kind == "relaunch",
            ProcedureRelation.removed_at.is_(None),
        )
    )
    if relaunched and proc.status != "awarded":
        proc.status = "relaunched"
    if bump_version or proc.notice_count != len(notices):
        proc.version = (proc.version or 0) + 1
    proc.notice_count = len(notices)

    per_source: dict[str, list[Notice]] = defaultdict(list)
    for n in notices:
        per_source[n.source].append(n)
    for source, items in per_source.items():
        session.add(
            ProcedureSource(
                procedure_id=procedure_id,
                source=source,
                first_seen_at=min(n.created_at for n in items),
                first_published_at=min(
                    (n.published_at for n in items if n.published_at), default=None
                ),
                last_seen_at=max(n.created_at for n in items),
                notice_count=len(items),
            )
        )

    # Lots: latest description per lot key.
    for n in by_date:
        for lot in n.lots_json or []:
            stmt = pg_insert(Lot).values(
                procedure_id=procedure_id,
                lot_key=lot["lot_key"],
                title=lot.get("title"),
                description=lot.get("description"),
                cpv_main=lot.get("cpv_main"),
                cpv_additional=lot.get("cpv_additional") or [],
                estimated_value=lot.get("estimated_value"),
                nature=lot.get("nature"),
                source_notice_id=n.id,
            )
            session.execute(
                stmt.on_conflict_do_update(
                    constraint="uq_lots_key",
                    set_={
                        k: stmt.excluded[k]
                        for k in (
                            "title",
                            "description",
                            "cpv_main",
                            "cpv_additional",
                            "estimated_value",
                            "nature",
                            "source_notice_id",
                        )
                    },
                )
            )


def _status(notices: list[Notice], deadline: datetime | None) -> str:
    types = {n.notice_type for n in notices}
    if "cancellation" in types:
        return "cancelled"
    awards = [n for n in notices if n.notice_type in ("award", "modification")]
    if awards:
        outcomes = {(n.payload_json or {}).get("award_outcome") for n in awards}
        if outcomes == {"unsuccessful"}:
            return "unsuccessful"
        return "awarded"
    if types <= {"pin"}:
        return "planned"
    if deadline and deadline < datetime.now(UTC):
        return "closed"
    return "open"


def recompute_all(engine: Engine) -> int:
    with Session(engine) as session:
        ids = session.scalars(select(Procedure.id).where(Procedure.merged_into_id.is_(None))).all()
        for i, pid in enumerate(ids, 1):
            recompute_procedure(session, pid)
            if i % 500 == 0:
                session.commit()
        session.commit()
    return len(ids)


def close_expired(engine: Engine) -> int:
    """Nightly: procedures still 'open' (or 'planned') after their deadline become 'closed'
    (the status is otherwise only recomputed when a new notice arrives)."""
    with engine.begin() as conn:
        return conn.execute(
            text(
                "UPDATE procedures SET status = 'closed', updated_at = now() "
                "WHERE status IN ('open', 'planned') AND deadline_at < now() "
                "AND merged_into_id IS NULL"
            )
        ).rowcount
