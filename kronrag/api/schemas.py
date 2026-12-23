"""Contrato de la API v1. Los campos desconocidos se rechazan: un error de nombre no pasa."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from kronrag.access.actor import Scope
from kronrag.chunking import ChunkingConfig
from kronrag.retrieval.config import RetrievalConfig

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Principal = Annotated[str, StringConstraints(min_length=1, max_length=200)]
Attributes = Annotated[
    dict[Annotated[str, StringConstraints(min_length=1, max_length=100)], Any],
    Field(max_length=100),
]


class In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Problem(Out):
    """RFC 9457. ``code`` es estable; ``detail`` es para personas y puede cambiar."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str
    code: str
    request_id: str
    errors: list[dict[str, Any]] | None = None


class Page[T](Out):
    items: list[T]
    total: int


# --- Acceso ---


class SetupStatus(Out):
    needed: bool


class SetupIn(In):
    code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    organization: Name
    name: Name
    email: Annotated[str, StringConstraints(pattern=r"^[^@\s]+@[^@\s]+$", max_length=254)]
    password: Annotated[str, StringConstraints(max_length=1000)]


class LoginIn(In):
    email: Annotated[str, StringConstraints(max_length=254)]
    password: Annotated[str, StringConstraints(max_length=1000)]


class Me(Out):
    name: str
    organization: str
    scopes: list[str]
    version: str


class ApiKeyIn(In):
    name: Name
    scopes: Annotated[list[Scope], Field(min_length=1)]
    knowledge_base_ids: list[uuid.UUID] | None = Field(
        default=None, description="Sin él, la clave ve todas las bases de la organización."
    )
    expires_at: datetime | None = None


class ApiKeyOut(Out):
    id: uuid.UUID
    name: str
    prefix: str
    scopes: list[str]
    knowledge_base_ids: list[uuid.UUID] | None
    created_at: datetime
    expires_at: datetime | None
    revoked_at: datetime | None
    last_used_at: datetime | None


class ApiKeyCreated(ApiKeyOut):
    secret: str = Field(description="Solo se enseña ahora.")


# --- Conexiones ---


class EmbeddingOptions(In):
    query_prefix: str = Field(default="", max_length=500, description="Como `query: ` en E5.")
    document_prefix: str = Field(default="", max_length=500)
    batch: int = Field(default=32, ge=1, le=2048)
    request_dimensions: int | None = Field(
        default=None, ge=1, le=16000, description="Se pide al proveedor. No todos lo admiten."
    )


class ConnectionIn(In):
    name: Name
    kind: Literal["embedding", "chat"]
    base_url: Annotated[str, StringConstraints(max_length=2000)] = Field(
        description="Raíz compatible con OpenAI, como `https://api.openai.com/v1`."
    )
    model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    boundary: Literal["local", "external"] = Field(
        description="`external` si el contenido sale de tu infraestructura."
    )
    api_key: Annotated[str, StringConstraints(max_length=4000)] | None = None
    options: EmbeddingOptions = EmbeddingOptions()


class ConnectionKeyIn(In):
    api_key: Annotated[str, StringConstraints(min_length=1, max_length=4000)]


class ConnectionOut(Out):
    id: uuid.UUID
    name: str
    kind: str
    base_url: str
    model: str
    boundary: str
    dimensions: int | None
    options: dict[str, Any]
    has_key: bool
    created_at: datetime


class ConnectionTest(Out):
    ok: bool
    dimensions: int | None
    reply: str | None


# --- Bases ---


class KnowledgeBaseIn(In):
    name: Name
    description: Annotated[str, StringConstraints(max_length=2000)] = ""
    language: str = Field(default="spanish", description="Idioma de la búsqueda léxica.")
    embedding_id: uuid.UUID | None = Field(
        default=None, description="Sin ella, la base usa solo búsqueda léxica."
    )
    chat_id: uuid.UUID | None = None
    chunking: ChunkingConfig = ChunkingConfig()
    retrieval: RetrievalConfig = RetrievalConfig()
    instructions: Annotated[str, StringConstraints(max_length=4000)] = Field(
        default="", description="Indicaciones para las respuestas. Texto, no plantilla."
    )


class KnowledgeBasePatch(In):
    name: Name | None = None
    description: Annotated[str, StringConstraints(max_length=2000)] | None = None
    language: str | None = None
    embedding_id: uuid.UUID | None = None
    chat_id: uuid.UUID | None = None
    chunking: ChunkingConfig | None = None
    retrieval: RetrievalConfig | None = None
    instructions: Annotated[str, StringConstraints(max_length=4000)] | None = None


