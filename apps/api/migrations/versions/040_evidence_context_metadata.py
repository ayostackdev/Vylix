"""Persist section and document type metadata for evidence context.

Revision ID: 040
Revises: 039
"""
from typing import Sequence, Union

from alembic import op

revision: str = "040"
down_revision: Union[str, None] = "039"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE material_parents "
        "ADD COLUMN IF NOT EXISTS section_path TEXT NOT NULL DEFAULT 'Document'"
    )
    op.execute(
        "ALTER TABLE material_parents "
        "ADD COLUMN IF NOT EXISTS doc_type TEXT NOT NULL DEFAULT 'document'"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE material_parents DROP COLUMN IF EXISTS doc_type")
    op.execute("ALTER TABLE material_parents DROP COLUMN IF EXISTS section_path")
