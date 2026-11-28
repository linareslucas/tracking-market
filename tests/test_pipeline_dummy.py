"""End-to-end: dummy connector through fetch -> raw store -> parse -> notices -> cursor."""

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from veille.connectors.dummy import DUMMY_ITEMS, DummyConnector
from veille.models import ConnectorRun, ConnectorState, Notice, RawDocument
from veille.pipeline.ingest import reparse_source, run_connector


def count(engine, model) -> int:
    with Session(engine) as s:
        return s.scalar(select(func.count()).select_from(model))


def test_full_chain(db, store):
    result = run_connector(DummyConnector(), db, store)
    assert result.status == "partial"  # one malformed item on purpose
    assert (result.items_fetched, result.items_new, result.items_failed) == (4, 4, 1)

    with Session(db) as s:
        notices = {n.source_notice_id: n for n in s.scalars(select(Notice))}
        assert set(notices) == {"D-001", "D-002", "D-003"}
        assert notices["D-001"].in_scope and notices["D-001"].notice_type == "contract_notice"
        assert not notices["D-002"].in_scope and notices["D-002"].excluded_reason == "nature_works"
        assert notices["D-003"].notice_type == "corrigendum"
        assert notices["D-003"].related_notice_ids == ["D-001"]
        assert notices["D-001"].published_at.utcoffset().total_seconds() == 0

        broken = s.scalar(select(RawDocument).where(RawDocument.source_id == "D-004"))
        assert broken.parse_status == "error" and "malformed" in broken.parse_error

        assert s.get(ConnectorState, "dummy").cursor == {"next_index": len(DUMMY_ITEMS)}
        run = s.get(ConnectorRun, result.run_id)
        assert run.status == "partial" and run.ended_at is not None and run.items_failed == 1


def test_full_text_search_french_unaccent(db, store):
    run_connector(DummyConnector(), db, store)
    with Session(db) as s:
        hits = s.scalars(
            select(Notice.source_notice_id).where(
                Notice.search_tsv.op("@@")(
                    func.plainto_tsquery("french", func.immutable_unaccent("collectivite"))
                )
            )
        ).all()
    assert hits == ["D-001"]  # matches "collectivité" despite missing accent


def test_rerun_is_idempotent(db, store):
    run_connector(DummyConnector(), db, store)
    second = run_connector(DummyConnector(), db, store)  # cursor at end: nothing new
    assert second.items_fetched == 0 and second.status == "success"
    backfill = run_connector(DummyConnector(), db, store, backfill_from=date(2026, 1, 1))
    assert backfill.items_fetched == 4 and backfill.items_new == 0
    assert count(db, RawDocument) == 4
    assert count(db, Notice) == 3


def test_changed_content_creates_new_raw_version(db, store):
    items = [dict(DUMMY_ITEMS[0])]
    run_connector(DummyConnector(items), db, store)
    items[0] = {**items[0], "title": "Titre corrigé"}
    run_connector(DummyConnector(items), db, store, backfill_from=date(2026, 1, 1))
    assert count(db, RawDocument) == 2
    with Session(db) as s:
        assert s.scalar(select(Notice.title)) == "Titre corrigé"


def test_reparse_fixes_errors_without_refetch(db, store):
    run_connector(DummyConnector(), db, store)

    class FixedParser(DummyConnector):
        parser_version = "2"

        def parse(self, raw):
            if b'"broken"' in raw.content:
                return []
            return super().parse(raw)

    stats = reparse_source(FixedParser(), db, store, only_errors=True)
    assert stats == {"documents": 1, "notices": 0, "errors": 0}
    with Session(db) as s:
        doc = s.scalar(select(RawDocument).where(RawDocument.source_id == "D-004"))
        assert doc.parse_status == "skipped" and doc.parser_version == "2"


def test_fetch_failure_marks_run_failed_and_keeps_cursor(db, store):
    class Exploding(DummyConnector):
        def fetch_since(self, cursor, *, backfill_from=None):
            yield from super().fetch_since(cursor, backfill_from=backfill_from)
            raise ConnectionError("source down")

    result = run_connector(Exploding(DUMMY_ITEMS[:1]), db, store)
    assert result.status == "failed"
    with Session(db) as s:
        run = s.get(ConnectorRun, result.run_id)
        assert run.status == "failed" and "source down" in run.error_log
        # the uncommitted batch was rolled back, so the cursor must not have advanced
        assert s.get(ConnectorState, "dummy") is None
