"""buyer-only trigram index on organizations

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_organizations_buyer_name_trgm",
        "organizations",
        ["normalized_name"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"normalized_name": "gin_trgm_ops"},
        postgresql_where=sa.text("kind IN ('buyer', 'both')"),
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index("ix_organizations_buyer_name_trgm", table_name="organizations")
