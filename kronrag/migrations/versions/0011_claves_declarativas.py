"""Identificador externo único para las claves declarativas."""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("api_key", sa.Column("external_id", sa.String(500), nullable=True))
    op.create_unique_constraint(
        op.f("uq_api_key_organization_id_external_id"),
        "api_key",
        ["organization_id", "external_id"],
    )


def downgrade() -> None:
    op.drop_constraint(op.f("uq_api_key_organization_id_external_id"), "api_key", type_="unique")
    op.drop_column("api_key", "external_id")
