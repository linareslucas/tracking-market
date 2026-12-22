"""Login / logout / current user."""

from typing import Any

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from veille.api.deps import current_user, get_db
from veille.auth import (
    SESSION_COOKIE,
    SESSION_TTL,
    LoginThrottle,
    authenticate,
    create_session,
    revoke_session,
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
