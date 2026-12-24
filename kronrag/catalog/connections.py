"""Conexiones con modelos: alta, prueba y paso a ``Target``."""

import uuid
from typing import Any

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from kronrag.access import audit
from kronrag.access.actor import Actor
from kronrag.core import crypto, net
from kronrag.core.db import transaction
from kronrag.core.errors import Conflict, Invalid, NotFound, ProviderError
from kronrag.core.models import Connection, KnowledgeBase, KnowledgeIndex
from kronrag.providers import Target, local
from kronrag.providers.embeddings import embeddings
from kronrag.providers.openai_compatible import OpenAICompatible

_MAX_DIMENSIONS = 16_000


def get(
    session: Session, actor: Actor, connection_id: uuid.UUID, kind: str | None = None
) -> Connection:
    found = session.scalar(
        select(Connection).where(
            Connection.id == connection_id, Connection.organization_id == actor.organization_id
        )
    )
    if found is None:
        raise NotFound("No existe esa conexión.")
    if kind and found.kind != kind:
        raise Invalid(f"La conexión «{found.name}» no es de tipo «{kind}».")
    return found


def target(connection: Connection, options: dict[str, Any] | None = None) -> Target:
    """``options`` son las del índice, si se consulta uno: mandan sobre las actuales."""
    secret = connection.secret
    return Target(
        base_url=connection.base_url,
        model=connection.model,
        api_key=crypto.decrypt(secret, context=f"connection:{connection.id}") if secret else None,
        **(connection.options if options is None else options),
    )


def create(
    session: Session,
    actor: Actor,
    *,
    name: str,
    kind: str,
    base_url: str,
    model: str,
    boundary: str,
    api_key: str | None,
    options: dict[str, Any],
) -> Connection:
    actor.require_all_bases()
    base_url = base_url.strip().rstrip("/")
    if base_url == local.ADDRESS:
        included = local.MODELS.get(model)
        if included is None or kind != "embedding":
            raise Invalid(f"Para embeddings, viene incluido: {', '.join(local.MODELS)}.")
        # No sale de aquí, lo diga quien lo diga, y sin sus prefijos encuentra peor.
        boundary, api_key = "local", None
        prefixes = {
            "query_prefix": included.query_prefix,
            "document_prefix": included.document_prefix,
        }
        options = {**options, **prefixes, "request_dimensions": None}
    else:
        try:
            net.resolve(httpx.URL(base_url), "provider")
        except httpx.InvalidURL as error:
            raise Invalid("La dirección no es válida.") from error
    taken = select(Connection.id).where(
        Connection.organization_id == actor.organization_id, Connection.name == name
    )
    if session.scalar(taken):
        raise Conflict("Ya existe una conexión con ese nombre.")
    connection = Connection(
        id=uuid.uuid7(),
        organization_id=actor.organization_id,
        name=name,
        kind=kind,
        base_url=base_url,
        model=model,
        boundary=boundary,
        options=options if kind == "embedding" else {},
    )
    if api_key:
        connection.secret = crypto.encrypt(api_key, context=f"connection:{connection.id}")
    session.add(connection)
    session.flush()
    audit.record(session, actor, "connection.create", connection.id, kind=kind, model=model)
    return connection


def replace_key(session: Session, actor: Actor, connection_id: uuid.UUID, api_key: str) -> None:
    actor.require_all_bases()
    connection = get(session, actor, connection_id)
    connection.secret = crypto.encrypt(api_key, context=f"connection:{connection.id}")
    audit.record(session, actor, "connection.replace_key", connection.id)


def remove(session: Session, actor: Actor, connection_id: uuid.UUID) -> None:
    actor.require_all_bases()
    connection = get(session, actor, connection_id)
    used = session.scalar(
        select(KnowledgeBase.id)
        .outerjoin(KnowledgeIndex, KnowledgeIndex.knowledge_base_id == KnowledgeBase.id)
        .where(
            KnowledgeBase.organization_id == actor.organization_id,
            or_(
                KnowledgeBase.embedding_id == connection.id,
                KnowledgeBase.chat_id == connection.id,
                KnowledgeBase.rerank_id == connection.id,
                KnowledgeIndex.embedding_id == connection.id,
            ),
        )
        .limit(1)
    )
    if used:
        raise Conflict("La usa una base de conocimiento.", code="in_use")
    audit.record(session, actor, "connection.delete", connection.id, name=connection.name)
    session.delete(connection)


def test(actor: Actor, connection_id: uuid.UUID) -> dict[str, Any]:
    """Llama de verdad al modelo. En embeddings, fija la dimensión."""
    actor.require_all_bases()
    with transaction() as session:
        connection = get(session, actor, connection_id)
        kind, destination = connection.kind, target(connection)
    model = OpenAICompatible(destination)
    if kind == "chat":
        messages = [{"role": "user", "content": "Responde solo: ok"}]
        reply = "".join(model.stream(messages, max_tokens=256))
        return {"ok": True, "dimensions": None, "reply": reply[:200]}
    if kind == "rerank":
        texts = ["El perro duerme en el sofá.", "El plazo de devolución es de 30 días."]
        first, second = model.rerank("¿Cuánto tiempo tengo para devolver algo?", texts, timeout=30)
        # Si no distingue algo tan fácil, no es un modelo de reordenar o está mal servido.
        if second <= first:
            raise ProviderError("El modelo responde, pero no ordena bien un caso evidente.")
        return {"ok": True, "dimensions": None, "reply": None}
    dimensions = len(embeddings(destination).embed(["prueba"])[0])
    if dimensions > _MAX_DIMENSIONS:
        raise ProviderError(f"pgvector admite hasta {_MAX_DIMENSIONS} dimensiones.")
    with transaction() as session:
        connection = get(session, actor, connection_id)
        if connection.dimensions not in (None, dimensions):
            raise Conflict(
                f"El modelo daba {connection.dimensions} dimensiones y ahora da {dimensions}. "
                "Crea otra conexión y reindexa.",
                code="dimensions_changed",
            )
        connection.dimensions = dimensions
    return {"ok": True, "dimensions": dimensions, "reply": None}
