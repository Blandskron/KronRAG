"""Conexiones, bases de conocimiento y documentos."""

import json
import uuid
from contextlib import ExitStack
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Path, Query, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session, undefer
from starlette.background import BackgroundTask

from kronrag.access import identity, quotas
from kronrag.access.actor import Actor
from kronrag.api import schemas
from kronrag.api.deps import Admin, BaseManager, BaseReader, Reader, Writer
from kronrag.catalog import connections
from kronrag.core.config import settings
from kronrag.core.db import transaction
from kronrag.core.errors import Invalid, NotFound, TooLarge
from kronrag.core.models import (
    AuditEvent,
    Chunk,
    Connection,
    Document,
    DocumentVersion,
    IdentitySource,
    KnowledgeBase,
    KnowledgeIndex,
)
from kronrag.ingestion import bases, documents, files
from kronrag.ingestion.documents import Accepted, Incoming
from kronrag.retrieval.config import RetrievalConfig

router = APIRouter()

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


# --- Conexiones ---------------------------------------------------------------------------


def _connection(row: Connection) -> schemas.ConnectionOut:
    fields = {
        name: getattr(row, name) for name in schemas.ConnectionOut.model_fields if name != "has_key"
    }
    return schemas.ConnectionOut(**fields, has_key=row.secret is not None)


@router.get("/connections", tags=["Modelos"], summary="Listar conexiones")
def list_connections(actor: Admin) -> schemas.Page[schemas.ConnectionOut]:
    with transaction() as session:
        rows = session.scalars(
            select(Connection)
            .where(Connection.organization_id == actor.organization_id)
            .order_by(Connection.name)
        )
        items = [_connection(row) for row in rows]
    return schemas.Page(items=items, total=len(items))


@router.post("/connections", tags=["Modelos"], status_code=201, summary="Registrar un modelo")
def create_connection(body: schemas.ConnectionIn, actor: Admin) -> schemas.ConnectionOut:
    """No llama al modelo. Una conexión de embeddings se prueba antes de usarla."""
    with transaction() as session:
        values = body.model_dump(exclude={"options"})
        options = body.options.model_dump()
        return _connection(connections.create(session, actor, **values, options=options))


@router.put(
    "/connections/{connection_id}/key",
    tags=["Modelos"],
    status_code=204,
    summary="Cambiar la clave",
)
def replace_key(connection_id: uuid.UUID, body: schemas.ConnectionKeyIn, actor: Admin) -> None:
    with transaction() as session:
        connections.replace_key(session, actor, connection_id, body.api_key)


@router.post("/connections/{connection_id}/test", tags=["Modelos"], summary="Probar")
def test_connection(connection_id: uuid.UUID, actor: Admin) -> schemas.ConnectionTest:
    """Hace una llamada mínima, que el proveedor puede cobrar. En embeddings fija la dimensión."""
    return schemas.ConnectionTest(**connections.test(actor, connection_id))


@router.delete(
    "/connections/{connection_id}", tags=["Modelos"], status_code=204, summary="Eliminar"
)
def delete_connection(connection_id: uuid.UUID, actor: Admin) -> None:
    with transaction() as session:
        connections.remove(session, actor, connection_id)


# --- Identidad ----------------------------------------------------------------------------


@router.get("/identities", tags=["Identidad"], summary="Listar fuentes de identidad")
def list_identities(actor: Admin) -> schemas.Page[schemas.IdentityOut]:
    actor.require_all_bases()
    with transaction() as session:
        rows = session.scalars(
            select(IdentitySource)
            .where(IdentitySource.organization_id == actor.organization_id)
            .order_by(IdentitySource.name)
        )
        items = [schemas.IdentityOut.model_validate(row) for row in rows]
    return schemas.Page(items=items, total=len(items))


