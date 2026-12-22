"""Ingestion-side tables: raw documents, notices, connector state/runs, job queue."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CHAR,
    REAL,
    BigInteger,
    Boolean,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from veille.models.base import Base, TimestampMixin

NOTICE_TYPES = (
    "pin",
    "contract_notice",
    "corrigendum",
    "award",
    "cancellation",
    "modification",
    "other",
)


class RawDocument(Base):
    """Immutable raw payload as fetched from a source (content stored on disk, gzipped)."""

    __tablename__ = "raw_documents"
    __table_args__ = (
        UniqueConstraint("source", "source_id", "content_hash", name="uq_raw_documents_identity"),
        Index("ix_raw_documents_parse_status", "source", "parse_status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    source_id: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    content_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    content_type: Mapped[str] = mapped_column(Text, nullable=False)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    parse_status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    parse_error: Mapped[str | None] = mapped_column(Text)
    parser_version: Mapped[str | None] = mapped_column(Text)
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class Notice(TimestampMixin, Base):
    """A single published notice, normalized to the pivot model."""

    __tablename__ = "notices"
    __table_args__ = (
        UniqueConstraint("source", "source_notice_id", "version", name="uq_notices_identity"),
        Index("ix_notices_published_at", "published_at"),
        Index("ix_notices_procedure_identifier", "procedure_identifier"),
        Index("ix_notices_search_tsv", "search_tsv", postgresql_using="gin"),
        Index("ix_notices_keyword_tsv", "keyword_tsv", postgresql_using="gin"),
        Index("ix_notices_cpv_main", "cpv_main"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    raw_document_id: Mapped[int] = mapped_column(
        ForeignKey("raw_documents.id", ondelete="RESTRICT"), nullable=False
    )
    source: Mapped[str] = mapped_column(Text, nullable=False)
    source_notice_id: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    notice_type: Mapped[str] = mapped_column(Text, nullable=False)
    notice_subtype: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    language: Mapped[str | None] = mapped_column(CHAR(2))
    title: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    buyer_name_raw: Mapped[str | None] = mapped_column(Text)
    buyer_siret_raw: Mapped[str | None] = mapped_column(Text)
    procedure_identifier: Mapped[str | None] = mapped_column(Text)
    related_notice_ids: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default="{}"
    )
    url: Mapped[str | None] = mapped_column(Text)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    estimated_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str | None] = mapped_column(CHAR(3))
    procedure_type: Mapped[str | None] = mapped_column(Text)
    contract_nature: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default="{}"
    )
    cpv_main: Mapped[str | None] = mapped_column(Text)
    cpv_additional: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default="{}"
    )
    cpv_inferred: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cpv_confidence: Mapped[float | None] = mapped_column(REAL)
    nuts_codes: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    postcodes: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    departments: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    lots_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default="[]"
    )
    in_scope: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    excluded_reason: Mapped[str | None] = mapped_column(Text)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    # Full-text vector; `immutable_unaccent` is created by the initial migration.
    search_tsv: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('french', immutable_unaccent(coalesce(title, ''))), 'A') || "
            "setweight(to_tsvector('french', immutable_unaccent(coalesce(description, ''))), 'B')",
            persisted=True,
        ),
    )
    # Unstemmed vector for saved-search keywords: French stemming maps "communication" to
    # "commun", which also matches "commune" / "communauté". Queried with prefixes instead.
    keyword_tsv: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('simple', immutable_unaccent(lower("
            "coalesce(title, '') || ' ' || coalesce(description, ''))))",
            persisted=True,
        ),
    )


class ConnectorState(Base):
    __tablename__ = "connector_state"

    connector: Mapped[str] = mapped_column(Text, primary_key=True)
    cursor: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ConnectorRun(Base):
    __tablename__ = "connector_runs"
    __table_args__ = (Index("ix_connector_runs_connector_started", "connector", "started_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    connector: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(Text, nullable=False, default="incremental")
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, nullable=False, default="running")
    items_fetched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    items_new: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    items_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_log: Mapped[str | None] = mapped_column(Text)
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class Job(TimestampMixin, Base):
    """Persistent task queue consumed with SELECT ... FOR UPDATE SKIP LOCKED."""

    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_pending", "status", "run_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    last_error: Mapped[str | None] = mapped_column(Text)
    locked_by: Mapped[str | None] = mapped_column(Text)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
