"""BM25 en SQL sobre ``tsvector`` (ADR-06).

Las estadísticas salen solo de lo que la consulta puede ver: ni la frecuencia de un término
revela que existe un documento restringido.
"""

import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from kronrag.core.text import codes
from kronrag.stores import Hit, Visibility
from kronrag.stores.visibility import condition

LANGUAGES = (
    "simple",
    "spanish",
    "english",
    "portuguese",
    "french",
    "german",
    "italian",
    "dutch",
)
_K1, _B = 1.2, 0.75


def terms_sql(value: str, language: str) -> str:
    """Expresión SQL que pasa ``value`` a raíces. La misma al indexar y al consultar."""
    if language not in LANGUAGES:
        raise ValueError(language)
    if language in ("spanish", "simple"):
        # Se escribe con y sin tildes: se quitan en los dos lados.
        value = f"unaccent({value})"
    if language == "spanish":
        # El algoritmo solo reconoce «-ción» con tilde: sin esto, «facturacion» y
        # «facturaciones» tendrían raíces distintas.
        value = f"regexp_replace({value}, '([cs])ion\\M', '\\1ión', 'gi')"
    return f"to_tsvector('{language}', {value})"


def search(
    session: Session,
    index_id: uuid.UUID,
    language: str,
    query: str,
    *,
    limit: int,
    visibility: Visibility,
) -> list[Hit]:
    visible, values = condition(visibility)
    rows = session.execute(
        text(
            f"""
            WITH wanted AS (
                SELECT lexeme FROM unnest({terms_sql("CAST(:query AS text)", language)})
            ), visible AS NOT MATERIALIZED (
                SELECT c.id, c.length, c.terms
                FROM chunk c JOIN document d ON d.id = c.document_id
                WHERE c.index_id = :index_id AND {visible}
            ), totals AS (
                SELECT count(*)::float AS n, greatest(avg(length), 1)::float AS mean FROM visible
            ), matches AS (
                -- Marca las raíces buscadas y descarta el resto antes de desplegarlas: hacerlo
                -- después cuesta diez veces más. Al indexar no se usan pesos.
                SELECT v.id, v.length, t.lexeme, cardinality(t.positions)::float AS tf
                FROM visible v, unnest(ts_filter(
                    setweight(v.terms, 'A', (SELECT array_agg(lexeme) FROM wanted)), '{{a}}'
                )) t
                WHERE v.terms @@ (SELECT string_agg(quote_literal(lexeme), ' | ')::tsquery
                                  FROM wanted)
            ), frequency AS (
                SELECT lexeme, count(*)::float AS df FROM matches GROUP BY lexeme
            )
            -- Se redondea porque el orden de las filas depende del plan, y sumar decimales en
            -- otro orden cambia el último dígito, y con él quién gana un empate.
            SELECT m.id, round(sum(
                ln(1 + (n - df + 0.5) / (df + 0.5))
                * tf * ({_K1} + 1) / (tf + {_K1} * (1 - {_B} + {_B} * m.length / mean))
            )::numeric, 9) AS score
            FROM matches m JOIN frequency USING (lexeme) CROSS JOIN totals
            GROUP BY m.id ORDER BY score DESC, m.id LIMIT :limit
            """  # noqa: S608
        ),
        {**values, "query": f"{query} {codes(query)}", "index_id": index_id, "limit": limit},
    )
    return [Hit(row.id, float(row.score)) for row in rows]