@router.post("/identities", tags=["Identidad"], status_code=201, summary="Registrar un KronIAM")
def create_identity(body: schemas.IdentityIn, actor: Admin) -> schemas.IdentityOut:
    """Las bases que la exijan solo responden a quien presente su token."""
    with transaction() as session:
        row = identity.create(session, actor, **body.model_dump())
        return schemas.IdentityOut.model_validate(row)


@router.put(
    "/identities/{identity_id}/secret",
    tags=["Identidad"],
    status_code=204,
    summary="Cambiar el secreto",
)
def replace_identity_secret(
    identity_id: uuid.UUID, body: schemas.IdentitySecretIn, actor: Admin
) -> None:
    with transaction() as session:
        identity.replace_secret(session, actor, identity_id, body.client_secret)


@router.post("/identities/{identity_id}/test", tags=["Identidad"], summary="Probar")
def test_identity(identity_id: uuid.UUID, actor: Admin) -> schemas.IdentityTest:
    """Comprueba la dirección, el emisor y la credencial. No necesita a ninguna persona."""
    actor.require_all_bases()
    with transaction() as session:
        source = identity.source(session, actor, identity_id)
    identity.test(source)
    return schemas.IdentityTest(ok=True)


@router.delete("/identities/{identity_id}", tags=["Identidad"], status_code=204, summary="Eliminar")
def delete_identity(identity_id: uuid.UUID, actor: Admin) -> None:
    with transaction() as session:
        identity.remove(session, actor, identity_id)


# --- Bases --------------------------------------------------------------------------------


def _base(session: Session, base: KnowledgeBase) -> schemas.KnowledgeBaseOut:
    count = session.scalar(
        select(func.count()).select_from(Document).where(Document.knowledge_base_id == base.id)
    )
    index = bases.active_index(session, base.id)
    chunks = session.scalar(
        select(func.count()).select_from(Chunk).where(Chunk.index_id == index.id)
    )
    return _base_out(base, index, count or 0, chunks or 0, bases.needs_reprocess(session, base))


def _base_out(
    base: KnowledgeBase, index: KnowledgeIndex, documents: int, chunks: int, reprocess: bool
) -> schemas.KnowledgeBaseOut:
    computed = {"documents", "chunks", "needs_reindex", "needs_reprocess"}
    fields = {
        name: getattr(base, name)
        for name in schemas.KnowledgeBaseOut.model_fields
        if name not in computed
    }
    return schemas.KnowledgeBaseOut(
        **fields,
        documents=documents,
        chunks=chunks,
        needs_reindex=(index.language, index.chunking, index.embedding_id)
        != (base.language, base.chunking, base.embedding_id),
        needs_reprocess=reprocess,
    )


def _page_bases(
    session: Session, actor: Actor, limit: int, offset: int
) -> schemas.Page[schemas.KnowledgeBaseOut]:
    org = actor.organization_id
    query = select(KnowledgeBase).where(KnowledgeBase.organization_id == org)
    if actor.knowledge_bases is not None:
        query = query.where(KnowledgeBase.id.in_(actor.knowledge_bases))
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    page = list(
        session.scalars(
            query.order_by(KnowledgeBase.name, KnowledgeBase.id).limit(limit).offset(offset)
        )
    )
    if not page:
        return schemas.Page(items=[], total=total)
    ids = [base.id for base in page]
    active = {
        i.knowledge_base_id: i
        for i in session.scalars(
            select(KnowledgeIndex).where(
                KnowledgeIndex.organization_id == org,
                KnowledgeIndex.knowledge_base_id.in_(ids),
                KnowledgeIndex.status == "active",
            )
        )
    }
    documents = {
        identifier: count
        for identifier, count in session.execute(
            select(Document.knowledge_base_id, func.count())
            .where(Document.organization_id == org, Document.knowledge_base_id.in_(ids))
            .group_by(Document.knowledge_base_id)
        )
    }
    chunks = {
        identifier: count
        for identifier, count in session.execute(
            select(Chunk.index_id, func.count())
            .where(
                Chunk.organization_id == org, Chunk.index_id.in_([i.id for i in active.values()])
            )
            .group_by(Chunk.index_id)
        )
    }
    outdated = set(
        session.scalars(
            select(Document.knowledge_base_id)
            .join(DocumentVersion, DocumentVersion.id == Document.current_version_id)
            .join(KnowledgeBase, KnowledgeBase.id == Document.knowledge_base_id)
            .where(
                Document.organization_id == org,
                DocumentVersion.organization_id == org,
                KnowledgeBase.organization_id == org,
                Document.knowledge_base_id.in_(ids),
                DocumentVersion.rules != KnowledgeBase.sensitive,
            )
            .distinct()
        )
    )
    items = [
        _base_out(
            base,
            active[base.id],
            documents.get(base.id, 0),
            chunks.get(active[base.id].id, 0),
            base.id in outdated,
        )
        for base in page
    ]
    return schemas.Page(items=items, total=total)


