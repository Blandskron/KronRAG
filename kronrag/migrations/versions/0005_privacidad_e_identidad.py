"""Privacidad e identidad"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "identity_source",
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("issuer", sa.Text(), nullable=False),
        sa.Column("server_url", sa.Text(), nullable=False),
        sa.Column("client_id", sa.String(length=200), nullable=False),
        sa.Column("secret", sa.LargeBinary(), nullable=False),
        sa.Column("audience", sa.Text(), nullable=False),
        sa.Column("tenant", sa.String(length=200), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organization.id"],
            name=op.f("fk_identity_source_organization_id"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_identity_source")),
        sa.UniqueConstraint(
            "organization_id", "name", name=op.f("uq_identity_source_organization_id_name")
        ),
    )
    op.create_index(
        op.f("ix_identity_source_organization_id"),
        "identity_source",
        ["organization_id"],
        unique=False,
    )
    op.add_column(
        "document_version",
        sa.Column(
            "rules", postgresql.JSONB(astext_type=sa.Text()), server_default="{}", nullable=False
        ),
    )
    op.add_column(
        "document_version",
        sa.Column(
            "sensitive",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.add_column("knowledge_base", sa.Column("identity_id", sa.Uuid(), nullable=True))
    op.add_column(
        "knowledge_base",
        sa.Column(
            "sensitive",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.add_column("knowledge_base", sa.Column("documents_days", sa.Integer(), nullable=True))
    op.add_column("knowledge_base", sa.Column("versions_days", sa.Integer(), nullable=True))
    op.create_foreign_key(
        op.f("fk_knowledge_base_identity_id"),
        "knowledge_base",
        "identity_source",
        ["identity_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.add_column("organization", sa.Column("activity_days", sa.Integer(), nullable=True))
    op.add_column("organization", sa.Column("audit_days", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("organization", "audit_days")
    op.drop_column("organization", "activity_days")
    op.drop_constraint(op.f("fk_knowledge_base_identity_id"), "knowledge_base", type_="foreignkey")
    op.drop_column("knowledge_base", "versions_days")
    op.drop_column("knowledge_base", "documents_days")
    op.drop_column("knowledge_base", "sensitive")
    op.drop_column("knowledge_base", "identity_id")
    op.drop_column("document_version", "sensitive")
    op.drop_column("document_version", "rules")
    op.drop_index(op.f("ix_identity_source_organization_id"), table_name="identity_source")
    op.drop_table("identity_source")
