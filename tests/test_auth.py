"""Authentication: hashing, sessions, cookie flags, CSRF guard, throttling."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from veille.auth import LoginThrottle, hash_password, verify_password
from veille.models import UserSession

CREDS = {"email": "alice@example.org", "password": "correct horse battery"}


def test_password_hashing():
    h = hash_password("correct horse battery")
    assert h.startswith("$argon2id$")
    assert verify_password(h, "correct horse battery")
    assert not verify_password(h, "wrong")
    assert not verify_password("garbage", "x")
    with pytest.raises(ValueError):
        hash_password("short")


def test_login_me_logout(client, make_user, db):
    make_user()
    r = client.post("/api/auth/login", json={**CREDS, "email": "ALICE@example.org "})
    assert r.status_code == 200 and r.json()["name"] == "Alice"
    cookie = r.headers["set-cookie"]
    assert "veille_session=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert client.get("/api/auth/me").json()["email"] == "alice@example.org"
    with Session(db) as s:
        stored = s.scalar(select(UserSession.token_hash))
    assert client.cookies["veille_session"] not in stored  # only the hash is stored
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/me").status_code == 401


def test_wrong_password_and_unknown_user_look_the_same(client, make_user):
    make_user()
    a = client.post("/api/auth/login", json={**CREDS, "password": "nope"})
    b = client.post("/api/auth/login", json={**CREDS, "email": "bob@example.org"})
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()


def test_disabled_user_cannot_log_in(client, make_user):
    make_user(is_active=False)
    assert client.post("/api/auth/login", json=CREDS).status_code == 401


def test_csrf_header_required_for_state_changes(client, make_user):
    make_user()
    r = client.post("/api/auth/login", json=CREDS, headers={"X-Requested-With": ""})
    assert r.status_code == 403


def test_login_throttling(client, make_user):
    make_user()
    for _ in range(10):
        client.post("/api/auth/login", json={**CREDS, "password": "nope"})
    assert client.post("/api/auth/login", json=CREDS).status_code == 429


def test_throttle_window():
    t = LoginThrottle(limit=2, window=60)
    t.failure("k")
    assert not t.blocked("k")
    t.failure("k")
    assert t.blocked("k")
    t.success("k")
    assert not t.blocked("k")
