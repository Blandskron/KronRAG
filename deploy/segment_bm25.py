"""Ensayo T5-10: bloques por segmento. Solo en una base efímera, sin migración de producto."""

import argparse
import hashlib
import json
import os
import tempfile
import time
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from typing import Any, cast

import psycopg
from sqlalchemy import text
from sqlalchemy.orm import Session

from deploy.measure_bm25 import equivalent
from deploy.measure_scale import SERVER, Pattern, pg_memory, seed
from deploy.profile_bm25 import Profile, Rows, aggregate
from kronrag.core.db import engine, transaction
from kronrag.retrieval import lexical, lexical_packed
from kronrag.stores import Hit, Visibility

VARIANTS = ("actual", "segmentos", "cache-fria", "cache-caliente")
CACHE_BYTES = 64 * 1024**2
CACHE_ENTRIES = 8192
ManifestKey = tuple[uuid.UUID, uuid.UUID, str, int, int, bytes]
CacheKey = tuple[uuid.UUID, uuid.UUID, int, bytes]
DOCUMENTS_PER_SEGMENT = 128

# La agrupación inicial por ACL es únicamente una pista de localidad. La autorización
# se vuelve a comprobar para cada miembro en la instantánea de búsqueda.
BUILD = (
    """CREATE TABLE segment_state (
        organization_id uuid NOT NULL, index_id uuid NOT NULL, valid boolean NOT NULL,
        PRIMARY KEY (organization_id, index_id)
    )""",
    """CREATE TABLE segment_member (
        organization_id uuid NOT NULL, index_id uuid NOT NULL,
        document_id uuid NOT NULL, segment bigint NOT NULL,
        PRIMARY KEY (organization_id, index_id, document_id)
    )""",
    """CREATE TABLE segment_catalog (
        organization_id uuid NOT NULL, index_id uuid NOT NULL,
        segment bigint NOT NULL, documents bigint NOT NULL,
        PRIMARY KEY (organization_id, index_id, segment)
    )""",
    """CREATE TABLE segment_posting (
        organization_id uuid NOT NULL, index_id uuid NOT NULL,
        lexeme text NOT NULL, segment bigint NOT NULL, df bigint NOT NULL, data bytea NOT NULL,
        digest bytea GENERATED ALWAYS AS (sha256(data)) STORED,
        PRIMARY KEY (organization_id, index_id, lexeme, segment),
        CHECK (df > 0 AND octet_length(data) = df * 16)
    )""",
    """CREATE FUNCTION invalidate_segment_experiment() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE segment_state SET valid = false WHERE valid;
            RETURN NULL;
        END;
    $$""",
    """CREATE TRIGGER invalidate_segment_state
        AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON lexical_document
        FOR EACH STATEMENT EXECUTE FUNCTION invalidate_segment_experiment()""",
    """CREATE TRIGGER invalidate_segment_postings
        AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON lexical_posting
        FOR EACH STATEMENT EXECUTE FUNCTION invalidate_segment_experiment()""",
)


def build(organization: uuid.UUID, index: uuid.UUID, size: int = DOCUMENTS_PER_SEGMENT) -> None:
    if size < 1:
        raise ValueError("Tamaño de segmento inválido.")
    # Esta variante solo es un prototipo en un entorno desechable: serializa la
    # construcción y no reconstruye en producción. Cualquier escritura posterior
    # invalida todos los segmentos del ensayo en la misma transacción.
    with transaction() as session:
        session.execute(text("LOCK TABLE lexical_document, lexical_posting IN SHARE MODE"))
        for statement in BUILD:
            session.execute(text(statement))
        params = {"org": organization, "idx": index, "size": size}
        session.execute(
            text("""
                INSERT INTO segment_member
                SELECT organization_id, index_id, document_id,
                    dense_rank() OVER (ORDER BY acl, group_number) AS segment
                FROM (
                    SELECT l.organization_id, l.index_id, l.document_id,
                        d.allowed_principals AS acl,
                        (row_number() OVER (
                            PARTITION BY d.allowed_principals ORDER BY l.document_id
                        ) - 1) / :size AS group_number
                    FROM lexical_document l JOIN document d ON d.id = l.document_id
                        AND d.organization_id = l.organization_id
                    WHERE l.organization_id = :org AND l.index_id = :idx
                ) grouped
            """),
            params,
        )
        session.execute(
            text("""
                INSERT INTO segment_catalog
                SELECT organization_id, index_id, segment, count(*)
                FROM segment_member GROUP BY organization_id, index_id, segment
            """)
        )
        session.execute(
            text("""
                INSERT INTO segment_posting (organization_id, index_id, lexeme, segment, df, data)
                SELECT p.organization_id, p.index_id, p.lexeme, m.segment,
                    sum(p.df), string_agg(p.data, ''::bytea ORDER BY p.document_id)
                FROM lexical_posting p JOIN segment_member m
                  USING (organization_id, index_id, document_id)
                WHERE p.organization_id = :org AND p.index_id = :idx
                GROUP BY p.organization_id, p.index_id, p.lexeme, m.segment
            """),
            params,
        )
        session.execute(
            text("""
                INSERT INTO segment_state VALUES (
                    :org, :idx, NOT EXISTS (
                        SELECT 1 FROM lexical_document l
                        WHERE l.organization_id = :org AND l.index_id = :idx AND NOT l.ready
                    )
                )
            """),
            params,
        )
        for table in ("segment_state", "segment_member", "segment_catalog", "segment_posting"):
            session.execute(text(f"ANALYZE {table}"))


