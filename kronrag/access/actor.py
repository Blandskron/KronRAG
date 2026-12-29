"""Quién llama y qué puede. Una sola decisión, que deniega por defecto."""

import uuid
from dataclasses import dataclass
from typing import Literal, get_args

from kronrag.core.errors import Forbidden, NotFound

Scope = Literal["search", "answers", "documents:read", "documents:write", "bases:manage", "admin"]
SCOPES: frozenset[str] = frozenset(get_args(Scope))


@dataclass(frozen=True, slots=True)
class Actor:
    organization_id: uuid.UUID
    # Para auditoría: «user:<id>», «key:<id>» o «system».
    label: str
    scopes: frozenset[str]
    # None: todas las bases de su organización.
    knowledge_bases: frozenset[uuid.UUID] | None = None
    name: str = ""
    manager_key_id: uuid.UUID | None = None
    api_key_id: uuid.UUID | None = None

    def require(self, scope: Scope) -> None:
        if scope not in self.scopes:
            raise Forbidden(f"Hace falta el alcance «{scope}».", code="missing_scope")

    def sees(self, knowledge_base_id: uuid.UUID) -> bool:
        return self.knowledge_bases is None or knowledge_base_id in self.knowledge_bases

    def require_base(self, knowledge_base_id: uuid.UUID) -> None:
        # 404 y no 403: no se confirma que exista.
        if not self.sees(knowledge_base_id):
            raise NotFound("No existe esa base de conocimiento.")

    def require_all_bases(self) -> None:
        """Lo que afecta a toda la organización no lo hace una clave limitada a unas bases."""
        if self.knowledge_bases is not None:
            raise Forbidden("Esta clave está limitada a unas bases.", code="restricted_key")
