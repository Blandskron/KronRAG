"""Documentos: alta, versiones, cambios y borrado."""

import hashlib
import uuid
from collections.abc import Set
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any
from urllib.parse import unquote

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kronrag.access import audit, quotas
from kronrag.access.actor import Actor
from kronrag.core import net
from kronrag.core.config import settings
from kronrag.core.errors import BlockedAddress, Conflict, Invalid, NotFound, TooLarge
from kronrag.core.models import (
    Document,
    DocumentRemoval,
    DocumentVersion,
    Job,
    KnowledgeBase,
    now,
)
from kronrag.core.text import clean
from kronrag.extraction.detect import media_type
from kronrag.ingestion import bases, files, jobs, sensitive

_MAX_REDIRECTS = 5


@dataclass(slots=True)
class Incoming:
    data: bytes
    filename: str
    source: str
    declared_type: str | None = None
    title: str | None = None
    external_id: str | None = None
    source_uri: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    allowed_principals: list[str] | None = None
    # Lo que dijo quien carga. Lo demás se conserva: un olvido no abre un documento restringido.
    sent: Set[str] = frozenset()
    source_version: int | None = None


@dataclass(slots=True)
class Accepted:
    document: Document
    version: DocumentVersion
    job: Job | None
    # El contenido ya estaba: no se hizo nada.
    duplicate: bool = False


def get(session: Session, actor: Actor, document_id: uuid.UUID, *, lock: bool = False) -> Document:
    query = select(Document).where(
        Document.id == document_id, Document.organization_id == actor.organization_id
    )
    document = session.scalar(query.with_for_update() if lock else query)
    if document is None or not actor.sees(document.knowledge_base_id):
        raise NotFound("No existe ese documento.")
    return document


def _title(value: str) -> str:
    return clean(value).replace("\n", " ")[:500]


def _principals(values: list[str] | None) -> list[str] | None:
    if values is None:
        return None
    # Una lista vacía sería «nadie», y casi siempre es un error de quien llama.
    if not values:
        raise Invalid("«allowed_principals» no puede estar vacía. Omítela para no restringir.")
    return sorted(set(values))


def _same_content(
    session: Session, base_id: uuid.UUID, sha256: str, document: Document | None
) -> tuple[Document, DocumentVersion] | None:
    """Un documento cuya última versión tiene ya este contenido."""
    latest = (
        select(func.max(DocumentVersion.number))
        .where(DocumentVersion.document_id == Document.id)
        .correlate(Document)
        .scalar_subquery()
    )
    query = (
        select(Document, DocumentVersion)
        .join(DocumentVersion, DocumentVersion.document_id == Document.id)
        .where(
            Document.knowledge_base_id == base_id,
            DocumentVersion.sha256 == sha256,
            DocumentVersion.number == latest,
        )
        .limit(1)
    )
    if document is not None:
        query = query.where(Document.id == document.id)
    row = session.execute(query).first()
    return (row[0], row[1]) if row else None


def _lock(session: Session, base_id: uuid.UUID, name: str) -> None:
    """Las cargas y bajas simultáneas de lo mismo van de una en una."""
    lock = func.hashtextextended(f"{base_id}/{name}", 0)
    session.execute(select(func.pg_advisory_xact_lock(lock)))


def _by_external_id(session: Session, base_id: uuid.UUID, external_id: str) -> Document | None:
    return session.scalar(
        select(Document)
        .where(Document.knowledge_base_id == base_id, Document.external_id == external_id)
        .with_for_update()
    )


def _removal(session: Session, base_id: uuid.UUID, external_id: str) -> DocumentRemoval | None:
    return session.scalar(
        select(DocumentRemoval).where(
            DocumentRemoval.knowledge_base_id == base_id,
            DocumentRemoval.external_hash == _hash(external_id),
        )
    )


def _hash(external_id: str) -> str:
    return hashlib.sha256(external_id.encode()).hexdigest()


def _stale(known: int) -> Conflict:
    return Conflict(f"Llega tarde: ya se aplicó la versión {known}.", code="stale_version")


