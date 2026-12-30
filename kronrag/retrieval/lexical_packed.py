"""BM25 vectorizado sobre bloques visibles de una misma instantánea."""

import math
import uuid
from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np
from sqlalchemy import text
from sqlalchemy.orm import Session

from kronrag.core.text import codes
from kronrag.retrieval import lexical
from kronrag.stores import Hit, Visibility
from kronrag.stores.visibility import condition

# Límite por consulta, no por número máximo de identificador. Si se excede, SQL exacto.
MAX_OCCURRENCES = 1_000_000
MAX_CANDIDATES = 100_000
_RECORD = np.dtype([("number", ">i8"), ("length", ">i4"), ("tf", ">i4")])


@dataclass(frozen=True, slots=True)
class Block:
    n: int
    mean: float
    df: int
    data: bytes


def score_candidates(blocks: Iterable[Block], limit: int) -> list[tuple[int, float]] | None:
    """None pide la ruta exacta; una lista vacía es un resultado sin coincidencias."""
    numbers: list[np.ndarray] = []
    weights: list[np.ndarray] = []
    count = 0
    for block in blocks:
        count += block.df
        if (
            count > MAX_OCCURRENCES
            or not 0 < block.df <= block.n
            or not math.isfinite(block.mean)
            or block.mean < 1
            or len(block.data) != block.df * _RECORD.itemsize
        ):
            return None
        rows = np.frombuffer(block.data, dtype=_RECORD)
        if np.any(rows["number"] < 1) or np.any(rows["length"] < 0) or np.any(rows["tf"] < 0):
            return None
        tf = rows["tf"].astype(np.float64)
        length = rows["length"].astype(np.float64)
        idf = math.log(1 + (block.n - block.df + 0.5) / (block.df + 0.5))
        numbers.append(rows["number"].astype(np.int64))
        weights.append(idf * tf * 2.2 / (tf + 1.2 * (1 - 0.75 + 0.75 * length / block.mean)))
    if not numbers or limit < 1:
        return []
    ids = np.concatenate(numbers)
    contributions = np.concatenate(weights)
    first, last = int(ids.min()), int(ids.max())
    if last - first < count:
        # Caso denso: la memoria depende de las ocurrencias, no del máximo ID.
        scores = np.bincount(ids - first, weights=contributions)
        keys = np.arange(scores.size, dtype=np.int64) + first
        # Un término con posiciones vacías puede puntuar cero; no descartar esos IDs.
        present = np.unique(ids - first)
    else:
        keys, inverse = np.unique(ids, return_inverse=True)
        scores = np.bincount(inverse, weights=contributions)
        present = np.arange(keys.size)
    if present.size > limit:
        kth = float(np.partition(scores[present], -limit)[-limit])
        # No recortar a ciegas: todos los potenciales empates a nueve decimales.
        margin = max(1e-8, abs(kth) * np.finfo(np.float64).eps * (len(numbers) + 4) * 8)
        present = present[scores[present] >= kth - margin]
    if present.size > MAX_CANDIDATES:
        return None
    return [(int(keys[i]), float(scores[i])) for i in present]


def search(
    session: Session,
    index_id: uuid.UUID,
    language: str,
    query: str,
    *,
    limit: int,
    visibility: Visibility,
) -> list[Hit]:
    """Solo desde la transacción de ranking REPEATABLE READ de retrieval.service.

    Las dos lecturas ven los mismos fragmentos, estados y permisos. La carga final del
    texto se hace después, en una transacción nueva. No hay caché entre peticiones.
    """
    visible, values = condition(visibility)
    params = {
        **values,
        "index_id": index_id,
        "query": f"{query} {codes(query)}",
        "limit": limit,
        "max_occurrences": MAX_OCCURRENCES,
    }
    rows = session.execute(
        text(f"""
        WITH wanted AS (
            SELECT lexeme FROM unnest({lexical.terms_sql("CAST(:query AS text)", language)})
        ), allowed AS MATERIALIZED (
            SELECT d.id, s.ready, s.n, s.total_length
            FROM document d JOIN knowledge_index i ON i.knowledge_base_id = d.knowledge_base_id
            LEFT JOIN lexical_document s ON s.document_id = d.id
              AND s.organization_id = :organization_id AND s.index_id = :index_id
            WHERE i.id = :index_id AND i.organization_id = :organization_id AND {visible}
              AND (s.document_id IS NOT NULL OR EXISTS (
                  SELECT 1 FROM chunk c WHERE c.document_id = d.id
                    AND c.organization_id = :organization_id AND c.index_id = :index_id
              ))
        ), totals AS (
            SELECT coalesce(bool_and(coalesce(ready AND n > 0 AND total_length >= 0, false)), true)
                       AS ready,
                   coalesce(sum(n), 0)::bigint AS n,
                   greatest(sum(total_length) / nullif(sum(n), 0), 1)::float AS mean
            FROM allowed
        ), matches AS MATERIALIZED (
            SELECT p.lexeme, p.df, p.data
            FROM lexical_posting p JOIN wanted USING (lexeme)
            JOIN allowed a ON a.id = p.document_id
            WHERE p.organization_id = :organization_id AND p.index_id = :index_id
        ), budget AS (
            SELECT coalesce(sum(df), 0) <= :max_occurrences AS fits FROM matches
        ), packed AS (
            SELECT lexeme, sum(m.df)::bigint AS df, string_agg(m.data, ''::bytea) AS data
            FROM matches m CROSS JOIN totals t CROSS JOIN budget b
            WHERE t.ready AND b.fits GROUP BY lexeme
        )
        SELECT t.ready AND b.fits AS usable, t.n, t.mean, p.df, p.data
        FROM totals t CROSS JOIN budget b LEFT JOIN packed p ON true
        ORDER BY p.lexeme
        """),  # noqa: S608
        params,
    ).all()
    candidates = (
        score_candidates(
            (Block(r.n, r.mean, r.df, r.data) for r in rows if r.df is not None), limit
        )
        if rows[0].usable
        else None
    )
    if candidates is None:
        return lexical.search(
            session, index_id, language, query, limit=limit, visibility=visibility
        )
    if not candidates:
        return []
    # Redondeo y orden por UUID como la consulta de referencia. Se verifica nuevamente el
    # ámbito y la autorización en SQL; el número interno nunca sale en una respuesta.
    results = session.execute(
        text(f"""
        SELECT c.id, round(r.score::numeric, 9) AS score
        FROM unnest(CAST(:numbers AS bigint[]), CAST(:scores AS double precision[]))
                r(number, score)
        JOIN chunk c ON c.lexical_number = r.number AND c.organization_id = :organization_id
            AND c.index_id = :index_id
        JOIN document d ON d.id = c.document_id
        WHERE {visible}
        ORDER BY score DESC, c.id LIMIT :limit
        """),  # noqa: S608
        {**params, "numbers": [n for n, _ in candidates], "scores": [s for _, s in candidates]},
    )
    return [Hit(row.id, float(row.score)) for row in results]
