"""Evaluación"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "evaluation_set",
        sa.Column("knowledge_base_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["knowledge_base_id"],
            ["knowledge_base.id"],
            name=op.f("fk_evaluation_set_knowledge_base_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organization.id"],
            name=op.f("fk_evaluation_set_organization_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_set")),
        sa.UniqueConstraint(
            "knowledge_base_id", "name", name=op.f("uq_evaluation_set_knowledge_base_id_name")
        ),
    )
    op.create_index(
        op.f("ix_evaluation_set_organization_id"),
        "evaluation_set",
        ["organization_id"],
        unique=False,
    )
    op.create_table(
        "evaluation_set_version",
        sa.Column("set_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("cases", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organization.id"],
            name=op.f("fk_evaluation_set_version_organization_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["set_id"],
            ["evaluation_set.id"],
            name=op.f("fk_evaluation_set_version_set_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_set_version")),
        sa.UniqueConstraint(
            "set_id", "number", name=op.f("uq_evaluation_set_version_set_id_number")
        ),
    )
    op.create_index(
        op.f("ix_evaluation_set_version_organization_id"),
        "evaluation_set_version",
        ["organization_id"],
        unique=False,
    )
    op.create_table(
        "evaluation_run",
        sa.Column("knowledge_base_id", sa.Uuid(), nullable=False),
        sa.Column("set_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("k", sa.Integer(), nullable=False),
        sa.Column("retrieval", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("index", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("done", sa.Integer(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("metrics", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("usage", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("unknown", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("results", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name=op.f("ck_evaluation_run_status"),
        ),
        sa.ForeignKeyConstraint(
            ["knowledge_base_id"],
            ["knowledge_base.id"],
            name=op.f("fk_evaluation_run_knowledge_base_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organization.id"],
            name=op.f("fk_evaluation_run_organization_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["set_id"],
            ["evaluation_set.id"],
            name=op.f("fk_evaluation_run_set_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["evaluation_set_version.id"],
            name=op.f("fk_evaluation_run_version_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_run")),
    )
    op.create_index(
        op.f("ix_evaluation_run_knowledge_base_id"),
        "evaluation_run",
        ["knowledge_base_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_evaluation_run_organization_id"),
        "evaluation_run",
        ["organization_id"],
        unique=False,
    )
    op.create_index(op.f("ix_evaluation_run_set_id"), "evaluation_run", ["set_id"], unique=False)
    op.create_index(
        op.f("ix_evaluation_run_version_id"), "evaluation_run", ["version_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_evaluation_run_version_id"), table_name="evaluation_run")
    op.drop_index(op.f("ix_evaluation_run_set_id"), table_name="evaluation_run")
    op.drop_index(op.f("ix_evaluation_run_organization_id"), table_name="evaluation_run")
    op.drop_index(op.f("ix_evaluation_run_knowledge_base_id"), table_name="evaluation_run")
    op.drop_table("evaluation_run")
    op.drop_index(
        op.f("ix_evaluation_set_version_organization_id"), table_name="evaluation_set_version"
    )
    op.drop_table("evaluation_set_version")
    op.drop_index(op.f("ix_evaluation_set_organization_id"), table_name="evaluation_set")
    op.drop_table("evaluation_set")