def _require_whole(incoming: Incoming, external_id: str | None) -> None:
    """Con versión, una carga dice el estado entero.

    Si callara los permisos, dependerían de que antes llegara la que los puso: adelantándose a
    ella, dejaría abierto un documento restringido.
    """
    if incoming.source_version is None:
        return
    missing = sorted({"attributes", "allowed_principals"} - incoming.sent)
    if not external_id:
        missing.insert(0, "external_id")
    if missing:
        raise Invalid(
            f"Con «source_version» hay que enviar también {', '.join(missing)}. "
            "Sin atributos es {}, y sin restringir, null.",
            code="incomplete_version",
        )


def _in_order(
    session: Session,
    base_id: uuid.UUID,
    external_id: str,
    document: Document | None,
    version: int | None,
) -> bool:
    """Falla si la carga llega tarde. ``True`` si es la misma versión que ya está."""
    removal = None if document else _removal(session, base_id, external_id)
    row = document or removal
    known = row.source_version if row else None
    if known is None:
        return False
    if version is None:
        raise Conflict(
            f"Este documento va por la versión {known}: envía «source_version».",
            code="version_required",
        )
    if version < known or (removal and version == known):
        raise _stale(known)
    if removal:
        session.delete(removal)
        session.flush()
    return version == known


def accept(session: Session, actor: Actor, base_id: uuid.UUID, incoming: Incoming) -> Accepted:
    """Guarda el original y encola su proceso. La versión anterior responde hasta que termine."""
    base = bases.get(session, actor, base_id)
    if not incoming.data:
        raise Invalid("El documento está vacío.", code="empty")
    limit = settings().max_upload_mb
    if len(incoming.data) > limit * 1024 * 1024:
        raise TooLarge(f"El documento supera {limit} MB.")
    filename = clean(PurePath(incoming.filename.replace("\\", "/")).name)[:255] or "documento"
    kind = media_type(filename, incoming.data, incoming.declared_type)
    sha256 = hashlib.sha256(incoming.data).hexdigest()
    principals = _principals(incoming.allowed_principals)
    external_id = incoming.external_id or None
    _require_whole(incoming, external_id)
    # Ya aquí: si el archivo no se puede leer, nadie más los revisará.
    filename = sensitive.mask_name(filename, base.sensitive)
    if incoming.title:
        incoming.title = sensitive.review(_title(incoming.title), base.sensitive)[0]
    title = _title(incoming.title or "") or _title(PurePath(filename).stem) or filename

    # Cuotas de capacidad antes del cerrojo del documento; el orden evita interbloqueos.
    guards = quotas.storage_guards(session, actor, base)
    # Dos cargas simultáneas de lo mismo no crean dos documentos.
    _lock(session, base.id, external_id or sha256)
    document, repeated = None, False
    if external_id:
        document = _by_external_id(session, base.id, external_id)
        repeated = _in_order(session, base.id, external_id, document, incoming.source_version)
    if document is not None or external_id is None:
        same = _same_content(session, base.id, sha256, document)
        if repeated and document is not None:
            told = (incoming.attributes, principals)
            if same is None or told != (document.attributes, document.allowed_principals):
                raise _stale(document.source_version or 0)
            # Ni siquiera lo que no cambia: después pudo editarse a mano.
            return Accepted(*same, None, duplicate=True)
        if same and not (external_id and _reads_differently(*same, incoming, title, filename)):
            found, version = same
            other = "allowed_principals" in incoming.sent and found.allowed_principals != principals
            if external_id is None and other:
                # Devolver el que hay diría que está protegido como se pidió, y no es así.
                raise Conflict(
                    f"El mismo contenido ya está en el documento {found.id} con otros permisos.",
                    code="duplicate_with_other_access",
                )
            if external_id:
                _apply(found, incoming, principals)
            return Accepted(found, version, None, duplicate=True)

    quotas.check_storage(
        session, guards, new_document=document is None, original_bytes=len(incoming.data)
    )
    if document is None:
        document = Document(
            organization_id=base.organization_id,
            created_by_key_id=actor.api_key_id,
            knowledge_base_id=base.id,
            external_id=external_id,
            title=title,
            source=incoming.source,
            source_uri=incoming.source_uri,
            attributes=incoming.attributes,
            allowed_principals=principals,
            source_version=incoming.source_version,
        )
        session.add(document)
        session.flush()
        audit.record(session, actor, "document.create", document.id, source=incoming.source)
    else:
        _apply(document, incoming, principals)
        if incoming.title:
            document.title = title
        document.status = "processing"
        audit.record(session, actor, "document.replace", document.id, source=incoming.source)
    number = session.scalar(
        select(func.coalesce(func.max(DocumentVersion.number), 0)).where(
            DocumentVersion.document_id == document.id
        )
    )
    version_id = uuid.uuid7()
    version = DocumentVersion(
        id=version_id,
        organization_id=base.organization_id,
        created_by_key_id=actor.api_key_id,
        document_id=document.id,
        number=(number or 0) + 1,
        sha256=sha256,
        size=len(incoming.data),
        filename=filename,
        media_type=kind,
        storage_key=files.key_for(base.organization_id, version_id),
        # Sin título explícito, se usará el del propio documento. Si no lo tiene, el que ya
        # había; con versión, el del archivo: lo de antes pudo no llegar todavía.
        info={"titled": bool(incoming.title)}
        | ({"name": title} if incoming.source_version is not None else {}),
    )
    session.add(version)
    session.flush()
    # Antes de confirmar: si falla, no queda una versión sin archivo. Si después falla la
    # confirmación, sobra un archivo, que ``kronrag verify`` encuentra.
    files.store().save(version.storage_key, incoming.data)
    return Accepted(document, version, _process(session, document, version))


