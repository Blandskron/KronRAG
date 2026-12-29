"""T5-07: carga sintética, API real y proveedor de embeddings simulado.

Mide rutas y PostgreSQL; no mide calidad semántica ni el coste de un modelo real.
Crea y elimina una base de datos efímera. No ejecutar en producción.
"""

import argparse
import json
import math
import os
import platform
import statistics
import struct
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import psycopg
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, text

from tests.fake_provider import running

SERVER = os.environ.get("KRONRAG_TEST_DATABASE", "postgresql://postgres@127.0.0.1:55432")
DIMENSIONS = 384
QUERIES = 50
CONCURRENCY = (1, 10, 50)
CHUNKS_PER_DOCUMENT = 20
COPY_HEADER = b"PGCOPY\n\xff\r\n\0" + struct.pack("!ii", 0, 0)
COPY_TRAILER = struct.pack("!h", -1)


def vector_row(chunk: uuid.UUID, index: uuid.UUID, vector: np.ndarray) -> bytes:
    """Formato binario de COPY PostgreSQL y vector (float32 de orden de red)."""
    raw = np.asarray(vector, dtype=">f4").tobytes()
    value = struct.pack("!hh", len(vector), 0) + raw
    return (
        struct.pack("!hi", 3, 16)
        + chunk.bytes
        + struct.pack("!i", 16)
        + index.bytes
        + struct.pack("!i", len(value))
        + value
    )


class Pattern:
    def __init__(self, dimensions: int = DIMENSIONS) -> None:
        self.random = np.random.default_rng(707)
        self.centers = self.random.normal(size=(200, dimensions)).astype(np.float32)
        self.dimensions = dimensions
        self.words = [f"palabra{number}" for number in range(30_000)]
        self.templates = [self.body() for _ in range(1000)]
        self.questions = [
            f"palabra1 palabra2 palabra{100 + i * 17}"
            if i % 2 == 0
            else f"palabra{100 + i * 17} palabra{101 + i * 19}"
            for i in range(10)
        ]
        self.query_vectors = dict(zip(self.questions, self.vectors(10).tolist(), strict=True))

    def body(self) -> str:
        ranks = np.minimum(self.random.zipf(1.3, 180), len(self.words)) - 1
        return " ".join(self.words[rank] for rank in ranks)

    def vectors(self, count: int) -> np.ndarray:
        vectors = self.centers[self.random.integers(0, 200, count)]
        vectors = vectors + self.random.normal(size=(count, self.dimensions)).astype(np.float32)
        return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)

    def embed(self, questions: list[str]) -> list[list[float]]:
        return [
            self.query_vectors.get(question, [1.0] + [0.0] * (self.dimensions - 1))
            for question in questions
        ]


