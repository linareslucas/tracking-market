"""Render and send digests (SMTP), and decide who receives one now."""

import smtplib
import ssl
from datetime import UTC, datetime
from decimal import Decimal
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from veille.config import Settings, get_settings
from veille.digest.build import Digest, DigestItem, SearchSection, build_digest
from veille.logging import get_logger
from veille.models import DigestSent, User

log = get_logger(__name__)
PARIS = ZoneInfo("Europe/Paris")
DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MONTHS = [
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
]

_env = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    # Notice titles and descriptions are third-party text: always escape in HTML.
    autoescape=select_autoescape(["html"]),
    trim_blocks=True,
    lstrip_blocks=True,
)


def money(value: Any) -> str:
    if value is None or Decimal(value) <= 0:
        return "montant non publié"
    amount = Decimal(value)
    if amount >= 1_000_000:
        return f"{amount / 1_000_000:.1f} M€".replace(".", ",")
    if amount >= 1_000:
        return f"{amount / 1_000:.0f} k€"
    return f"{amount:.0f} €"


def when(value: datetime | None) -> str:
    if value is None:
        return "non précisée"
    local = value.astimezone(PARIS)
    return f"{local:%d/%m} à {local:%Hh%M}"


def score_bg(score: int) -> str:
    return "#c8f0d0" if score >= 75 else "#fde9b5" if score >= 50 else "#ececea"


def date_label(now: datetime) -> str:
    d = now.astimezone(PARIS)
    return f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]} {d.year}"


def render(digest: Digest, settings: Settings, now: datetime) -> tuple[str, str, str]:
    base = settings.public_url.rstrip("/")
    n = digest.new_count
    subject = (
        f"Veille du {date_label(now)} : {n} nouvel avis"
        if n == 1
        else f"Veille du {date_label(now)} : {n} nouveaux avis"
        if n
        else f"Veille du {date_label(now)} : pas de nouvel avis"
    )
    if digest.followups:
        subject += f", {len(digest.followups)} suivi{'s' if len(digest.followups) > 1 else ''}"
    intro = (
        "Voici les nouveaux avis de vos recherches depuis le dernier envoi."
        if n
        else "Aucun nouvel avis depuis le dernier envoi pour vos recherches."
    )
    ctx = {
        "digest": digest,
        "subject": subject,
        "preheader": intro,
        "intro": intro,
        "first_name": digest.user.name.split()[0] if digest.user.name else "",
        "date_label": date_label(now),
        "app_url": base + "/",
        "picks_url": base + "/selection",
        "settings_url": base + "/parametres",
        "link": lambda item: f"{base}/procedures/{item.procedure_id}",
        "search_link": lambda section: f"{base}/recherches/{section.search_id}",
        "money": money,
        "when": when,
        "score_bg": score_bg,
    }
    html = _env.get_template("digest.html").render(**ctx)
    text = _env.get_template("digest.txt").render(**ctx)
    return subject, html, text


def build_message(settings: Settings, to: User, subject: str, html: str, text: str) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((settings.mail_from_name, settings.mail_from))
    msg["To"] = formataddr((to.name, to.email))
    msg["Message-ID"] = make_msgid(domain=settings.mail_from.split("@")[-1] or None)
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    return msg


class SmtpSender:
    def __init__(self, settings: Settings):
        if not settings.smtp_host or not settings.mail_from:
            raise RuntimeError("SMTP not configured (VEILLE_SMTP_HOST / VEILLE_MAIL_FROM)")
        self.s = settings

    def send(self, msg: EmailMessage) -> None:
        s = self.s
        context = ssl.create_default_context()
        if s.smtp_security == "ssl":
            server: smtplib.SMTP = smtplib.SMTP_SSL(
                s.smtp_host, s.smtp_port, context=context, timeout=30
            )
        else:
            server = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30)
        with server:
            if s.smtp_security == "starttls":
                server.starttls(context=context)
            if s.smtp_user:
                server.login(s.smtp_user, s.smtp_password)
            server.send_message(msg)


def due_users(session: Session, now: datetime) -> list[User]:
    """Users whose digest is due at this Paris hour and day and not yet sent today."""
    local = now.astimezone(PARIS)
    users = session.scalars(
        select(User).where(
            User.is_active.is_(True),
            User.digest_enabled.is_(True),
            User.digest_hour <= local.hour,
        )
    ).all()
    out = []
    for u in users:
        if local.isoweekday() not in (u.digest_days or []):
            continue
        already = session.scalar(
            select(DigestSent.id).where(
                DigestSent.user_id == u.id,
                DigestSent.digest_date == local.date(),
                DigestSent.status == "sent",
            )
        )
        if already is None:
            out.append(u)
    return out


def send_digests(
    engine: Engine,
    *,
    now: datetime | None = None,
    sender: Any = None,
    only_user_id: int | None = None,
    settings: Settings | None = None,
    since: datetime | None = None,
) -> dict[str, Any]:
    """Send the digests due now; `only_user_id` sends one user's digest regardless of
    schedule (manual test from the CLI). A failed send is retried at the next hourly run."""
    s = settings or get_settings()
    now = now or datetime.now(UTC)
    sender = sender or SmtpSender(s)
    stats: dict[str, Any] = {"sent": 0, "failed": 0, "users": []}
    with Session(engine) as session:
        if only_user_id is not None:
            users = [session.get(User, only_user_id)]
        else:
            users = due_users(session, now)
        for user in users:
            if user is None:
                continue
            digest = build_digest(session, user, now, s.digest_min_score, s.digest_max_items, since)
            subject, html, text = render(digest, s, now)
            record = DigestSent(
                user_id=user.id,
                digest_date=now.astimezone(PARIS).date(),
                sent_at=now,
                period_start=digest.period_start,
                items=digest.summary_items(),
                status="sent",
            )
            try:
                sender.send(build_message(s, user, subject, html, text))
            except Exception as exc:
                record.status, record.error = "failed", f"{type(exc).__name__}: {exc}"[:2000]
                stats["failed"] += 1
                log.error("digest.failed", user_id=user.id, error=record.error)
            else:
                stats["sent"] += 1
                stats["users"].append(user.email)
                log.info(
                    "digest.sent",
                    user_id=user.id,
                    new=digest.new_count,
                    followups=len(digest.followups),
                    deadlines=len(digest.deadlines),
                )
            session.add(record)
            session.commit()
    return stats


__all__ = ["DigestItem", "SearchSection", "render", "send_digests", "due_users"]