def segment_sql(statement: str) -> str:
    """La tabla allowed del producto sigue siendo el único origen de autorización."""
    old = """matches AS MATERIALIZED (
            SELECT p.lexeme, p.df, p.data
            FROM lexical_posting p JOIN wanted USING (lexeme)
            JOIN allowed a ON a.id = p.document_id
            WHERE p.organization_id = :organization_id AND p.index_id = :index_id
        )"""
    if "matches AS MATERIALIZED" not in statement:
        return statement
    if old not in statement:
        raise RuntimeError("Cambió el contrato de consulta de referencia.")
    return statement.replace(
        old,
        """full_segments AS MATERIALIZED (
            SELECT m.segment
            FROM allowed a JOIN segment_member m ON m.document_id = a.id
            JOIN segment_catalog c USING (organization_id, index_id, segment)
            JOIN segment_state st USING (organization_id, index_id)
            WHERE m.organization_id = :organization_id AND m.index_id = :index_id AND st.valid
            GROUP BY m.segment, c.documents
            HAVING count(*) = c.documents
        ), partial_docs AS MATERIALIZED (
            SELECT a.id
            FROM allowed a LEFT JOIN segment_member m ON m.document_id = a.id
                AND m.organization_id = :organization_id AND m.index_id = :index_id
            LEFT JOIN full_segments s ON s.segment = m.segment
            WHERE s.segment IS NULL
        ), matches AS MATERIALIZED (
            SELECT p.lexeme, p.df, p.data
            FROM segment_posting p JOIN wanted USING (lexeme)
            JOIN full_segments s USING (segment)
            WHERE p.organization_id = :organization_id AND p.index_id = :index_id
            UNION ALL
            SELECT p.lexeme, p.df, p.data
            FROM lexical_posting p JOIN wanted USING (lexeme)
            JOIN partial_docs a ON a.id = p.document_id
            WHERE p.organization_id = :organization_id AND p.index_id = :index_id
        )""",
    )


class ByteCache:
    """Solo bytes derivados inmutables del ensayo; nunca decisiones de acceso."""

    def __init__(self, byte_limit: int = CACHE_BYTES, entry_limit: int = CACHE_ENTRIES):
        self.byte_limit, self.entry_limit = byte_limit, entry_limit
        if byte_limit < 0 or entry_limit < 0:
            raise ValueError("Límite inválido.")
        self._data: OrderedDict[CacheKey, bytes] = OrderedDict()
        self._bytes = 0
        self._peak = 0
        self._lock = Lock()

    def get(self, key: CacheKey) -> bytes | None:
        with self._lock:
            data = self._data.get(key)
            if data is not None:
                self._data.move_to_end(key)
            return data

    def put(self, key: CacheKey, data: bytes) -> None:
        if len(data) != key[2] * 16 or hashlib.sha256(data).digest() != key[3]:
            raise RuntimeError("Bloque distinto del manifiesto autorizado.")
        if len(data) > self.byte_limit or self.entry_limit == 0:
            return
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                return
            while self._data and (
                self._bytes + len(data) > self.byte_limit or len(self._data) >= self.entry_limit
            ):
                _, evicted = self._data.popitem(last=False)
                self._bytes -= len(evicted)
            self._data[key] = data
            self._bytes += len(data)
            self._peak = max(self._peak, self._bytes)

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {"bytes": self._bytes, "peak_bytes": self._peak, "entries": len(self._data)}