@router.get("/knowledge-bases", tags=["Bases de conocimiento"], summary="Listar bases")
def list_bases(
    actor: BaseReader, limit: Limit = 50, offset: Offset = 0
) -> schemas.Page[schemas.KnowledgeBaseOut]:
    with transaction() as session:
        # Los recuentos y el índice activo deben corresponder a la misma foto de la página.
        session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        return _page_bases(session, actor, limit, offset)


@router.post(
    "/knowledge-bases",
    tags=["Bases de conocimiento"],
    status_code=201,
    summary="Crear una base",
    responses={200: {"model": schemas.KnowledgeBaseOut, "description": "Base ya existente"}},
)
def create_base(
    body: schemas.KnowledgeBaseIn, actor: BaseManager, response: Response
) -> schemas.KnowledgeBaseOut:
    with transaction() as session:
        base, created = bases.create(session, actor, body.model_dump())
        if not created:
            response.status_code = 200
        return _base(session, base)


@router.get("/knowledge-bases/{base_id}", tags=["Bases de conocimiento"], summary="Ver una base")
def get_base(base_id: uuid.UUID, actor: BaseReader) -> schemas.KnowledgeBaseOut:
    with transaction() as session:
        return _base(session, bases.get(session, actor, base_id))


@router.put(
    "/knowledge-bases/{base_id}/quota", tags=["Bases de conocimiento"], summary="Configurar cuotas"
)
def configure_base_quota(base_id: uuid.UUID, body: quotas.Limits, actor: Admin) -> quotas.Limits:
    with transaction() as session:
        base = bases.get(session, actor, base_id)
        return quotas.configure(session, actor, base, body)


@router.patch("/knowledge-bases/{base_id}", tags=["Bases de conocimiento"], summary="Cambiar")
def update_base(
    base_id: uuid.UUID, body: schemas.KnowledgeBasePatch, actor: Admin
) -> schemas.KnowledgeBaseOut:
    """Idioma, embeddings y chunking se aplican al reindexar: mira `needs_reindex`.

    Las reglas de datos sensibles valen para lo que se procese desde ahora: lo anterior sigue
    igual hasta `reprocess`. Los plazos se aplican en la revisión diaria.

    Cambiar `retrieval` publica otra versión, que vale desde la siguiente consulta.
    """
    values = body.model_dump(exclude_unset=True)
    optional = {
        "embedding_id",
        "chat_id",
        "rerank_id",
        "identity_id",
        "documents_days",
        "versions_days",
    }
    for name, value in values.items():
        if value is None and name not in optional:
            raise Invalid(f"«{name}» no puede ser nulo.")
    with transaction() as session:
        return _base(session, bases.update(session, actor, base_id, values))


@router.delete(
    "/knowledge-bases/{base_id}",
    tags=["Bases de conocimiento"],
    status_code=204,
    summary="Eliminar una base y todo su contenido",
)
def delete_base(base_id: uuid.UUID, actor: BaseManager) -> None:
    with transaction() as session:
        bases.remove(session, actor, base_id)


