"""Procesa una versión: extraer, fragmentar, vectorizar y publicar.

Lo lento ocurre fuera de transacciones. Publicar es una sola: comprueba el arrendamiento, que
el documento siga ahí y que los índices sean los mismos, y cambia todo a la vez. Repetir un
trabajo da el mismo resultado.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session, undefer

from kronrag.catalog import connections
from kronrag.chunking import ChunkingConfig, Piece, chunk
from kronrag.core import metrics, tracing
from kronrag.core.config import settings
from kronrag.core.db import transaction
from kronrag.core.errors import KronRAGError, ProviderError
from kronrag.core.models import (
    Chunk,
    ChunkVector,
    Connection,
    Document,
    DocumentVersion,
    Job,
    KnowledgeBase,
    KnowledgeIndex,
    now,
)
from kronrag.core.text import codes
from kronrag.extraction.model import Extracted, ExtractionError, assemble
from kronrag.extraction.sandbox import extract_file
from kronrag.ingestion import files, jobs, sensitive
from kronrag.ingestion.jobs import Claimed
from kronrag.providers import Target
from kronrag.providers.embeddings import embeddings
from kronrag.retrieval.lexical import terms_sql
from kronrag.stores import IndexRef
from kronrag.stores.lexical import refresh
from kronrag.stores.pgvector import STORE


class Changed(Exception):
    """La configuración cambió mientras se procesaba: hay que repetir. No es un fallo."""


@dataclass(slots=True)
class _Plan:
    """Un índice donde publicar, con lo que hace falta para prepararlo sin la base."""

    id: uuid.UUID
    language: str
    chunking: ChunkingConfig
    dimensions: int | None
    approximate: bool
    target: Target | None


@dataclass(slots=True)
class _Prepared:
    plan: _Plan
    pieces: list[Piece]
    vectors: list[list[float]]


def _plans(session: Session, base_id: uuid.UUID) -> list[_Plan]:
    """El activo y el que se construye: lo que llega mientras tanto entra en los dos."""
    plans = []
    for index in session.scalars(
        select(KnowledgeIndex)
        .where(
            KnowledgeIndex.knowledge_base_id == base_id,
            KnowledgeIndex.status.in_(("active", "building")),
        )
        .order_by(KnowledgeIndex.number)
    ):
        destination = None
        if index.embedding_id is not None:
            connection = session.get_one(Connection, index.embedding_id)
            destination = connections.target(connection, index.options)
        plans.append(
            _Plan(
                index.id,
                index.language,
                ChunkingConfig.model_validate(index.chunking),
                index.dimensions,
                index.approximate,
                destination,
            )
        )
    return plans


def _prepare(plan: _Plan, title: str, body: str, document: Extracted) -> _Prepared:
    with tracing.span("chunk") as span:
        pieces = chunk(body, document.blocks, plan.chunking)
        span.set_attribute("kronrag.chunks", len(pieces))
    vectors: list[list[float]] = []
    if plan.target is not None:
        prefix = plan.target.document_prefix
        inputs = [prefix + _indexed(title, piece, body) for piece in pieces]
        vectors = embeddings(plan.target).embed(inputs)
        if vectors and len(vectors[0]) != plan.dimensions:
            raise ProviderError(
                f"El modelo da {len(vectors[0])} dimensiones y el índice espera "
                f"{plan.dimensions}. Crea otra conexión y reindexa.",
                code="dimensions_changed",
            )
    return _Prepared(plan, pieces, vectors)


def _indexed(title: str, piece: Piece, body: str) -> str:
    """Lo que se busca: el trozo con su título y su sección, para que se entienda solo."""
    parts = (title, piece.context, body[piece.start : piece.end])
    return "\n".join(part for part in parts if part)


def _with_codes(value: str) -> str:
    """Solo para la búsqueda por palabras: no va al modelo ni a la cita."""
    return f"{value}\n{codes(value)}"


def _write(
    session: Session, prepared: _Prepared, document: Document, version_id: uuid.UUID, body: str
) -> None:
    plan = prepared.plan
    session.execute(
        delete(Chunk).where(Chunk.index_id == plan.id, Chunk.document_id == document.id)
    )
    if not prepared.pieces:
        return
    identifiers = [uuid.uuid7() for _ in prepared.pieces]
    session.execute(
        text(
            "INSERT INTO chunk (id, created_at, organization_id, index_id, document_id, "  # noqa: S608
            "version_id, ordinal, text, context, headings, char_start, char_end, page_start, "
            "page_end, terms, length) "
            "SELECT :id, now(), :organization_id, :index_id, :document_id, :version_id, :ordinal, "
            ":text, :context, :headings, :char_start, :char_end, :page_start, :page_end, t, "
            "(SELECT coalesce(sum(cardinality(positions)), 0) FROM unnest(t)) "
            f"FROM {terms_sql('CAST(:indexed AS text)', plan.language)} t"
        ),
        [
            {
                "id": identifier,
                "organization_id": document.organization_id,
                "index_id": plan.id,
                "document_id": document.id,
                "version_id": version_id,
                "ordinal": ordinal,
                "text": body[piece.start : piece.end],
                "context": piece.context,
                "headings": piece.headings,
                "char_start": piece.start,
                "char_end": piece.end,
                "page_start": piece.page_start,
                "page_end": piece.page_end,
                "indexed": _with_codes(_indexed(document.title, piece, body)),
            }
            for ordinal, (identifier, piece) in enumerate(
                zip(identifiers, prepared.pieces, strict=True)
            )
        ],
    )
    refresh(session, document.organization_id, plan.id, document.id)
    if prepared.vectors:
        reference = IndexRef(plan.id, plan.dimensions or 0, plan.approximate)
        STORE.add(session, reference, list(zip(identifiers, prepared.vectors, strict=True)))


def _lock_plans(
    session: Session, base_id: uuid.UUID, prepared: list[_Prepared], rules: dict[str, str]
) -> None:
    # Compartido: varias ingestas a la vez, pero ninguna mientras cambia el índice activo.
    current = session.scalar(
        select(KnowledgeBase.sensitive)
        .where(KnowledgeBase.id == base_id)
        .with_for_update(read=True)
    )
    # Unas reglas más estrictas no pueden llegar tarde a lo que ya se procesaba.
    if current is not None and current != rules:
        raise Changed
    if {p.id for p in _plans(session, base_id)} != {p.plan.id for p in prepared}:
        raise Changed


def _superseded(session: Session, version: DocumentVersion) -> bool:
    newer = select(DocumentVersion.id).where(
        DocumentVersion.document_id == version.document_id,
        DocumentVersion.number > version.number,
    )
    return session.scalar(newer.limit(1)) is not None


def ingest(claimed: Claimed) -> None:
    version_id = uuid.UUID(claimed.payload["version_id"])
    with transaction() as session:
        row = session.execute(
            select(DocumentVersion, Document)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(DocumentVersion.id == version_id)
            # Si se está borrando, espera y no la encuentra, en vez de fallar al marcarla.
            .with_for_update(of=DocumentVersion)
        ).first()
        if row is None or _superseded(session, row[0]):
            # Se borró, o ya llegó otra versión: no hay nada que publicar.
            jobs.succeed(session, claimed)
            return
        version, document = row
        version.status = "processing"
        key, media, title = version.storage_key, version.media_type, document.title
        titled, base_id = version.info.get("titled"), document.knowledge_base_id
        name = version.info.get("name")
        plans = _plans(session, base_id)
        rules = session.get_one(KnowledgeBase, base_id).sensitive

    with tracing.span("extract", {"kronrag.media_type": media}), files.store().local(key) as path:
        extracted = extract_file(path, media)
    original = title
    if not titled:
        title = (extracted.title or "").replace("\n", " ") or name or title
    # Antes de nada más: lo que se enmascara no llega a guardarse ni al modelo.
    title, report = sensitive.screen(extracted.blocks, title, rules)
    title = title[:500]
    if rejected := report.text("reject", rules):
        raise ExtractionError("sensitive_data", f"Contiene {rejected}, y esta base no lo admite.")
    notes = [sensitive.review(note, rules)[0] for note in extracted.warnings]
    for action, verb in (("warn", "Contiene"), ("mask", "Enmascarado:")):
        if noted := report.text(action, rules):
            notes.append(f"{verb} {noted}.")
    body, extracted.blocks = assemble(extracted.blocks)
    prepared = [_prepare(plan, title, body, extracted) for plan in plans]

    with tracing.span("publish"), transaction() as session:
        jobs.hold(session, claimed)
        _lock_plans(session, base_id, prepared, rules)
        current = session.scalar(
            select(Document)
            .join(DocumentVersion, DocumentVersion.document_id == Document.id)
            .where(DocumentVersion.id == version_id)
            .with_for_update(of=Document)
        )
        # Si llegó otra mientras tanto, esta ya no publica: pisaría el título de la nueva.
        if current is None or _superseded(session, session.get_one(DocumentVersion, version_id)):
            jobs.succeed(session, claimed)
            return
        if titled and current.title != original:
            raise Changed
        current.title = title
        for item in prepared:
            _write(session, item, current, version_id, body)
        previous = current.current_version_id
        current.current_version_id, current.status = version_id, "ready"
        current.updated_at = now()
        version = session.get_one(DocumentVersion, version_id)
        version.status, version.error, version.error_code = "ready", None, None
        version.text, version.pages = body, extracted.pages
        version.rules, version.sensitive = rules, report.stored()
        version.filename = sensitive.mask_name(version.filename, rules)
        _forget_text(session, current.id, rules)
        version.info = {
            **version.info,
            "warnings": notes,
            "characters": len(body),
            "chunks": len(prepared[0].pieces) if prepared else 0,
            # Para reindexar sin volver a leer el archivo.
            "blocks": [[b.kind, b.level, b.page, b.start, b.end] for b in extracted.blocks],
        }
        # Una versión anterior que no llegó a terminar tampoco se queda «en proceso».
        session.execute(
            update(DocumentVersion)
            .where(
                DocumentVersion.document_id == current.id,
                DocumentVersion.number < version.number,
                DocumentVersion.status.in_(("queued", "processing")),
            )
            .values(status="superseded")
        )
        if previous not in (None, version_id):
            session.execute(
                update(DocumentVersion)
                .where(DocumentVersion.id == previous)
                .values(status="superseded")
            )
        jobs.succeed(session, claimed)
    metrics.CHUNKS.inc(sum(len(item.pieces) for item in prepared))
    for item in prepared:
        maybe_optimize(item.plan.id)


def _forget_text(session: Session, document_id: uuid.UUID, rules: dict[str, str]) -> None:
    """El texto de otras versiones, leído con otras reglas, conserva lo que ahora se oculta."""
    if not {"mask", "reject"} & set(rules.values()):
        return
    session.execute(
        update(DocumentVersion)
        .where(DocumentVersion.document_id == document_id, DocumentVersion.rules != rules)
        .values(text=None, info=DocumentVersion.info.op("-")("blocks"), sensitive={})
        .execution_options(synchronize_session=False)
    )


def _withdraw(session: Session, version: DocumentVersion) -> None:
    """Rechazado: tampoco sigue respondiendo lo que se publicó con otras reglas."""
    document = session.get_one(Document, version.document_id, with_for_update=True)
    rules = session.get_one(KnowledgeBase, document.knowledge_base_id).sensitive
    published = session.get(DocumentVersion, document.current_version_id or version.id)
    if published is not None and (published.id == version.id or published.rules != rules):
        session.execute(delete(Chunk).where(Chunk.document_id == document.id))
        document.current_version_id = published.text = None
        if published.id != version.id:
            published.status = "superseded"
    session.flush()
    _forget_text(session, document.id, rules)


def ingest_failed(session: Session, claimed: Claimed, code: str, detail: str) -> None:
    version = session.get(DocumentVersion, uuid.UUID(claimed.payload["version_id"]))
    if version is None:
        return
    version.status, version.error_code, version.error = "failed", code, detail
    if code == "sensitive_data":
        _withdraw(session, version)
    # Con una versión anterior publicada, el documento sigue respondiendo.
    session.execute(
        update(Document)
        .where(Document.id == version.document_id)
        .values(status=text("CASE WHEN current_version_id IS NULL THEN 'failed' ELSE 'ready' END"))
    )


def cancel_ingest(session: Session, job: Job) -> None:
    """No cambia lo publicado ni deja una versión nueva esperando un trabajo cancelado."""
    row = session.execute(
        select(DocumentVersion, Document)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(
            DocumentVersion.id == uuid.UUID(job.payload["version_id"]),
            DocumentVersion.organization_id == job.organization_id,
            Document.organization_id == job.organization_id,
            Document.knowledge_base_id == job.knowledge_base_id,
        )
        .with_for_update(of=(DocumentVersion, Document))
    ).first()
    if row is None:
        return
    version, document = row
    if version.id == document.current_version_id or version.status == "superseded":
        return
    # Puede haber otro trabajo por un título nuevo: ese trabajo sigue siendo responsable.
    if session.scalar(
        select(Job.id)
        .where(
            Job.organization_id == job.organization_id,
            Job.knowledge_base_id == job.knowledge_base_id,
            Job.kind == "ingest",
            Job.id != job.id,
            Job.status.in_(("queued", "running")),
            Job.payload["version_id"].astext == str(version.id),
        )
        .limit(1)
    ):
        return
    version.status, version.error_code, version.error = "failed", "cancelled", job.error
    if not _superseded(session, version):
        document.status = "ready" if document.current_version_id is not None else "failed"


def _stored_document(version: DocumentVersion) -> tuple[str, Extracted]:
    from kronrag.extraction.model import Block

    body = version.text or ""
    blocks = [
        Block(kind, body[start:end], level, page, start, end)
        for kind, level, page, start, end in version.info["blocks"]
    ]
    return body, Extracted(blocks)


def reindex(claimed: Claimed) -> None:
    """Llena el índice nuevo documento a documento, y al final cambia de una vez."""
    index_id = uuid.UUID(claimed.payload["index_id"])
    while True:
        with transaction() as session:
            index = session.get(KnowledgeIndex, index_id)
            if index is None or index.status != "building":
                jobs.succeed(session, claimed)
                return
            base_id = index.knowledge_base_id
            plan = next(p for p in _plans(session, base_id) if p.id == index_id)
            pending = _pending(session, index)
            if pending is not None:
                document, version = pending
                document_id, version_id, title = document.id, version.id, document.title
                body, extracted = _stored_document(version)
        if pending is None:
            break
        prepared = _prepare(plan, title, body, extracted)
        with transaction() as session:
            job = jobs.hold(session, claimed)
            locked = session.scalar(
                select(Document)
                .where(Document.id == document_id, Document.current_version_id == version_id)
                .with_for_update()
            )
            # Si cambió mientras tanto, la siguiente vuelta lo verá.
            if locked is not None and locked.title == title:
                _write(session, prepared, locked, version_id, body)
                job.progress = {"documents": job.progress.get("documents", 0) + 1}
                metrics.CHUNKS.inc(len(prepared.pieces))
    approximate = maybe_optimize(index_id)
    with transaction() as session:
        jobs.hold(session, claimed)
        session.execute(
            select(KnowledgeBase.id).where(KnowledgeBase.id == base_id).with_for_update()
        )
        index = session.get_one(KnowledgeIndex, index_id)
        if _pending(session, index) is not None:
            raise Changed
        old = session.scalar(
            select(KnowledgeIndex).where(
                KnowledgeIndex.knowledge_base_id == base_id, KnowledgeIndex.status == "active"
            )
        )
        if old is not None:
            payload = {"files": [], "indexes": [str(old.id)]}
            jobs.enqueue(session, claimed.organization_id, "purge", payload)
            session.delete(old)
            session.flush()
        # Pudo construirlo otro worker, que lo anotó por su cuenta.
        index.status, index.approximate = "active", index.approximate or approximate
        jobs.succeed(session, claimed)


def _pending(session: Session, index: KnowledgeIndex) -> tuple[Document, DocumentVersion] | None:
    """Un documento publicado que aún no está en el índice con su versión actual."""
    indexed = (
        select(Chunk.id)
        .where(Chunk.index_id == index.id, Chunk.version_id == Document.current_version_id)
        .exists()
    )
    row = session.execute(
        select(Document, DocumentVersion)
        .join(DocumentVersion, DocumentVersion.id == Document.current_version_id)
        .options(undefer(DocumentVersion.text))
        .where(Document.knowledge_base_id == index.knowledge_base_id, ~indexed)
        .order_by(Document.id)
        .limit(1)
    ).first()
    return (row[0], row[1]) if row else None


def reindex_failed(session: Session, claimed: Claimed | Job, _code: str, detail: str) -> None:
    index = session.get(KnowledgeIndex, uuid.UUID(claimed.payload["index_id"]))
    if index is not None and index.status == "building":
        # El activo no se ha tocado: la base sigue respondiendo como antes.
        index.status, index.error = "failed", detail
        session.execute(delete(Chunk).where(Chunk.index_id == index.id))


def maybe_optimize(index_id: uuid.UUID) -> bool:
    """Crea el índice HNSW si el tamaño lo pide (ADR-05)."""
    with transaction() as session:
        index = session.get(KnowledgeIndex, index_id)
        if index is None or index.approximate or not index.dimensions:
            return bool(index and index.approximate)
        count = session.scalar(
            select(func.count()).select_from(ChunkVector).where(ChunkVector.index_id == index_id)
        )
        if (count or 0) < settings().hnsw_threshold:
            return False
        reference = IndexRef(index_id, index.dimensions, True)
    if not STORE.optimize(reference):
        return False
    with transaction() as session:
        session.execute(
            update(KnowledgeIndex).where(KnowledgeIndex.id == index_id).values(approximate=True)
        )
    return True


def purge(claimed: Claimed) -> None:
    store = files.store()
    for key in claimed.payload["files"]:
        store.remove(key)
    for index_id in claimed.payload["indexes"]:
        STORE.drop(uuid.UUID(index_id))
    with transaction() as session:
        jobs.succeed(session, claimed)


__all__ = [
    "Changed",
    "ExtractionError",
    "KronRAGError",
    "ingest",
    "ingest_failed",
    "purge",
    "reindex",
    "reindex_failed",
]
