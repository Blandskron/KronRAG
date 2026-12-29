"""Cola en PostgreSQL con arrendamiento (ADR-12)."""

import random
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from kronrag.access.actor import Actor
from kronrag.core import metrics, tracing
from kronrag.core.config import settings
from kronrag.core.db import transaction
from kronrag.core.errors import Conflict, NotFound
from kronrag.core.models import Job, JobDispatch, now


class LeaseLost(Exception):
    """Otro worker tiene ya este trabajo: lo hecho aquí se descarta."""


@dataclass(frozen=True, slots=True)
class Claimed:
    id: uuid.UUID
    kind: str
    payload: dict[str, Any]
    organization_id: uuid.UUID
    attempts: int
    lease: uuid.UUID


def enqueue(
    session: Session,
    organization_id: uuid.UUID,
    kind: str,
    payload: dict[str, Any],
    knowledge_base_id: uuid.UUID | None = None,
) -> Job:
    if origin := tracing.carrier():
        # Quien siga la carga de un documento llega así a su procesamiento.
        payload = {**payload, "traceparent": origin}
    job = Job(
        organization_id=organization_id,
        kind=kind,
        payload=payload,
        knowledge_base_id=knowledge_base_id,
    )
    session.add(job)
    session.flush()
    return job


def claim() -> Claimed | None:
    """Turno menos ocupado, después el que lleva más tiempo sin recibir trabajo."""
    with transaction() as session:
        # Serializa solo la elección, nunca la ejecución. Compartido por procesos y pods.
        # La siguiente consulta ve el turno confirmado por el worker que salió del cerrojo.
        session.execute(select(func.pg_advisory_xact_lock(7205759403792795)))
        instant = now()
        active = (
            select(Job.organization_id, Job.knowledge_base_id, func.count().label("total"))
            .where(Job.status == "running", Job.locked_until >= instant)
            .group_by(Job.organization_id, Job.knowledge_base_id)
            .subquery()
        )
        job = session.scalar(
            select(Job)
            .outerjoin(
                active,
                and_(
                    Job.organization_id == active.c.organization_id,
                    Job.knowledge_base_id.is_not_distinct_from(active.c.knowledge_base_id),
                ),
            )
            .outerjoin(
                JobDispatch,
                and_(
                    Job.organization_id == JobDispatch.organization_id,
                    Job.knowledge_base_id.is_not_distinct_from(JobDispatch.knowledge_base_id),
                ),
            )
            .where(
                or_(
                    (Job.status == "queued") & (Job.run_after <= instant),
                    (Job.status == "running") & (Job.locked_until < instant),
                )
            )
            .order_by(
                func.coalesce(active.c.total, 0),
                JobDispatch.last_claimed_at.asc().nulls_first(),
                Job.run_after,
                Job.id,
            )
            .limit(1)
            .with_for_update(of=Job, skip_locked=True)
        )
        if job is None:
            return None
        # Una espera de reintento empieza cuando vuelve a ser elegible; un arrendamiento
        # vencido empieza al vencer. No se cuenta el tiempo de ejecución anterior.
        eligible = job.locked_until if job.status == "running" else job.run_after
        if eligible is None:
            raise RuntimeError("Trabajo elegible sin fecha.")
        seconds = max(0.0, (instant - eligible).total_seconds())
        job.status = "running"
        job.attempts += 1
        job.lease = uuid.uuid4()
        job.locked_until = instant + timedelta(seconds=settings().job_lease)
        session.execute(
            insert(JobDispatch)
            .values(
                organization_id=job.organization_id,
                knowledge_base_id=job.knowledge_base_id,
                last_claimed_at=instant,
            )
            .on_conflict_do_update(
                index_elements=[JobDispatch.organization_id, JobDispatch.knowledge_base_id],
                set_={"last_claimed_at": instant},
            )
        )
        claimed = Claimed(
            job.id, job.kind, job.payload, job.organization_id, job.attempts, job.lease
        )
    metrics.JOB_WAIT_SECONDS.labels(claimed.kind).observe(seconds)
    return claimed


def cancel(session: Session, actor: Actor, job_id: uuid.UUID) -> tuple[Job, bool]:
    """Cancela antes del arrendamiento. No se interrumpe un worker ni un borrado obligatorio."""
    query = select(Job).where(Job.id == job_id, Job.organization_id == actor.organization_id)
    if actor.knowledge_bases is not None:
        query = query.where(Job.knowledge_base_id.in_(actor.knowledge_bases))
    job = session.scalar(query.with_for_update())
    if job is None:
        raise NotFound("No existe ese trabajo.")
    if job.kind == "ingest":
        actor.require("documents:write")
    else:
        actor.require("admin")
    if job.kind not in {"ingest", "reindex", "evaluate"} or job.payload.get("reprocess"):
        raise Conflict(
            "Este trabajo de mantenimiento no se puede cancelar.", code="job_not_cancellable"
        )
    if job.status == "cancelled":
        return job, False
    if job.status != "queued":
        raise Conflict("Solo se puede cancelar un trabajo en cola.", code="job_not_queued")
    job.status, job.finished_at = "cancelled", now()
    job.error_code, job.error = "cancelled", "Cancelado antes de ejecutarse de nuevo."
    job.lease = job.locked_until = None
    return job, True


def renew(claimed: Claimed) -> bool:
    with transaction() as session:
        return bool(
            session.scalar(
                update(Job)
                .where(Job.id == claimed.id, Job.lease == claimed.lease, Job.status == "running")
                .values(locked_until=now() + timedelta(seconds=settings().job_lease))
                .returning(Job.id)
            )
        )


def hold(session: Session, claimed: Claimed) -> Job:
    """Bloquea el trabajo en esta transacción, o falla si ya no es de quien llama."""
    job = session.scalar(
        select(Job)
        .where(Job.id == claimed.id, Job.lease == claimed.lease, Job.status == "running")
        .with_for_update()
    )
    if job is None:
        raise LeaseLost(claimed.id)
    return job


def succeed(session: Session, claimed: Claimed) -> None:
    job = hold(session, claimed)
    job.status, job.finished_at, job.lease, job.locked_until = "succeeded", now(), None, None
    job.error = job.error_code = None


def fail(session: Session, claimed: Claimed, code: str, detail: str, *, retry: bool) -> bool:
    """Reprograma o da por fallido. Devuelve si es definitivo."""
    job = hold(session, claimed)
    job.error_code, job.error, job.lease, job.locked_until = code, detail, None, None
    if retry and job.attempts < settings().job_attempts:
        # Espera creciente con azar: los reintentos no vuelven todos a la vez.
        wait = min(5 * 2 ** (job.attempts - 1), 600) * random.uniform(0.75, 1.25)  # noqa: S311
        job.status, job.run_after = "queued", now() + timedelta(seconds=wait)
        return False
    job.status, job.finished_at = "failed", now()
    return True


def measure() -> dict[str, int]:
    with transaction() as session:
        rows = session.execute(select(Job.status, func.count()).group_by(Job.status))
        counts = {status: count for status, count in rows}
    for status in ("queued", "running", "failed"):
        metrics.QUEUE.labels(status).set(counts.get(status, 0))
    return counts
