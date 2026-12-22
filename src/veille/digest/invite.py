"""Invitation e-mail, with a temporary password."""

from typing import Any

from veille.auth import TEMP_PASSWORD_TTL
from veille.config import Settings
from veille.digest.send import SmtpSender, _env, build_message
from veille.models import User


def render_invitation(
    settings: Settings, user: User, password: str, invited_by: str
) -> tuple[str, str, str]:
    ctx = {
        "first_name": user.name.split()[0],
        "email": user.email,
        "password": password,
        "invited_by": invited_by,
        "days": TEMP_PASSWORD_TTL.days,
        "login_url": settings.public_url.rstrip("/") + "/connexion",
    }
    return (
        "Votre accès à Tracking Market",
        _env.get_template("invite.html").render(**ctx),
        _env.get_template("invite.txt").render(**ctx),
    )


def send_invitation(
    settings: Settings, user: User, password: str, *, invited_by: str, sender: Any = None
) -> None:
    subject, html, text = render_invitation(settings, user, password, invited_by)
    (sender or SmtpSender(settings)).send(build_message(settings, user, subject, html, text))
