"""Conjuntos de preguntas. Una versión no cambia: es lo que hace comparables dos ejecuciones."""

import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kronrag.access import audit
from kronrag.access.actor import Actor
from kronrag.core.errors import Conflict, Invalid, NotFound
from kronrag.core.models import EvaluationSet, EvaluationSetVersion
from kronrag.ingestion import bases
from kronrag.retrieval import filters

type Case = dict[str, Any]


def get(session: Session, actor: Actor, set_id: uuid.UUID) -> EvaluationSet:
    found = session.scalar(
        select(EvaluationSet).where(
            EvaluationSet.id == set_id, EvaluationSet.organization_id == actor.organization_id
        )
    )
    if found is None or not actor.sees(found.knowledge_base_id):
        raise NotFound("No existe ese conjunto de evaluación.")
    return found


def version(session: Session, found: EvaluationSet, number: int | None) -> EvaluationSetVersion:
    """La pedida o, sin número, la última."""
    query = select(EvaluationSetVersion).where(EvaluationSetVersion.set_id == found.id)
    if number is not None:
        query = query.where(EvaluationSetVersion.number == number)
    row = session.scalar(query.order_by(EvaluationSetVersion.number.desc()).limit(1))
    if row is None:
        raise NotFound("No existe esa versión del conjunto.")
    return row


def _checked(cases: list[Case]) -> list[Case]:
    seen = set()
    for number, case in enumerate(cases, 1):
        try:
            filters.parse(case["filters"])
        except Invalid as error:
            raise Invalid(f"Pregunta {number}: {error.detail}") from error
        # Repetida, pesaría el doble en la media.
        key = (case["query"], repr(case["filters"]), tuple(sorted(case["principals"])))
        if key in seen:
            raise Invalid(f"Pregunta {number}: está repetida.")
        seen.add(key)
    return cases


def create(
    session: Session, actor: Actor, base_id: uuid.UUID, name: str, cases: list[Case]
) -> tuple[EvaluationSet, EvaluationSetVersion]:
    base = bases.get(session, actor, base_id)
    taken = select(EvaluationSet.id).where(
        EvaluationSet.knowledge_base_id == base.id, EvaluationSet.name == name
    )
    if session.scalar(taken):
        raise Conflict("Ya existe un conjunto con ese nombre en esta base.")
    created = EvaluationSet(
        organization_id=actor.organization_id, knowledge_base_id=base.id, name=name
    )
    session.add(created)
    session.flush()
    first = _add(session, created, 1, cases)
    audit.record(session, actor, "evaluation_set.create", created.id, cases=len(cases))
    return created, first


def _add(
    session: Session, found: EvaluationSet, number: int, cases: list[Case]
) -> EvaluationSetVersion:
    row = EvaluationSetVersion(
        organization_id=found.organization_id,
        set_id=found.id,
        number=number,
        cases=_checked(cases),
        size=len(cases),
    )
    session.add(row)
    session.flush()
    return row


def replace(
    session: Session, actor: Actor, set_id: uuid.UUID, cases: list[Case]
) -> tuple[EvaluationSet, EvaluationSetVersion]:
    """Publica otra versión. Las ejecuciones anteriores conservan la suya."""
    found = get(session, actor, set_id)
    session.refresh(found, with_for_update=True)
    last = session.scalar(
        select(func.max(EvaluationSetVersion.number)).where(EvaluationSetVersion.set_id == found.id)
    )
    row = _add(session, found, (last or 0) + 1, cases)
    audit.record(
        session, actor, "evaluation_set.version", found.id, number=row.number, cases=len(cases)
    )
    return found, row


def remove(session: Session, actor: Actor, set_id: uuid.UUID) -> None:
    found = get(session, actor, set_id)
    audit.record(session, actor, "evaluation_set.delete", found.id, name=found.name)
    session.delete(found)