def _reads_differently(
    document: Document, version: DocumentVersion, incoming: Incoming, title: str, filename: str
) -> bool:
    """El mismo contenido, pero con otro título, que se indexa, u otro nombre o formato."""
    if incoming.title and title != document.title:
        return True
    return incoming.source_version is not None and (
        bool(incoming.title) != version.info.get("titled") or filename != version.filename
    )


def _apply(document: Document, incoming: Incoming, principals: list[str] | None) -> None:
    whole = incoming.source_version is not None
    if whole:
        document.source_version = incoming.source_version
    # Con otra forma de carga, la dirección de antes ya no es de donde viene.
    if whole or "source_uri" in incoming.sent or document.source != incoming.source:
        document.source_uri = incoming.source_uri
    document.source = incoming.source
    if "attributes" in incoming.sent:
        document.attributes = incoming.attributes
    if "allowed_principals" in incoming.sent:
        document.allowed_principals = principals
    document.updated_at = now()


def _process(session: Session, document: Document, version: DocumentVersion) -> Job:
    payload = {"version_id": str(version.id)}
    return jobs.enqueue(
        session, document.organization_id, "ingest", payload, document.knowledge_base_id
    )


def latest_version(session: Session, document_id: uuid.UUID) -> DocumentVersion:
    return session.scalars(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == document_id)
        .order_by(DocumentVersion.number.desc())
        .limit(1)
    ).one()


def update(
    session: Session, actor: Actor, document_id: uuid.UUID, values: dict[str, Any]
) -> tuple[Document, Job | None]:
    """Permisos y metadatos cambian al momento. El título se indexa: exige procesar de nuevo."""
    document = get(session, actor, document_id, lock=True)
    if "allowed_principals" in values:
        document.allowed_principals = _principals(values["allowed_principals"])
    if values.get("attributes") is not None:
        document.attributes = values["attributes"]
    job = None
    title = _title(values.get("title") or "")
    if title:
        base = session.get_one(KnowledgeBase, document.knowledge_base_id)
        title = _title(sensitive.review(title, base.sensitive)[0])
    if title and title != document.title:
        document.title = title
        version = latest_version(session, document.id)
        version.info = {**version.info, "titled": True}
        job = _process(session, document, version)
    audit.record(session, actor, "document.update", document.id, fields=sorted(values))
    return document, job


