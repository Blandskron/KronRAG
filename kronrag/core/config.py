"""Configuración por variables de entorno ``KRONRAG_*``. Sin secretos por defecto.

Las de trazas usan los nombres comunes de OpenTelemetry, que ya conoce quien las usa.
"""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="KRONRAG_", extra="ignore")

    database_url: SecretStr = SecretStr("")
    # Archivos originales y, si no se monta aparte, la clave maestra.
    data_dir: Path = Path("data")
    master_key_file: Path | None = None
    # El modelo de embeddings incluido. En la imagen ya está.
    models_dir: Path = Path("models")
    public_url: str = "http://localhost:8060"
    host: str = "127.0.0.1"
    port: int = 8060
    role: Literal["all", "api", "worker"] = "all"
    workers: Annotated[int, Field(ge=1, le=32)] = 2

    # Redes privadas a las que sí se puede salir, como «ollama:11434». Una lista por propósito:
    # permitir un modelo local no permite que un documento lea la red interna.
    private_providers: Annotated[frozenset[str], NoDecode] = frozenset()
    private_sources: Annotated[frozenset[str], NoDecode] = frozenset()
    private_identities: Annotated[frozenset[str], NoDecode] = frozenset()

    # Dónde van los archivos originales. Sin contenedor, en el volumen.
    s3_bucket: str = ""
    # Vacía: la de AWS para esa región.
    s3_endpoint: str = ""
    s3_region: str = "us-east-1"
    s3_access_key_id: str = ""
    s3_secret_access_key: SecretStr = SecretStr("")
    s3_prefix: str = ""

    max_upload_mb: Annotated[int, Field(ge=1, le=2048)] = 50
    max_document_chars: Annotated[int, Field(ge=1000)] = 20_000_000
    extraction_timeout: Annotated[int, Field(ge=1)] = 120
    extraction_memory_mb: Annotated[int, Field(ge=256)] = 1024
    provider_timeout: Annotated[int, Field(ge=1)] = 60
    # Más corto: pasado ese tiempo, la consulta responde sin reordenar.
    rerank_timeout: Annotated[int, Field(ge=1)] = 10

    job_attempts: Annotated[int, Field(ge=1, le=20)] = 5
    job_lease: Annotated[int, Field(ge=5)] = 60
    # Fragmentos a partir de los que un índice pasa de búsqueda exacta a HNSW (ADR-05).
    hnsw_threshold: Annotated[int, Field(ge=1)] = 10_000

    session_hours: Annotated[int, Field(ge=1, le=720)] = 12
    # Sin él, /metrics no existe.
    metrics_token: SecretStr = SecretStr("")
    # Adónde se envían las trazas, como «http://collector:4318». Vacío: no hay trazas.
    otlp_endpoint: str = Field("", validation_alias="OTEL_EXPORTER_OTLP_ENDPOINT")
    # «nombre=valor», separados por comas.
    otlp_headers: SecretStr = Field(SecretStr(""), validation_alias="OTEL_EXPORTER_OTLP_HEADERS")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @field_validator("private_providers", "private_sources", "private_identities", mode="before")
    @classmethod
    def _split(cls, value: object) -> object:
        if isinstance(value, str):
            return frozenset(part.strip().lower() for part in value.split(",") if part.strip())
        return value

    @property
    def secure_cookies(self) -> bool:
        return self.public_url.startswith("https://")

    @property
    def s3_address(self) -> str:
        return self.s3_endpoint or f"https://s3.{self.s3_region}.amazonaws.com"

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "files"


@lru_cache
def settings() -> Settings:
    return Settings()
