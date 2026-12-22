from veille.connectors.dummy import DummyConnector
from veille.pipeline.ingest import run_connector


def test_health_is_public(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_connectors_requires_login(client):
    assert client.get("/api/connectors").status_code == 401


def test_connectors(logged_in, db, store):
    run_connector(DummyConnector(), db, store)
    [dummy] = logged_in.get("/api/connectors").json()
    assert dummy["connector"] == "dummy"
    assert dummy["last_run"]["status"] == "partial"
    assert dummy["notices"] == 3
    assert dummy["cursor"] == {"next_index": 4}
