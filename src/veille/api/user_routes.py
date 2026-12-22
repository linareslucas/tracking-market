"""User management, for administrators: invite, invite again, deactivate, change role."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from veille.api.deps import admin_user, get_db
from veille.auth import revoke_all_sessions, set_temporary_password
from veille.config import get_settings
from veille.digest.invite import send_invitation
from veille.logging import get_logger
from veille.models import User

router = APIRouter(prefix="/api/admin/users", tags=["users"])
log = get_logger(__name__)


def _out(u: User) -> dict[str, Any]:
    return {
        "id": u.id,
        "email": u.email,
        "name": u.name,
        "is_admin": u.is_admin,
        "is_active": u.is_active,
        "last_login_at": u.last_login_at,
        "created_at": u.created_at,
        "pending": u.must_change_password,
        "invitation_expires_at": u.temp_password_expires_at,
    }


def _get(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "utilisateur introuvable")
    return user


def _invite(user: User, password: str, admin: User) -> None:
    try:
        send_invitation(get_settings(), user, password, invited_by=admin.name)
    except Exception as exc:  # SMTP refusal, network, missing configuration
        log.error("invitation.failed", user_id=user.id, error=f"{type(exc).__name__}: {exc}")
        # Raising rolls the transaction back: no account nobody was told about.
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            "l'e-mail n'a pas pu être envoyé, rien n'a été modifié",
        ) from exc


class InviteIn(BaseModel):
    email: str = Field(max_length=320, pattern=r"^[^@\s<>\",;:]+@[^@\s<>\",;:]+\.[^@\s<>\",;:]+$")
    name: str = Field(min_length=1, max_length=120)
    is_admin: bool = False

    @field_validator("email", "name", mode="before")
    @classmethod
    def _clean(cls, v: Any) -> Any:
        return " ".join(v.split()) if isinstance(v, str) else v


@router.get("")
def list_users(
    db: Session = Depends(get_db), _: User = Depends(admin_user)
) -> list[dict[str, Any]]:
    return [_out(u) for u in db.scalars(select(User).order_by(User.is_active.desc(), User.name))]


@router.post("", status_code=201)
def invite_user(
    body: InviteIn, db: Session = Depends(get_db), admin: User = Depends(admin_user)
) -> dict[str, Any]:
    if db.scalar(select(User.id).where(func.lower(User.email) == body.email.lower())):
        raise HTTPException(status.HTTP_409_CONFLICT, "un compte existe déjà avec cet e-mail")
    user = User(email=body.email, name=body.name, is_admin=body.is_admin)
    password = set_temporary_password(user)
    db.add(user)
    db.flush()
    db.refresh(user)
    _invite(user, password, admin)
    return _out(user)


@router.post("/{user_id}/invitation")
def invite_again(
    user_id: int, db: Session = Depends(get_db), admin: User = Depends(admin_user)
) -> dict[str, Any]:
    """New temporary password by e-mail: lost invitation or forgotten password."""
    user = _get(db, user_id)
    if user.id == admin.id:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "changez votre propre mot de passe dans Paramètres"
        )
    if not user.is_active:
        raise HTTPException(status.HTTP_409_CONFLICT, "réactivez d'abord ce compte")
    password = set_temporary_password(user)
    revoke_all_sessions(db, user.id)
    db.flush()
    _invite(user, password, admin)
    return _out(user)


class UserPatch(BaseModel):
    is_admin: bool | None = None
    is_active: bool | None = None


@router.patch("/{user_id}")
def update_user(
    user_id: int,
    body: UserPatch,
    db: Session = Depends(get_db),
    admin: User = Depends(admin_user),
) -> dict[str, Any]:
    user = _get(db, user_id)
    if user.id == admin.id:
        # Also guarantees that one active administrator always remains.
        raise HTTPException(
            status.HTTP_409_CONFLICT, "vous ne pouvez pas modifier votre propre compte ici"
        )
    if body.is_admin is not None:
        user.is_admin = body.is_admin
    if body.is_active is not None:
        user.is_active = body.is_active
        if not body.is_active:
            revoke_all_sessions(db, user.id)
    db.flush()
    return _out(user)
