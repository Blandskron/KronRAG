"""Cuotas opcionales y atribución de documentos a claves."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("api_key", "knowledge_base"):
        op.add_column(
            table,
            sa.Column(
                "quota", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
            ),
        )
        op.alter_column(table, "quota", server_default=None)
    op.create_table(
        "quota_window",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("api_key_id", sa.Uuid(), nullable=True),
        sa.Column("knowledge_base_id", sa.Uuid(), nullable=True),
        sa.Column("operation", sa.String(16), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quota_window")),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organization.id"],
            name=op.f("fk_quota_window_organization_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["api_key_id"],
            ["api_key.id"],
            name=op.f("fk_quota_window_api_key_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["knowledge_base_id"],
            ["knowledge_base.id"],
            name=op.f("fk_quota_window_knowledge_base_id"),
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "(api_key_id IS NULL) <> (knowledge_base_id IS NULL)",
            name=op.f("ck_quota_window_resource"),
        ),
        sa.CheckConstraint(
            "operation IN ('queries', 'uploads')", name=op.f("ck_quota_window_operation")
        ),
        sa.UniqueConstraint(
            "organization_id",
            "api_key_id",
            "knowledge_base_id",
            "operation",
            name=op.f("uq_quota_window_organization_id_api_key_id_knowledge_base_id_operation"),
            postgresql_nulls_not_distinct=True,
        ),
    )
    for name in ("organization_id", "api_key_id", "knowledge_base_id"):
        op.create_index(op.f(f"ix_quota_window_{name}"), "quota_window", [name])
    for table in ("document", "document_version"):
        op.add_column(table, sa.Column("created_by_key_id", sa.Uuid(), nullable=True))
        op.create_foreign_key(
            op.f(f"fk_{table}_created_by_key_id"),
            table,
            "api_key",
            ["created_by_key_id"],
            ["id"],
            ondelete="SET NULL",
        )
        op.create_index(op.f(f"ix_{table}_created_by_key_id"), table, ["created_by_key_id"])


def downgrade() -> None:
    op.drop_table("quota_window")
    for table in ("document_version", "document"):
        op.drop_index(op.f(f"ix_{table}_created_by_key_id"), table_name=table)
        op.drop_constraint(op.f(f"fk_{table}_created_by_key_id"), table, type_="foreignkey")
        op.drop_column(table, "created_by_key_id")
    for table in ("knowledge_base", "api_key"):
        op.drop_column(table, "quota")
