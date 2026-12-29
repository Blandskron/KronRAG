"""La condición SQL de lo que se puede ver. La comparten todas las señales de recuperación."""

import json
from typing import Any

from kronrag.stores import Visibility

_OPERATORS = {"gt": ">", "gte": ">=", "lt": "<", "lte": "<="}


def condition(visibility: Visibility) -> tuple[str, dict[str, Any]]:
    """Condición sobre ``document d``. Los valores van siempre como parámetros."""
    clauses = ["d.organization_id = :organization_id"]
    values: dict[str, Any] = {"organization_id": visibility.organization_id}
    if visibility.principals:
        clauses.append(
            "(d.allowed_principals IS NULL OR d.allowed_principals && CAST(:principals AS text[]))"
        )
        values["principals"] = list(visibility.principals)
    else:
        clauses.append("d.allowed_principals IS NULL")
    if visibility.document_ids:
        clauses.append("d.id = ANY(CAST(:document_ids AS uuid[]))")
        values["document_ids"] = list(visibility.document_ids)
    if visibility.external_ids:
        clauses.append("d.external_id = ANY(CAST(:external_ids AS text[]))")
        values["external_ids"] = list(visibility.external_ids)
    for number, (field, rule) in enumerate(visibility.filters.items()):
        name = f"field_{number}"
        values[name] = field
        actual = f"(d.attributes -> CAST(:{name} AS text))"
        for operator, operand in rule.items():
            parameter = f"value_{number}_{operator}"
            values[parameter] = json.dumps(operand)
            wanted = f"CAST(:{parameter} AS jsonb)"
            if operator == "in":
                # Sirve igual si el atributo es un valor o una lista: basta que coincida uno.
                clauses.append(
                    f"({actual} <@ {wanted} OR EXISTS (SELECT 1 FROM jsonb_array_elements("  # noqa: S608
                    f"CASE jsonb_typeof({actual}) WHEN 'array' THEN {actual} ELSE '[]' END) e "
                    f"WHERE e <@ {wanted}))"
                )
            elif operator == "ne":
                clauses.append(f"{actual} IS DISTINCT FROM {wanted}")
            else:
                # jsonb ordena números con números y textos con textos: se exige el mismo tipo.
                clauses.append(
                    f"(jsonb_typeof({actual}) = jsonb_typeof({wanted}) "
                    f"AND {actual} {_OPERATORS[operator]} {wanted})"
                )
    return " AND ".join(clauses), values
