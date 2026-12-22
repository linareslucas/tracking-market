"""Password hashing (Argon2id), server-side sessions and login throttling."""

import hashlib
import secrets
import time
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from veille.models import User, UserSession

SESSION_COOKIE = "veille_session"
SESSION_TTL = timedelta(days=30)
MIN_PASSWORD_LENGTH = 12

_hasher = PasswordHasher()
# Used to spend the same time when the e-mail is unknown (no user enumeration by timing).
_DUMMY_HASH = _hasher.hash("not-a-real-password-for-timing-only")


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# Characters that cannot be mistaken for one another when copied from an e-mail.
_TEMP_ALPHABET = "abcdefghjkmnpqrstuvwxyzACDEFGHJKLMNPQRTUVWXYZ2346789"
TEMP_PASSWORD_TTL = timedelta(days=7)


class TemporaryPasswordExpired(Exception):
    pass


def set_temporary_password(user: User) -> str:
    """Give the user a random password, valid 7 days and only to choose their own."""
    password = "-".join("".join(secrets.choice(_TEMP_ALPHABET) for _ in range(5)) for _ in range(4))
    user.password_hash = hash_password(password)
    user.must_change_password = True
    user.temp_password_expires_at = datetime.now(UTC) + TEMP_PASSWORD_TTL
    return password


def set_own_password(user: User, password: str) -> None:
    user.password_hash = hash_password(password)
    user.must_change_password = False
    user.temp_password_expires_at = None


def authenticate(session: Session, email: str, password: str) -> User | None:
    user = session.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))
    if user is None or not user.is_active:
        verify_password(_DUMMY_HASH, password)
        return None
    if not verify_password(user.password_hash, password):
        return None
    expires = user.temp_password_expires_at
    if user.must_change_password and expires and expires < datetime.now(UTC):
        raise TemporaryPasswordExpired
    if _hasher.check_needs_rehash(user.password_hash):
        user.password_hash = _hasher.hash(password)
    user.last_login_at = datetime.now(UTC)
    return user


def create_session(
    session: Session, user: User, *, user_agent: str | None = None, ip: str | None = None
) -> str:
    """Returns the raw token for the cookie; only its hash is stored."""
    token = secrets.token_urlsafe(32)
    session.add(
        UserSession(
            token_hash=_token_hash(token),
            user_id=user.id,
            expires_at=datetime.now(UTC) + SESSION_TTL,
            user_agent=(user_agent or "")[:300] or None,
            ip=ip,
        )
    )
    session.execute(delete(UserSession).where(UserSession.expires_at < datetime.now(UTC)))
    return token


def user_for_token(session: Session, token: str | None) -> User | None:
    if not token:
        return None
    row = session.scalar(
        select(UserSession).where(
            UserSession.token_hash == _token_hash(token),
            UserSession.expires_at > datetime.now(UTC),
        )
    )
    if row is None:
        return None
    user = session.get(User, row.user_id)
    if user is None or not user.is_active:
        return None
    now = datetime.now(UTC)
    if now - row.last_seen_at > timedelta(minutes=5):
        row.last_seen_at = now
        row.expires_at = now + SESSION_TTL  # sliding expiry
    return user


def revoke_session(session: Session, token: str | None) -> None:
    if token:
        session.execute(delete(UserSession).where(UserSession.token_hash == _token_hash(token)))


def revoke_all_sessions(session: Session, user_id: int) -> None:
    session.execute(delete(UserSession).where(UserSession.user_id == user_id))


class LoginThrottle:
    """At most `limit` failed attempts per key (IP and e-mail) in `window` seconds.

    In-process: enough for a single API worker on one VPS; fail2ban covers SSH separately.
    """

    def __init__(self, limit: int = 10, window: float = 900.0):
        self.limit = limit
        self.window = window
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, key: str, now: float) -> deque[float]:
        q = self._failures[key]
        while q and now - q[0] > self.window:
            q.popleft()
        return q

    def blocked(self, *keys: str) -> bool:
        now = time.monotonic()
        return any(len(self._prune(k, now)) >= self.limit for k in keys)

    def failure(self, *keys: str) -> None:
        now = time.monotonic()
        for k in keys:
            self._prune(k, now).append(now)

    def success(self, *keys: str) -> None:
        for k in keys:
            self._failures.pop(k, None)