def manifest_sql(query: str) -> str:
    """Mismo CTE de autorización; solo los segmentos completos devuelven su huella."""
    if "matches AS MATERIALIZED" not in query:
        return query
    query = segment_sql(query)
    query = query.replace(
        "SELECT p.lexeme, p.df, p.data\n            FROM segment_posting",
        "SELECT p.lexeme, p.df, NULL::bytea AS data, p.segment, p.digest\n"
        "            FROM segment_posting",
    ).replace(
        "SELECT p.lexeme, p.df, p.data\n            FROM lexical_posting",
        "SELECT p.lexeme, p.df, p.data, NULL::bigint AS segment, NULL::bytea AS digest\n"
        "            FROM lexical_posting",
    )
    split = "), packed AS ("
    if split not in query or "p.segment, p.digest" not in query:
        raise RuntimeError("Cambió el contrato del manifiesto.")
    return (
        query.split(split)[0]  # noqa: S608 — SQL fijo del motor, sin parámetros interpolados
        + """)
        SELECT t.ready AND b.fits AS usable, t.n, t.mean,
               m.lexeme, m.df, m.data, m.segment, m.digest
        FROM totals t CROSS JOIN budget b
        LEFT JOIN matches m ON t.ready AND b.fits
        ORDER BY m.lexeme, m.segment NULLS LAST
    """
    )


def manifest_rows(
    session: Session, query: str, params: dict[str, Any], cache: ByteCache
) -> tuple[Rows, dict[str, int]]:
    # Ambas lecturas se ejecutan en la misma instantánea RR de sample. Cada clave
    # procede del manifiesto autorizado recién consultado, también para los hits.
    raw = session.execute(text(query), params).all()
    first = raw[0]
    stats = {"hits": 0, "misses": 0, "loaded_bytes": 0, "partial_bytes": 0}
    if not first.usable:
        return Rows(
            [SimpleNamespace(usable=False, n=first.n, mean=first.mean, df=None, data=None)]
        ), stats
    blocks: dict[ManifestKey, bytes] = {}
    missing: list[ManifestKey] = []
    for row in raw:
        if row.segment is None:
            stats["partial_bytes"] += len(row.data or b"")
            continue
        key = (
            params["organization_id"],
            params["index_id"],
            row.lexeme,
            row.segment,
            row.df,
            bytes(row.digest),
        )
        data = cache.get((key[0], key[1], key[4], key[5]))
        if data is None:
            missing.append(key)
            stats["misses"] += 1
        else:
            blocks[key] = data
            stats["hits"] += 1
    if missing:
        # No se reciben claves del exterior ni se hace lectura de un segmento no
        # autorizado. La instantánea y las huellas ligan esta lectura al manifiesto.
        found = session.execute(
            text("""
                SELECT p.lexeme, p.segment, p.df, p.digest, p.data
                FROM segment_posting p JOIN
                    unnest(CAST(:lexemes AS text[]), CAST(:segments AS bigint[]),
                           CAST(:dfs AS bigint[]), CAST(:digests AS bytea[]))
                    AS m(lexeme, segment, df, digest)
                    USING (lexeme, segment, df, digest)
                WHERE p.organization_id = :organization_id AND p.index_id = :index_id
            """),
            {
                **params,
                "lexemes": [k[2] for k in missing],
                "segments": [k[3] for k in missing],
                "dfs": [k[4] for k in missing],
                "digests": [k[5] for k in missing],
            },
        )
        expected = set(missing)
        for row in found:
            key = (
                params["organization_id"],
                params["index_id"],
                row.lexeme,
                row.segment,
                row.df,
                bytes(row.digest),
            )
            if key not in expected:
                raise RuntimeError("Bloque fuera del manifiesto.")
            data = bytes(row.data)
            cache.put((key[0], key[1], key[4], key[5]), data)
            blocks[key] = data
            stats["loaded_bytes"] += len(data)
            expected.remove(key)
        if expected:
            raise RuntimeError("Bloques autorizados ausentes.")
    grouped: dict[str, list[bytes]] = {}
    dfs: dict[str, int] = {}
    for row in raw:
        if row.df is None:
            continue
        data = (
            bytes(row.data)
            if row.segment is None
            else blocks[
                (
                    params["organization_id"],
                    params["index_id"],
                    row.lexeme,
                    row.segment,
                    row.df,
                    bytes(row.digest),
                )
            ]
        )
        grouped.setdefault(row.lexeme, []).append(data)
        dfs[row.lexeme] = dfs.get(row.lexeme, 0) + row.df
    return Rows(
        [
            SimpleNamespace(
                usable=True, n=first.n, mean=first.mean, df=dfs[lexeme], data=b"".join(parts)
            )
            for lexeme, parts in grouped.items()
        ]
        or [SimpleNamespace(usable=True, n=first.n, mean=first.mean, df=None, data=None)]
    ), stats


