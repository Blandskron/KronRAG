"""T5-10: bloques binarios autorizados en SQL, cálculo vectorizado sin caché de resultados."""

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

PACKED_TABLE = "experiment_bm25_packed"


@dataclass(frozen=True)
class Block:
    n: int
    mean: float
    df: int
    data: bytes


def prepare_packed(session: Session) -> None:
    """Agrupa por término y documento; cada registro son tres enteros big-endian."""
    session.execute(
        text("""
        CREATE UNLOGGED TABLE experiment_bm25_packed AS
        SELECT p.organization_id, p.index_id, p.lexeme, p.document_id,
               count(*) AS df,
               string_agg(int4send(n.number) || int4send(p.length) || int4send(p.tf),
                          ''::bytea ORDER BY n.number) AS data
        FROM experiment_bm25 p JOIN experiment_bm25_numbers n ON n.id = p.id
        GROUP BY p.organization_id, p.index_id, p.lexeme, p.document_id
        ORDER BY p.organization_id, p.index_id, p.lexeme, p.document_id
        """)
    )
    session.execute(
        text("""
        CREATE INDEX experiment_bm25_packed_idx
        ON experiment_bm25_packed (organization_id, index_id, lexeme, document_id)
        """)
    )
    session.execute(text("ANALYZE experiment_bm25_packed"))


def score_candidates(blocks: Iterable[Block], limit: int) -> list[tuple[int, float]]:
    """Devuelve candidatos para redondear en PostgreSQL; nunca recorta empates cercanos.

    Los IDs densos son locales al índice y ya se han restringido por permisos en SQL.
    Cada bloque reúne todas las ocurrencias visibles de un término, sin duplicados.
    """
    if limit < 1:
        return []
    numbers: list[np.ndarray] = []
    weights: list[np.ndarray] = []
    for block in blocks:
        rows = np.frombuffer(block.data, dtype=">i4").reshape((-1, 3))
        if rows.shape[0] != block.df or not 0 < block.df <= block.n or block.mean < 1:
            raise ValueError("Bloque BM25 inconsistente")
        if np.any(rows[:, 0] < 1) or np.any(rows[:, 1:] < 0):
            raise ValueError("Datos BM25 inválidos")
        tf = rows[:, 2].astype(np.float64)
        length = rows[:, 1].astype(np.float64)
        idf = math.log(1 + (block.n - block.df + 0.5) / (block.df + 0.5))
        numbers.append(rows[:, 0].astype(np.intp))
        weights.append(idf * tf * 2.2 / (tf + 1.2 * (1 - 0.75 + 0.75 * length / block.mean)))
    if not numbers:
        return []
    # Bincount suma exactamente los aportes de los términos presentes; evita un bucle Python.
    scores = np.bincount(np.concatenate(numbers), weights=np.concatenate(weights))
    positive = np.flatnonzero(scores > 0.0)
    if positive.size > limit:
        kth = float(np.partition(scores[positive], -limit)[-limit])
        # Incluye todos los que podrían empatar tras redondear a 9 decimales. Se deja
        # margen de suma floating point dependiente del número de términos.
        margin = max(1e-8, abs(kth) * np.finfo(np.float64).eps * (len(numbers) + 4) * 8)
        positive = positive[scores[positive] >= kth - margin]
    return [(int(number), float(scores[number])) for number in positive]


def search_vectorized(
    session: Session,
    index: uuid.UUID,
    query: str,
    visibility: Visibility,
    *,
    language: str,
    limit: int,
) -> list[Hit]:
    visible, values = condition(visibility)
    params = {**values, "query": f"{query} {codes(query)}", "index_id": index, "limit": limit}
    rows = session.execute(
        text(f"""
        WITH wanted AS (
            SELECT lexeme FROM unnest({lexical.terms_sql("CAST(:query AS text)", language)})
        ), allowed AS MATERIALIZED (
            SELECT d.id, s.n, s.total_length
            FROM experiment_bm25_docs s JOIN document d ON d.id = s.document_id
            WHERE s.organization_id = :organization_id AND s.index_id = :index_id
                  AND {visible}
        ), totals AS (
            SELECT sum(n)::bigint AS n,
                   greatest(sum(total_length) / nullif(sum(n), 0), 1)::float AS mean
            FROM allowed
        ), postings AS (
            SELECT b.lexeme, sum(b.df)::bigint AS df, string_agg(b.data, ''::bytea) AS data
            FROM experiment_bm25_packed b JOIN wanted USING (lexeme)
            JOIN allowed a ON a.id = b.document_id
            WHERE b.organization_id = :organization_id AND b.index_id = :index_id
            GROUP BY b.lexeme
        )
        SELECT n, mean, df, data FROM postings CROSS JOIN totals ORDER BY lexeme
        """),  # noqa: S608
        params,
    )
    candidates = score_candidates((Block(r.n, r.mean, r.df, r.data) for r in rows), limit)
    if not candidates:
        return []
    # Redondeo y desempate del producto. La segunda consulta vuelve a comprobar
    # el documento y su ámbito; el experimento no usa resultados de una ACL anterior.
    results = session.execute(
        text(f"""
        SELECT n.id, round(c.score::numeric, 9) AS score
        FROM unnest(CAST(:numbers AS integer[]), CAST(:scores AS double precision[]))
                c(number, score)
        JOIN experiment_bm25_numbers n ON n.number = c.number
            AND n.organization_id = :organization_id AND n.index_id = :index_id
        JOIN chunk k ON k.id = n.id AND k.organization_id = :organization_id
            AND k.index_id = :index_id
        JOIN document d ON d.id = k.document_id
        WHERE {visible}
        ORDER BY score DESC, n.id LIMIT :limit
        """),  # noqa: S608
        {**params, "numbers": [n for n, _ in candidates], "scores": [s for _, s in candidates]},
    )
    return [Hit(row.id, float(row.score)) for row in results]
