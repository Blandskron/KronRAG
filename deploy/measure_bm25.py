"""T5-10: compara estrategias BM25 exactas en PostgreSQL desechable, sin cambiar el producto."""

import argparse
import json
import os
import tempfile
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import psycopg
from sqlalchemy import text
from sqlalchemy.orm import Session

from deploy.bm25_compact import TABLES, prepare_compact, search_compact
from deploy.bm25_vectorized import PACKED_TABLE, prepare_packed, search_vectorized
from deploy.measure_scale import SERVER, Pattern, concurrent_load, pg_memory, seed
from kronrag.core.text import codes
from kronrag.retrieval import lexical
from kronrag.stores import Hit, Visibility
from kronrag.stores.visibility import condition

METHODS = ("actual", "ventana", "postings", "compacto", "vectorizado")


def prepare(session: Session, *, compact: bool = True) -> None:
    """Tabla desechable: no es una migración ni una nueva dependencia del producto."""
    session.execute(
        text("""
        CREATE UNLOGGED TABLE experiment_bm25 AS
        SELECT c.organization_id, c.index_id, c.document_id, c.id, c.length,
               t.lexeme, cardinality(t.positions) AS tf
        FROM chunk c CROSS JOIN LATERAL unnest(c.terms) t
        """)
    )
    session.execute(
        text("""
        CREATE INDEX experiment_bm25_lookup
        ON experiment_bm25 (index_id, lexeme)
        INCLUDE (organization_id, document_id, id, length, tf)
        """)
    )
    session.execute(text("ANALYZE experiment_bm25"))
    if compact:
        prepare_compact(session)
        prepare_packed(session)


def candidate(
    session: Session,
    method: str,
    index: uuid.UUID,
    query: str,
    visibility: Visibility,
    *,
    language: str = "simple",
    limit: int = 50,
) -> list[Hit]:
    if method == "actual":
        return lexical.search(session, index, language, query, limit=limit, visibility=visibility)
    if method == "compacto":
        return search_compact(session, index, query, visibility, language=language, limit=limit)
    if method == "vectorizado":
        return search_vectorized(session, index, query, visibility, language=language, limit=limit)
    visible, values = condition(visibility)
    if method == "ventana":
        matches = """
            SELECT v.id, v.length, t.lexeme, cardinality(t.positions)::float AS tf
            FROM visible v, unnest(ts_filter(
                setweight(v.terms, 'A', (SELECT array_agg(lexeme) FROM wanted)), '{a}'
            )) t
            WHERE v.terms @@ (SELECT string_agg(quote_literal(lexeme), ' | ')::tsquery
                              FROM wanted)
        """
    elif method == "postings":
        # Permisos y atributos actuales, nunca copiados a la tabla de términos.
        matches = f"""
            SELECT p.id, p.length, p.lexeme, p.tf::float AS tf
            FROM experiment_bm25 p JOIN wanted USING (lexeme)
            JOIN document d ON d.id = p.document_id
            WHERE p.index_id = :index_id AND p.organization_id = :organization_id
                  AND {visible}
        """  # noqa: S608
    else:
        raise ValueError(method)
    statement = text(f"""
        WITH wanted AS (
            SELECT lexeme FROM unnest({lexical.terms_sql("CAST(:query AS text)", language)})
        ), visible AS NOT MATERIALIZED (
            SELECT c.id, c.length, c.terms
            FROM chunk c JOIN document d ON d.id = c.document_id
            WHERE c.index_id = :index_id AND {visible}
        ), totals AS (
            SELECT count(*)::float AS n, greatest(avg(length), 1)::float AS mean FROM visible
        ), matches AS (
            {matches}
        ), counted AS (
            SELECT *, count(*) OVER (PARTITION BY lexeme)::float AS df FROM matches
        )
        SELECT id, round(sum(
            ln(1 + (n - df + 0.5) / (df + 0.5))
            * tf * (1.2 + 1) / (tf + 1.2 * (1 - 0.75 + 0.75 * length / mean))
        )::numeric, 9) AS score
        FROM counted CROSS JOIN totals
        GROUP BY id ORDER BY score DESC, id LIMIT :limit
        """)  # noqa: S608
    rows = session.execute(
        statement, {**values, "query": f"{query} {codes(query)}", "index_id": index, "limit": limit}
    )
    return [Hit(row.id, float(row.score)) for row in rows]


