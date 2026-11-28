from veille.connectors.dummy import DummyConnector
from veille.pipeline.dedup import run_dedup
from veille.pipeline.ingest import run_connector
from veille.pipeline.quality import QUERIES, format_markdown, quality_report


def test_quality_report_runs_every_query(db, store):
    run_connector(DummyConnector(), db, store)
    run_dedup(db)
    report = quality_report(db)
    assert set(report) == set(QUERIES)
    [dummy] = report["parse_rate"]
    assert (dummy["documents"], dummy["errors"]) == (4, 1)
    assert "### scope_audit" in format_markdown(report)
