"""Bases de conocimiento e índices."""

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kronrag.access import audit
from kronrag.access.actor import Actor
from kronrag.catalog import connections
from kronrag.chunking import ChunkingConfig
from kronrag.core.errors import Conflict, Invalid, NotFound
from kronrag.core.models import (
    Document,
    DocumentVersion,
    Job,
    KnowledgeBase,
    KnowledgeIndex,
    RetrievalVersion,
)
from kronrag.ingestion import jobs
from kronrag.retrieval.config import RetrievalConfig
from kronrag.retrieval.lexical import LANGUAGES


def get(session: Session, actor: Actor, base_id: uuid.UUID) -> KnowledgeBase:
    actor.require_base(base_id)
    base = session.scalar(
        select(KnowledgeBase).where(
            KnowledgeBase.id == base_id, KnowledgeBase.organization_id == actor.organization_id
        )
    )
    if base is None:
        raise NotFound("No existe esa base de conocimiento.")
    return base


def _check(session: Session, actor: Actor, values: dict[str, Any]) -> dict[str, Any]:
    if "language" in values and values["language"] not in LANGUAGES:
        raise Invalid(f"Idiomas admitidos: {', '.join(LANGUAGES)}.")
    if embedding_id := values.get("embedding_id"):
        connection = connections.get(session, actor, embedding_id, "embedding")
        if connection.dimensions is None:
            raise Conflict("Prueba antes la conexión de embeddings.", code="untested_connection")
    if chat_id := values.get("chat_id"):
        connections.get(session, actor, chat_id, "chat")
    if "chunking" in values:
        values["chunking"] = ChunkingConfig.model_validate(values["chunking"]).model_dump()
    if "retrieval" in values:
        values["retrieval"] = RetrievalConfig.model_validate(values["retrieval"]).model_dump()
    return values


def _name_taken(session: Session, actor: Actor, name: str) -> bool:
    return bool(
        session.scalar(
            select(KnowledgeBase.id).where(
                KnowledgeBase.organization_id == actor.organization_id, KnowledgeBase.name == name
            )
        )
    )


def _new_index(session: Session, base: KnowledgeBase, status: str) -> KnowledgeIndex:
    number = session.scalar(
        select(func.coalesce(func.max(KnowledgeIndex.number), 0)).where(
            KnowledgeIndex.knowledge_base_id == base.id
        )
    )
    index = KnowledgeIndex(
        organization_id=base.organization_id,
        knowledge_base_id=base.id,
        number=(number or 0) + 1,
        status=status,
        language=base.language,
        chunking=base.chunking,
        embedding_id=base.embedding_id,
    )
    if base.embedding_id is not None:
        actor = Actor(base.organization_id, "system", frozenset())
        connection = connections.get(session, actor, base.embedding_id, "embedding")
        index.model, index.dimensions = connection.model, connection.dimensions
        index.options = connection.options
    session.add(index)
    session.flush()
    return index


def create(session: Session, actor: Actor, values: dict[str, Any]) -> KnowledgeBase:
    actor.require_all_bases()
    values = _check(session, actor, {"chunking": {}, "retrieval": {}, **values})
    if _name_taken(session, actor, values["name"]):
        raise Conflict("Ya existe una base con ese nombre.")
    base = KnowledgeBase(organization_id=actor.organization_id, **values)
    session.add(base)
    session.flush()
    _publish(session, actor, base, base.retrieval)
    _new_index(session, base, "active")
    audit.record(session, actor, "knowledge_base.create", base.id, name=base.name)
    return base


def _publish(session: Session, actor: Actor, base: KnowledgeBase, config: dict[str, Any]) -> None:
    last = session.scalar(
        select(func.max(RetrievalVersion.number)).where(
            RetrievalVersion.knowledge_base_id == base.id
        )
    )
    row = RetrievalVersion(
        organization_id=base.organization_id,
        knowledge_base_id=base.id,
        number=(last or 0) + 1,
        config=config,
        created_by=actor.label,
    )
    session.add(row)
    base.retrieval, base.retrieval_version = config, row.number
    session.flush()


