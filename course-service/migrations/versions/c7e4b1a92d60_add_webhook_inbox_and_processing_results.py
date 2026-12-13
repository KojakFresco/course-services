"""add webhook inbox and storage processing results

Revision ID: c7e4b1a92d60
Revises: a6b93c4d2e10
Create Date: 2026-12-14 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c7e4b1a92d60"
down_revision: str | Sequence[str] | None = "a6b93c4d2e10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "assignments",
        sa.Column("material_storage_url", sa.Text(), nullable=True),
    )
    op.add_column(
        "assignments",
        sa.Column("material_processing_status", sa.String(length=16), nullable=True),
    )
    op.add_column(
        "assignments",
        sa.Column("material_processing_error", sa.Text(), nullable=True),
    )
    op.add_column(
        "submissions",
        sa.Column("artifacts_processing_status", sa.String(length=16), nullable=True),
    )
    op.add_column(
        "submissions",
        sa.Column("artifacts_processing_error", sa.Text(), nullable=True),
    )
    op.create_table(
        "processed_webhooks",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("source", sa.String(length=80), nullable=False),
        sa.Column("event_type", sa.String(length=128), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("event_id"),
    )


def downgrade() -> None:
    op.drop_table("processed_webhooks")
    op.drop_column("submissions", "artifacts_processing_error")
    op.drop_column("submissions", "artifacts_processing_status")
    op.drop_column("assignments", "material_processing_error")
    op.drop_column("assignments", "material_processing_status")
    op.drop_column("assignments", "material_storage_url")