def seed(
    organization: uuid.UUID, base: uuid.UUID, index: uuid.UUID, count: int, pattern: Pattern
) -> None:
    """Carga directa de registros sintéticos; no mide extracción ni embedding de ingesta."""
    from kronrag.core.db import transaction
    from kronrag.core.models import Document, DocumentVersion
    from kronrag.retrieval.lexical import terms_sql

    if count < CHUNKS_PER_DOCUMENT or count % CHUNKS_PER_DOCUMENT:
        raise ValueError("El número de fragmentos debe ser múltiplo de 20.")
    terms = terms_sql("text", "simple")
    for start in range(0, count, 10_000):
        size = min(count - start, 10_000)
        docs = []
        versions = []
        chunks: list[tuple[uuid.UUID, uuid.UUID, uuid.UUID, int, str, int, int]] = []
        for group in range(size // CHUNKS_PER_DOCUMENT):
            number = start // CHUNKS_PER_DOCUMENT + group
            doc, ver = uuid.uuid4(), uuid.uuid4()
            restricted = number % 10 == 0
            # En bases secundarias habrá documentos visibles aunque solo tengan un grupo.
            restricted = restricted and count > CHUNKS_PER_DOCUMENT
            paragraphs = [
                pattern.templates[(start + group * 20 + j) % len(pattern.templates)]
                for j in range(CHUNKS_PER_DOCUMENT)
            ]
            content = "\n".join(paragraphs)
            docs.append(
                dict(
                    id=doc,
                    organization_id=organization,
                    knowledge_base_id=base,
                    title=("privado-" if restricted else "publico-") + str(number),
                    source="text",
                    status="ready",
                    allowed_principals=["ana"] if restricted else None,
                    current_version_id=ver,
                )
            )
            versions.append(
                dict(
                    id=ver,
                    organization_id=organization,
                    document_id=doc,
                    number=1,
                    status="ready",
                    filename="sintetico.txt",
                    media_type="text/plain",
                    size=len(content.encode()),
                    sha256=uuid.uuid4().hex * 2,
                    storage_key=uuid.uuid4().hex,
                    text=content,
                )
            )
            offset = 0
            for ordinal, body in enumerate(paragraphs):
                chunks.append((uuid.uuid4(), doc, ver, ordinal, body, offset, offset + len(body)))
                offset += len(body) + 1
        with transaction() as session:
            session.execute(insert(Document), docs)
            session.execute(insert(DocumentVersion), versions)
            raw: Any = session.connection().connection.driver_connection
            with raw.cursor() as cursor:
                # El staging temporal calcula tsvector con la misma función del producto.
                cursor.execute(
                    "CREATE TEMP TABLE scale_chunk (LIKE chunk INCLUDING DEFAULTS) ON COMMIT DROP"
                )
                cursor.execute("ALTER TABLE scale_chunk DROP COLUMN lexical_number")
                with cursor.copy(
                    "COPY scale_chunk (id, organization_id, index_id, document_id, "
                    "version_id, ordinal, text, context, headings, char_start, char_end, "
                    "terms, length, created_at) FROM STDIN"
                ) as copy:
                    now = time.strftime("%Y-%m-%d %H:%M:%S+00")
                    for cid, doc, ver, ordinal, body, begin, end in chunks:
                        copy.write_row(
                            (
                                cid,
                                organization,
                                index,
                                doc,
                                ver,
                                ordinal,
                                body,
                                "",
                                "{}",
                                begin,
                                end,
                                "",
                                180,
                                now,
                            )
                        )
                cursor.execute(f"UPDATE scale_chunk SET terms = {terms}")  # noqa: S608
                cursor.execute(
                    "INSERT INTO chunk (id, organization_id, index_id, document_id, version_id, "
                    "ordinal, text, context, headings, char_start, char_end, page_start, page_end, "
                    "terms, length, created_at) SELECT id, organization_id, index_id, document_id, "
                    "version_id, ordinal, text, context, headings, char_start, char_end, "
                    "page_start, page_end, terms, length, created_at FROM scale_chunk"
                )
                cursor.execute(
                    "SELECT kronrag_lexical_refresh(organization_id, index_id, document_id) "
                    "FROM (SELECT DISTINCT organization_id, index_id, document_id "
                    "FROM scale_chunk) s"
                )
                with cursor.copy(
                    "COPY chunk_vector (chunk_id, index_id, embedding) "
                    "FROM STDIN WITH (FORMAT BINARY)"
                ) as copy:
                    copy.write(COPY_HEADER)
                    for i in range(0, size, 1000):
                        vectors = pattern.vectors(min(size - i, 1000))
                        copy.write(
                            b"".join(
                                vector_row(row[0], index, vector)
                                for row, vector in zip(chunks[i : i + 1000], vectors, strict=True)
                            )
                        )
                    copy.write(COPY_TRAILER)
        if start % 100_000 == 0:
            print(f"CARGA {start + size}/{count}", flush=True)


def summary(rows: list[dict[str, Any]], seconds: float) -> dict[str, Any]:
    times = sorted(row["ms"] for row in rows)
    return {
        "requests": len(rows),
        "ok": sum(row["status"] == 200 for row in rows),
        "statuses": {
            str(code): sum(row["status"] == code for row in rows)
            for code in sorted({row["status"] for row in rows})
        },
        "p50_ms": round(statistics.median(times), 2),
        "p95_ms": round(times[math.ceil(len(times) * 0.95) - 1], 2),
        "throughput_rps": round(len(rows) / max(seconds, 0.001), 2),
        "errors": [row["error"] for row in rows if row.get("error")],
        "empty": sum(row["status"] == 200 and not row["ids"] for row in rows),
    }


def search(client: Any, key: str, base: uuid.UUID, question: str, mode: str) -> dict[str, Any]:
    started = time.perf_counter()
    response = client.post(
        "/api/v1/search",
        headers={"Authorization": f"Bearer {key}"},
        json={
            "knowledge_base_ids": [str(base)],
            "query": question,
            "retrieval": {"mode": mode, "top_k": 10, "candidates": 50},
        },
    )
    ids = []
    error = None
    if response.status_code == 200:
        body = response.json()
        for hit in body["results"]:
            if hit["knowledge_base_id"] != str(base) or hit["title"].startswith("privado-"):
                raise RuntimeError("La consulta devolvió una base o documento restringido.")
            ids.append(hit["chunk_id"])
        if body["warnings"] or (mode != "lexical" and len(ids) != 10):
            raise RuntimeError("Resultado incompleto o degradado; no se puede certificar la carga.")
    else:
        error = response.json().get("code", "http_error")
    return {
        "ms": (time.perf_counter() - started) * 1000,
        "status": response.status_code,
        "ids": ids,
        "error": error,
    }


def concurrent_load(
    call: Callable[[int], dict[str, Any]], workers: int, count: int = QUERIES
) -> dict[str, Any]:
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as executor:
        rows = list(executor.map(call, range(count)))
    return summary(rows, time.perf_counter() - started)


def pg_memory() -> int | None:
    name = os.environ.get("KRONRAG_SCALE_PG_CONTAINER")
    if not name:
        return None
    value = subprocess.run(
        ["docker", "exec", name, "cat", "/sys/fs/cgroup/memory.peak"],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    return (
        int(value.stdout.strip())
        if value.returncode == 0 and value.stdout.strip().isdigit()
        else None
    )


def run(
    count: int,
    bases_count: int,
    output: Path,
    workers: Iterable[int] = CONCURRENCY,
    query_count: int = QUERIES,
) -> dict[str, Any]:
    from kronrag.access import services
    from kronrag.access.actor import SCOPES, Actor
    from kronrag.api.app import create_app
    from kronrag.api.schemas import KnowledgeBaseIn
    from kronrag.core.db import engine, transaction
    from kronrag.core.models import KnowledgeIndex
    from kronrag.ingestion import bases
    from kronrag.stores import IndexRef
    from kronrag.stores.pgvector import STORE

    pattern = Pattern()
    started = time.perf_counter()
    with (
        running() as fake,
        TestClient(
            create_app(), base_url="http://localhost:8060", raise_server_exceptions=False
        ) as client,
    ):
        fake.dimensions = DIMENSIONS
        fake.vectors = pattern.embed
        with transaction() as session:
            owner = services.create_organization(
                session,
                organization="Carga",
                name="Carga",
                email="carga@example.com",
                password=uuid.uuid4().hex,
            )
            organization = owner.organization_id
            actor = Actor(organization, "benchmark", SCOPES)
            _, key = services.create_key(
                session,
                actor,
                name="prueba",
                scopes=sorted(SCOPES),
                knowledge_base_ids=None,
                expires_at=None,
            )
        headers = {"Authorization": f"Bearer {key}"}
        connection = client.post(
            "/api/v1/connections",
            headers=headers,
            json={
                "name": "simulado",
                "kind": "embedding",
                "model": "sintetico",
                "base_url": fake.url,
                "boundary": "local",
            },
        )
        connection.raise_for_status()
        cid = connection.json()["id"]
        probe = client.post(f"/api/v1/connections/{cid}/test", headers=headers)
        probe.raise_for_status()
        if probe.json()["dimensions"] != DIMENSIONS:
            raise RuntimeError("Dimensión del proveedor incorrecta.")
        created = []
        with transaction() as session:
            for i in range(bases_count):
                options = KnowledgeBaseIn(
                    name=f"Base {i}", language="simple", embedding_id=uuid.UUID(cid)
                )
                base_row, _ = bases.create(session, actor, options.model_dump())
                index_row = session.scalar(
                    select(KnowledgeIndex).where(KnowledgeIndex.knowledge_base_id == base_row.id)
                )
                if index_row is None:
                    raise RuntimeError("No se creó el índice.")
                created.append((base_row.id, index_row.id))
        for i, (base, index) in enumerate(created):
            seed(organization, base, index, count if i == 0 else 20, pattern)
        load_seconds = time.perf_counter() - started
        with engine().connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text("VACUUM ANALYZE"))
        base, index = created[0]
        exact = [search(client, key, base, q, "semantic") for q in pattern.questions]
        if any(row["status"] != 200 for row in exact):
            raise RuntimeError("La referencia exacta falló.")
        start = time.perf_counter()
        if not STORE.optimize(IndexRef(index, DIMENSIONS, False)):
            raise RuntimeError("No se construyó HNSW.")
        build_seconds = time.perf_counter() - start
        with transaction() as session:
            session.get_one(KnowledgeIndex, index).approximate = True
        approximate = [search(client, key, base, q, "semantic") for q in pattern.questions]
        if any(row["status"] != 200 for row in approximate):
            raise RuntimeError("La consulta HNSW falló.")
        recall = statistics.mean(
            len(set(a["ids"]) & set(b["ids"])) / 10 for a, b in zip(exact, approximate, strict=True)
        )
        report: dict[str, Any] = {
            "commit": os.environ.get("GITHUB_SHA", "local"),
            "count_main": count,
            "bases": bases_count,
            "count_total": count + (bases_count - 1) * 20,
            "dimension": DIMENSIONS,
            "cpu": os.cpu_count(),
            "platform": platform.platform(),
            "load_seconds": round(load_seconds, 2),
            "hnsw_seconds": round(build_seconds, 2),
            "recall_at_10": recall,
            "exact": summary(exact, sum(r["ms"] for r in exact) / 1000),
            "hnsw": summary(approximate, sum(r["ms"] for r in approximate) / 1000),
            "loads": [],
        }
        output.parent.mkdir(parents=True, exist_ok=True)
        for mode in ("semantic", "lexical", "hybrid"):
            for scope in ("main", "distributed"):
                if scope == "distributed" and bases_count < 2:
                    continue

                def call(number: int, mode: str = mode, scope: str = scope) -> dict[str, Any]:
                    chosen = (
                        base
                        if scope == "main"
                        else created[1 + number * (bases_count - 1) // query_count][0]
                    )
                    return search(
                        client,
                        key,
                        chosen,
                        pattern.questions[number % len(pattern.questions)],
                        mode,
                    )

                call(0)
                for concurrency in workers:
                    result = concurrent_load(call, concurrency, query_count)
                    report["loads"].append(
                        {"mode": mode, "scope": scope, "concurrency": concurrency, **result}
                    )
                    print("CARGA_RESULTADO", json.dumps(report["loads"][-1]), flush=True)
                    output.write_text(json.dumps(report, indent=2) + "\n")
        with engine().connect() as conn:
            report["db_bytes"] = conn.scalar(text("SELECT pg_database_size(current_database())"))
            report["pg_version"] = conn.scalar(text("SELECT version()"))
            report["maintenance_work_mem"] = conn.scalar(text("SHOW maintenance_work_mem"))
            report["parallel_maintenance_workers"] = conn.scalar(
                text("SHOW max_parallel_maintenance_workers")
            )
            report["pgvector"] = conn.scalar(
                text("SELECT extversion FROM pg_extension WHERE extname='vector'")
            )
            report["hnsw_scans"] = conn.scalar(
                text(
                    "SELECT coalesce(sum(idx_scan), 0)::bigint FROM pg_stat_user_indexes "
                    "WHERE indexrelname LIKE 'hnsw%'"
                )
            )
            report["chunk_count_verified"] = conn.scalar(text("SELECT count(*) FROM chunk"))
        if platform.system() == "Linux":
            import resource

            report["python_peak_rss_bytes"] = (
                resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
            )
        else:
            report["python_peak_rss_bytes"] = None
        report["postgres_peak_cgroup_bytes"] = pg_memory()
        measured = [
            row for row in report["loads"] if row["mode"] == "hybrid" and row["concurrency"] == 10
        ]
        report["r10_api_500ms_synthetic"] = (
            all(row["p95_ms"] <= 500 and row["ok"] == row["requests"] for row in measured)
            if count == 100_000 and bases_count == 1000 and len(measured) == 2
            else None
        )
        output.write_text(json.dumps(report, indent=2) + "\n")
        print("ESCALA_RESULTADO", json.dumps(report), flush=True)
        if report["chunk_count_verified"] != report["count_total"]:
            raise RuntimeError("El corpus no contiene la cantidad solicitada.")
        return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("count", type=int)
    parser.add_argument("output", type=Path)
    parser.add_argument("--bases", type=int, default=1000)
    args = parser.parse_args()
    if args.count < 20 or args.count % 20 or not 1 <= args.bases <= 1000:
        parser.error("count debe ser múltiplo de 20 y bases entre 1 y 1000")
    name = f"kronrag_scale_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(f"{SERVER}/postgres", autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    os.environ["KRONRAG_DATABASE_URL"] = f"{SERVER}/{name}"
    os.environ["KRONRAG_PRIVATE_PROVIDERS"] = "127.0.0.1"
    try:
        with tempfile.TemporaryDirectory() as folder:
            os.environ["KRONRAG_DATA_DIR"] = folder
            from kronrag.cli import _migrate
            from kronrag.core.db import engine

            _migrate()
            try:
                run(args.count, args.bases, args.output)
            finally:
                engine().dispose()
    finally:
        with psycopg.connect(f"{SERVER}/postgres", autocommit=True) as admin:
            admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


if __name__ == "__main__":
    main()