def update_metadata_batch(
    session: Session, actor: Actor, base_id: uuid.UUID, changes: dict[str, dict[str, Any]]
) -> int:
    """Todos los documentos de una base, en una transacción y sin nuevos trabajos."""
    base = bases.get(session, actor, base_id)
    # Orden fijo de bloqueo para que dos lotes solapados no se bloqueen mutuamente.
    rows = list(
        session.scalars(
            select(Document)
            .where(
                Document.organization_id == actor.organization_id,
                Document.knowledge_base_id == base.id,
                Document.external_id.in_(changes),
            )
            .order_by(Document.id)
            .with_for_update()
        )
    )
    if len(rows) != len(changes):
        raise NotFound("No existen todos los documentos de esta base.")
    for document in rows:
        if document.external_id is None:
            raise NotFound("No existen todos los documentos de esta base.")
        values = changes[document.external_id]
        if "allowed_principals" in values:
            document.allowed_principals = _principals(values["allowed_principals"])
        if "attributes" in values:
            document.attributes = values["attributes"]
        # Solo identificador interno y nombres de campos, nunca sus valores.
        audit.record(session, actor, "document.update", document.id, fields=sorted(values))
    return len(rows)


def retry(session: Session, actor: Actor, document_id: uuid.UUID) -> Job:
    document = get(session, actor, document_id, lock=True)
    version = latest_version(session, document.id)
    if version.status != "failed":
        raise Conflict("La última versión no ha fallado.", code="not_failed")
    version.status, version.error, version.error_code = "queued", None, None
    document.status = "processing"
    audit.record(session, actor, "document.retry", document.id)
    return _process(session, document, version)


def remove(session: Session, actor: Actor, document_id: uuid.UUID) -> None:
    """Fragmentos y vectores desaparecen con esta transacción; el archivo, después."""
    _remove(session, actor, get(session, actor, document_id, lock=True))


def remove_in_order(
    session: Session, actor: Actor, base_id: uuid.UUID, external_id: str, version: int
) -> None:
    """Una baja que puede llegar antes que la carga a la que sustituye, y repetirse."""
    base = bases.get(session, actor, base_id)
    _lock(session, base.id, external_id)
    document = _by_external_id(session, base.id, external_id)
    if document is not None:
        if document.source_version is not None and version <= document.source_version:
            raise _stale(document.source_version)
        _remove(session, actor, document)
    removal = _removal(session, base.id, external_id)
    if removal is None:
        removal = DocumentRemoval(
            organization_id=base.organization_id,
            knowledge_base_id=base.id,
            external_hash=_hash(external_id),
            source_version=version,
        )
        session.add(removal)
    if version < removal.source_version:
        raise _stale(removal.source_version)
    removal.source_version = version


def _remove(session: Session, actor: Actor, document: Document) -> None:
    keys = list(
        session.scalars(
            select(DocumentVersion.storage_key).where(DocumentVersion.document_id == document.id)
        )
    )
    jobs.enqueue(session, document.organization_id, "purge", {"files": keys, "indexes": []})
    audit.record(session, actor, "document.delete", document.id)
    session.delete(document)


def download(address: str) -> Incoming:
    """Trae una URL. Cada salto se comprueba como el primero."""
    limit = settings().max_upload_mb * 1024 * 1024
    try:
        url = httpx.URL(address.strip())
        with net.client("source") as http:
            for _ in range(_MAX_REDIRECTS + 1):
                with http.stream("GET", url) as response:
                    if response.is_redirect:
                        following = url.join(response.headers["location"])
                        if url.scheme == "https" and following.scheme != "https":
                            raise BlockedAddress("La dirección redirige a una sin cifrar.")
                        url = following
                        continue
                    if response.status_code != 200:
                        raise Invalid(
                            f"La dirección respondió HTTP {response.status_code}.",
                            code="download_failed",
                        )
                    data = bytearray()
                    for part in response.iter_bytes():
                        data += part
                        if len(data) > limit:
                            raise TooLarge(f"La página supera {settings().max_upload_mb} MB.")
                    name = unquote(PurePath(url.path).name) or url.host
                    return Incoming(
                        data=bytes(data),
                        filename=name,
                        source="url",
                        declared_type=response.headers.get("content-type"),
                        source_uri=str(url),
                        sent={"source_uri"},
                    )
    except httpx.InvalidURL as error:
        raise Invalid("La dirección no es válida.") from error
    except httpx.HTTPError as error:
        raise Invalid("No se pudo descargar la dirección.", code="download_failed") from error
    raise Invalid("La dirección redirige demasiadas veces.", code="download_failed")