@router.get(
    "/knowledge-bases/{base_id}/indexes", tags=["Bases de conocimiento"], summary="Ver sus índices"
)
def list_indexes(base_id: uuid.UUID, actor: Reader) -> schemas.Page[schemas.IndexOut]:
    with transaction() as session:
        base = bases.get(session, actor, base_id)
        rows = session.scalars(
            select(KnowledgeIndex)
            .where(KnowledgeIndex.knowledge_base_id == base.id)
            .order_by(KnowledgeIndex.number.desc())
        )
        items = [schemas.IndexOut.model_validate(row) for row in rows]
    return schemas.Page(items=items, total=len(items))


@router.get(
    "/knowledge-bases/{base_id}/retrieval-versions",
    tags=["Bases de conocimiento"],
    summary="Ver las versiones de la búsqueda",
)
def list_retrieval_versions(
    base_id: uuid.UUID, actor: Reader
) -> schemas.Page[schemas.RetrievalVersionOut]:
    with transaction() as session:
        base, rows = bases.retrieval_versions(session, actor, base_id)
        items = [
            schemas.RetrievalVersionOut(
                number=row.number,
                active=row.number == base.retrieval_version,
                config=RetrievalConfig.model_validate(row.config),
                created_by=row.created_by,
                created_at=row.created_at,
            )
            for row in rows
        ]
    return schemas.Page(items=items, total=len(items))


@router.post(
    "/knowledge-bases/{base_id}/retrieval-versions/{number}/activate",
    tags=["Bases de conocimiento"],
    summary="Volver a una versión de la búsqueda",
)
def activate_retrieval_version(
    base_id: uuid.UUID, number: Annotated[int, Path(ge=1)], actor: Admin
) -> schemas.KnowledgeBaseOut:
    """Vale desde la siguiente consulta. No hay que reindexar."""
    with transaction() as session:
        return _base(session, bases.activate_retrieval(session, actor, base_id, number))


@router.post(
    "/knowledge-bases/{base_id}/reindex",
    tags=["Bases de conocimiento"],
    status_code=202,
    summary="Reindexar con la configuración actual",
)
def reindex(base_id: uuid.UUID, actor: Admin) -> schemas.ReindexOut:
    """La base responde con el índice anterior hasta que el nuevo está completo."""
    with transaction() as session:
        index, job = bases.reindex(session, actor, base_id)
        return schemas.ReindexOut(index=schemas.IndexOut.model_validate(index), job_id=job.id)


@router.post(
    "/knowledge-bases/{base_id}/reprocess",
    tags=["Bases de conocimiento"],
    status_code=202,
    summary="Aplicar las reglas de datos sensibles a lo ya cargado",
)
def reprocess(base_id: uuid.UUID, actor: Admin) -> schemas.ReprocessOut:
    """Lee otra vez los originales. Con modelo de embeddings, vuelve a llamarlo.

    Hasta que termine, cada documento sigue respondiendo como antes.
    """
    with transaction() as session:
        return schemas.ReprocessOut(documents=bases.reprocess(session, actor, base_id))


# --- Documentos ---------------------------------------------------------------------------


def _accepted(accepted: Accepted, response: Response) -> schemas.DocumentAccepted:
    response.status_code = 200 if accepted.duplicate else 202
    return schemas.DocumentAccepted(
        document=schemas.DocumentOut.model_validate(accepted.document),
        version_id=accepted.version.id,
        job_id=accepted.job.id if accepted.job else None,
        duplicate=accepted.duplicate,
    )


def _json_field(name: str, value: str | None, kind: Any) -> Any:
    if value is None or value == "":
        return None
    try:
        return TypeAdapter(kind).validate_python(json.loads(value))
    except (ValueError, ValidationError) as error:
        raise Invalid(f"«{name}» no es un JSON válido para ese campo.") from error


_ACCEPTED: dict[int | str, dict[str, Any]] = {200: {"description": "Ya estaba"}}


