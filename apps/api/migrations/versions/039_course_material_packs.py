"""Add shareable course material packs and claims.

Revision ID: 039
Revises: 038
"""
from typing import Sequence, Union

from alembic import op

from app.db_rls_baseline import baseline_statements

revision: str = "039"
down_revision: Union[str, None] = "038"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_PACK_TABLES = {
    "materials",
    "course_material_packs",
    "course_material_pack_items",
    "course_material_pack_claims",
}


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS course_material_packs (
            id UUID PRIMARY KEY,
            course_id UUID NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
            created_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
            title VARCHAR(120) NOT NULL,
            description TEXT,
            is_published BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_course_material_packs_course_published "
        "ON course_material_packs (course_id, is_published)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_course_material_packs_created_at "
        "ON course_material_packs (created_at)"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS course_material_pack_items (
            pack_id UUID NOT NULL
                REFERENCES course_material_packs(id) ON DELETE CASCADE,
            material_id UUID NOT NULL
                REFERENCES materials(id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            PRIMARY KEY (pack_id, material_id),
            CONSTRAINT uq_course_material_pack_item_position
                UNIQUE (pack_id, position)
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_course_material_pack_items_material_id "
        "ON course_material_pack_items (material_id)"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS course_material_pack_claims (
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            pack_id UUID NOT NULL
                REFERENCES course_material_packs(id) ON DELETE CASCADE,
            claimed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (user_id, pack_id)
        )
        """
    )

    for statement in baseline_statements(_PACK_TABLES):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS course_material_pack_claims")
    op.execute("DROP TABLE IF EXISTS course_material_pack_items")
    op.execute("DROP TABLE IF EXISTS course_material_packs")
    op.execute("DROP POLICY IF EXISTS materials_rls_select ON materials")
    op.execute(
        """
        CREATE POLICY materials_rls_select ON materials FOR SELECT
        USING (
            materials.uploader_id =
                current_setting('app.current_user_id', true)::uuid
            OR current_setting('app.current_user_id', true) IS NULL
        )
        """
    )
