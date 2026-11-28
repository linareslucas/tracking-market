"""BOAMP connector fetch logic against a mocked ODS API, then through the real pipeline."""

import json
from datetime import date

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.conftest import FIXTURES
from veille.connectors.boamp import BoampConnector
from veille.connectors.http import HttpClient
from veille.models import ConnectorState, Notice

RECORDS = json.loads((FIXTURES / "boamp" / "ods_records_sample_2026-11-27.json").read_text())


def make_transport(by_day: dict[str, list[dict]], calls: list, fail_first: bool = False):
    state = {"failed": not fail_first}

    def handler(request: httpx.Request) -> httpx.Response:
        if not state["failed"]:
            state["failed"] = True
            return httpx.Response(503)
        where = request.url.params["where"]
        day = where.split("'")[1]
        offset, limit = int(request.url.params["offset"]), int(request.url.params["limit"])
        calls.append((day, offset))
        rows = by_day.get(day, [])
        return httpx.Response(
            200, json={"total_count": len(rows), "results": rows[offset : offset + limit]}
        )

    return httpx.MockTransport(handler)


def connector(by_day, calls, today, **kw):
    http = HttpClient(transport=make_transport(by_day, calls, **kw), retry_base_delay_s=0)
    return BoampConnector(http=http, today=today)


def test_fetch_paginates_per_day_and_checkpoints():
    many = [dict(RECORDS[0], idweb=f"26-{i:06d}") for i in range(230)]
    calls: list = []
    c = connector({"2026-11-26": many, "2026-11-27": RECORDS[:3]}, calls, date(2026, 11, 27))
    items = list(c.fetch_since({"last_day": "2026-11-26"}))
    assert len(items) == 233
    assert calls == [("2026-11-26", 0), ("2026-11-26", 100), ("2026-11-26", 200), ("2026-11-27", 0)]
    assert items[0].checkpoint == {"last_day": "2026-11-26"}
    assert items[-1].checkpoint == {"last_day": "2026-11-27"}


def test_default_lookback_and_retry_on_503():
    calls: list = []
    c = connector({}, calls, date(2026, 11, 27), fail_first=True)
    assert list(c.fetch_since({})) == []
    assert [d for d, _ in calls] == ["2026-11-25", "2026-11-26", "2026-11-27"]


def test_end_to_end_pipeline(db, store):
    from veille.pipeline.ingest import run_connector

    calls: list = []
    c = connector({"2026-11-27": RECORDS}, calls, date(2026, 11, 27))
    result = run_connector(c, db, store, backfill_from=date(2026, 11, 27))
    assert result.status == "success"
    assert result.items_new == len(RECORDS) and result.notices_upserted == len(RECORDS)
    with Session(db) as s:
        assert s.scalar(select(func.count()).select_from(Notice)) == len(RECORDS)
        excluded = s.scalar(select(func.count()).where(Notice.in_scope.is_(False)))
        assert 0 < excluded < len(RECORDS)
        assert s.get(ConnectorState, "boamp") is None  # backfill never moves the cursor

    calls.clear()
    c2 = connector({"2026-11-27": RECORDS}, calls, date(2026, 11, 27))
    again = run_connector(c2, db, store, backfill_from=date(2026, 11, 27))
    assert again.items_new == 0 and again.notices_upserted == 0  # idempotent


def test_truncated_json_body_is_retried():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, content=b'{"total_count": 1, "results": [{"idw')
        return httpx.Response(200, json={"total_count": 1, "results": [RECORDS[0]]})

    http = HttpClient(transport=httpx.MockTransport(handler), retry_base_delay_s=0)
    c = BoampConnector(http=http, today=date(2026, 11, 27))
    assert len(list(c.fetch_since({"last_day": "2026-11-27"}))) == 1
    assert calls["n"] == 2