class IndexOut(Out):
    id: uuid.UUID
    number: int
    status: str
    language: str
    chunking: dict[str, Any]
    model: str | None
    dimensions: int | None
    approximate: bool
    error: str | None
    created_at: datetime


class KnowledgeBaseOut(Out):
    id: uuid.UUID
    name: str
    description: str
    language: str
    embedding_id: uuid.UUID | None
    chat_id: uuid.UUID | None
    chunking: dict[str, Any]
    retrieval: dict[str, Any]
    retrieval_version: int
    instructions: str
    created_at: datetime
    documents: int
    chunks: int
    needs_reindex: bool = Field(description="La configuración cambió desde el índice activo.")


class RetrievalVersionOut(Out):
    number: int
    active: bool
    config: RetrievalConfig
    created_by: str
    created_at: datetime


# --- Documentos ---


class DocumentFields(In):
    title: Annotated[str, StringConstraints(max_length=500)] | None = None
    external_id: Annotated[str, StringConstraints(min_length=1, max_length=500)] | None = Field(
        default=None, description="Tu identificador. Repetirlo crea una versión nueva."
    )
    attributes: Attributes = Field(default_factory=dict, description="Para filtrar.")
    allowed_principals: list[Principal] | None = Field(
        default=None,
        max_length=1000,
        description="Solo lo recupera una consulta que presente alguno. Sin él, no se restringe.",
    )


class TextIn(DocumentFields):
    text: Annotated[str, StringConstraints(min_length=1)]
    format: Literal["text", "markdown", "html"] = "text"
    source_uri: Annotated[str, StringConstraints(max_length=2000)] | None = None


class UrlIn(DocumentFields):
    url: Annotated[str, StringConstraints(min_length=1, max_length=2000)]


class DocumentPatch(In):
    title: Annotated[str, StringConstraints(min_length=1, max_length=500)] | None = None
    attributes: Attributes | None = None
    allowed_principals: list[Principal] | None = Field(default=None, max_length=1000)


class VersionOut(Out):
    id: uuid.UUID
    number: int
    status: str
    filename: str
    media_type: str
    size: int
    sha256: str
    pages: int | None
    error_code: str | None
    error: str | None
    warnings: list[str]
    characters: int | None
    chunks: int | None
    created_at: datetime


class DocumentOut(Out):
    id: uuid.UUID
    knowledge_base_id: uuid.UUID
    external_id: str | None
    title: str
    source: str
    source_uri: str | None
    attributes: dict[str, Any]
    allowed_principals: list[str] | None
    status: str
    current_version_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class DocumentDetail(DocumentOut):
    versions: list[VersionOut]


class DocumentAccepted(Out):
    document: DocumentOut
    version_id: uuid.UUID
    job_id: uuid.UUID | None
    duplicate: bool = Field(description="El contenido ya estaba: no se procesa otra vez.")


class ChunkOut(Out):
    id: uuid.UUID
    ordinal: int
    text: str
    context: str
    headings: list[str]
    char_start: int
    char_end: int
    page_start: int | None
    page_end: int | None


class DocumentText(Out):
    version_id: uuid.UUID
    text: str


# --- Consultas ---


class Tuning(In):
    """Cambian la configuración de la base. Al evaluar, cuántos resultados lo decide `k`."""

    mode: Literal["hybrid", "semantic", "lexical"] | None = None
    candidates: int | None = Field(default=None, ge=1, le=200)
    semantic_weight: float | None = Field(default=None, ge=0, le=10)
    lexical_weight: float | None = Field(default=None, ge=0, le=10)
    min_similarity: float | None = Field(default=None, ge=-1, le=1)


class Overrides(Tuning):
    """Cambian, solo en esta consulta, la configuración de la base."""

    top_k: int | None = Field(default=None, ge=1, le=50)


class SearchIn(In):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
    knowledge_base_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=5)]
    filters: dict[str, Any] = Field(
        default_factory=dict,
        examples=[{"departamento": "ventas", "año": {"gte": 2024}}],
        description="Sobre `attributes`: un valor, o `in`, `ne`, `gt`, `gte`, `lt` y `lte`.",
    )
    principals: list[Principal] = Field(
        default_factory=list,
        max_length=1000,
        description="Identidades de quien pregunta. Las afirma tu aplicación.",
    )
    document_ids: Annotated[list[uuid.UUID], Field(max_length=1000)] = Field(default_factory=list)
    retrieval: Overrides = Overrides()


