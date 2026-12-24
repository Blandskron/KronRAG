"""Lo que caduca (ADR-23): documentos, versiones sustituidas y registros.

Un trabajo al día por organización. Cada borrado deja constancia de qué y por qué plazo,
nunca de su contenido.
"""

import uuid
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, Select, delete, exists, func, or_, select, text
from sqlalchemy.orm import Session, aliased

from kronrag.access import audit
from kronrag.access.actor import Actor
from kronrag.core.db import transaction
from kronrag.core.models import (
    AuditEvent,
    Document,
    DocumentVersion,
    EvaluationRun,
    Job,
    KnowledgeBase,
    Organization,
    QueryRecord,
    now,
)
from kronrag.ingestion import jobs
from kronrag.ingestion.jobs import Claimed

_BATCH = 100
# Algo menos de un día: la revisión no se va retrasando.
_EVERY = timedelta(hours=23)


def _last_load() -> ColumnElement[datetime]:
    """Cuándo llegó el contenido de un documento por última vez. Cambiar sus datos no cuenta."""
    return (
        select(func.max(DocumentVersion.created_at))
        .where(DocumentVersion.document_id == Document.id)
        .correlate(Document)
        .scalar_subquery()
    )


def expired_documents(base_id: uuid.UUID, before: datetime) -> Select[Document]:
    return select(Document).where(Document.knowledge_base_id == base_id, _last_load() < before)


def expired_versions(base_id: uuid.UUID, before: datetime) -> Select[DocumentVersion]:
    """Las que ya no se consultan y tienen otra más nueva desde antes de esa fecha."""
    newer = aliased(DocumentVersion)
    return (
        select(DocumentVersion)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(
            Document.knowledge_base_id == base_id,
            DocumentVersion.id.is_distinct_from(Document.current_version_id),
            exists().where(
                newer.document_id == DocumentVersion.document_id,
                newer.number > DocumentVersion.number,
                newer.created_at < before,
            ),
        )
    )


def schedule() -> int:
    """Encola la revisión de quien tenga algún plazo y no la haya tenido hoy."""
    with transaction() as session:
        # Varios workers preguntan a la vez: solo uno encola.
        if not session.scalar(select(func.pg_try_advisory_xact_lock(func.hashtext("retain")))):
            return 0
        with_base = exists().where(
            KnowledgeBase.organization_id == Organization.id,
            or_(
                KnowledgeBase.documents_days.is_not(None), KnowledgeBase.versions_days.is_not(None)
            ),
        )
        recent = exists().where(
            Job.organization_id == Organization.id,
            Job.kind == "retain",
            or_(Job.created_at > now() - _EVERY, Job.status.in_(("queued", "running"))),
        )
        due = session.scalars(
            select(Organization.id).where(
                or_(
                    Organization.activity_days.is_not(None),
                    Organization.audit_days.is_not(None),
                    with_base,
                ),
                ~recent,
            )
        ).all()
        for organization_id in due:
            jobs.enqueue(session, organization_id, "retain", {})
        return len(due)


def execute(claimed: Claimed) -> None:
    system = Actor(claimed.organization_id, "system", frozenset())
    with transaction() as session:
        terms = session.execute(
            select(KnowledgeBase.id, KnowledgeBase.documents_days, KnowledgeBase.versions_days)
            .where(KnowledgeBase.organization_id == claimed.organization_id)
            .order_by(KnowledgeBase.id)
        ).all()
    for base_id, documents_days, versions_days in terms:
        if documents_days is not None:
            while _expire_documents(claimed, system, base_id, documents_days):
                pass
        if versions_days is not None:
            while _expire_versions(claimed, system, base_id, versions_days):
                pass
    with transaction() as session:
        jobs.hold(session, claimed)
        _expire_records(session, system)
        jobs.succeed(session, claimed)


def _purge(session: Session, claimed: Claimed, keys: list[str]) -> None:
    payload = {"files": keys, "indexes": []}
    jobs.enqueue(session, claimed.organization_id, "purge", payload)


def _expire_documents(claimed: Claimed, system: Actor, base_id: uuid.UUID, days: int) -> bool:
    """Un lote. Devuelve si puede quedar más."""
    with transaction() as session:
        jobs.hold(session, claimed)
        query = expired_documents(base_id, now() - timedelta(days=days))
        found = session.scalars(query.limit(_BATCH).with_for_update(of=Document)).all()
        if not found:
            return False
        keys = session.scalars(
            select(DocumentVersion.storage_key).where(
                DocumentVersion.document_id.in_([document.id for document in found])
            )
        )
        _purge(session, claimed, list(keys))
        for document in found:
            audit.record(session, system, "document.expire", document.id, days=days)
        session.execute(delete(Document).where(Document.id.in_([d.id for d in found])))
        return len(found) == _BATCH