@router.post(
    "/knowledge-bases/{base_id}/documents",
    tags=["Documentos"],
    status_code=202,
    responses=_ACCEPTED,
    summary="Cargar un archivo",
)
def upload(
    base_id: uuid.UUID,
    actor: Writer,
    response: Response,
    file: Annotated[
        UploadFile, File(description="PDF, DOCX, XLSX, PPTX, TXT, MD, HTML, CSV, JSON o XML")
    ],
    title: Annotated[str | None, Form(max_length=500)] = None,
    external_id: Annotated[str | None, Form(max_length=500)] = None,
    attributes: Annotated[
        str | None, Form(description="Objeto JSON. Al recargar, `{}` los quita.")
    ] = None,
    allowed_principals: Annotated[
        str | None, Form(description="Lista JSON. Al recargar, `null` quita la restricción.")
    ] = None,
    source_version: Annotated[
        schemas.SourceVersion | None, Form(description="El orden de tus cambios")
    ] = None,
) -> schemas.DocumentAccepted:
    """Con un `external_id` que ya existe, lo que no se envía se conserva."""
    limit = settings().max_upload_mb
    data = file.file.read(limit * 1024 * 1024 + 1)
    if len(data) > limit * 1024 * 1024:
        raise TooLarge(f"El documento supera {limit} MB.")
    kind = list[schemas.Principal] | None
    fields = {"attributes": attributes, "allowed_principals": allowed_principals}
    incoming = Incoming(
        data=data,
        filename=file.filename or "documento",
        source="file",
        declared_type=file.content_type,
        title=title,
        external_id=external_id,
        attributes=_json_field("attributes", attributes, schemas.Attributes) or {},
        allowed_principals=_json_field("allowed_principals", allowed_principals, kind),
        # Un campo vacío de un formulario es que nadie lo rellenó, no una orden de quitar.
        sent={name for name, value in fields.items() if value},
        source_version=source_version,
    )
    with transaction() as session:
        quotas.admit_rate(session, actor, [base_id], "uploads")
    with transaction() as session:
        return _accepted(documents.accept(session, actor, base_id, incoming), response)


@router.post(
    "/knowledge-bases/{base_id}/documents/text",
    tags=["Documentos"],
    status_code=202,
    responses=_ACCEPTED,
    summary="Cargar texto",
)
def add_text(
    base_id: uuid.UUID, body: schemas.TextIn, actor: Writer, response: Response
) -> schemas.DocumentAccepted:
    """Con un `external_id` que ya existe, lo que no se envía se conserva."""
    suffix = {"text": "txt", "markdown": "md", "html": "html"}[body.format]
    incoming = Incoming(
        data=body.text.encode(),
        filename=f"texto.{suffix}",
        source="text",
        **body.model_dump(exclude={"text", "format"}),
        sent=body.model_fields_set,
    )
    with transaction() as session:
        quotas.admit_rate(session, actor, [base_id], "uploads")
    with transaction() as session:
        return _accepted(documents.accept(session, actor, base_id, incoming), response)


@router.post(
    "/knowledge-bases/{base_id}/documents/url",
    tags=["Documentos"],
    status_code=202,
    responses=_ACCEPTED,
    summary="Cargar una URL",
)
def add_url(
    base_id: uuid.UUID, body: schemas.UrlIn, actor: Writer, response: Response
) -> schemas.DocumentAccepted:
    """Descarga una sola dirección, ahora. No sigue enlaces ni ejecuta JavaScript.

    Si ya estaba cargada, lo que no se envía se conserva.
    """
    with transaction() as session:
        quotas.admit_rate(session, actor, [base_id], "uploads")
    incoming = documents.download(body.url)
    for name, value in body.model_dump(exclude={"url"}).items():
        setattr(incoming, name, value)
    incoming.sent |= body.model_fields_set
    # Volver a cargar la misma dirección actualiza el documento en vez de duplicarlo.
    incoming.external_id = body.external_id or body.url
    with transaction() as session:
        return _accepted(documents.accept(session, actor, base_id, incoming), response)


