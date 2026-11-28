"""Generic ingestion pipeline shared by every connector.

fetch_since -> raw store (content-addressed) -> raw_documents (idempotent) -> parse ->
scope filter -> notices upsert -> cursor checkpoint -> connector_runs bookkeeping.
"""

import traceback
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import Engine, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from veille.connectors.base import Connector, NormalizedNotice, RawItem, RawPayload
from veille.logging import get_logger
from veille.models import ConnectorRun, ConnectorState, Notice, RawDocument
from veille.pipeline.normalize import normalize_notice
from veille.pipeline.scope import decide_scope
from veille.storage import RawStore

log = get_logger(__name__)

COMMIT_EVERY = 50
MAX_ERROR_LOG = 20_000


@dataclass
class RunResult:
    run_id: int
    status: str
    items_fetched: int = 0
    items_new: int = 0
    items_failed: int = 0
    notices_upserted: int = 0
    errors: list[str] = field(default_factory=list)


def _now() -> datetime:
    return datetime.now(UTC)


def notice_row(raw_document_id: int, source: str, n: NormalizedNotice) -> dict[str, Any]:
    n = normalize_notice(n)
    decision = decide_scope(n)
    payload = dict(n.payload)
    payload["_scope_rule"] = decision.rule
    if n.contract_nature_additional:
        payload["contract_nature_additional"] = n.contract_nature_additional
    return {
        "raw_document_id": raw_document_id,
        "source": source,
        "source_notice_id": n.source_notice_id,
        "version": n.version,
        "notice_type": n.notice_type,
        "notice_subtype": n.notice_subtype,
        "published_at": n.published_at,
        "language": n.language,
        "title": n.title,
        "description": n.description,
        "buyer_name_raw": n.buyer_name_raw,
        "buyer_siret_raw": n.buyer_siret_raw,
        "procedure_identifier": n.procedure_identifier,
        "related_notice_ids": n.related_notice_ids,
        "url": n.url,
        "deadline_at": n.deadline_at,
        "estimated_value": n.estimated_value,
        "currency": n.currency,
        "procedure_type": n.procedure_type,
        "contract_nature": n.contract_nature,
        "cpv_main": n.cpv_main,
        "cpv_additional": n.cpv_additional,
        "nuts_codes": n.nuts_codes,
        "postcodes": n.postcodes,
        "departments": n.departments,
        "lots_json": [lot.model_dump(mode="json") for lot in n.lots],
        "in_scope": decision.in_scope,
        "excluded_reason": decision.excluded_reason,
        "payload_json": payload,
    }


def upsert_notices(
    session: Session, raw_document_id: int, source: str, notices: list[NormalizedNotice]
) -> int:
    if not notices:
        return 0
    rows = [notice_row(raw_document_id, source, n) for n in notices]
    stmt = pg_insert(Notice).values(rows)
    updatable = {
        k: stmt.excluded[k] for k in rows[0] if k not in ("source", "source_notice_id", "version")
    }
    updatable["updated_at"] = _now()
    stmt = stmt.on_conflict_do_update(constraint="uq_notices_identity", set_=updatable)
    session.execute(stmt)
    return len(rows)


def store_raw(
    session: Session, store: RawStore, source: str, item: RawItem
) -> tuple[RawDocument, bool]:
    """Persist bytes + metadata. Returns (document, is_new). Idempotent on content."""
    blob = store.put(source, item.content)
    existing = session.scalar(
        select(RawDocument).where(
            RawDocument.source == source,
            RawDocument.source_id == item.source_id,
            RawDocument.content_hash == blob.content_hash,
        )
    )
    if existing is not None:
        return existing, False
    doc = RawDocument(
        source=source,
        source_id=item.source_id,
        url=item.url,
        fetched_at=_now(),
        content_hash=blob.content_hash,
        content_type=item.content_type,
        storage_path=blob.storage_path,
        size_bytes=blob.size_bytes,
        parse_status="pending",
        meta=item.meta,
    )
    session.add(doc)
    session.flush()
    return doc, True