def _expire_versions(claimed: Claimed, system: Actor, base_id: uuid.UUID, days: int) -> bool:
    with transaction() as session:
        jobs.hold(session, claimed)
        query = expired_versions(base_id, now() - timedelta(days=days))
        # El documento, bloqueado: que una de ellas no pase a ser la actual a la vez.
        found = session.scalars(query.limit(_BATCH).with_for_update(of=Document)).all()
        if not found:
            return False
        _purge(session, claimed, [version.storage_key for version in found])
        for version in found:
            detail = {"document_id": str(version.document_id), "number": version.number}
            audit.record(session, system, "version.expire", version.id, days=days, **detail)
        session.execute(
            delete(DocumentVersion).where(DocumentVersion.id.in_([v.id for v in found]))
        )
        return len(found) == _BATCH


def _expire_records(session: Session, system: Actor) -> None:
    organization = session.get_one(Organization, system.organization_id)
    removed: dict[str, int] = {}

    def expire(name: str, model: type, moment: ColumnElement[datetime], days: int | None) -> None:
        if days is None:
            return
        gone = session.execute(
            delete(model).where(
                model.organization_id == organization.id,  # type: ignore[attr-defined]
                moment < now() - timedelta(days=days),
            )
        )
        if count := gone.rowcount:  # type: ignore[attr-defined]
            removed[name] = count

    activity = organization.activity_days
    # Lo que no ha terminado no tiene fecha de fin, así que se queda.
    expire("queries", QueryRecord, QueryRecord.created_at, activity)  # type: ignore[arg-type]
    expire("jobs", Job, Job.finished_at, activity)  # type: ignore[arg-type]
    expire("evaluation_runs", EvaluationRun, EvaluationRun.finished_at, activity)  # type: ignore[arg-type]
    expire("audit", AuditEvent, AuditEvent.created_at, organization.audit_days)  # type: ignore[arg-type]
    if removed:
        audit.record(session, system, "records.expire", organization.id, **removed)


# --- Plazos de la organización ------------------------------------------------------------


def terms(session: Session, actor: Actor) -> Organization:
    actor.require_all_bases()
    return session.get_one(Organization, actor.organization_id)


def update(
    session: Session, actor: Actor, activity_days: int | None, audit_days: int | None
) -> Organization:
    organization = terms(session, actor)
    organization.activity_days, organization.audit_days = activity_days, audit_days
    detail = {"activity_days": activity_days, "audit_days": audit_days}
    audit.record(session, actor, "retention.update", organization.id, **detail)
    return organization


# --- Comprobar ----------------------------------------------------------------------------

# Entre que algo vence y se borra pasa un día como mucho; con el doble, algo no funciona.
_LATE = "interval '2 days'"
OVERDUE = {
    "Documentos vencidos sin borrar": f"""
        SELECT count(*) FROM document d JOIN knowledge_base b ON b.id = d.knowledge_base_id
        WHERE b.documents_days IS NOT NULL
        AND (SELECT max(v.created_at) FROM document_version v WHERE v.document_id = d.id)
            < now() - b.documents_days * interval '1 day' - {_LATE}""",  # noqa: S608
    "Versiones vencidas sin borrar": f"""
        SELECT count(*) FROM document_version v JOIN document d ON d.id = v.document_id
        JOIN knowledge_base b ON b.id = d.knowledge_base_id
        WHERE b.versions_days IS NOT NULL AND v.id IS DISTINCT FROM d.current_version_id
        AND EXISTS (SELECT 1 FROM document_version n WHERE n.document_id = v.document_id
            AND n.number > v.number
            AND n.created_at < now() - b.versions_days * interval '1 day' - {_LATE})""",  # noqa: S608
    **{
        f"{name} sin borrar": f"""
        SELECT count(*) FROM {table} r JOIN organization o ON o.id = r.organization_id
        WHERE r.{moment} < now() - o.{days} * interval '1 day' - {_LATE}"""  # noqa: S608
        for name, table, moment, days in (
            ("Consultas vencidas", "query_record", "created_at", "activity_days"),
            ("Trabajos vencidos", "job", "finished_at", "activity_days"),
            ("Evaluaciones vencidas", "evaluation_run", "finished_at", "activity_days"),
            ("Actividad vencida", "audit_event", "created_at", "audit_days"),
        )
    },
}


def overdue(session: Session) -> list[str]:
    counts = ((name, session.scalar(text(query))) for name, query in OVERDUE.items())
    return [f"{name}: {count}." for name, count in counts if count]
