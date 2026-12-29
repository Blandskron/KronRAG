"""Etiquetas literales de evaluación: contrato compartido por API y CLI."""

from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


class PassageLabel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    external_id: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    char_start: int = Field(ge=0)
    char_end: int = Field(gt=0)
    text: Annotated[str, StringConstraints(min_length=1, max_length=8000)]

    @model_validator(mode="after")
    def _span(self) -> Self:
        if self.char_end - self.char_start != len(self.text):
            raise ValueError("El texto literal debe ocupar el intervalo indicado.")
        return self


def validate_labels(labels: list[PassageLabel], relevant: list[str]) -> None:
    spans = {(p.external_id, p.char_start, p.char_end) for p in labels}
    if len(spans) != len(labels):
        raise ValueError("Hay pasajes repetidos.")
    if any(p.external_id not in relevant for p in labels):
        raise ValueError("Los pasajes deben pertenecer a documentos de «relevant».")


Labels = Annotated[list[PassageLabel], Field(max_length=100)]
