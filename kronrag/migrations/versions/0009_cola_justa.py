"""Turnos de la cola y cancelación antes de ejecutar."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "job_dispatch",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("knowledge_base_id", sa.Uuid(), nullable=True),
        sa.Column("last_claimed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_dispatch")),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organization.id"],
            name=op.f("fk_job_dispatch_organization_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["knowledge_base_id"],
            ["knowledge_base.id"],
            name=op.f("fk_job_dispatch_knowledge_base_id"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "organization_id",
            "knowledge_base_id",
            name=op.f("uq_job_dispatch_organization_id_knowledge_base_id"),
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(op.f("ix_job_dispatch_organization_id"), "job_dispatch", ["organization_id"])
    op.create_index(
        op.f("ix_job_dispatch_knowledge_base_id"), "job_dispatch", ["knowledge_base_id"]
    )
    op.drop_constraint(op.f("ck_job_status"), "job", type_="check")
    op.create_check_constraint(
        op.f("ck_job_status"),
        "job",
        "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')",
    )


def downgrade() -> None:
    # El código anterior no conoce cancelled; el trabajo no vuelve a encolarse.
    op.execute("UPDATE job SET status = 'failed' WHERE status = 'cancelled'")
    op.drop_constraint(op.f("ck_job_status"), "job", type_="check")
    op.create_check_constraint(
        op.f("ck_job_status"),
        "job",
        "status IN ('queued', 'running', 'succeeded', 'failed')",
    )
    op.drop_table("job_dispatch")
