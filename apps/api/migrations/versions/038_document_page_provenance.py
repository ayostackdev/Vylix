"""Persist page provenance for hierarchical document chunks.

Revision ID: 038
Revises: 037
"""
from typing import Sequence, Union

from alembic import op

revision: str = "038"
down_revision: Union[str, None] = "037"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE material_chunks "
        "ADD COLUMN IF NOT EXISTS page_number INTEGER"
    )
    op.execute(
        "ALTER TABLE material_parents "
        "ADD COLUMN IF NOT EXISTS page_number INTEGER"
    )
    op.execute(
        "ALTER TABLE materials "
        "ADD COLUMN IF NOT EXISTS processing_metadata JSONB"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE materials DROP COLUMN IF EXISTS processing_metadata")
    op.execute("ALTER TABLE material_parents DROP COLUMN IF EXISTS page_number")
    op.execute("ALTER TABLE material_chunks DROP COLUMN IF EXISTS page_number")
