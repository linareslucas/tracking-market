from fastapi.testclient import TestClient

from veille.connectors.dummy import DummyConnector
from veille.db import get_engine
from veille.pipeline.ingest import run_connector


def test_health_and_connectors(db, store):
    get_engine.cache_clear()  # pick up the test database URL set by the engine fixture
    from veille.api.main import app

    run_connector(DummyConnector(), db, store)
    client = TestClient(app)
    assert client.get("/health").json() == {"status": "ok"}
    [dummy] = client.get("/api/connectors").json()
    assert dummy["connector"] == "dummy"
    assert dummy["last_run"]["status"] == "partial"
    assert dummy["notices"] == 3
    assert dummy["cursor"] == {"next_index": 4}
