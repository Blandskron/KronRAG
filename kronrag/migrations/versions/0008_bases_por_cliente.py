"""Identificadores y propiedad de las bases por cliente."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("knowledge_base", sa.Column("external_id", sa.String(500), nullable=True))
    op.add_column("knowledge_base", sa.Column("manager_key_id", sa.Uuid(), nullable=True))
    op.create_unique_constraint(
        op.f("uq_knowledge_base_organization_id_external_id"),
        "knowledge_base",
        ["organization_id", "external_id"],
    )
    op.create_foreign_key(
        op.f("fk_knowledge_base_manager_key_id"),
        "knowledge_base",
        "api_key",
        ["manager_key_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(op.f("ix_knowledge_base_manager_key_id"), "knowledge_base", ["manager_key_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_knowledge_base_manager_key_id"), table_name="knowledge_base")
    op.drop_constraint(
        op.f("fk_knowledge_base_manager_key_id"), "knowledge_base", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("uq_knowledge_base_organization_id_external_id"), "knowledge_base", type_="unique"
    )
    op.drop_column("knowledge_base", "manager_key_id")
    op.drop_column("knowledge_base", "external_id")