class SegmentProfile(Profile):
    def __init__(
        self,
        session: Session,
        variant: str,
        visibility: Visibility,
        *,
        explain: bool,
        cache: ByteCache | None = None,
    ):
        super().__init__(session, "actual", visibility, explain=explain)
        self.segmented = variant != "actual"
        self.cache = cache
        self.cache_stats: dict[str, int] = {}

    def execute(self, statement: Any, params: dict[str, Any]) -> Rows:
        if self.cache is not None and "matches AS MATERIALIZED" in statement.text:
            query = manifest_sql(statement.text)
            if self.explain:
                self.plans["blocks"] = self.session.scalar(
                    text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query), params
                )
            started = time.perf_counter()
            rows, self.cache_stats = manifest_rows(self.session, query, params, self.cache)
            self.stages["blocks"] = (time.perf_counter() - started) * 1000
            self.occurrences = sum(row.df or 0 for row in rows)
            return rows
        if self.segmented:
            statement = text(segment_sql(statement.text))
        return super().execute(statement, params)


def sample(
    index: uuid.UUID,
    scope: Visibility,
    query: str,
    variant: str,
    *,
    explain: bool = False,
    cache: ByteCache | None = None,
) -> tuple[list[Hit], dict[str, Any], dict[str, Any]]:
    if variant == "cache-fria":
        cache = ByteCache()
    if variant == "cache-caliente" and cache is None:
        raise ValueError("La prueba caliente requiere un almacén explícito.")
    started = time.perf_counter()
    with transaction() as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        profile = SegmentProfile(session, variant, scope, explain=explain, cache=cache)
        ranking = lexical_packed.search(
            cast(Session, profile), index, "simple", query, limit=50, visibility=scope
        )
    elapsed = (time.perf_counter() - started) * 1000
    profile.stages["residual"] = max(0.0, elapsed - sum(profile.stages.values()))
    return (
        ranking,
        {
            "ms": elapsed,
            "stages": profile.stages,
            "occurrences": profile.occurrences,
            "candidates": profile.candidates,
            "fallback": profile.fallback,
            "cache": profile.cache_stats,
        },
        profile.plans,
    )