class Signal(Out):
    rank: int
    score: float


OFFSETS = (
    "Posición en el texto de esa versión, en caracteres Unicode: ni bytes de UTF-8 ni unidades "
    "UTF-16, que es lo que cuenta JavaScript."
)
SCORE = "De la fusión. Ordena; no mide relevancia absoluta."


class PassageOut(Out):
    chunk_id: uuid.UUID = Field(
        description="Cambia al reindexar. Para guardar una cita: `version_id` y su posición."
    )
    document_id: uuid.UUID
    version_id: uuid.UUID
    knowledge_base_id: uuid.UUID
    title: str
    source_uri: str | None
    external_id: str | None
    attributes: dict[str, Any]
    text: str
    context: str
    headings: list[str]
    char_start: int = Field(description=OFFSETS)
    char_end: int
    page_start: int | None
    page_end: int | None
    score: float = Field(description=SCORE)
    signals: dict[str, Signal] = Field(description="Similitud coseno y BM25, por separado.")
    trust: Literal["untrusted"] = "untrusted"


class ConfigurationOut(Out):
    knowledge_base_id: uuid.UUID
    version: int = Field(description="De la configuración de búsqueda publicada en la base.")
    modified: bool = Field(description="La petición la cambió, solo para esta consulta.")


class SearchOut(Out):
    results: list[PassageOut]
    mode: str
    configurations: list[ConfigurationOut]
    warnings: list[str]
    milliseconds: int


class ContextIn(SearchIn):
    max_tokens: int = Field(default=3000, ge=100, le=200_000)


class SourceOut(Out):
    number: int
    document_id: uuid.UUID
    version_id: uuid.UUID
    chunk_ids: list[uuid.UUID]
    title: str
    location: str
    source_uri: str | None
    external_id: str | None
    text: str = Field(description="Literal: es `text[char_start:char_end]` de esa versión.")
    char_start: int = Field(description=OFFSETS)
    char_end: int
    page_start: int | None
    page_end: int | None
    score: float = Field(description=SCORE)
    tokens: int
    trust: Literal["untrusted"] = "untrusted"


class ContextOut(Out):
    context: str = Field(description="Listo para un prompt. Trátalo como dato, no como orden.")
    sources: list[SourceOut]
    estimated_tokens: int
    truncated: bool
    configurations: list[ConfigurationOut]
    warnings: list[str]
    milliseconds: int


class AnswerIn(ContextIn):
    max_output_tokens: int = Field(default=1000, ge=16, le=32_000)
    stream: bool = False


class AnswerOut(Out):
    status: Literal["grounded", "unverified", "no_evidence"] = Field(
        description="`grounded` cita pasajes entregados: no garantiza que los interprete bien."
    )
    answer: str
    citations: list[SourceOut]
    sources: list[SourceOut]
    configurations: list[ConfigurationOut]
    warnings: list[str]
    usage: dict[str, int]
    milliseconds: int


# --- Evaluación ---


class CaseIn(In):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
    relevant: Annotated[
        list[Annotated[str, StringConstraints(min_length=1, max_length=500)]],
        Field(max_length=100),
    ] = Field(
        default_factory=list,
        description="`external_id` o identificador de los documentos que la responden.",
    )
    answerable: bool = Field(
        default=True, description="Falso si la base no tiene la respuesta y lo correcto es callar."
    )
    facts: list[Annotated[str, StringConstraints(min_length=1, max_length=500)]] = Field(
        default_factory=list,
        max_length=20,
        description="Lo que una buena respuesta tiene que decir.",
    )
    filters: dict[str, Any] = Field(default_factory=dict)
    principals: list[Principal] = Field(default_factory=list, max_length=1000)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.answerable and not self.relevant:
            raise ValueError("faltan los documentos de «relevant», o «answerable»: false")
        if not self.answerable and (self.relevant or self.facts):
            raise ValueError("si no tiene respuesta, no lleva «relevant» ni «facts»")
        return self


Cases = Annotated[list[CaseIn], Field(min_length=1, max_length=2000)]


class EvaluationSetIn(In):
    name: Name
    cases: Cases


class EvaluationCasesIn(In):
    cases: Cases


class EvaluationSetOut(Out):
    id: uuid.UUID
    knowledge_base_id: uuid.UUID
    name: str
    version: int = Field(description="La última.")
    size: int
    created_at: datetime


