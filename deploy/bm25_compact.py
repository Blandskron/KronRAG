"""Segunda comparación T5-10: bloques invertidos por documento, solo experimentales."""

import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from kronrag.core.text import codes
from kronrag.retrieval import lexical
from kronrag.stores import Hit, Visibility
from kronrag.stores.visibility import condition

TABLES = ("experiment_bm25_blocks", "experiment_bm25_docs", "experiment_bm25_numbers")


def prepare_compact(session: Session) -> None:
    """IDs densos en orden UUID (para desempatar), estadísticas y bloques por documento.

    No guarda permisos ni atributos. Las filas de los tres objetos solo representan la
    instantánea de fragmentos del experimento: no se usan para atender tráfico real.
    """
    session.execute(
        text("""
        CREATE UNLOGGED TABLE experiment_bm25_numbers AS
        SELECT organization_id, index_id, id,
               row_number() OVER (
                   PARTITION BY organization_id, index_id ORDER BY id
               )::integer AS number
        FROM chunk
        """)
    )
    session.execute(
        text("""
        CREATE UNIQUE INDEX experiment_bm25_number_idx
        ON experiment_bm25_numbers (organization_id, index_id, number)
        """)
    )
    session.execute(
        text("""
        CREATE UNIQUE INDEX experiment_bm25_chunk_idx
        ON experiment_bm25_numbers (id)
        INCLUDE (number)
        """)
    )
    # Los fragmentos sin términos también cuentan para N y longitud media.
    session.execute(
        text("""
        CREATE UNLOGGED TABLE experiment_bm25_docs AS
        SELECT organization_id, index_id, document_id, count(*) AS n,
               sum(length) AS total_length
        FROM chunk GROUP BY organization_id, index_id, document_id
        """)
    )
    session.execute(
        text("""
        CREATE INDEX experiment_bm25_docs_idx
        ON experiment_bm25_docs (organization_id, index_id, document_id)
        INCLUDE (n, total_length)
        """)
    )
    session.execute(
        text("""
        CREATE UNLOGGED TABLE experiment_bm25_blocks AS
        SELECT p.organization_id, p.index_id, p.document_id, p.lexeme,
               count(*) AS df,
               array_agg(n.number ORDER BY n.number) AS numbers,
               array_agg(p.length ORDER BY n.number) AS lengths,
               array_agg(p.tf ORDER BY n.number) AS tfs
        FROM experiment_bm25 p JOIN experiment_bm25_numbers n ON n.id = p.id
        GROUP BY p.organization_id, p.index_id, p.document_id, p.lexeme
        """)
    )
    session.execute(
        text("""
        CREATE INDEX experiment_bm25_blocks_idx
        ON experiment_bm25_blocks (organization_id, index_id, lexeme, document_id)
        """)
    )
    for table in TABLES:
        session.execute(text(f"ANALYZE {table}"))


def search_compact(
    session: Session,
    index: uuid.UUID,
    query: str,
    visibility: Visibility,
    *,
    language: str,
    limit: int,
) -> list[Hit]:
    visible, values = condition(visibility)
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
            SELECT sum(n)::float AS n,
                   greatest(sum(total_length) / nullif(sum(n), 0), 1)::float AS mean
            FROM allowed
        ), blocks AS MATERIALIZED (
            SELECT b.lexeme, b.df, b.numbers, b.lengths, b.tfs
            FROM experiment_bm25_blocks b JOIN wanted w USING (lexeme)
            JOIN allowed a ON a.id = b.document_id
            WHERE b.organization_id = :organization_id AND b.index_id = :index_id
        ), frequency AS (
            SELECT lexeme, sum(df)::float AS df FROM blocks GROUP BY lexeme
        ), factors AS (
            SELECT lexeme, ln(1 + (n - df + 0.5) / (df + 0.5)) AS idf, mean
            FROM frequency CROSS JOIN totals
        ), ranked AS (
            SELECT t.number, round(sum(
                idf * t.tf::float * (1.2 + 1)
                / (t.tf::float + 1.2 * (1 - 0.75 + 0.75 * t.length / mean))
            )::numeric, 9) AS score
            FROM blocks b JOIN factors f USING (lexeme)
            CROSS JOIN LATERAL unnest(b.numbers, b.lengths, b.tfs)
                AS t(number, length, tf)
            GROUP BY t.number ORDER BY score DESC, t.number LIMIT :limit
        )
        SELECT n.id, r.score
        FROM ranked r JOIN experiment_bm25_numbers n USING (number)
        WHERE n.organization_id = :organization_id AND n.index_id = :index_id
        ORDER BY score DESC, r.number
        """),  # noqa: S608
        {**values, "query": f"{query} {codes(query)}", "index_id": index, "limit": limit},
    )
    return [Hit(row.id, float(row.score)) for row in rows]