def measure(
    index: uuid.UUID,
    organization: uuid.UUID,
    questions: list[str],
    output: Path,
    report: dict[str, Any],
    *,
    query_count: int = 50,
    concurrencies: tuple[int, ...] = (1, 10, 50),
) -> None:
    shared_cache = ByteCache()

    def compare_sample(
        scope: Visibility, q: str, variant: str, *, explain: bool = False
    ) -> tuple[list[Hit], dict[str, Any], dict[str, Any]]:
        return sample(
            index,
            scope,
            q,
            variant,
            explain=explain,
            cache=shared_cache if variant == "cache-caliente" else None,
        )

    scopes = {
        "publica": Visibility(organization),
        "ana": Visibility(organization, ("ana",)),
        "ajena": Visibility(uuid.uuid4()),
    }
    with transaction() as session:
        references = {
            name: [
                lexical.search(session, index, "simple", q, limit=50, visibility=scope)
                for q in questions
            ]
            for name, scope in scopes.items()
        }
    if any(references["ajena"]):
        raise RuntimeError("La referencia devolvió resultados ajenos.")
    for variant in VARIANTS:
        for name, scope in scopes.items():
            matched = [
                equivalent(expected, compare_sample(scope, q, variant)[0])
                for q, expected in zip(questions, references[name], strict=True)
            ]
            report["equivalence"][f"{variant}/{name}"] = all(matched)
            if not all(matched):
                output.write_text(json.dumps(report, indent=2) + "\n")
                raise RuntimeError(f"Ranking distinto: {variant}/{name}")
        for kind, question in (("comun", questions[0]), ("rara", questions[1])):
            report["plans"][f"{variant}/{kind}"] = compare_sample(
                scopes["publica"], question, variant, explain=True
            )[2]
    for kind, indices in (
        ("comun", list(range(0, len(questions), 2))),
        ("rara", list(range(1, len(questions), 2))),
    ):
        for concurrency in concurrencies:
            for variant in VARIANTS if concurrency == 1 else tuple(reversed(VARIANTS)):

                def call(
                    number: int, variant: str = variant, indices: list[int] = indices
                ) -> dict[str, Any]:
                    i = indices[number % len(indices)]
                    started = time.perf_counter()
                    try:
                        found, row, _ = compare_sample(scopes["publica"], questions[i], variant)
                        if not equivalent(references["publica"][i], found):
                            raise RuntimeError("Ranking distinto en carga")
                        return {**row, "status": 200, "ids": [str(x.chunk_id) for x in found]}
                    except Exception as exc:
                        return {
                            "ms": (time.perf_counter() - started) * 1000,
                            "status": 500,
                            "ids": [],
                            "error": type(exc).__name__,
                        }

                call(0)
                started = time.perf_counter()
                with ThreadPoolExecutor(max_workers=concurrency) as executor:
                    results = list(executor.map(call, range(query_count)))
                result = {
                    "variant": variant,
                    "kind": kind,
                    "concurrency": concurrency,
                    **aggregate(results, time.perf_counter() - started),
                }
                result["cache"] = {
                    key: sum(row.get("cache", {}).get(key, 0) for row in results)
                    for key in ("hits", "misses", "loaded_bytes", "partial_bytes")
                }
                report["measurements"].append(result)
                print("SEGMENTO_CARGA", json.dumps(result), flush=True)
                output.write_text(json.dumps(report, indent=2) + "\n")
    report["cache"] = {
        **shared_cache.stats(),
        "byte_limit": CACHE_BYTES,
        "entry_limit": CACHE_ENTRIES,
    }
    report["postgres_peak_cgroup_bytes"] = pg_memory()
    try:
        import resource

        report["python_peak_rss_bytes"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    except ImportError:
        report["python_peak_rss_bytes"] = None
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(
        "SEGMENTO_RESULTADO",
        json.dumps({k: v for k, v in report.items() if k != "plans"}),
        flush=True,
    )
    if any(row["ok"] != row["requests"] for row in report["measurements"]):
        raise RuntimeError("La comparación tuvo fallos; consultar resultados.")


def run(
    corpus: str,
    output: Path,
    *,
    count: int = 100_000,
    base_count: int = 1000,
    query_count: int = 50,
    concurrencies: tuple[int, ...] = (1, 10, 50),
) -> None:
    from kronrag.access import services
    from kronrag.core.models import KnowledgeBase, KnowledgeIndex

    pattern = Pattern()
    if corpus == "distinto":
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
    for i, (base_id, index_id) in enumerate(pairs):
        seed(organization, base_id, index_id, count if i == 0 else 20, pattern)
    with engine().connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("VACUUM ANALYZE"))
        total = conn.scalar(text("SELECT count(*) FROM chunk"))
    if total != count + (base_count - 1) * 20:
        raise RuntimeError("Cardinalidad incorrecta")
    load_seconds = round(time.perf_counter() - started, 2)
    started = time.perf_counter()
    build(organization, pairs[0][1])
    build_seconds = round(time.perf_counter() - started, 2)
    with transaction() as session:
        storage = {
            table: session.scalar(
                text("SELECT pg_total_relation_size(CAST(:name AS regclass))"), {"name": table}
            )
            for table in (
                "lexical_posting",
                "segment_posting",
                "segment_member",
                "segment_catalog",
                "segment_state",
            )
        }
        segments = session.scalar(text("SELECT count(*) FROM segment_catalog"))
    report = {
        "commit": os.environ.get("GITHUB_SHA", "local"),
        "corpus": corpus,
        "count_main": count,
        "bases": base_count,
        "count_total": total,
        "unique_templates": len(set(pattern.templates)),
        "cpu": os.cpu_count(),
        "load_seconds": load_seconds,
        "build_seconds": build_seconds,
        "segments": segments,
        "documents_per_segment": DOCUMENTS_PER_SEGMENT,
        "storage": storage,
        "equivalence": {},
        "plans": {},
        "measurements": [],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    measure(
        pairs[0][1],
        organization,
        pattern.questions,
        output,
        report,
        query_count=query_count,
        concurrencies=concurrencies,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("corpus", choices=("repetido", "distinto"))
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    database = f"kronrag_segment_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(f"{SERVER}/postgres", autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{database}"')
    os.environ["KRONRAG_DATABASE_URL"] = f"{SERVER}/{database}"
    try:
        with tempfile.TemporaryDirectory() as folder:
            os.environ["KRONRAG_DATA_DIR"] = folder
            from kronrag.cli import _migrate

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
