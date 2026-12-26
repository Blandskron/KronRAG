"""Conjuntos de evaluación, ejecuciones y comparación."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, defer

from kronrag.api import schemas
from kronrag.api.deps import Admin
from kronrag.core.db import transaction
from kronrag.core.models import EvaluationRun, EvaluationSet, EvaluationSetVersion
from kronrag.evaluation import runs, sets
from kronrag.ingestion import bases

router = APIRouter(tags=["Evaluación"])


def _set(row: EvaluationSet, number: int, size: int) -> schemas.EvaluationSetOut:
    return schemas.EvaluationSetOut(
        id=row.id,
        knowledge_base_id=row.knowledge_base_id,
        name=row.name,
        version=number,
        size=size,
        created_at=row.created_at,
    )


def _run(row: EvaluationRun, name: str, number: int) -> schemas.EvaluationRunOut:
    fields: dict[str, Any] = {
        field: getattr(row, field)
        for field in schemas.EvaluationRunOut.model_fields
        if field not in ("set_name", "version")
    }
    return schemas.EvaluationRunOut(**fields, set_name=name, version=number)


def _named(session: Session, row: EvaluationRun) -> schemas.EvaluationRunOut:
    found = session.get_one(EvaluationSet, row.set_id)
    number = session.scalar(
        select(EvaluationSetVersion.number).where(EvaluationSetVersion.id == row.version_id)
    )
    return _run(row, found.name, number or 0)


@router.get("/knowledge-bases/{base_id}/evaluation-sets", summary="Listar conjuntos")
def list_sets(base_id: uuid.UUID, actor: Admin) -> schemas.Page[schemas.EvaluationSetOut]:
    last = (
        select(EvaluationSetVersion.set_id, func.max(EvaluationSetVersion.number).label("number"))
        .group_by(EvaluationSetVersion.set_id)
        .subquery()
    )
    with transaction() as session:
        base = bases.get(session, actor, base_id)
        rows = session.execute(
            select(EvaluationSet, EvaluationSetVersion.number, EvaluationSetVersion.size)
            .join(last, last.c.set_id == EvaluationSet.id)
            .join(
                EvaluationSetVersion,
                (EvaluationSetVersion.set_id == last.c.set_id)
                & (EvaluationSetVersion.number == last.c.number),
            )
            .where(EvaluationSet.knowledge_base_id == base.id)
            .order_by(EvaluationSet.name)
        )
        items = [_set(*row) for row in rows]
    return schemas.Page(items=items, total=len(items))


@router.post(
    "/knowledge-bases/{base_id}/evaluation-sets", status_code=201, summary="Crear un conjunto"
)
def create_set(
    base_id: uuid.UUID, body: schemas.EvaluationSetIn, actor: Admin
) -> schemas.EvaluationSetOut:
    """Guarda las preguntas tal como llegan: no incluyas datos personales."""
    cases = [case.model_dump() for case in body.cases]
    with transaction() as session:
        row, version = sets.create(session, actor, base_id, body.name, cases)
        return _set(row, version.number, version.size)


@router.post("/evaluation-sets/{set_id}/versions", status_code=201, summary="Publicar otra versión")
def replace_cases(
    set_id: uuid.UUID, body: schemas.EvaluationCasesIn, actor: Admin
) -> schemas.EvaluationSetOut:
    """Sustituye todas las preguntas. Lo ya medido conserva las suyas."""
    cases = [case.model_dump() for case in body.cases]
    with transaction() as session:
        row, version = sets.replace(session, actor, set_id, cases)
        return _set(row, version.number, version.size)


@router.get("/evaluation-sets/{set_id}/cases", summary="Ver las preguntas")
def get_cases(
    set_id: uuid.UUID, actor: Admin, version: Annotated[int | None, Query(ge=1)] = None
) -> schemas.EvaluationCasesOut:
    with transaction() as session:
        row = sets.version(session, sets.get(session, actor, set_id), version)
        cases = [schemas.CaseIn.model_validate(case) for case in row.cases]
        return schemas.EvaluationCasesOut(version=row.number, cases=cases)


@router.delete("/evaluation-sets/{set_id}", status_code=204, summary="Eliminar un conjunto")
def delete_set(set_id: uuid.UUID, actor: Admin) -> None:
    """También sus versiones y ejecuciones."""
    with transaction() as session:
        sets.remove(session, actor, set_id)


@router.post("/evaluation-sets/{set_id}/runs", status_code=202, summary="Medir")
def start_run(
    set_id: uuid.UUID, body: schemas.EvaluationRunIn, actor: Admin
) -> schemas.EvaluationRunOut:
    """Hace una búsqueda por pregunta con el índice activo.

    Con `judge_id`, además responde con el modelo de la base y otro modelo juzga la respuesta.
    """
    with transaction() as session:
        run = runs.start(
            session,
            actor,
            set_id,
            number=body.version,
            label=body.label,
            k=body.k,
            overrides=body.retrieval.model_dump(exclude_none=True),
            judge_id=body.judge_id,
        )
        return _named(session, run)


@router.get("/knowledge-bases/{base_id}/evaluation-runs", summary="Listar ejecuciones")
def list_runs(
    base_id: uuid.UUID,
    actor: Admin,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> schemas.Page[schemas.EvaluationRunOut]:
    with transaction() as session:
        base = bases.get(session, actor, base_id)
        mine = EvaluationRun.knowledge_base_id == base.id
        total = session.scalar(select(func.count()).select_from(EvaluationRun).where(mine))
        rows = session.execute(
            select(EvaluationRun, EvaluationSet.name, EvaluationSetVersion.number)
            .join(EvaluationSet, EvaluationSet.id == EvaluationRun.set_id)
            .join(EvaluationSetVersion, EvaluationSetVersion.id == EvaluationRun.version_id)
            .where(mine)
            .options(defer(EvaluationRun.results))
            .order_by(EvaluationRun.id.desc())
            .limit(limit)
            .offset(offset)
        )
        items = [_run(*row) for row in rows]
    return schemas.Page(items=items, total=total or 0)


@router.get("/evaluation-runs/{run_id}", summary="Ver una ejecución")
def get_run(run_id: uuid.UUID, actor: Admin) -> schemas.EvaluationRunDetail:
    with transaction() as session:
        run = runs.get(session, actor, run_id)
        cases = session.get_one(EvaluationSetVersion, run.version_id).cases
        # Sin terminar no hay resultados.
        results = [
            schemas.CaseResult(query=case["query"], relevant=case["relevant"], **result)
            for case, result in zip(cases, run.results, strict=False)
        ]
        shown = _named(session, run)
    return schemas.EvaluationRunDetail(**shown.model_dump(), results=results)


@router.delete("/evaluation-runs/{run_id}", status_code=204, summary="Eliminar una ejecución")
def delete_run(run_id: uuid.UUID, actor: Admin) -> None:
    """Si está en marcha, se detiene."""
    with transaction() as session:
        runs.remove(session, actor, run_id)


@router.get("/evaluation-runs/{run_id}/comparison", summary="Comparar con otra ejecución")
def compare(run_id: uuid.UUID, baseline: uuid.UUID, actor: Admin) -> schemas.ComparisonOut:
    """Las dos tienen que ser de la misma versión del conjunto y con la misma `k`."""
    with transaction() as session:
        found = runs.compare(session, actor, run_id, baseline)
        cases = session.get_one(EvaluationSetVersion, found.candidate.version_id).cases

        def shown(numbers: list[int]) -> list[schemas.ComparedCase]:
            items = []
            for number in numbers:
                before, after = found.baseline.results[number], found.candidate.results[number]
                items.append(
                    schemas.ComparedCase(
                        query=cases[number]["query"],
                        relevant=cases[number]["relevant"],
                        baseline=before["found"],
                        candidate=after["found"],
                        change=round(after["ndcg"] - before["ndcg"], 4),
                    )
                )
            return sorted(items, key=lambda item: -abs(item.change))

        return schemas.ComparisonOut(
            baseline=_named(session, found.baseline),
            candidate=_named(session, found.candidate),
            metrics={
                name: schemas.DifferenceOut.model_validate(value)
                for name, value in found.metrics.items()
            },
            warnings=found.warnings,
            enough=found.enough,
            improved=shown(found.improved),
            worsened=shown(found.worsened),
        )
