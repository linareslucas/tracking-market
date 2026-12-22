"""User management: invitations, temporary passwords, rights."""

import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from veille.config import Settings
from veille.models import User

OWN = "my own long password"


@pytest.fixture
def outbox(monkeypatch):
    sent = []

    class Sender:
        fail = False

        def __init__(self, settings):
            pass

        def send(self, msg):
            if Sender.fail:
                raise ConnectionRefusedError("smtp down")
            sent.append(msg)

    monkeypatch.setattr("veille.digest.invite.SmtpSender", Sender)
    monkeypatch.setattr(
        "veille.api.user_routes.get_settings",
        lambda: Settings(mail_from="veille@example.org", public_url="https://app.example.org"),
    )
    sent_box = sent
    return sent_box, Sender


@pytest.fixture
def admin(client, make_user):
    make_user(email="admin@example.org", is_admin=True, name="Ada Admin")
    login(client, "admin@example.org", "correct horse battery")
    return client


def login(client, email, password, expect=200):
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == expect, r.text
    return r.json()


def temp_password(msg):
    body = msg.get_body(("plain",)).get_content()
    return re.search(r"temporaire : (\S+)", body).group(1)


def test_only_admins(logged_in):
    assert logged_in.get("/api/admin/users").status_code == 403
    r = logged_in.post("/api/admin/users", json={"email": "x@example.org", "name": "X"})
    assert r.status_code == 403
    assert logged_in.patch("/api/admin/users/1", json={"is_admin": True}).status_code == 403


def test_invitation_until_own_password(admin, outbox):
    sent, _ = outbox
    r = admin.post("/api/admin/users", json={"email": " bob@example.org ", "name": "Bob <b>Martin"})
    assert r.status_code == 201 and r.json()["pending"] and "password" not in r.text
    [msg] = sent
    assert msg["To"].endswith("<bob@example.org>")
    html = msg.get_body(("html",)).get_content()
    assert "https://app.example.org/connexion" in html and "Ada Admin" in html
    password = temp_password(msg)
    assert password in html
    dup = admin.post("/api/admin/users", json={"email": "BOB@example.org", "name": "B"})
    assert dup.status_code == 409

    assert login(admin, "bob@example.org", password)["must_change_password"] is True
    # The temporary password opens nothing else.
    for path in ("/api/searches", "/api/picks", "/api/explore?q=x", "/api/admin/users"):
        assert admin.get(path).status_code == 403
    assert admin.get("/api/auth/me").status_code == 200
    same = {"current_password": password, "new_password": password}
    assert admin.put("/api/auth/me/password", json=same).status_code == 422
    r = admin.put("/api/auth/me/password", json={"current_password": password, "new_password": OWN})
    assert r.status_code == 204
    assert admin.get("/api/searches").status_code == 200
    login(admin, "bob@example.org", password, 401)
    assert login(admin, "bob@example.org", OWN)["must_change_password"] is False


def test_failed_email_creates_nothing(admin, outbox, db):
    _, sender = outbox
    sender.fail = True
    r = admin.post("/api/admin/users", json={"email": "bob@example.org", "name": "Bob"})
    assert r.status_code == 502
    with Session(db) as s:
        assert s.scalar(select(User).where(User.email == "bob@example.org")) is None


def test_failed_second_invitation_keeps_the_password(admin, outbox, make_user):
    _, sender = outbox
    uid = make_user(email="bob@example.org", password=OWN)
    sender.fail = True
    assert admin.post(f"/api/admin/users/{uid}/invitation").status_code == 502
    assert login(admin, "bob@example.org", OWN)["must_change_password"] is False


@pytest.mark.parametrize(
    "email", ["bob", "a@b", "a@example.org\nBcc: x@example.org", "a@example.org,c@example.org"]
)
def test_bad_addresses(admin, outbox, email):
    assert admin.post("/api/admin/users", json={"email": email, "name": "B"}).status_code == 422
    assert not outbox[0]


def test_expired_invitation_then_new_one(admin, outbox, db):
    sent, _ = outbox
    uid = admin.post("/api/admin/users", json={"email": "bob@example.org", "name": "Bob"}).json()[
        "id"
    ]
    with Session(db) as s:
        s.get(User, uid).temp_password_expires_at = datetime.now(UTC) - timedelta(minutes=1)
        s.commit()
    assert "expiré" in login(admin, "bob@example.org", temp_password(sent[0]), 401)["detail"]
    assert admin.post(f"/api/admin/users/{uid}/invitation").status_code == 200
    login(admin, "bob@example.org", temp_password(sent[0]), 401)
    login(admin, "bob@example.org", temp_password(sent[1]))


def test_deactivate_and_roles(admin, outbox, make_user, client):
    uid = make_user(email="bob@example.org", password=OWN)
    me = next(u for u in admin.get("/api/admin/users").json() if u["email"] == "admin@example.org")
    for change in ({"is_active": False}, {"is_admin": False}):
        assert admin.patch(f"/api/admin/users/{me['id']}", json=change).status_code == 409
    assert admin.post(f"/api/admin/users/{me['id']}/invitation").status_code == 409
    assert admin.patch(f"/api/admin/users/{uid}", json={"is_admin": True}).json()["is_admin"]
    assert not admin.patch(f"/api/admin/users/{uid}", json={"is_active": False}).json()["is_active"]
    assert admin.post(f"/api/admin/users/{uid}/invitation").status_code == 409
    assert admin.patch("/api/admin/users/9999", json={}).status_code == 404
    login(client, "bob@example.org", OWN, 401)
