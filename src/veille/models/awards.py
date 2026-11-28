"""Awarded contracts: DECP staging table and the unified `awards` table."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CHAR,
    REAL,
    BigInteger,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from veille.models.base import Base

END_DATE_SQL = (
    "CASE WHEN {d} IS NOT NULL AND {m} IS NOT NULL AND {m} BETWEEN 0 AND 600 "
    "THEN ({d} + make_interval(months => {m}))::date END"
)


class DecpContract(Base):
    """Current state of a DECP contract line (one row per contract holder)."""

    __tablename__ = "decp_contracts"
    __table_args__ = (
        Index("ix_decp_contracts_buyer_siret", "buyer_siret"),
        Index("ix_decp_contracts_supplier_id", "supplier_id"),
        Index("ix_decp_contracts_cpv", "cpv"),
        Index("ix_decp_contracts_end", "estimated_end_date"),
        Index(
            "ix_decp_contracts_object_trgm",
            "object",
            postgresql_using="gin",
            postgresql_ops={"object": "gin_trgm_ops"},
        ),
    )

    row_key: Mapped[str] = mapped_column(Text, primary_key=True)
    uid: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    market_id: Mapped[str | None] = mapped_column(Text)
    nature: Mapped[str | None] = mapped_column(Text)
    buyer_siret: Mapped[str | None] = mapped_column(Text)
    buyer_name: Mapped[str | None] = mapped_column(Text)
    buyer_department: Mapped[str | None] = mapped_column(Text)
    supplier_id: Mapped[str | None] = mapped_column(Text)
    supplier_id_type: Mapped[str | None] = mapped_column(Text)
    supplier_name: Mapped[str | None] = mapped_column(Text)
    supplier_department: Mapped[str | None] = mapped_column(Text)
    supplier_naf: Mapped[str | None] = mapped_column(Text)
    supplier_category: Mapped[str | None] = mapped_column(Text)
    object: Mapped[str | None] = mapped_column(Text)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    amount_rationalized: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    amount_anomaly: Mapped[str | None] = mapped_column(Text)
    contract_type: Mapped[str | None] = mapped_column(Text)
    cpv: Mapped[str | None] = mapped_column(Text)
    procedure: Mapped[str | None] = mapped_column(Text)
    techniques: Mapped[str | None] = mapped_column(Text)
    duration_months: Mapped[int | None] = mapped_column(Integer)
    offers_received: Mapped[int | None] = mapped_column(Integer)
    notified_at: Mapped[date | None] = mapped_column(Date)
    data_published_at: Mapped[date | None] = mapped_column(Date)
    framework_id: Mapped[str | None] = mapped_column(Text)
    location_code: Mapped[str | None] = mapped_column(Text)
    location_type: Mapped[str | None] = mapped_column(Text)
    modification_id: Mapped[int | None] = mapped_column(Integer)
    source_dataset: Mapped[str | None] = mapped_column(Text)
    estimated_end_date: Mapped[date | None] = mapped_column(
        Date,
        Computed(END_DATE_SQL.format(d="notified_at", m="duration_months"), persisted=True),
    )
    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    matched_procedure_id: Mapped[int | None] = mapped_column(
        ForeignKey("procedures.id", ondelete="SET NULL"), index=True
    )
    match_method: Mapped[str | None] = mapped_column(Text)
    match_score: Mapped[float | None] = mapped_column(REAL)


class Award(Base):
    """One awarded contract holder for a procedure/lot, from a notice or from DECP."""

    __tablename__ = "awards"
    __table_args__ = (
        UniqueConstraint("source", "source_key", name="uq_awards_source_key"),
        Index("ix_awards_supplier", "supplier_id"),
        Index("ix_awards_supplier_siret", "supplier_siret"),
        Index("ix_awards_end", "estimated_end_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)  # 'notice' or 'decp'
    source_key: Mapped[str] = mapped_column(Text, nullable=False)
    procedure_id: Mapped[int | None] = mapped_column(
        ForeignKey("procedures.id", ondelete="SET NULL"), index=True
    )
    lot_key: Mapped[str | None] = mapped_column(Text)
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id"))
    supplier_name: Mapped[str | None] = mapped_column(Text)
    supplier_siret: Mapped[str | None] = mapped_column(CHAR(14))
    buyer_siret: Mapped[str | None] = mapped_column(CHAR(14))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    currency: Mapped[str | None] = mapped_column(CHAR(3))
    award_date: Mapped[date | None] = mapped_column(Date)
    duration_months: Mapped[int | None] = mapped_column(Integer)
    cpv: Mapped[str | None] = mapped_column(Text)
    notice_id: Mapped[int | None] = mapped_column(ForeignKey("notices.id", ondelete="CASCADE"))
    decp_row_key: Mapped[str | None] = mapped_column(
        ForeignKey("decp_contracts.row_key", ondelete="CASCADE")
    )
    estimated_end_date: Mapped[date | None] = mapped_column(
        Date,
        Computed(END_DATE_SQL.format(d="award_date", m="duration_months"), persisted=True),
    )
    extra: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
