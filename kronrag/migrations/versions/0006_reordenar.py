"""Modelo para reordenar"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def _kinds(*names: str) -> None:
    op.drop_constraint(op.f("ck_connection_kind"), "connection", type_="check")
    listed = ", ".join(f"'{name}'" for name in names)
    op.create_check_constraint(op.f("ck_connection_kind"), "connection", f"kind IN ({listed})")


def upgrade() -> None:
    _kinds("embedding", "chat", "rerank")
    op.add_column("knowledge_base", sa.Column("rerank_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_knowledge_base_rerank_id"),
        "knowledge_base",
        "connection",
        ["rerank_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    # Como quedaría al publicarla hoy: si no, guardar sin cambios crearía otra versión.
    op.execute("""UPDATE knowledge_base SET retrieval = '{"rerank": 0}'::jsonb || retrieval""")
    op.execute("""UPDATE retrieval_version SET config = '{"rerank": 0}'::jsonb || config""")


def downgrade() -> None:
    op.execute("UPDATE retrieval_version SET config = config - 'rerank'")
    op.execute("UPDATE knowledge_base SET retrieval = retrieval - 'rerank'")
    op.drop_constraint(op.f("fk_knowledge_base_rerank_id"), "knowledge_base", type_="foreignkey")
    op.drop_column("knowledge_base", "rerank_id")
    op.execute("DELETE FROM connection WHERE kind = 'rerank'")
    _kinds("embedding", "chat")
