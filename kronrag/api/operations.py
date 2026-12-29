"""Trabajos, auditoría, resumen y salud."""

import secrets
import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Header, Query, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import func, select, text

from kronrag.access import audit as audit_log
from kronrag.api import schemas
from kronrag.api.deps import Admin, JobCanceller, Reader
from kronrag.core.config import settings
from kronrag.core.db import transaction
from kronrag.core.errors import NotFound, Unauthorized
from kronrag.core.models import (
    AuditEvent,
    Chunk,
    Document,
    Job,
    KnowledgeBase,
    KnowledgeIndex,
    QueryRecord,
    now,
)
from kronrag.evaluation import runs
from kronrag.ingestion import jobs, pipeline, retention

router = APIRouter()
probes = APIRouter(include_in_schema=False)


@router.get("/jobs", tags=["Trabajos"], summary="Listar trabajos")
def list_jobs(
    actor: Reader,
    status: str | None = None,
    knowledge_base_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> schemas.Page[schemas.JobOut]:
    query = select(Job).where(Job.organization_id == actor.organization_id)
    if actor.knowledge_bases is not None:
        query = query.where(Job.knowledge_base_id.in_(actor.knowledge_bases))
    if status:
        query = query.where(Job.status == status)
    if knowledge_base_id:
        query = query.where(Job.knowledge_base_id == knowledge_base_id)
    with transaction() as session:
        total = session.scalar(select(func.count()).select_from(query.subquery()))
        rows = session.scalars(query.order_by(Job.id.desc()).limit(limit).offset(offset))
        items = [_job(row) for row in rows]
    return schemas.Page(items=items, total=total or 0)


def _job(row: Job) -> schemas.JobOut:
    shown = schemas.JobOut.model_validate(row)
    # Rutas internas del almacén: no le dicen nada a quien llama.
    shown.payload.pop("files", None)
    shown.payload.pop("traceparent", None)
    return shown


@router.get("/jobs/{job_id}", tags=["Trabajos"], summary="Ver un trabajo")
def get_job(job_id: uuid.UUID, actor: Reader) -> schemas.JobOut:
    with transaction() as session:
        job = session.scalar(
            select(Job).where(Job.id == job_id, Job.organization_id == actor.organization_id)
        )
        if job is None or (
            actor.knowledge_bases is not None and job.knowledge_base_id not in actor.knowledge_bases
        ):
            raise NotFound("No existe ese trabajo.")
        return _job(job)


@router.post("/jobs/{job_id}/cancel", tags=["Trabajos"], summary="Cancelar un trabajo en cola")
def cancel_job(job_id: uuid.UUID, actor: JobCanceller) -> schemas.JobOut:
    """No interrumpe trabajos en curso. Repetir una cancelación devuelve el mismo estado."""
    with transaction() as session:
        job, changed = jobs.cancel(session, actor, job_id)
        if changed:
            if job.kind == "ingest":
                pipeline.cancel_ingest(session, job)
            elif job.kind == "reindex":
                pipeline.reindex_failed(session, job, "cancelled", job.error or "Cancelado.")
            else:
                runs.failed(session, job, "cancelled", job.error or "Cancelado.")
            audit_log.record(session, actor, "job.cancel", job.id)
        return _job(job)


@router.get("/audit", tags=["Operación"], summary="Últimos cambios")
def audit(
    actor: Admin, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> schemas.Page[schemas.AuditOut]:
    actor.require_all_bases()
    query = select(AuditEvent).where(AuditEvent.organization_id == actor.organization_id)
    with transaction() as session:
        total = session.scalar(select(func.count()).select_from(query.subquery()))
        rows = session.scalars(query.order_by(AuditEvent.id.desc()).limit(limit))
        items = [schemas.AuditOut.model_validate(row) for row in rows]
    return schemas.Page(items=items, total=total or 0)


@router.get("/retention", tags=["Operación"], summary="Cuánto se guardan los registros")
def get_retention(actor: Admin) -> schemas.RetentionOut:
    with transaction() as session:
        return schemas.RetentionOut.model_validate(retention.terms(session, actor))


@router.put("/retention", tags=["Operación"], summary="Cambiar cuánto se guardan los registros")
def set_retention(body: schemas.RetentionIn, actor: Admin) -> schemas.RetentionOut:
    """Se aplica en la revisión diaria. Los plazos de documentos son de cada base."""
    with transaction() as session:
        return schemas.RetentionOut.model_validate(
            retention.update(session, actor, body.activity_days, body.audit_days)
        )


@router.get("/overview", tags=["Operación"], summary="Resumen de la organización")
def overview(actor: Admin) -> schemas.Overview:
    actor.require_all_bases()
    mine = actor.organization_id
    with transaction() as session:
        bases = session.scalar(
            select(func.count())
            .select_from(KnowledgeBase)
            .where(KnowledgeBase.organization_id == mine)
        )
        by_status = select(Document.status, func.count()).where(Document.organization_id == mine)
        documents = dict(session.execute(by_status.group_by(Document.status)).all())
        chunks = session.scalar(
            select(func.count())
            .select_from(Chunk)
            .join(KnowledgeIndex, KnowledgeIndex.id == Chunk.index_id)
            .where(Chunk.organization_id == mine, KnowledgeIndex.status == "active")
        )
        by_job = select(Job.status, func.count()).where(Job.organization_id == mine)
        counts = dict(session.execute(by_job.group_by(Job.status)).all())
        spent = QueryRecord.milliseconds
        queries, median, p95, empty = session.execute(
            select(
                func.count(),
                func.percentile_disc(0.5).within_group(spent),
                func.percentile_disc(0.95).within_group(spent),
                func.count().filter(QueryRecord.status == "no_evidence"),
            ).where(
                QueryRecord.organization_id == mine,
                QueryRecord.created_at > now() - timedelta(days=1),
            )
        ).one()
    return schemas.Overview(
        knowledge_bases=bases or 0,
        documents=documents,
        chunks=chunks or 0,
        jobs=counts,
        queries=queries,
        median_milliseconds=median,
        p95_milliseconds=p95,
        no_evidence=empty,
    )


@probes.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@probes.get("/health/ready")
def ready(request: Request, response: Response) -> dict[str, str]:
    """La base responde y los workers viven. Un proveedor caído no cuenta."""
    worker = getattr(request.app.state, "worker", None)
    try:
        with transaction() as session:
            session.execute(text("SELECT 1 FROM setting LIMIT 1"))
        healthy = worker is None or worker.alive()
    except Exception:
        healthy = False
    if not healthy:
        response.status_code = 503
    return {"status": "ok" if healthy else "unavailable"}


@probes.get("/metrics")
def metrics(authorization: Annotated[str, Header()] = "") -> Response:
    token = settings().metrics_token.get_secret_value()
    if not token:
        raise NotFound("Las métricas están desactivadas.")
    if not secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        raise Unauthorized("Hace falta el token de métricas.")
    jobs.measure()
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
