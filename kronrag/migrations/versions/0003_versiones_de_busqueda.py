"""Versiones de la búsqueda"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "retrieval_version",
        sa.Column("knowledge_base_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_by", sa.String(length=200), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["knowledge_base_id"],
            ["knowledge_base.id"],
            name=op.f("fk_retrieval_version_knowledge_base_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organization.id"],
            name=op.f("fk_retrieval_version_organization_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_retrieval_version")),
        sa.UniqueConstraint(
            "knowledge_base_id",
            "number",
            name=op.f("uq_retrieval_version_knowledge_base_id_number"),
        ),
    )
    op.create_index(
        op.f("ix_retrieval_version_organization_id"),
        "retrieval_version",
        ["organization_id"],
        unique=False,
    )
    op.add_column("evaluation_run", sa.Column("retrieval_version", sa.Integer(), nullable=True))
    # Lo que cada base tenía es su versión 1. De las consultas anteriores no se sabe.
    op.add_column(
        "knowledge_base",
        sa.Column("retrieval_version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.alter_column("knowledge_base", "retrieval_version", server_default=None)
    op.add_column(
        "query_record",
        sa.Column(
            "configurations",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
    )
    op.alter_column("query_record", "configurations", server_default=None)
    op.execute(
        "INSERT INTO retrieval_version "
        "(id, organization_id, knowledge_base_id, number, config, created_by, created_at) "
        "SELECT gen_random_uuid(), organization_id, id, 1, retrieval, 'migración', now() "
        "FROM knowledge_base"
    )


def downgrade() -> None:
    op.drop_column("query_record", "configurations")
    op.drop_column("knowledge_base", "retrieval_version")
    op.drop_column("evaluation_run", "retrieval_version")
    op.drop_index(op.f("ix_retrieval_version_organization_id"), table_name="retrieval_version")
    op.drop_table("retrieval_version")