class Explain:
    """Presenta la misma sentencia y parámetros de la función al EXPLAIN."""

    def __init__(self, session: Session, *, run: bool = False) -> None:
        self.session = session
        self.run = run
        self.plans: list[Any] = []
        self.plan: Any = None

    def execute(self, statement: Any, params: dict[str, Any]) -> list[Any]:
        plan = self.session.scalar(
            text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement.text), params
        )
        self.plans.append(plan)
        self.plan = self.plans[0]
        return list(self.session.execute(statement, params)) if self.run else []


def equivalent(reference: list[Hit], found: list[Hit]) -> bool:
    return [r.chunk_id for r in reference] == [r.chunk_id for r in found] and all(
        abs(a.score - b.score) <= 1e-9 for a, b in zip(reference, found, strict=True)
    )


def measure(
    index: uuid.UUID,
    organization: uuid.UUID,
    questions: list[str],
    output: Path,
    metadata: dict[str, Any],
) -> None:
    from kronrag.core.db import transaction

    # Comprueba también las estadísticas con una identidad, y con una organización ajena.
    visibilities = {
        "publica": Visibility(organization),
        "ana": Visibility(organization, ("ana",)),
        "ajena": Visibility(uuid.uuid4()),
    }
    report = {**metadata, "measurements": [], "plans": {}, "equivalence": {}}
    with transaction() as session:
        for scope, visible in visibilities.items():
            references = [candidate(session, "actual", index, q, visible) for q in questions]
            for method in METHODS:
                matches = [
                    equivalent(expected, candidate(session, method, index, query, visible))
                    for query, expected in zip(questions, references, strict=True)
                ]
                report["equivalence"][f"{scope}/{method}"] = all(matches)
                output.write_text(json.dumps(report, indent=2) + "\n")
                if not all(matches):
                    raise RuntimeError(f"Rank o puntuación diferentes: {scope}/{method}")
            if scope == "ajena" and any(references):
                raise RuntimeError("Se devolvieron datos de otra organización.")
        report["postings_bytes"] = session.scalar(
            text("SELECT pg_total_relation_size('experiment_bm25')")
        )
        report["postings_count"] = session.scalar(text("SELECT count(*) FROM experiment_bm25"))
        report["compact_bytes"] = sum(
            session.scalar(
                text("SELECT pg_total_relation_size(CAST(:table AS regclass))"), {"table": table}
            )
            for table in TABLES
        )
        report["packed_bytes"] = sum(
            session.scalar(
                text("SELECT pg_total_relation_size(CAST(:table AS regclass))"), {"table": table}
            )
            for table in (PACKED_TABLE, *TABLES[1:])
        )
        report["compact_blocks"] = session.scalar(
            text("SELECT count(*) FROM experiment_bm25_blocks")
        )
    with transaction() as session:
        for method in METHODS:
            for kind, query in (("comun", questions[0]), ("rara", questions[1])):
                proxy = Explain(session, run=method == "vectorizado")
                candidate(cast(Session, proxy), method, index, query, visibilities["publica"])
                report["plans"][f"{method}/{kind}"] = (
                    proxy.plans if method == "vectorizado" else proxy.plan
                )

    def caller(method: str, kind: str) -> Callable[[int], dict[str, Any]]:
        selected = questions[::2] if kind == "comun" else questions[1::2]

        def call(i: int) -> dict[str, Any]:
            started = time.perf_counter()
            try:
                with transaction() as session:
                    found = candidate(
                        session, method, index, selected[i % len(selected)], visibilities["publica"]
                    )
                return {
                    "status": 200,
                    "ms": (time.perf_counter() - started) * 1000,
                    "ids": [str(hit.chunk_id) for hit in found],
                    "error": None,
                }
            except Exception as exc:
                return {
                    "status": 500,
                    "ms": (time.perf_counter() - started) * 1000,
                    "ids": [],
                    "error": type(exc).__name__,
                }

        return call

    # Alterna el orden para que no sea siempre el actual quien calienta la base.
    for kind in ("comun", "rara"):
        for concurrency in (1, 10, 50):
            ordered = METHODS if concurrency == 1 else tuple(reversed(METHODS))
            for method in ordered:
                call = caller(method, kind)
                call(0)
                result = {
                    "method": method,
                    "query": kind,
                    "concurrency": concurrency,
                    **concurrent_load(call, concurrency, 50),
                }
                report["measurements"].append(result)
                print("BM25_CARGA", json.dumps(result), flush=True)
                output.write_text(json.dumps(report, indent=2) + "\n")
    report["postgres_peak_cgroup_bytes"] = pg_memory()
    try:
        import resource

        report["python_peak_rss_bytes"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    except ImportError:
        report["python_peak_rss_bytes"] = None
    output.write_text(json.dumps(report, indent=2) + "\n")
    # Los planes completos están en el artefacto, no en la salida del job.
    print(
        "BM25_RESULTADO", json.dumps({k: v for k, v in report.items() if k != "plans"}), flush=True
    )


def run(corpus: str, output: Path) -> None:
    from kronrag.access import services
    from kronrag.core.db import engine, transaction
    from kronrag.core.models import KnowledgeBase, KnowledgeIndex

    count, base_count = 100_000, 1000
    pattern = Pattern()
    if corpus == "distinto":
        # Mantiene el mismo Zipf y longitud pero no reutiliza las 1000 plantillas.
        pattern.templates.extend(pattern.body() for _ in range(count - len(pattern.templates)))
    started = time.perf_counter()
    with transaction() as session:
        organization = services.create_organization(
            session, organization="M", name="M", email="m@example.com", password=uuid.uuid4().hex
        ).organization_id
        pairs = []
        for i in range(base_count):
            base = KnowledgeBase(
                organization_id=organization,
                name=f"M{i}",
                language="simple",
                chunking={},
                retrieval={},
            )
            session.add(base)
            session.flush()
            index = KnowledgeIndex(
                organization_id=organization,
                knowledge_base_id=base.id,
                number=1,
                status="active",
                language="simple",
                chunking={},
                dimensions=384,
            )
            session.add(index)
            session.flush()
            pairs.append((base.id, index.id))
    unique = len(set(pattern.templates))
    for i, (base_id, index_id) in enumerate(pairs):
        seed(organization, base_id, index_id, count if i == 0 else 20, pattern)
    load_seconds = time.perf_counter() - started
    with engine().connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("VACUUM ANALYZE"))
    started = time.perf_counter()
    with transaction() as session:
        prepare(session, compact=False)
    postings_build_seconds = time.perf_counter() - started
    started = time.perf_counter()
    with transaction() as session:
        prepare_compact(session)
    compact_build_seconds = time.perf_counter() - started
    started = time.perf_counter()
    with transaction() as session:
        prepare_packed(session)
    packed_build_seconds = time.perf_counter() - started
    with engine().connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("VACUUM ANALYZE experiment_bm25"))
        for table in (*TABLES, PACKED_TABLE):
            conn.execute(text(f"VACUUM ANALYZE {table}"))
        chunks = conn.scalar(text("SELECT count(*) FROM chunk"))
        db_bytes = conn.scalar(text("SELECT pg_database_size(current_database())"))
    if chunks != count + (base_count - 1) * 20:
        raise RuntimeError("Cardinalidad incorrecta")
    output.parent.mkdir(parents=True, exist_ok=True)
    measure(
        pairs[0][1],
        organization,
        pattern.questions,
        output,
        {
            "commit": os.environ.get("GITHUB_SHA", "local"),
            "corpus": corpus,
            "unique_templates": unique,
            "count_main": count,
            "bases": base_count,
            "count_total": chunks,
            "load_seconds": round(load_seconds, 2),
            "postings_build_seconds": round(postings_build_seconds, 2),
            "compact_build_seconds": round(compact_build_seconds, 2),
            "packed_build_seconds": round(packed_build_seconds, 2),
            "db_bytes": db_bytes,
            "cpu": os.cpu_count(),
        },
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", choices=("repetido", "distinto"))
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    database = f"kronrag_bm25_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(f"{SERVER}/postgres", autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{database}"')
    os.environ["KRONRAG_DATABASE_URL"] = f"{SERVER}/{database}"
    try:
        with tempfile.TemporaryDirectory() as folder:
            os.environ["KRONRAG_DATA_DIR"] = folder
            from kronrag.cli import _migrate
            from kronrag.core.db import engine

            _migrate()
            try:
                run(args.corpus, args.output)
            finally:
                engine().dispose()
    finally:
        with psycopg.connect(f"{SERVER}/postgres", autocommit=True) as admin:
            admin.execute(f'DROP DATABASE "{database}" WITH (FORCE)')


if __name__ == "__main__":
    main()