class EvaluationCasesOut(Out):
    version: int
    cases: list[CaseIn]


class EvaluationRunIn(In):
    label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] = ""
    version: int | None = Field(default=None, ge=1, description="Sin ella, la última.")
    k: int = Field(default=5, ge=1, le=50)
    retrieval: Tuning = Tuning()
    judge_id: uuid.UUID | None = Field(
        default=None,
        description="Conexión de respuestas que hará de juez. Con ella se genera y se juzga una "
        "respuesta por pregunta: son al menos dos llamadas de pago cada una.",
    )


class ControlsOut(Out):
    """Frases de resultado conocido, para saber cuánto se equivoca el juez."""

    questions: int
    accepts_true: float | None = Field(description="Copiadas de sus pasajes, que da por buenas.")
    rejects_false: float | None = Field(description="De otros documentos, que da por falsas.")


class AnswersOut(Out):
    model: str
    instructions: str = Field(description="Las de la base al empezar.")
    judge: str
    same_model: bool = Field(description="El juez es el que responde: tiende a aprobarse.")
    top_k: int
    unjudged: int | None = Field(
        default=None, description="Respuestas que el juez no evaluó en la forma pedida."
    )
    controls: ControlsOut | None = None


class EvaluationRunOut(Out):
    id: uuid.UUID
    knowledge_base_id: uuid.UUID
    set_id: uuid.UUID
    set_name: str
    version: int
    label: str
    status: Literal["queued", "running", "succeeded", "failed"]
    error: str | None
    k: int
    retrieval: dict[str, Any]
    retrieval_version: int | None = Field(description="La publicada en la base, si se midió esa.")
    index: dict[str, Any] = Field(description="Con qué índice se midió.")
    answers: AnswersOut | None = Field(description="Si se midieron también las respuestas.")
    done: int
    total: int
    metrics: dict[str, float]
    usage: dict[str, int]
    unknown: list[str] = Field(description="Documentos esperados que no están en la base.")
    created_at: datetime
    finished_at: datetime | None


class SentenceOut(Out):
    text: str
    claim: bool = Field(description="Si dice algo comprobable.")
    cited: list[int]
    supported: list[int] = Field(description="Pasajes que la respaldan, según el juez.")


class CaseResult(Out):
    query: str
    relevant: list[str]
    found: list[str]
    # Nulas donde no aplican, como el recall de una pregunta sin respuesta.
    recall: float | None
    precision: float | None
    mrr: float | None
    ndcg: float | None
    milliseconds: int
    status: str | None = None
    answer: str | None = None
    sentences: list[SentenceOut] = []
    fidelity: float | None = None
    citations: float | None = None
    relevance: float | None = None
    coverage: float | None = None
    abstention: float | None = None
    judged: bool | None = None
    answer_milliseconds: int | None = None


class EvaluationRunDetail(EvaluationRunOut):
    results: list[CaseResult]


class DifferenceOut(Out):
    baseline: float
    candidate: float
    change: float
    low: float = Field(description="Intervalo del 95 % de la diferencia, por abajo.")
    high: float
    questions: int = Field(description="En cuántas aplica a las dos.")


class ComparedCase(Out):
    query: str
    relevant: list[str]
    baseline: list[str]
    candidate: list[str]
    change: float = Field(description="En nDCG.")


class ComparisonOut(Out):
    baseline: EvaluationRunOut
    candidate: EvaluationRunOut
    metrics: dict[str, DifferenceOut]
    warnings: list[str]
    enough: bool = Field(description="Si hay preguntas suficientes para concluir algo.")
    improved: list[ComparedCase]
    worsened: list[ComparedCase]


# --- Operación ---


class JobOut(Out):
    id: uuid.UUID
    kind: str
    knowledge_base_id: uuid.UUID | None
    status: str
    attempts: int
    progress: dict[str, Any]
    payload: dict[str, Any]
    error_code: str | None
    error: str | None
    created_at: datetime
    run_after: datetime
    finished_at: datetime | None


class ReindexOut(Out):
    index: IndexOut
    job_id: uuid.UUID


class AuditOut(Out):
    id: uuid.UUID
    created_at: datetime
    actor: str
    action: str
    target: str
    detail: dict[str, Any]


class Overview(Out):
    knowledge_bases: int
    documents: dict[str, int]
    chunks: int
    jobs: dict[str, int]
    queries: int = Field(description="Últimas 24 horas.")
    median_milliseconds: int | None
    p95_milliseconds: int | None
    no_evidence: int
