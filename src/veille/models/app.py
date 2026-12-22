"""Application-side tables: users and sessions (phase 2)."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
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
