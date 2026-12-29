"""Modelo de datos. Toda fila de cliente lleva ``organization_id`` y se consulta con ella."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

Json = dict[str, Any]


def now() -> datetime:
    return datetime.now(UTC)


class Vector(UserDefinedType[str]):
    """``vector`` de pgvector sin dimensión: cada índice tiene la suya."""

    cache_ok = True

    def get_col_spec(self, **_: object) -> str:
        return "vector"


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {  # noqa: RUF012
        Json: JSONB,
        list[str]: ARRAY(Text),
        datetime: DateTime(timezone=True),
        uuid.UUID: Uuid,
    }


class _Row(Base):
    __abstract__ = True

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid7)
    created_at: Mapped[datetime] = mapped_column(default=now)


class _Owned(_Row):
    __abstract__ = True

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization.id", ondelete="CASCADE"), index=True
    )


class Setting(Base):
    """Estado de la instalación: huella de la clave maestra y código del primer propietario."""

    __tablename__ = "setting"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class Throttle(Base):
    """Intentos fallidos por ventana, compartidos entre procesos."""

    __tablename__ = "throttle"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    count: Mapped[int] = mapped_column(Integer)
    expires_at: Mapped[datetime]


class Organization(_Row):
    __tablename__ = "organization"

    name: Mapped[str] = mapped_column(String(120), unique=True)
    # Días que se guardan consultas, trabajos y evaluaciones, y la actividad. Nulo: siempre.
    activity_days: Mapped[int | None]
    audit_days: Mapped[int | None]


class User(_Owned):
    __tablename__ = "user_account"

    email: Mapped[str] = mapped_column(String(254), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(Text)


class UserSession(_Row):
    __tablename__ = "user_session"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user_account.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime]


class ApiKey(_Owned):
    __tablename__ = "api_key"
    __table_args__ = (UniqueConstraint("organization_id", "external_id"),)
    external_id: Mapped[str | None] = mapped_column(String(500))

    name: Mapped[str] = mapped_column(String(120))
    prefix: Mapped[str] = mapped_column(String(16))
    secret_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scopes: Mapped[list[str]]
    # Nulo: todas las bases de la organización.
    knowledge_base_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(Uuid))
    expires_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
    last_used_at: Mapped[datetime | None]
    quota: Mapped[Json] = mapped_column(default=dict)


class Connection(_Owned):
    """Un modelo en un proveedor, con su credencial cifrada."""

    __tablename__ = "connection"
    __table_args__ = (
        UniqueConstraint("organization_id", "name"),
        CheckConstraint("kind IN ('embedding', 'chat', 'rerank')", name="kind"),
        CheckConstraint("boundary IN ('local', 'external')", name="boundary"),
    )

    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(16))
    base_url: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(String(200))
    secret: Mapped[bytes | None] = mapped_column(LargeBinary)
    # Lo declara quien administra: KronRAG no puede saber qué hay detrás de una dirección.
    boundary: Mapped[str] = mapped_column(String(16))
    # Solo embeddings. La dimensión la fija la primera prueba.
    dimensions: Mapped[int | None]
    options: Mapped[Json] = mapped_column(default=dict)


class IdentitySource(_Owned):
    """Un KronIAM que dice quién pregunta, con la credencial para consultarlo (ADR-22)."""

    __tablename__ = "identity_source"
    __table_args__ = (UniqueConstraint("organization_id", "name"),)

    name: Mapped[str] = mapped_column(String(120))
    issuer: Mapped[str] = mapped_column(Text)
    # Por dónde se alcanza desde aquí: puede ser una dirección interna.
    server_url: Mapped[str] = mapped_column(Text)
    client_id: Mapped[str] = mapped_column(String(200))
    secret: Mapped[bytes] = mapped_column(LargeBinary)
    audience: Mapped[str] = mapped_column(Text)
    # La organización de allí cuyas personas se admiten aquí.
    tenant: Mapped[str] = mapped_column(String(200))


class KnowledgeBase(_Owned):
    __tablename__ = "knowledge_base"
    __table_args__ = (
        UniqueConstraint("organization_id", "name"),
        UniqueConstraint("organization_id", "external_id"),
    )

    name: Mapped[str] = mapped_column(String(120))
    external_id: Mapped[str | None] = mapped_column(String(500))
    manager_key_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("api_key.id", ondelete="SET NULL"), index=True
    )
    description: Mapped[str] = mapped_column(Text, default="")
    language: Mapped[str] = mapped_column(String(32))
    embedding_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("connection.id", ondelete="RESTRICT")
    )
    chat_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("connection.id", ondelete="SET NULL")
    )
    rerank_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("connection.id", ondelete="RESTRICT")
    )
    chunking: Mapped[Json]
    # Copia de la versión publicada, para no buscarla en cada consulta.
    retrieval: Mapped[Json]
    retrieval_version: Mapped[int] = mapped_column(default=1)
    instructions: Mapped[str] = mapped_column(Text, default="")
    # Con ella, solo se consulta con el token de una persona.
    identity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("identity_source.id", ondelete="RESTRICT")
    )
    # Qué hacer con cada tipo de dato sensible. Los que no están, nada.
    sensitive: Mapped[Json] = mapped_column(default=dict)
    # Días que se guardan los documentos y las versiones sustituidas. Nulo: siempre.
    documents_days: Mapped[int | None]
    versions_days: Mapped[int | None]
    quota: Mapped[Json] = mapped_column(default=dict)


class QuotaWindow(_Owned):
    """Una ventana de ritmo por operación y recurso, sin datos de las peticiones."""

    __tablename__ = "quota_window"
    __table_args__ = (
        CheckConstraint("(api_key_id IS NULL) <> (knowledge_base_id IS NULL)", name="resource"),
        CheckConstraint("operation IN ('queries', 'uploads')", name="operation"),
        UniqueConstraint(
            "organization_id",
            "api_key_id",
            "knowledge_base_id",
            "operation",
            postgresql_nulls_not_distinct=True,
        ),
    )

    api_key_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("api_key.id", ondelete="CASCADE"), index=True
    )
    knowledge_base_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("knowledge_base.id", ondelete="CASCADE"), index=True
    )
    operation: Mapped[str] = mapped_column(String(16))
    count: Mapped[int]
    expires_at: Mapped[datetime]


class RetrievalVersion(_Owned):
    """Una configuración de búsqueda publicada. No cambia (ADR-19)."""

    __tablename__ = "retrieval_version"
    __table_args__ = (UniqueConstraint("knowledge_base_id", "number"),)

    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_base.id", ondelete="CASCADE")
    )
    number: Mapped[int]
    config: Mapped[Json]
    created_by: Mapped[str] = mapped_column(String(200))


class KnowledgeIndex(_Owned):
    """Configuración inmutable con la que se fragmentó y vectorizó (ADR-11)."""

    __tablename__ = "knowledge_index"
    __table_args__ = (
        UniqueConstraint("knowledge_base_id", "number"),
        Index(
            "uq_knowledge_index_active",
            "knowledge_base_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        CheckConstraint("status IN ('building', 'active', 'failed')", name="status"),
    )

    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_base.id", ondelete="CASCADE")
    )
    number: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    language: Mapped[str] = mapped_column(String(32))
    chunking: Mapped[Json]
    embedding_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("connection.id", ondelete="RESTRICT")
    )
    model: Mapped[str | None] = mapped_column(String(200))
    dimensions: Mapped[int | None]
    options: Mapped[Json] = mapped_column(default=dict)
    approximate: Mapped[bool] = mapped_column(default=False)
    error: Mapped[str | None] = mapped_column(Text)


class Document(_Owned):
    __tablename__ = "document"
    __table_args__ = (
        Index(
            "uq_document_external",
            "knowledge_base_id",
            "external_id",
            unique=True,
            postgresql_where=text("external_id IS NOT NULL"),
        ),
        Index("ix_document_attributes", "attributes", postgresql_using="gin"),
        CheckConstraint("status IN ('processing', 'ready', 'failed')", name="status"),
    )

    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_base.id", ondelete="CASCADE"), index=True
    )
    created_by_key_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("api_key.id", ondelete="SET NULL"), index=True
    )
    external_id: Mapped[str | None] = mapped_column(String(500))
    title: Mapped[str] = mapped_column(String(500))
    source: Mapped[str] = mapped_column(String(16))
    source_uri: Mapped[str | None] = mapped_column(Text)
    attributes: Mapped[Json] = mapped_column(default=dict)
    # Nulo: lo ve quien pueda consultar la base. Con valor: hace falta presentar uno.
    allowed_principals: Mapped[list[str] | None]
    # La de la aplicación, si la manda: una carga con otra menor o igual llega tarde.
    source_version: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), default="processing")
    # La que se consulta. Mientras se procesa otra, sigue siendo la anterior.
    current_version_id: Mapped[uuid.UUID | None]
    updated_at: Mapped[datetime] = mapped_column(default=now, onupdate=now)


class DocumentRemoval(_Owned):
    """Una baja con versión, para que una carga más vieja que llegue después no la deshaga."""

    __tablename__ = "document_removal"
    __table_args__ = (UniqueConstraint("knowledge_base_id", "external_hash"),)

    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_base.id", ondelete="CASCADE")
    )
    # La huella del ``external_id``: lo borrado no deja escrito cómo se llamaba.
    external_hash: Mapped[str] = mapped_column(String(64))
    source_version: Mapped[int] = mapped_column(BigInteger)


class DocumentVersion(_Owned):
    __tablename__ = "document_version"
    __table_args__ = (
        UniqueConstraint("document_id", "number"),
        Index("ix_document_version_sha256", "organization_id", "sha256"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document.id", ondelete="CASCADE"))
    created_by_key_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("api_key.id", ondelete="SET NULL"), index=True
    )
    number: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(BigInteger)
    filename: Mapped[str] = mapped_column(String(255))
    media_type: Mapped[str] = mapped_column(String(120))
    storage_key: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="queued")
    error_code: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str | None] = mapped_column(Text)
    # Texto extraído: los fragmentos son trozos literales suyos (ADR-08).
    text: Mapped[str | None] = mapped_column(Text, deferred=True)
    pages: Mapped[int | None]
    info: Mapped[Json] = mapped_column(default=dict)
    # Reglas con las que se procesó y qué se encontró: tipo y posición, nunca el valor.
    rules: Mapped[Json] = mapped_column(default=dict)
    sensitive: Mapped[Json] = mapped_column(default=dict)


class Chunk(_Owned):
    __tablename__ = "chunk"
    __table_args__ = (
        UniqueConstraint("index_id", "version_id", "ordinal"),
        UniqueConstraint("lexical_number"),
        Index("ix_chunk_terms", "terms", postgresql_using="gin"),
    )

    index_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_index.id", ondelete="CASCADE")
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document.id", ondelete="CASCADE"), index=True
    )
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document_version.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int]
    text: Mapped[str] = mapped_column(Text)
    context: Mapped[str] = mapped_column(Text, default="")
    headings: Mapped[list[str]]
    char_start: Mapped[int]
    char_end: Mapped[int]
    page_start: Mapped[int | None]
    page_end: Mapped[int | None]
    terms: Mapped[str] = mapped_column(TSVECTOR)
    length: Mapped[int]
    lexical_number: Mapped[int] = mapped_column(BigInteger, Identity(always=True))


class LexicalDocument(Base):
    """Estado derivado por documento e índice; no guarda una copia de la ACL."""

    __tablename__ = "lexical_document"
    __table_args__ = (
        Index("ix_lexical_document_document", "document_id"),
        Index("ix_lexical_document_index", "index_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization.id", ondelete="CASCADE"), primary_key=True
    )
    index_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_index.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document.id", ondelete="CASCADE"), primary_key=True
    )
    ready: Mapped[bool]
    n: Mapped[int] = mapped_column(BigInteger)
    total_length: Mapped[int] = mapped_column(BigInteger)


class LexicalPosting(Base):
    """Bloque de números (int64), longitudes y frecuencias (int32), en big-endian."""

    __tablename__ = "lexical_posting"
    __table_args__ = (
        ForeignKeyConstraint(
            ("organization_id", "index_id", "document_id"),
            (
                "lexical_document.organization_id",
                "lexical_document.index_id",
                "lexical_document.document_id",
            ),
            ondelete="CASCADE",
        ),
        Index("ix_lexical_posting_document", "organization_id", "index_id", "document_id"),
        CheckConstraint("df > 0 AND octet_length(data) = df * 16", name="packed_size"),
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    index_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    lexeme: Mapped[str] = mapped_column(Text, primary_key=True)
    document_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    df: Mapped[int] = mapped_column(BigInteger)
    data: Mapped[bytes] = mapped_column(LargeBinary)


class ChunkVector(Base):
    """Tabla del adaptador pgvector. Nadie más la consulta."""

    __tablename__ = "chunk_vector"

    chunk_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chunk.id", ondelete="CASCADE"), primary_key=True
    )
    index_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_index.id", ondelete="CASCADE"), index=True
    )
    embedding: Mapped[str] = mapped_column(Vector)


class Job(_Owned):
    __tablename__ = "job"
    __table_args__ = (
        Index("ix_job_next", "run_after", postgresql_where=text("status IN ('queued', 'running')")),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')", name="status"
        ),
    )

    kind: Mapped[str] = mapped_column(String(32))
    payload: Mapped[Json]
    knowledge_base_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("knowledge_base.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(16), default="queued")
    attempts: Mapped[int] = mapped_column(default=0)
    progress: Mapped[Json] = mapped_column(default=dict)
    run_after: Mapped[datetime] = mapped_column(default=now)
    locked_until: Mapped[datetime | None]
    # Cambia en cada intento: quien perdió el arrendamiento ya no puede escribir.
    lease: Mapped[uuid.UUID | None]
    error_code: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None]


class JobDispatch(_Owned):
    """Último turno concedido a cada base; los trabajos de sistema tienen su propio turno."""

    __tablename__ = "job_dispatch"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "knowledge_base_id", postgresql_nulls_not_distinct=True
        ),
    )

    knowledge_base_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("knowledge_base.id", ondelete="CASCADE"), index=True
    )
    last_claimed_at: Mapped[datetime]


class EvaluationSet(_Owned):
    """Preguntas con los documentos que las responden, para una base."""

    __tablename__ = "evaluation_set"
    __table_args__ = (UniqueConstraint("knowledge_base_id", "name"),)

    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_base.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(120))


class EvaluationSetVersion(_Owned):
    """No cambia una vez creada."""

    __tablename__ = "evaluation_set_version"
    __table_args__ = (UniqueConstraint("set_id", "number"),)

    set_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evaluation_set.id", ondelete="CASCADE"))
    number: Mapped[int]
    size: Mapped[int]
    cases: Mapped[list[Json]] = mapped_column(JSONB)


class EvaluationRun(_Owned):
    __tablename__ = "evaluation_run"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="status"),
    )

    knowledge_base_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("knowledge_base.id", ondelete="CASCADE"), index=True
    )
    set_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluation_set.id", ondelete="CASCADE"), index=True
    )
    version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluation_set_version.id", ondelete="CASCADE"), index=True
    )
    label: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(16), default="queued")
    error: Mapped[str | None] = mapped_column(Text)
    k: Mapped[int]
    # Copias: ni cambiar la base ni reindexar alteran con qué se midió.
    retrieval: Mapped[Json]
    # La publicada, si se midió esa. Sin número, era una prueba.
    retrieval_version: Mapped[int | None]
    index: Mapped[Json]
    # Modelo que respondió, juez y sus controles. Nulo: solo se midió la búsqueda.
    answers: Mapped[Json | None]
    done: Mapped[int] = mapped_column(default=0)
    total: Mapped[int]
    metrics: Mapped[Json] = mapped_column(default=dict)
    usage: Mapped[Json] = mapped_column(default=dict)
    unknown: Mapped[list[str]] = mapped_column(default=list)
    # Una entrada por pregunta, en el orden del conjunto.
    results: Mapped[list[Json]] = mapped_column(JSONB, default=list)
    finished_at: Mapped[datetime | None]


class QueryRecord(_Owned):
    """Una consulta, sin su texto: no se guarda qué pregunta nadie."""

    __tablename__ = "query_record"
    __table_args__ = (Index("ix_query_record_recent", "organization_id", "created_at"),)

    kind: Mapped[str] = mapped_column(String(16))
    knowledge_base_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid))
    mode: Mapped[str] = mapped_column(String(16))
    # Por base: qué versión de la configuración, y si la petición la cambió.
    configurations: Mapped[list[Json]] = mapped_column(JSONB, default=list)
    results: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    milliseconds: Mapped[int]
    usage: Mapped[Json] = mapped_column(default=dict)


class AuditEvent(_Owned):
    __tablename__ = "audit_event"

    actor: Mapped[str] = mapped_column(String(200))
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str] = mapped_column(String(200))
    detail: Mapped[Json] = mapped_column(default=dict)
