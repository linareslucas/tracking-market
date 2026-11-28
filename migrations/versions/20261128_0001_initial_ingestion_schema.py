"""initial ingestion schema

Revision ID: 0001
Revises:
Create Date: 2026-11-28 22:51:25.524934
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Extensions (pgvector image ships `vector`; pg_trgm and unaccent are contrib).
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
    # unaccent() is STABLE, so it cannot be used in generated columns or indexes; this wrapper
    # pins the dictionary and is safe to declare IMMUTABLE.
    op.execute(
        "CREATE OR REPLACE FUNCTION immutable_unaccent(text) RETURNS text "
        "LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT "
        "AS $$ SELECT public.unaccent('public.unaccent'::regdictionary, $1) $$"
    )
    op.create_table(
        "connector_runs",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("connector", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("items_fetched", sa.Integer(), nullable=False),
        sa.Column("items_new", sa.Integer(), nullable=False),
        sa.Column("items_failed", sa.Integer(), nullable=False),
        sa.Column("error_log", sa.Text(), nullable=True),
        sa.Column("stats", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_connector_runs")),
    )
    op.create_index(
        "ix_connector_runs_connector_started",
        "connector_runs",
        ["connector", "started_at"],
        unique=False,
    )
    op.create_table(
        "connector_state",
        sa.Column("connector", sa.Text(), nullable=False),
        sa.Column("cursor", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("connector", name=op.f("pk_connector_state")),
    )
    op.create_table(
        "jobs",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "run_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("locked_by", sa.Text(), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_jobs")),
    )
    op.create_index("ix_jobs_pending", "jobs", ["status", "run_at"], unique=False)
    op.create_table(
        "raw_documents",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("content_type", sa.Text(), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("parse_status", sa.Text(), nullable=False),
        sa.Column("parse_error", sa.Text(), nullable=True),
        sa.Column("parser_version", sa.Text(), nullable=True),
        sa.Column("meta", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_raw_documents")),
        sa.UniqueConstraint(
            "source", "source_id", "content_hash", name="uq_raw_documents_identity"
        ),
    )
    op.create_index(
        "ix_raw_documents_parse_status", "raw_documents", ["source", "parse_status"], unique=False
    )
    op.create_table(
        "notices",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("raw_document_id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("source_notice_id", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("notice_type", sa.Text(), nullable=False),
        sa.Column("notice_subtype", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("language", sa.CHAR(length=2), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("buyer_name_raw", sa.Text(), nullable=True),
        sa.Column("buyer_siret_raw", sa.Text(), nullable=True),
        sa.Column("procedure_identifier", sa.Text(), nullable=True),
        sa.Column(
            "related_notice_ids", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("estimated_value", sa.Numeric(precision=18, scale=2), nullable=True),
        sa.Column("currency", sa.CHAR(length=3), nullable=True),
        sa.Column("procedure_type", sa.Text(), nullable=True),
        sa.Column(
            "contract_nature", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("cpv_main", sa.Text(), nullable=True),
        sa.Column(
            "cpv_additional", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("cpv_inferred", sa.Boolean(), nullable=False),
        sa.Column("cpv_confidence", sa.REAL(), nullable=True),
        sa.Column("nuts_codes", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False),
        sa.Column("postcodes", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False),
        sa.Column("departments", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False),
        sa.Column(
            "lots_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("in_scope", sa.Boolean(), nullable=False),
        sa.Column("excluded_reason", sa.Text(), nullable=True),
        sa.Column("payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "search_tsv",
            postgresql.TSVECTOR(),
            sa.Computed(
                "setweight(to_tsvector('french', immutable_unaccent(coalesce(title, ''))), 'A') || setweight(to_tsvector('french', immutable_unaccent(coalesce(description, ''))), 'B')",
                persisted=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["raw_document_id"],
            ["raw_documents.id"],
            name=op.f("fk_notices_raw_document_id_raw_documents"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notices")),
        sa.UniqueConstraint("source", "source_notice_id", "version", name="uq_notices_identity"),
    )
    op.create_index("ix_notices_cpv_main", "notices", ["cpv_main"], unique=False)
    op.create_index(
        "ix_notices_procedure_identifier", "notices", ["procedure_identifier"], unique=False
    )
    op.create_index("ix_notices_published_at", "notices", ["published_at"], unique=False)
    op.create_index(
        "ix_notices_search_tsv", "notices", ["search_tsv"], unique=False, postgresql_using="gin"
    )


def downgrade() -> None:
    op.drop_index("ix_notices_search_tsv", table_name="notices", postgresql_using="gin")
    op.drop_index("ix_notices_published_at", table_name="notices")
    op.drop_index("ix_notices_procedure_identifier", table_name="notices")
    op.drop_index("ix_notices_cpv_main", table_name="notices")
    op.drop_table("notices")
    op.drop_index("ix_raw_documents_parse_status", table_name="raw_documents")
    op.drop_table("raw_documents")
    op.drop_index("ix_jobs_pending", table_name="jobs")
    op.drop_table("jobs")
    op.drop_table("connector_state")
    op.drop_index("ix_connector_runs_connector_started", table_name="connector_runs")
    op.drop_table("connector_runs")
    op.execute("DROP FUNCTION IF EXISTS immutable_unaccent(text)")