@router.get(
    "/knowledge-bases/{base_id}/documents", tags=["Documentos"], summary="Listar documentos"
)
def list_documents(
    base_id: uuid.UUID,
    actor: Reader,
    status: str | None = None,
    external_id: str | None = None,
    title: Annotated[str | None, Query(max_length=200, description="Contiene")] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> schemas.Page[schemas.DocumentOut]:
    with transaction() as session:
        base = bases.get(session, actor, base_id)
        query = select(Document).where(Document.knowledge_base_id == base.id)
        if status:
            query = query.where(Document.status == status)
        if external_id:
            query = query.where(Document.external_id == external_id)
        if title:
            query = query.where(Document.title.icontains(title, autoescape=True))
        total = session.scalar(select(func.count()).select_from(query.subquery()))
        rows = session.scalars(query.order_by(Document.id.desc()).limit(limit).offset(offset))
        items = [schemas.DocumentOut.model_validate(row) for row in rows]
    return schemas.Page(items=items, total=total or 0)


@router.patch(
    "/knowledge-bases/{base_id}/documents",
    tags=["Documentos"],
    summary="Cambiar permisos y atributos por lote",
)
def update_documents_metadata(
    base_id: uuid.UUID, body: schemas.DocumentMetadataBatch, actor: Writer
) -> schemas.DocumentMetadataBatchOut:
    """Hasta 1000 identificadores externos de la misma base. Todo o nada, sin reindexar."""
    changes = {
        item.external_id: item.model_dump(exclude_unset=True, exclude={"external_id"})
        for item in body.items
    }
    with transaction() as session:
        return schemas.DocumentMetadataBatchOut(
            updated=documents.update_metadata_batch(session, actor, base_id, changes)
        )


@router.delete(
    "/knowledge-bases/{base_id}/documents",
    tags=["Documentos"],
    status_code=204,
    summary="Eliminar por tu identificador, en orden",
)
def delete_in_order(
    base_id: uuid.UUID,
    actor: Writer,
    external_id: Annotated[str, Query(min_length=1, max_length=500)],
    source_version: Annotated[schemas.SourceVersion, Query()],
) -> None:
    """Gana a cualquier carga con una versión menor o igual, también si llega después.

    Responde igual si el documento no existe: su carga puede estar aún de camino.
    """
    with transaction() as session:
        documents.remove_in_order(session, actor, base_id, external_id, source_version)


def _version(row: DocumentVersion) -> schemas.VersionOut:
    computed = {"warnings", "characters", "chunks"}
    fields = {
        name: getattr(row, name) for name in schemas.VersionOut.model_fields if name not in computed
    }
    return schemas.VersionOut(
        **fields,
        warnings=row.info.get("warnings", []),
        characters=row.info.get("characters"),
        chunks=row.info.get("chunks"),
    )


@router.get("/documents/{document_id}", tags=["Documentos"], summary="Ver un documento")
def get_document(document_id: uuid.UUID, actor: Reader) -> schemas.DocumentDetail:
    with transaction() as session:
        document = documents.get(session, actor, document_id)
        versions = session.scalars(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document.id)
            .order_by(DocumentVersion.number.desc())
        )
        fields = schemas.DocumentOut.model_validate(document).model_dump()
        return schemas.DocumentDetail(**fields, versions=[_version(row) for row in versions])


@router.patch("/documents/{document_id}", tags=["Documentos"], summary="Cambiar un documento")
def update_document(
    document_id: uuid.UUID, body: schemas.DocumentPatch, actor: Writer
) -> schemas.DocumentOut:
    """Permisos y atributos valen al momento. Un título nuevo se indexa en segundo plano."""
    with transaction() as session:
        values = body.model_dump(exclude_unset=True)
        document, _ = documents.update(session, actor, document_id, values)
        return schemas.DocumentOut.model_validate(document)


