"""Mantenimiento del índice léxico derivado en la misma transacción que los fragmentos."""

import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session


def refresh(
    session: Session, organization_id: uuid.UUID, index_id: uuid.UUID, document_id: uuid.UUID
) -> None:
    """Se llama una vez tras publicar todos los fragmentos de un documento/índice."""
    session.execute(
        text("SELECT kronrag_lexical_refresh(:organization_id, :index_id, :document_id)"),
        {"organization_id": organization_id, "index_id": index_id, "document_id": document_id},
    )
