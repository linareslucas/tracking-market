"""Application-side tables: users and sessions (phase 2)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from veille.models.base import Base, TimestampMixin


class User(TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (Index("uq_users_email_lower", text("lower(email)"), unique=True),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Digest preferences (spec §7): ISO weekdays (1 = Monday), hour in Europe/Paris.
    digest_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    digest_days: Mapped[list[int]] = mapped_column(
        ARRAY(SmallInteger), nullable=False, server_default="{1,2,3,4,5}"
    )
    digest_hour: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="7")
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set by an invitation: the temporary password only gives access to the "choose your
    # password" step, and stops working after `temp_password_expires_at`.
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    temp_password_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserSession(Base):
    """Server-side session. Only the SHA-256 of the cookie token is stored."""

    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    token_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False, unique=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    user_agent: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(Text)


class SavedSearch(TimestampMixin, Base):
    """A user's saved search (spec §6). `filters` and `keywords` are validated JSON documents
    (see veille.pipeline.matching.SearchFilters / SearchKeywords)."""

    __tablename__ = "saved_searches"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    owner_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    nl_description: Mapped[str | None] = mapped_column(Text)
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    keywords: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    # Bumped on every change of criteria: part of the LLM cache key.
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    last_matched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Synonym(Base):
    """Editable synonym list used to expand keywords (spec §6)."""

    __tablename__ = "synonyms"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    term: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    variants: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")


class SearchMatch(Base):
    """A procedure selected by a saved search, with its (cached) LLM qualification."""

    __tablename__ = "search_matches"
    __table_args__ = (
        UniqueConstraint("search_id", "procedure_id", name="uq_search_matches_pair"),
        Index("ix_search_matches_search_first", "search_id", "first_matched_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    search_id: Mapped[int] = mapped_column(
        ForeignKey("saved_searches.id", ondelete="CASCADE"), nullable=False
    )
    procedure_id: Mapped[int] = mapped_column(
        ForeignKey("procedures.id", ondelete="CASCADE"), nullable=False, index=True
    )
    first_matched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_matched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    still_matches: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    procedure_version: Mapped[int] = mapped_column(Integer, nullable=False)
    search_version: Mapped[int] = mapped_column(Integer, nullable=False)
    prefilter: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    # LLM qualification (spec §6.2), valid for (qualified_procedure_version, search_version).
    score: Mapped[int | None] = mapped_column(SmallInteger)
    summary: Mapped[str | None] = mapped_column(Text)
    why: Mapped[str | None] = mapped_column(Text)
    red_flags: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    qualification_model: Mapped[str | None] = mapped_column(Text)
    qualified_procedure_version: Mapped[int | None] = mapped_column(Integer)
    qualified_search_version: Mapped[int | None] = mapped_column(Integer)
    qualified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    qualification_error: Mapped[str | None] = mapped_column(Text)


class MatchFeedback(Base):
    """'Pertinent / non pertinent' button (spec §6.3), reused as few-shot examples."""

    __tablename__ = "match_feedback"
    __table_args__ = (
        UniqueConstraint("user_id", "search_id", "procedure_id", name="uq_match_feedback_key"),
        Index("ix_match_feedback_search", "search_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    search_id: Mapped[int] = mapped_column(
        ForeignKey("saved_searches.id", ondelete="CASCADE"), nullable=False
    )
    procedure_id: Mapped[int] = mapped_column(
        ForeignKey("procedures.id", ondelete="CASCADE"), nullable=False
    )
    relevant: Mapped[bool] = mapped_column(Boolean, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class LlmUsage(Base):
    """Token usage and cost per day / model / purpose (spec §6: track and cap daily cost)."""

    __tablename__ = "llm_usage"
    __table_args__ = (UniqueConstraint("day", "model", "purpose", name="uq_llm_usage_key"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, default=0)


PROCEDURE_STATUSES = ("new", "to_study", "go", "no_go", "answered", "won", "lost")


class ProcedureState(TimestampMixin, Base):
    """Team pipeline status of a procedure (spec §4: nouveau / à étudier / go / no-go / répondu /
    gagné / perdu) and its assignee. Shared by the whole team."""

    __tablename__ = "procedure_state"

    procedure_id: Mapped[int] = mapped_column(
        ForeignKey("procedures.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, default="new")
    assigned_to: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class Favorite(Base):
    __tablename__ = "favorites"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    procedure_id: Mapped[int] = mapped_column(
        ForeignKey("procedures.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ProcedureRead(Base):
    """Read / unread per user (spec §7: marquage lu / non lu)."""

    __tablename__ = "procedure_reads"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    procedure_id: Mapped[int] = mapped_column(
        ForeignKey("procedures.id", ondelete="CASCADE"), primary_key=True
    )
    read_version: Mapped[int] = mapped_column(Integer, nullable=False)
    read_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Comment(Base):
    __tablename__ = "comments"
    __table_args__ = (Index("ix_comments_procedure", "procedure_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    procedure_id: Mapped[int] = mapped_column(
        ForeignKey("procedures.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DigestSent(Base):
    __tablename__ = "digests_sent"
    __table_args__ = (Index("ix_digests_sent_user", "user_id", "sent_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    digest_date: Mapped[date] = mapped_column(Date, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)  # sent | failed
    items: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    error: Mapped[str | None] = mapped_column(Text)


class AgencyDocument(Base):
    """A page of the agency's own site (project, expertise, team…): what the AI knows of it."""

    __tablename__ = "agency_documents"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    url: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)  # project | page
    title: Mapped[str] = mapped_column(Text, nullable=False)
    client: Mapped[str | None] = mapped_column(Text)
    year: Mapped[str | None] = mapped_column(Text)
    facts: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class AgencyFit(Base):
    """AI triage of one open procedure against the agency's profile (cached per version)."""

    __tablename__ = "agency_fit"

    procedure_id: Mapped[int] = mapped_column(
        ForeignKey("procedures.id", ondelete="CASCADE"), primary_key=True
    )
    fit: Mapped[int] = mapped_column(SmallInteger, nullable=False, index=True)
    reason: Mapped[str | None] = mapped_column(Text)
    procedure_version: Mapped[int] = mapped_column(Integer, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)  # model/prompt version
    scored_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class DailyPick(Base):
    """Sélection du jour: the procedures the agency is best placed to win, chosen once a day."""

    __tablename__ = "daily_picks"
    __table_args__ = (
        UniqueConstraint("day", "rank", name="uq_daily_picks_rank"),
        UniqueConstraint("day", "procedure_id", name="uq_daily_picks_procedure"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    rank: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    procedure_id: Mapped[int] = mapped_column(
        ForeignKey("procedures.id", ondelete="CASCADE"), nullable=False, index=True
    )
    score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    why: Mapped[str] = mapped_column(Text, nullable=False)
    strengths: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    watch: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    # Past work the AI relies on: [{"label": …, "url": … or null}], resolved from known ids.
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
