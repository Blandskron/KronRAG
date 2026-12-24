"""Opciones de recuperación. Las de la petición mandan sobre las de la base."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Mode = Literal["hybrid", "semantic", "lexical"]


class RetrievalConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Mode = "hybrid"
    top_k: int = Field(default=8, ge=1, le=50)
    # Cuántos aporta cada señal antes de fusionar.
    candidates: int = Field(default=50, ge=1, le=200)
    rrf_k: int = Field(default=60, ge=1, le=1000)
    semantic_weight: float = Field(default=1.0, ge=0, le=10)
    lexical_weight: float = Field(default=1.0, ge=0, le=10)
    # Similitud coseno mínima de la señal semántica. Depende del modelo: se elige midiendo.
    min_similarity: float | None = Field(default=None, ge=-1, le=1)
    # Cuántos de los primeros vuelve a ordenar el modelo de la base. Con 0, ninguno.
    rerank: int = Field(default=0, ge=0, le=100)
