"""Deduplicated procedures, their identifiers, sources, lots and the traced notice links."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CHAR,
    REAL,
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from veille.models.base import Base, TimestampMixin


class Organization(TimestampMixin, Base):
    __tablename__ = "organizations"
    __table_args__ = (
        Index(
            "ix_organizations_normalized_name_trgm",
            "normalized_name",
            postgresql_using="gin",
            postgresql_ops={"normalized_name": "gin_trgm_ops"},
        ),
        # Buyer-only trigram index used by fuzzy dedup (suppliers from DECP are ~95 % of rows).
        Index(
            "ix_organizations_buyer_name_trgm",
            "normalized_name",
            postgresql_using="gin",
            postgresql_ops={"normalized_name": "gin_trgm_ops"},
            postgresql_where=text("kind IN ('buyer', 'both')"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    siret: Mapped[str | None] = mapped_column(CHAR(14), unique=True)
    siren: Mapped[str | None] = mapped_column(CHAR(9), index=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False, default="buyer")
    legal_form: Mapped[str | None] = mapped_column(Text)
    naf: Mapped[str | None] = mapped_column(Text)
    postcode: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(Text)
    department: Mapped[str | None] = mapped_column(Text)
    nuts: Mapped[str | None] = mapped_column(Text)
    address: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    sirene_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    sirene_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sirene_status: Mapped[str | None] = mapped_column(Text)


class Procedure(TimestampMixin, Base):
    __tablename__ = "procedures"
    __table_args__ = (
        Index("ix_procedures_deadline_at", "deadline_at"),
        Index("ix_procedures_status", "status"),
        Index("ix_procedures_cpv_all", "cpv_all", postgresql_using="gin"),
        Index("ix_procedures_departments", "departments", postgresql_using="gin"),
        Index(
            "ix_procedures_title_trgm",
            "canonical_title",
            postgresql_using="gin",
            postgresql_ops={"canonical_title": "gin_trgm_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    canonical_title: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    buyer_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id"), index=True)
    buyer_name: Mapped[str | None] = mapped_column(Text)
    buyer_siret: Mapped[str | None] = mapped_column(CHAR(14), index=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="open")
    first_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    estimated_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str | None] = mapped_column(CHAR(3))
    procedure_type: Mapped[str | None] = mapped_column(Text)
    contract_nature: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default="{}"
    )
    cpv_main: Mapped[str | None] = mapped_column(Text)
    cpv_all: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    nuts_codes: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    departments: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    url: Mapped[str | None] = mapped_column(Text)
    buyer_profile_url: Mapped[str | None] = mapped_column(Text)
    notice_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Incremented each time the set of linked notices changes (LLM cache key, spec §6).
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    merged_into_id: Mapped[int | None] = mapped_column(ForeignKey("procedures.id"))


class ProcedureIdentifier(Base):
    __tablename__ = "procedure_identifiers"
    __table_args__ = (UniqueConstraint("scheme", "value", name="uq_procedure_identifiers_key"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    procedure_id: Mapped[int] = mapped_column(
        ForeignKey("procedures.id", ondelete="CASCADE"), nullable=False, index=True
    )
    scheme: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    source_notice_id: Mapped[int | None] = mapped_column(
        ForeignKey("notices.id", ondelete="SET NULL")
    )


class ProcedureSource(Base):
    __tablename__ = "procedure_sources"

    procedure_id: Mapped[int] = mapped_column(
        ForeignKey("procedures.id", ondelete="CASCADE"), primary_key=True
    )
    source: Mapped[str] = mapped_column(Text, primary_key=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    first_published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    notice_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class NoticeProcedureLink(Base):
    """Traced, reversible link between a notice and the procedure it belongs to."""

    __tablename__ = "notice_procedure_links"
    __table_args__ = (
        Index(
            "uq_notice_procedure_links_active",
            "notice_id",
            unique=True,
            postgresql_where=text("reverted_at IS NULL"),
        ),
        Index("ix_notice_procedure_links_procedure", "procedure_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    notice_id: Mapped[int] = mapped_column(
        ForeignKey("notices.id", ondelete="CASCADE"), nullable=False
    )
    procedure_id: Mapped[int] = mapped_column(
        ForeignKey("procedures.id", ondelete="CASCADE"), nullable=False
    )
    method: Mapped[str] = mapped_column(Text, nullable=False)
    score: Mapped[float | None] = mapped_column(REAL)
    reason: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    reverted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reverted_reason: Mapped[str | None] = mapped_column(Text)


class DedupCandidate(Base):
    """Uncertain matches waiting for a human decision ("à vérifier")."""

    __tablename__ = "dedup_candidates"
    __table_args__ = (
        UniqueConstraint("notice_id", "procedure_id", name="uq_dedup_candidates_pair"),
        Index("ix_dedup_candidates_status", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    notice_id: Mapped[int] = mapped_column(
        ForeignKey("notices.id", ondelete="CASCADE"), nullable=False
    )
    procedure_id: Mapped[int] = mapped_column(
        ForeignKey("procedures.id", ondelete="CASCADE"), nullable=False
    )
    score: Mapped[float] = mapped_column(REAL, nullable=False)
    features: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    reviewed_by: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )


class Lot(TimestampMixin, Base):
    __tablename__ = "lots"
    __table_args__ = (UniqueConstraint("procedure_id", "lot_key", name="uq_lots_key"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    procedure_id: Mapped[int] = mapped_column(
        ForeignKey("procedures.id", ondelete="CASCADE"), nullable=False
    )
    lot_key: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    cpv_main: Mapped[str | None] = mapped_column(Text)
    cpv_additional: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default="{}"
    )
    estimated_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    nature: Mapped[str | None] = mapped_column(Text)
    source_notice_id: Mapped[int | None] = mapped_column(
        ForeignKey("notices.id", ondelete="SET NULL")
    )


class ProcedureRelation(Base):
    """Link between two procedures: a relaunch (new call after an unsuccessful/closed one) or a
    renewal (same need called again after an award). Traced and removable."""

    __tablename__ = "procedure_relations"
    __table_args__ = (
        UniqueConstraint(
            "from_procedure_id", "to_procedure_id", "kind", name="uq_procedure_relations_pair"
        ),
        Index("ix_procedure_relations_to", "to_procedure_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    from_procedure_id: Mapped[int] = mapped_column(
        ForeignKey("procedures.id", ondelete="CASCADE"), nullable=False
    )
    to_procedure_id: Mapped[int] = mapped_column(
        ForeignKey("procedures.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)  # 'relaunch' | 'renewal'
    method: Mapped[str] = mapped_column(Text, nullable=False, default="auto")
    score: Mapped[float | None] = mapped_column(REAL)
    features: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
