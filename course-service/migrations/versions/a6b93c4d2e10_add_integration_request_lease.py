"""add a lease for processing integration requests

Revision ID: a6b93c4d2e10
Revises: b2f4a6d8c0e1
Create Date: 2026-12-13 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a6b93c4d2e10"
down_revision: str | Sequence[str] | None = "b2f4a6d8c0e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "integration_requests",
        sa.Column("processing_lease_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_integration_requests_status_processing_lease_until",
        "integration_requests",
        ["status", "processing_lease_until"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_integration_requests_status_processing_lease_until",
        table_name="integration_requests",
    )
    op.drop_column("integration_requests", "processing_lease_until")
