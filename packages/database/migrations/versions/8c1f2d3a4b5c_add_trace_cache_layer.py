"""add trace cache layer

Revision ID: 8c1f2d3a4b5c
Revises: 9199ce17eb46
Create Date: 2026-12-25 09:10:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8c1f2d3a4b5c"
down_revision: str | None = "9199ce17eb46"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("request_traces", sa.Column("cache_layer", sa.String(length=16), nullable=True))


def downgrade() -> None:
    op.drop_column("request_traces", "cache_layer")
