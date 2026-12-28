"""Orden de las cargas"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document", sa.Column("source_version", sa.BigInteger(), nullable=True))
    op.create_table(
        "document_removal",
        sa.Column("knowledge_base_id", sa.Uuid(), nullable=False),
        sa.Column("external_hash", sa.String(length=64), nullable=False),
        sa.Column("source_version", sa.BigInteger(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["knowledge_base_id"],
            ["knowledge_base.id"],
            name=op.f("fk_document_removal_knowledge_base_id"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organization.id"],
            name=op.f("fk_document_removal_organization_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_removal")),
        sa.UniqueConstraint(
            "knowledge_base_id",
            "external_hash",
            name=op.f("uq_document_removal_knowledge_base_id_external_hash"),
        ),
    )
    op.create_index(
        op.f("ix_document_removal_organization_id"),
        "document_removal",
        ["organization_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("document_removal")
    op.drop_column("document", "source_version")
