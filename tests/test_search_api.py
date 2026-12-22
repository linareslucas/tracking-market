from datetime import UTC, datetime, timedelta

from tests.test_dedup import add, notice
from veille.pipeline.dedup import run_dedup

SOON = datetime.now(UTC) + timedelta(days=30)
BODY = {
    "name": "Communication",
    "nl_description": "Communication pour collectivités",
    "filters": {"cpv": ["79340000"], "departments": ["35"]},
    "keywords": {"any": ["communication"], "exclude": ["impression"]},
}


def seed(db):
    add(
        db,
        "boamp",
        notice(
            "26-1",
            title="Prestations de communication",
            cpv_main="79340000",
            departments=["35"],
            deadline_at=SOON,
        ),
    )
    add(
        db,
        "boamp",
        notice(
            "26-2",
            title="Impression de communication",
            cpv_main="79810000",
            departments=["35"],
            deadline_at=SOON,
            buyer_siret_raw=None,
            buyer_name_raw="X",
        ),
    )
    run_dedup(db)


def test_crud_and_feed(logged_in, db):
    seed(db)
    created = logged_in.post("/api/searches", json=BODY)
    assert created.status_code == 201, created.text
    sid = created.json()["id"]
    assert created.json()["version"] == 1
    feed = logged_in.get(f"/api/searches/{sid}/matches").json()["items"]
    assert [i["title"] for i in feed] == ["Prestations de communication"]
    assert feed[0]["prefilter"]["cpv"] and feed[0]["prefilter"]["keywords"]

    renamed = logged_in.put(f"/api/searches/{sid}", json={**BODY, "name": "Com"}).json()
    assert renamed["version"] == 1  # name only: LLM cache still valid
    changed = logged_in.put(f"/api/searches/{sid}", json={**BODY, "keywords": {"any": ["x"]}})
    assert changed.json()["version"] == 2

    assert [s["id"] for s in logged_in.get("/api/searches").json()] == [sid]
    assert logged_in.delete(f"/api/searches/{sid}").status_code == 204
    assert logged_in.get(f"/api/searches/{sid}/matches").status_code == 404


def test_preview(logged_in, db):
    seed(db)
    r = logged_in.post("/api/searches/preview", json=BODY).json()
    assert r["count"] == 1 and r["sample"][0]["title"] == "Prestations de communication"


def test_validation_errors_are_422(logged_in):
    bad = {**BODY, "filters": {"cpv": ["12"]}}
    assert logged_in.post("/api/searches", json=bad).status_code == 422


def test_private_search_of_another_user_is_invisible(logged_in, db, make_user, client):
    sid = logged_in.post("/api/searches", json={**BODY, "shared": False}).json()["id"]
    logged_in.post("/api/auth/logout")
    make_user(email="bob@example.org", name="Bob")
    client.post(
        "/api/auth/login", json={"email": "bob@example.org", "password": "correct horse battery"}
    )
    assert client.get(f"/api/searches/{sid}/matches").status_code == 404
    assert client.get("/api/searches").json() == []


def test_requires_login(client):
    assert client.get("/api/searches").status_code == 401


def test_feedback(logged_in, db):
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from veille.models import MatchFeedback

    seed(db)
    sid = logged_in.post("/api/searches", json=BODY).json()["id"]
    pid = logged_in.get(f"/api/searches/{sid}/matches").json()["items"][0]["id"]
    url = f"/api/searches/{sid}/matches/{pid}/feedback"
    assert logged_in.put(url, json={"relevant": False, "note": "hors cible"}).status_code == 200
    assert logged_in.put(url, json={"relevant": True}).status_code == 200  # upsert
    with Session(db) as s:
        rows = s.scalars(select(MatchFeedback)).all()
    assert len(rows) == 1 and rows[0].relevant and rows[0].note is None
    assert (
        logged_in.put(
            f"/api/searches/{sid}/matches/999999/feedback", json={"relevant": True}
        ).status_code
        == 404
    )
