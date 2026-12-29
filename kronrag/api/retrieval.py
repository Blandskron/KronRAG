"""Búsqueda, contexto y respuestas. Tres operaciones independientes."""

import json
import logging
from collections.abc import Iterator

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from kronrag import generation
from kronrag.access import identity, quotas
from kronrag.access.actor import Actor
from kronrag.api import schemas
from kronrag.api.deps import Answerer, Searcher, UserToken
from kronrag.core.db import transaction
from kronrag.core.errors import Invalid, KronRAGError, Unauthorized
from kronrag.core.text import estimate_tokens
from kronrag.generation import Event, Result
from kronrag.retrieval import context as contexts
from kronrag.retrieval import evidence, service
from kronrag.retrieval.context import Source

router = APIRouter(tags=["Consultas"])
log = logging.getLogger("kronrag.api")


def _query(body: schemas.SearchIn, actor: Actor, token: str | None) -> service.Query:
    """Quién pregunta lo dice KronIAM si la base lo exige; si no, quien tiene la clave."""
    with transaction() as session:
        source = service.identity_for(session, actor, body.knowledge_base_ids)
        quotas.admit_rate(session, actor, body.knowledge_base_ids, "queries")
    principals = body.principals
    if source is None:
        if token is not None:
            # Ignorarlo dejaría creer que el token protege algo.
            raise Invalid("Ninguna de esas bases usa el token.", code="unexpected_user_token")
    elif not token:
        raise Unauthorized("Falta el token de la persona.", code="user_token_required")
    elif principals:
        raise Invalid("Los principales salen del token.", code="principals_not_allowed")
    else:
        principals = identity.principals(source, token)
    return service.Query(
        text=body.query,
        knowledge_base_ids=body.knowledge_base_ids,
        principals=principals,
        identity_id=source.id if source else None,
        filters=body.filters,
        document_ids=body.document_ids,
        external_ids=body.external_ids,
        overrides=body.retrieval.model_dump(exclude_none=True),
    )


def _used(items: list[service.Configuration]) -> list[schemas.ConfigurationOut]:
    return [schemas.ConfigurationOut.model_validate(item) for item in items]


def _source(source: Source) -> schemas.SourceOut:
    passage = source.passage
    return schemas.SourceOut(
        number=source.number,
        document_id=passage.document_id,
        version_id=passage.version_id,
        chunk_ids=source.chunk_ids,
        title=passage.title,
        location=source.location,
        source_uri=passage.source_uri,
        external_id=passage.external_id,
        text=source.text,
        char_start=source.char_start,
        char_end=source.char_end,
        page_start=source.page_start,
        page_end=source.page_end,
        score=passage.score,
        tokens=source.tokens,
    )


@router.post("/search", summary="Buscar fragmentos")
def search(body: schemas.SearchIn, actor: Searcher, token: UserToken = None) -> schemas.SearchOut:
    """No usa ningún modelo generativo."""
    query = _query(body, actor, token)
    outcome = service.search(actor, query)
    status = "ok" if outcome.passages else "no_evidence"
    service.note(actor, "search", query, outcome, status, outcome.milliseconds)
    return schemas.SearchOut(
        evidence=schemas.EvidenceOut.model_validate(outcome.evidence),
        results=[schemas.PassageOut.model_validate(passage) for passage in outcome.passages],
        mode=outcome.mode,
        configurations=_used(outcome.configurations),
        warnings=outcome.warnings,
        milliseconds=outcome.milliseconds,
    )


@router.post("/context", summary="Construir contexto para tu propio modelo")
def context(
    body: schemas.ContextIn, actor: Searcher, token: UserToken = None
) -> schemas.ContextOut:
    """Une fragmentos vecinos y respeta el presupuesto. No usa ningún modelo generativo."""
    query = _query(body, actor, token)
    outcome = service.search(actor, query)
    sources, truncated = contexts.build(outcome.passages, max_tokens=body.max_tokens)
    status = "ok" if sources else "no_evidence"
    service.note(actor, "context", query, outcome, status, outcome.milliseconds)
    joined = "\n\n".join(f"[{s.number}] {s.location}\n{s.text}" for s in sources)
    # La nota de búsqueda no certifica un contexto al que le faltan fragmentos.
    delivered = {chunk for source in sources for chunk in source.chunk_ids}
    estimate = outcome.evidence
    if truncated or delivered != {passage.chunk_id for passage in outcome.passages}:
        estimate = evidence.Evidence(reason="incomplete_context")
    return schemas.ContextOut(
        evidence=schemas.EvidenceOut.model_validate(estimate),
        context=joined,
        sources=[_source(source) for source in sources],
        estimated_tokens=estimate_tokens(joined),
        truncated=truncated,
        configurations=_used(outcome.configurations),
        warnings=outcome.warnings,
        milliseconds=outcome.milliseconds,
    )


def _answer(result: Result) -> schemas.AnswerOut:
    sources = [_source(source) for source in result.sources]
    return schemas.AnswerOut(
        status=result.status,
        answer=result.text,
        citations=[sources[number - 1] for number in result.cited],
        sources=sources,
        configurations=_used(result.configurations),
        warnings=result.warnings,
        usage=result.usage,
        milliseconds=result.milliseconds,
    )


def _sse(name: str, data: object) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _stream(first: Event, events: Iterator[Event]) -> Iterator[str]:
    try:
        yield _sse("sources", [_source(source).model_dump(mode="json") for source in first.data])
        for event in events:
            if event.kind == "delta":
                yield _sse("delta", {"text": event.data})
            else:
                yield _sse("done", _answer(event.data).model_dump(mode="json"))
    except KronRAGError as error:
        yield _sse("error", {"code": error.code, "detail": error.detail})
    except Exception:
        log.exception("Falló una respuesta en streaming")
        yield _sse("error", {"code": "internal", "detail": "Error interno."})


@router.post(
    "/answers",
    summary="Responder con citas",
    response_model=schemas.AnswerOut,
    responses={
        200: {
            "content": {
                "text/event-stream": {
                    "example": "event: sources\ndata: [...]\n\n"
                    'event: delta\ndata: {"text": "…"}\n\n'
                    "event: done\ndata: {...}\n\n"
                }
            }
        }
    },
)
def answers(
    body: schemas.AnswerIn, actor: Answerer, token: UserToken = None
) -> schemas.AnswerOut | StreamingResponse:
    """Usa el modelo de respuestas de la primera base indicada.

    Con `stream: true` emite los eventos `sources`, `delta` (varios) y `done`, o `error`.
    """
    events = generation.answer(
        actor,
        _query(body, actor, token),
        max_context_tokens=body.max_tokens,
        max_output_tokens=body.max_output_tokens,
    )
    # El primer evento llega tras recuperar: un fallo anterior aún puede ser un error HTTP.
    first = next(events)
    if body.stream:
        # X-Accel-Buffering: nginx acumularía la respuesta entera.
        headers = {"X-Accel-Buffering": "no"}
        return StreamingResponse(
            _stream(first, events), media_type="text/event-stream", headers=headers
        )
    result = next(event.data for event in events if event.kind == "done")
    return _answer(result)