def retrieval_versions(
    session: Session, actor: Actor, base_id: uuid.UUID
) -> tuple[KnowledgeBase, list[RetrievalVersion]]:
    base = get(session, actor, base_id)
    rows = session.scalars(
        select(RetrievalVersion)
        .where(RetrievalVersion.knowledge_base_id == base.id)
        .order_by(RetrievalVersion.number.desc())
    )
    return base, list(rows)


def activate_retrieval(
    session: Session, actor: Actor, base_id: uuid.UUID, number: int
) -> KnowledgeBase:
    """Vuelve a una versión publicada. Conserva su número: es la misma configuración."""
    base = get(session, actor, base_id)
    session.refresh(base, with_for_update=True)
    row = session.scalar(
        select(RetrievalVersion).where(
            RetrievalVersion.knowledge_base_id == base.id, RetrievalVersion.number == number
        )
    )
    if row is None:
        raise NotFound("No existe esa versión de la configuración.")
    before = base.retrieval_version
    base.retrieval, base.retrieval_version = row.config, row.number
    audit.record(session, actor, "retrieval.activate", base.id, version=row.number, previous=before)
    return base


def update(
    session: Session, actor: Actor, base_id: uuid.UUID, values: dict[str, Any]
) -> KnowledgeBase:
    """Cambia la configuración. Idioma, embeddings y chunking valen desde la reindexación.

    Cambiar la búsqueda publica otra versión, que vale desde la siguiente consulta.
    """
    base = get(session, actor, base_id)
    # Dos cambios a la vez no pueden publicar el mismo número.
    session.refresh(base, with_for_update=True)
    values = _check(session, actor, values)
    name = values.get("name")
    if name and name != base.name and _name_taken(session, actor, name):
        raise Conflict("Ya existe una base con ese nombre.")
    retrieval = values.get("retrieval")
    for field, value in values.items():
        if field != "retrieval":
            setattr(base, field, value)
    if retrieval is not None and retrieval != base.retrieval:
        _publish(session, actor, base, retrieval)
        audit.record(session, actor, "retrieval.publish", base.id, version=base.retrieval_version)
    audit.record(session, actor, "knowledge_base.update", base.id, fields=sorted(values))
    return base


def active_index(session: Session, base_id: uuid.UUID) -> KnowledgeIndex:
    return session.scalars(
        select(KnowledgeIndex).where(
            KnowledgeIndex.knowledge_base_id == base_id, KnowledgeIndex.status == "active"
        )
    ).one()


def needs_reindex(session: Session, base: KnowledgeBase) -> bool:
    index = active_index(session, base.id)
    return (index.language, index.chunking, index.embedding_id) != (
        base.language,
        base.chunking,
        base.embedding_id,
    )


def reindex(session: Session, actor: Actor, base_id: uuid.UUID) -> tuple[KnowledgeIndex, Job]:
    base = get(session, actor, base_id)
    # Serializa con la ingestión: ver ``pipeline.index_version``.
    session.refresh(base, with_for_update=True)
    building = session.scalar(
        select(KnowledgeIndex.id).where(
            KnowledgeIndex.knowledge_base_id == base.id, KnowledgeIndex.status == "building"
        )
    )
    if building:
        raise Conflict("Ya hay una reindexación en curso.", code="reindexing")
    index = _new_index(session, base, "building")
    job = jobs.enqueue(
        session, base.organization_id, "reindex", {"index_id": str(index.id)}, base.id
    )
    audit.record(session, actor, "knowledge_base.reindex", base.id, index=index.number)
    return index, job


def remove(session: Session, actor: Actor, base_id: uuid.UUID) -> None:
    base = get(session, actor, base_id)
    actor.require_all_bases()
    keys = list(
        session.scalars(
            select(DocumentVersion.storage_key)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(Document.knowledge_base_id == base.id)
        )
    )
    indexes = session.scalars(
        select(KnowledgeIndex.id).where(KnowledgeIndex.knowledge_base_id == base.id)
    )
    payload = {"files": keys, "indexes": [str(index) for index in indexes]}
    jobs.enqueue(session, base.organization_id, "purge", payload)
    audit.record(session, actor, "knowledge_base.delete", base.id, name=base.name)
    session.delete(base)
