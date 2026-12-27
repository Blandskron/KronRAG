"""Cola en PostgreSQL con arrendamiento (ADR-12)."""

import random
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from kronrag.core import metrics, tracing
from kronrag.core.config import settings
from kronrag.core.db import transaction
from kronrag.core.models import Job, now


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
    """El siguiente trabajo, o uno cuyo worker murió."""
    with transaction() as session:
        job = session.scalar(
            select(Job)
            .where(
                or_(
                    (Job.status == "queued") & (Job.run_after <= now()),
                    (Job.status == "running") & (Job.locked_until < now()),
                )
            )
            # A la misma hora, por orden de llegada: los identificadores son UUIDv7.
            .order_by(Job.run_after, Job.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job is None:
            return None
        job.status = "running"
        job.attempts += 1
        job.lease = uuid.uuid4()
        job.locked_until = now() + timedelta(seconds=settings().job_lease)
        return Claimed(job.id, job.kind, job.payload, job.organization_id, job.attempts, job.lease)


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
