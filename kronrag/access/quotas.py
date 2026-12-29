"""Cuotas opcionales. Contabilidad en PostgreSQL, compartida por procesos de API."""

import math
import uuid
from datetime import timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kronrag.access import audit
from kronrag.access.actor import Actor
from kronrag.core.errors import NotFound, QuotaExceeded, Unauthorized
from kronrag.core.models import ApiKey, Document, DocumentVersion, KnowledgeBase, QuotaWindow, now

Scope = Literal["key", "base"]
Operation = Literal["queries", "uploads"]
Resource = ApiKey | KnowledgeBase


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    queries_per_minute: int | None = Field(default=None, ge=1, le=1_000_000)
    uploads_per_minute: int | None = Field(default=None, ge=1, le=1_000_000)
    max_documents: int | None = Field(default=None, ge=1, le=1_000_000_000)
    max_original_bytes: int | None = Field(default=None, ge=1, le=2**63 - 1)


def _lock(
    session: Session, scope: Scope, identifier: uuid.UUID, purpose: str, *, shared: bool = False
) -> None:
    name = f"kronrag/quota/{purpose}/{scope}/{identifier}"
    lock_id = func.hashtextextended(name, 0)
    lock = func.pg_advisory_xact_lock_shared if shared else func.pg_advisory_xact_lock
    session.execute(select(lock(lock_id)))


def _scope(row: Resource) -> Scope:
    return "key" if isinstance(row, ApiKey) else "base"


def _label(row: Resource) -> str:
    return "clave" if isinstance(row, ApiKey) else "base"


def _resources(session: Session, actor: Actor, ids: list[uuid.UUID]) -> list[Resource]:
    wanted = set(ids)
    for identifier in wanted:
        actor.require_base(identifier)
    bases = list(
        session.scalars(
            select(KnowledgeBase).where(
                KnowledgeBase.organization_id == actor.organization_id,
                KnowledgeBase.id.in_(wanted),
            )
        )
    )
    if len(bases) != len(wanted):
        raise NotFound("No existe esa base de conocimiento.")
    rows: list[Resource] = list(bases)
    if actor.api_key_id is not None:
        key = session.scalar(
            select(ApiKey).where(
                ApiKey.organization_id == actor.organization_id, ApiKey.id == actor.api_key_id
            )
        )
        if key is None or key.revoked_at or (key.expires_at and key.expires_at <= now()):
            raise Unauthorized("La clave de API no es válida.", code="invalid_api_key")
        rows.append(key)
    return sorted(rows, key=lambda row: (_scope(row), row.id))


def configure(session: Session, actor: Actor, row: Resource, limits: Limits) -> Limits:
    # Espera a las admisiones en curso, también si antes no había cuota.
    _lock(session, _scope(row), row.id, "config")
    session.refresh(row)
    row.quota = limits.model_dump(exclude_none=True)
    audit.record(
        session,
        actor,
        f"{'api_key' if isinstance(row, ApiKey) else 'knowledge_base'}.quota",
        row.id,
        fields=sorted(row.quota),
    )
    return limits


def _configured(session: Session, actor: Actor, ids: list[uuid.UUID]) -> list[Resource]:
    rows = _resources(session, actor, ids)
    # Los lectores de límites comparten cerrojos; una instalación sin cuotas no
    # serializa sus cargas. El administrador cambia la política fuera de admisiones.
    for row in rows:
        _lock(session, _scope(row), row.id, "config", shared=True)
        session.refresh(row)
    return rows


def admit_rate(
    session: Session, actor: Actor, base_ids: list[uuid.UUID], operation: Operation
) -> None:
    """Una petición cuenta una vez por clave y por cada base distinta, o nada si se rechaza."""
    field = f"{operation}_per_minute"
    rows = [row for row in _configured(session, actor, base_ids) if row.quota.get(field)]
    for row in rows:
        _lock(session, _scope(row), row.id, "rate")
    instant = now()
    for row in rows:
        limit = row.quota.get(field)
        if not limit:
            continue
        key_id = row.id if isinstance(row, ApiKey) else None
        base_id = row.id if isinstance(row, KnowledgeBase) else None
        window = session.scalar(
            select(QuotaWindow)
            .where(
                QuotaWindow.organization_id == row.organization_id,
                QuotaWindow.api_key_id == key_id,
                QuotaWindow.knowledge_base_id == base_id,
                QuotaWindow.operation == operation,
            )
            .with_for_update()
        )
        if window is None:
            session.add(
                QuotaWindow(
                    organization_id=row.organization_id,
                    api_key_id=key_id,
                    knowledge_base_id=base_id,
                    operation=operation,
                    count=1,
                    expires_at=instant + timedelta(minutes=1),
                )
            )
        elif window.expires_at <= instant:
            window.count, window.expires_at = 1, instant + timedelta(minutes=1)
        elif window.count >= limit:
            raise QuotaExceeded(
                f"Ritmo de {_label(row)} agotado.",
                max(1, math.ceil((window.expires_at - instant).total_seconds())),
                code="rate_limited",
            )
        else:
            window.count += 1


def storage_guards(session: Session, actor: Actor, base: KnowledgeBase) -> list[Resource]:
    """Cerrojos solo para cuotas configuradas; la contabilidad usa las filas reales."""
    rows = [
        row
        for row in _configured(session, actor, [base.id])
        if row.quota.get("max_documents") or row.quota.get("max_original_bytes")
    ]
    for row in rows:
        _lock(session, _scope(row), row.id, "storage")
    return rows


def check_storage(
    session: Session, rows: list[Resource], *, new_document: bool, original_bytes: int
) -> None:
    for row in rows:
        if isinstance(row, ApiKey):
            docs = Document.created_by_key_id == row.id
            versions = DocumentVersion.created_by_key_id == row.id
        else:
            docs = Document.knowledge_base_id == row.id
            versions = DocumentVersion.document_id.in_(
                select(Document.id).where(Document.organization_id == row.organization_id, docs)
            )
        max_docs = row.quota.get("max_documents")
        if new_document and max_docs:
            count = (
                session.scalar(
                    select(func.count())
                    .select_from(Document)
                    .where(Document.organization_id == row.organization_id, docs)
                )
                or 0
            )
            if count >= max_docs:
                raise QuotaExceeded(
                    f"Cuota de documentos de {_label(row)} agotada.", 60, code="document_quota"
                )
        max_bytes = row.quota.get("max_original_bytes")
        if max_bytes:
            size = (
                session.scalar(
                    select(func.coalesce(func.sum(DocumentVersion.size), 0)).where(
                        DocumentVersion.organization_id == row.organization_id, versions
                    )
                )
                or 0
            )
            if size + original_bytes > max_bytes:
                raise QuotaExceeded(
                    f"Cuota de originales de {_label(row)} agotada.", 60, code="storage_quota"
                )