def parse_document(
    session: Session, connector: Connector, store: RawStore, doc: RawDocument
) -> tuple[int, str | None]:
    """Parse one stored document and upsert its notices. Returns (n_notices, error)."""
    payload = RawPayload(
        source=doc.source,
        source_id=doc.source_id,
        content=store.get(doc.storage_path),
        content_type=doc.content_type,
        url=doc.url,
        fetched_at=doc.fetched_at,
        meta=doc.meta or {},
    )
    try:
        with session.begin_nested():
            notices = connector.parse(payload)
            count = upsert_notices(session, doc.id, connector.source, notices)
    except Exception as exc:  # parser bugs must never stop a run
        doc.parse_status = "error"
        doc.parse_error = f"{type(exc).__name__}: {exc}"
        doc.parser_version = connector.parser_version
        return 0, doc.parse_error
    doc.parse_status = "ok" if count else "skipped"
    doc.parse_error = None
    doc.parser_version = connector.parser_version
    return count, None


def _save_cursor(session: Session, connector_name: str, cursor: dict[str, Any]) -> None:
    stmt = pg_insert(ConnectorState).values(connector=connector_name, cursor=cursor)
    stmt = stmt.on_conflict_do_update(
        index_elements=["connector"], set_={"cursor": cursor, "updated_at": _now()}
    )
    session.execute(stmt)


def run_connector(
    connector: Connector,
    engine: Engine,
    store: RawStore,
    *,
    backfill_from: date | None = None,
) -> RunResult:
    mode = "backfill" if backfill_from else "incremental"
    bound = log.bind(connector=connector.name, mode=mode)

    with Session(engine) as session:
        run = ConnectorRun(connector=connector.name, mode=mode, status="running")
        session.add(run)
        session.commit()
        result = RunResult(run_id=run.id, status="running")
        state = session.get(ConnectorState, connector.name)
        cursor = dict(state.cursor) if state else {}
        bound.info("connector.run.start", run_id=run.id, cursor=cursor)

        pending_checkpoint: dict[str, Any] | None = None
        fatal: str | None = None
        try:
            for i, item in enumerate(connector.fetch_since(cursor, backfill_from=backfill_from), 1):
                result.items_fetched += 1
                doc, is_new = store_raw(session, store, connector.source, item)
                if is_new or doc.parse_status in ("pending", "error"):
                    result.items_new += int(is_new)
                    count, error = parse_document(session, connector, store, doc)
                    result.notices_upserted += count
                    if error:
                        result.items_failed += 1
                        result.errors.append(f"{item.source_id}: {error}")
                if item.checkpoint is not None and backfill_from is None:
                    pending_checkpoint = item.checkpoint
                if i % COMMIT_EVERY == 0:
                    if pending_checkpoint is not None:
                        _save_cursor(session, connector.name, pending_checkpoint)
                    session.commit()
        except Exception as exc:
            fatal = "".join(traceback.format_exception(exc))
            bound.error("connector.run.fatal", error=str(exc))
            session.rollback()
        finally:
            connector.close()

        # Persist whatever was committed safely, then close the run record.
        if fatal is None and pending_checkpoint is not None:
            _save_cursor(session, connector.name, pending_checkpoint)
        if fatal:
            status = "failed"
        elif result.items_failed:
            status = "partial"
        else:
            status = "success"
        error_log = "\n".join(result.errors + ([fatal] if fatal else []))[:MAX_ERROR_LOG] or None
        session.execute(
            update(ConnectorRun)
            .where(ConnectorRun.id == run.id)
            .values(
                status=status,
                ended_at=_now(),
                items_fetched=result.items_fetched,
                items_new=result.items_new,
                items_failed=result.items_failed,
                error_log=error_log,
                stats={"notices_upserted": result.notices_upserted},
            )
        )
        session.commit()
        result.status = status
        bound.info(
            "connector.run.end",
            run_id=run.id,
            status=status,
            fetched=result.items_fetched,
            new=result.items_new,
            failed=result.items_failed,
        )
        return result


def reparse_source(
    connector: Connector, engine: Engine, store: RawStore, *, only_errors: bool = False
) -> dict[str, int]:
    """Re-run the parser over stored raw documents (spec §3.2) without re-downloading."""
    stats = {"documents": 0, "notices": 0, "errors": 0}
    with Session(engine) as session:
        query = select(RawDocument).where(RawDocument.source == connector.source)
        if only_errors:
            query = query.where(RawDocument.parse_status == "error")
        for doc in session.scalars(query.order_by(RawDocument.id)).all():
            count, error = parse_document(session, connector, store, doc)
            stats["documents"] += 1
            stats["notices"] += count
            stats["errors"] += int(error is not None)
            if stats["documents"] % COMMIT_EVERY == 0:
                session.commit()
        session.commit()
    return stats
