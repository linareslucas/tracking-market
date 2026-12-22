"""Procedure page, team workflow, feed filters, CSV, preferences, dashboard and alerts."""

import csv
import io
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from tests.test_dedup import add, notice, procedure_of
from veille.models import ConnectorRun
from veille.pipeline.dedup import run_dedup

SOON = datetime.now(UTC) + timedelta(days=30)
SEARCH = {"name": "Com", "filters": {"cpv": ["79340000"]}, "keywords": {}}


@pytest.fixture
def setup(logged_in, db):
    a = add(
        db,
        "boamp",
        notice(
            "26-1",
            title="Prestations de communication",
            cpv_main="79340000",
            deadline_at=SOON,
            description="Détails",
        ),
    )
    add(
        db,
        "ted",
        notice(
            "1-2026",
            title="Prestations de communication",
            cpv_main="79340000",
            procedure_identifier="cf-a",
            deadline_at=SOON,
        ),
    )
    b = add(
        db,
        "boamp",
        notice(
            "26-2",
            title="Identité visuelle",
            cpv_main="79342000",
            deadline_at=SOON,
            buyer_siret_raw=None,
            buyer_name_raw="Ville B",
        ),
    )
    run_dedup(db)
    sid = logged_in.post("/api/searches", json=SEARCH).json()["id"]
    return {
        "client": logged_in,
        "a": procedure_of(db, a).id,
        "b": procedure_of(db, b).id,
        "search": sid,
    }


def test_procedure_detail(setup):
    c = setup["client"]
    d = c.get(f"/api/procedures/{setup['a']}").json()
    assert d["title"] == "Prestations de communication"
    assert d["state"]["status"] == "new" and d["favorite"] is False
    assert d["cpv"][0] == {"code": "79340000", "label": "Services de publicité et de marketing"}
    assert [m["search_name"] for m in d["matches"]] == ["Com"]
    assert d["buyer"]["siret"] == "21750001600019"
    assert c.get("/api/procedures/999999").status_code == 404


def test_status_assignment_and_pipeline(setup):
    c = setup["client"]
    me = c.get("/api/auth/me").json()["id"]
    r = c.put(f"/api/procedures/{setup['a']}/state", json={"status": "go", "assigned_to": me})
    assert r.status_code == 200
    assert c.put(f"/api/procedures/{setup['a']}/state", json={"status": "maybe"}).status_code == 422
    cols = c.get("/api/pipeline").json()["columns"]
    assert [p["id"] for p in cols["go"]] == [setup["a"]]
    assert cols["go"][0]["assignee"] == "Alice"
    assert set(cols) == {"to_study", "go", "no_go", "answered", "won", "lost"}


def test_favorite_read_and_feed_filters(setup):
    c = setup["client"]
    feed = c.get(f"/api/searches/{setup['search']}/matches").json()
    assert feed["total"] == 2 and all(i["unread"] for i in feed["items"])
    c.put(f"/api/procedures/{setup['a']}/favorite")
    c.put(f"/api/procedures/{setup['a']}/read", json={"read": True})
    items = {i["id"]: i for i in c.get(f"/api/searches/{setup['search']}/matches").json()["items"]}
    assert items[setup["a"]]["favorite"] and not items[setup["a"]]["unread"]
    unread = c.get(f"/api/searches/{setup['search']}/matches?unread_only=true").json()
    assert [i["id"] for i in unread["items"]] == [setup["b"]]
    c.put(f"/api/procedures/{setup['b']}/state", json={"status": "no_go"})
    assert c.get(f"/api/searches/{setup['search']}/matches").json()["total"] == 1
    assert c.get(f"/api/searches/{setup['search']}/matches?hide_no_go=false").json()["total"] == 2
    c.delete(f"/api/procedures/{setup['a']}/favorite")
    assert c.get(f"/api/procedures/{setup['a']}").json()["favorite"] is False


def test_comments(setup, make_user, client):
    c = setup["client"]
    created = c.post(f"/api/procedures/{setup['a']}/comments", json={"body": "  À étudier  "})
    assert created.status_code == 201 and created.json()["body"] == "À étudier"
    cid = created.json()["id"]
    c.post("/api/auth/logout")
    make_user(email="bob@example.org", name="Bob")
    client.post(
        "/api/auth/login", json={"email": "bob@example.org", "password": "correct horse battery"}
    )
    [comment] = client.get(f"/api/procedures/{setup['a']}").json()["comments"]
    assert comment["author"] == "Alice" and comment["mine"] is False
    assert client.delete(f"/api/comments/{cid}").status_code == 403


def test_csv_export(setup):
    r = setup["client"].get(f"/api/searches/{setup['search']}/export.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert r.text.startswith("\ufeff")
    rows = list(csv.reader(io.StringIO(r.text.lstrip("\ufeff")), delimiter=";"))
    assert rows[0][:3] == ["Score IA", "Objet", "Acheteur"]
    assert {row[1] for row in rows[1:]} == {"Prestations de communication", "Identité visuelle"}


def test_preferences_and_password(setup):
    c = setup["client"]
    p = c.put(
        "/api/auth/me/preferences",
        json={"digest_enabled": True, "digest_days": [5, 1, 1], "digest_hour": 8},
    ).json()
    assert p["digest_days"] == [1, 5] and p["digest_hour"] == 8
    bad = c.put(
        "/api/auth/me/preferences",
        json={"digest_enabled": True, "digest_days": [9], "digest_hour": 8},
    )
    assert bad.status_code == 422
    wrong = c.put(
        "/api/auth/me/password",
        json={"current_password": "nope", "new_password": "another long password"},
    )
    assert wrong.status_code == 403
    ok = c.put(
        "/api/auth/me/password",
        json={"current_password": "correct horse battery", "new_password": "another long password"},
    )
    assert ok.status_code == 204
    assert c.get("/api/auth/me").status_code == 200  # this session keeps working


def test_dashboard_and_alerts(setup, db):
    from veille.pipeline.health import send_alerts

    now = datetime.now(UTC)
    with Session(db) as s:
        for d in range(2, 9):  # a normal week, ~300 BOAMP items a day
            s.add(
                ConnectorRun(
                    connector="boamp",
                    mode="incremental",
                    status="success",
                    started_at=now - timedelta(days=d),
                    items_fetched=300,
                )
            )
        s.add(
            ConnectorRun(
                connector="boamp",
                mode="incremental",
                status="success",
                started_at=now - timedelta(hours=3),
                items_fetched=12,
            )
        )
        s.add(
            ConnectorRun(
                connector="decp",
                mode="full",
                status="failed",
                started_at=now - timedelta(hours=2),
                error_log="boom",
            )
        )
        s.commit()
    d = setup["client"].get("/api/dashboard").json()
    by = {c["connector"]: c for c in d["connectors"]}
    assert [a["kind"] for a in by["boamp"]["alerts"]] == ["low_volume"]
    assert [a["kind"] for a in by["decp"]["alerts"]] == ["failed"]
    assert d["totals"]["procedures_total"] == 2

    class Capture:
        sent = []

        def send(self, msg):
            self.sent.append(msg)

    with Session(db) as s:
        from veille.models import User

        s.query(User).update({"is_admin": True})
        s.commit()
    out = send_alerts(db, sender=Capture(), now=now)
    assert out == {"alerts": 2, "sent": 1}
    body = Capture.sent[0].get_content()
    assert "BOAMP : 12 éléments en 24 h contre 300" in body and "DECP : dernière exécution" in body
