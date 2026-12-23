"""Filtros de metadatos: ``{"año": 2026}`` o ``{"año": {"gte": 2020, "lt": 2026}}``."""

from typing import Any

from kronrag.core.errors import Invalid

_SCALARS = (str, int, float, bool)
_RANGE = frozenset({"gt", "gte", "lt", "lte"})


def _scalar(value: object) -> bool:
    return isinstance(value, _SCALARS)


def parse(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Comprueba la forma. Un valor suelto significa «igual a»."""
    if len(raw) > 20:
        raise Invalid("Como mucho, 20 filtros.")
    parsed: dict[str, dict[str, Any]] = {}
    for field, rule in raw.items():
        if _scalar(rule):
            parsed[field] = {"in": [rule]}
            continue
        if not isinstance(rule, dict) or not rule:
            raise Invalid(f"El filtro «{field}» no es válido.")
        for operator, operand in rule.items():
            if operator == "in":
                fine = isinstance(operand, list) and 0 < len(operand) <= 100
                fine = fine and all(_scalar(item) for item in operand)
            elif operator in _RANGE:
                fine = _scalar(operand) and not isinstance(operand, bool)
            else:
                fine = operator == "ne" and _scalar(operand)
            if not fine:
                raise Invalid(f"El filtro «{field}» usa mal «{operator}».")
        parsed[field] = dict(rule)
    return parsed
