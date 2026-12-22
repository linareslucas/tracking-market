"""Login / logout / current user."""

from typing import Any

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from veille.api.deps import current_user, get_db
from veille.auth import (
    MIN_PASSWORD_LENGTH,
    SESSION_COOKIE,
    SESSION_TTL,
    LoginThrottle,
    authenticate,
    create_session,
    hash_password,
    revoke_all_sessions,
    revoke_session,
    verify_password,
)
from veille.config import get_settings
from veille.models import User

router = APIRouter(prefix="/api/auth", tags=["auth"])
throttle = LoginThrottle()


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)


def user_out(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "is_admin": user.is_admin,
        "digest_enabled": user.digest_enabled,
        "digest_days": user.digest_days,
        "digest_hour": user.digest_hour,
    }


@router.post("/login")
def login(
    body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)
) -> dict[str, Any]:
    ip = request.client.host if request.client else "unknown"
    keys = (f"ip:{ip}", f"email:{body.email.strip().lower()}")
    if throttle.blocked(*keys):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "trop de tentatives, réessayez plus tard"
        )
    user = authenticate(db, body.email, body.password)
    if user is None:
        throttle.failure(*keys)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "e-mail ou mot de passe incorrect")
    throttle.success(*keys)
    token = create_session(db, user, user_agent=request.headers.get("user-agent"), ip=ip)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(SESSION_TTL.total_seconds()),
        httponly=True,
        secure=get_settings().env == "prod",
        samesite="lax",
        path="/",
    )
    return user_out(user)


@router.post("/logout", status_code=204)
def logout(
    response: Response,
    db: Session = Depends(get_db),
    token: str | None = Cookie(default=None, alias=SESSION_COOKIE),
) -> None:
    revoke_session(db, token)
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.get("/me")
def me(user: User = Depends(current_user)) -> dict[str, Any]:
    return user_out(user)


class PreferencesIn(BaseModel):
    digest_enabled: bool
    digest_days: list[int] = Field(min_length=0, max_length=7)
    digest_hour: int = Field(ge=5, le=22)


@router.put("/me/preferences")
def put_preferences(
    body: PreferencesIn, db: Session = Depends(get_db), user: User = Depends(current_user)
) -> dict[str, Any]:
    days = sorted(set(body.digest_days))
    if any(d < 1 or d > 7 for d in days):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "jours invalides (1 à 7)")
    user = db.merge(user)
    user.digest_enabled, user.digest_days, user.digest_hour = (
        body.digest_enabled,
        days,
        body.digest_hour,
    )
    return user_out(user)


class PasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=1024)


@router.put("/me/password", status_code=204)
def put_password(
    body: PasswordIn,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> None:
    user = db.merge(user)
    if not verify_password(user.password_hash, body.current_password):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "mot de passe actuel incorrect")
    user.password_hash = hash_password(body.new_password)
    # Log out every other session, keep this one working with a fresh token.
    revoke_all_sessions(db, user.id)
    token = create_session(
        db,
        user,
        user_agent=request.headers.get("user-agent"),
        ip=request.client.host if request.client else None,
    )
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(SESSION_TTL.total_seconds()),
        httponly=True,
        secure=get_settings().env == "prod",
        samesite="lax",
        path="/",
    )
