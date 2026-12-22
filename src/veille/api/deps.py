"""Shared API dependencies: DB session, current user, CSRF guard."""

from collections.abc import Iterator

from fastapi import Cookie, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from veille.auth import SESSION_COOKIE, user_for_token
from veille.db import get_engine
from veille.models import User

# State-changing requests must carry this header. Browsers cannot add a custom header to a
# cross-site request without a CORS preflight, and the API allows no cross-origin access.
CSRF_HEADER = "x-requested-with"
CSRF_VALUE = "veille"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def get_db() -> Iterator[Session]:
    with Session(get_engine()) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


def csrf_guard(request: Request) -> None:
    if request.method not in SAFE_METHODS and request.headers.get(CSRF_HEADER) != CSRF_VALUE:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "missing X-Requested-With header")


def session_user(
    db: Session = Depends(get_db),
    token: str | None = Cookie(default=None, alias=SESSION_COOKIE),
) -> User:
    user = user_for_token(db, token)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "authentication required")
    return user


def current_user(user: User = Depends(session_user)) -> User:
    """A logged-in user who has chosen their own password. With a temporary one, only the
    routes using `session_user` (who am I, change password) are open."""
    if user.must_change_password:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "choisissez d'abord votre mot de passe")
    return user


def admin_user(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "réservé aux administrateurs")
    return user