@router.delete("/documents/{document_id}", tags=["Documentos"], status_code=204, summary="Eliminar")
def delete_document(document_id: uuid.UUID, actor: Writer) -> None:
    """Deja de recuperarse al momento. El archivo se borra en segundo plano."""
    with transaction() as session:
        documents.remove(session, actor, document_id)


@router.post(
    "/documents/{document_id}/retry",
    tags=["Documentos"],
    status_code=202,
    summary="Reintentar una versión fallida",
)
def retry_document(document_id: uuid.UUID, actor: Writer) -> schemas.JobOut:
    with transaction() as session:
        return schemas.JobOut.model_validate(documents.retry(session, actor, document_id))


@router.get("/documents/{document_id}/chunks", tags=["Documentos"], summary="Ver sus fragmentos")
def list_chunks(
    document_id: uuid.UUID, actor: Reader, limit: Limit = 50, offset: Offset = 0
) -> schemas.Page[schemas.ChunkOut]:
    with transaction() as session:
        document = documents.get(session, actor, document_id)
        index = bases.active_index(session, document.knowledge_base_id)
        query = select(Chunk).where(Chunk.document_id == document.id, Chunk.index_id == index.id)
        total = session.scalar(select(func.count()).select_from(query.subquery()))
        rows = session.scalars(query.order_by(Chunk.ordinal).limit(limit).offset(offset))
        items = [schemas.ChunkOut.model_validate(row) for row in rows]
    return schemas.Page(items=items, total=total or 0)


@router.get(
    "/documents/{document_id}/text",
    tags=["Documentos"],
    summary="Texto extraído, para comprobar una cita",
)
def document_text(
    document_id: uuid.UUID, actor: Reader, version_id: uuid.UUID | None = None
) -> schemas.DocumentText:
    with transaction() as session:
        document = documents.get(session, actor, document_id)
        version = session.scalar(
            select(DocumentVersion)
            .options(undefer(DocumentVersion.text))
            .where(
                DocumentVersion.document_id == document.id,
                DocumentVersion.id == (version_id or document.current_version_id),
            )
        )
        if version is None or version.text is None:
            raise NotFound("Esa versión no tiene texto.")
        return schemas.DocumentText(version_id=version.id, text=version.text)


@router.get(
    "/documents/{document_id}/file",
    tags=["Documentos"],
    summary="Descargar el original",
    response_class=FileResponse,
)
def document_file(
    document_id: uuid.UUID, actor: Reader, version_id: uuid.UUID | None = None
) -> FileResponse:
    """Sin versión, el último original. Con versión, solo la solicitada, nunca otra."""
    with transaction() as session:
        document = documents.get(session, actor, document_id)
        if version_id is None:
            version = documents.latest_version(session, document.id)
        else:
            found = session.scalar(
                select(DocumentVersion).where(
                    DocumentVersion.organization_id == actor.organization_id,
                    DocumentVersion.document_id == document.id,
                    DocumentVersion.id == version_id,
                )
            )
            if found is None:
                # Solo se informa de caducidad si la auditoría de este documento lo acredita.
                expired = session.scalar(
                    select(AuditEvent.id)
                    .where(
                        AuditEvent.organization_id == actor.organization_id,
                        AuditEvent.action == "version.expire",
                        AuditEvent.target == str(version_id),
                        AuditEvent.detail["document_id"].as_string() == str(document.id),
                    )
                    .limit(1)
                )
                if expired is not None:
                    raise NotFound(
                        "Esa versión venció por el plazo de conservación.", code="version_expired"
                    )
                raise NotFound("No existe esa versión o ya no se conserva.")
            version = found
        key, name = version.storage_key, version.filename
    held = ExitStack()
    path = held.enter_context(files.store().local(key))
    # Siempre como descarga y sin tipo: un HTML ajeno no se abre en este origen.
    return FileResponse(
        path,
        filename=name,
        media_type="application/octet-stream",
        background=BackgroundTask(held.close),
    )
