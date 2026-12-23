"""Mide la búsqueda con datos sintéticos en una base de datos que crea y borra.

Uso: ``uv run --with numpy python deploy/measure.py [fragmentos] [dimensiones]``

Los vectores forman grupos, como los de un modelo, y las palabras siguen la ley de Zipf. Sirve
para comparar modos y configuraciones en la misma máquina, no para prometer tiempos.
"""

import os
import statistics
import sys
import tempfile
import time
import uuid
from collections.abc import Callable
from typing import Any

import numpy as np
import psycopg

SERVER = os.environ.get("KRONRAG_TEST_DATABASE", "postgresql://postgres@127.0.0.1:55432")
QUERIES = 40


def timed(action: Callable[[int], Any]) -> tuple[str, list[Any]]:
    times, results = [], []
    action(0)  # Fuera de la medida: conexión y caché frías.
    for number in range(QUERIES):
        started = time.perf_counter()
        results.append(action(number))
        times.append((time.perf_counter() - started) * 1000)
    p95 = statistics.quantiles(times, n=20)[-1]
    return f"{statistics.median(times):6.1f} | {p95:6.1f}", results


def main(count: int, dimensions: int) -> None:
    from sqlalchemy import text

    from kronrag.access import services
    from kronrag.cli import _migrate
    from kronrag.core.db import engine, transaction
    from kronrag.core.models import Document, DocumentVersion, KnowledgeBase, KnowledgeIndex
    from kronrag.retrieval import lexical
    from kronrag.stores import IndexRef, Visibility
    from kronrag.stores.pgvector import STORE

    _migrate()
    random = np.random.default_rng(7)
    centers = random.normal(size=(200, dimensions))

    def vectors(size: int) -> Any:
        found = centers[random.integers(0, 200, size)] + random.normal(size=(size, dimensions))
        return found / np.linalg.norm(found, axis=1, keepdims=True)

    vocabulary = [f"palabra{number}" for number in range(30_000)]

    def words(size: int) -> str:
        ranks = np.minimum(random.zipf(1.3, size), len(vocabulary)) - 1
        return " ".join(vocabulary[rank] for rank in ranks)

    with transaction() as session:
        organization = services.create_organization(
            session, organization="M", name="M", email="m@example.com", password=uuid.uuid4().hex
        ).organization_id
        base = KnowledgeBase(
            organization_id=organization, name="M", language="simple", chunking={}, retrieval={}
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
            dimensions=dimensions,
        )
        session.add(index)
        documents = []
        for number in range(count // 20):
            document = Document(
                organization_id=organization,
                knowledge_base_id=base.id,
                title=f"D{number}",
                source="text",
                # Uno de cada diez, restringido.
                allowed_principals=["ana"] if number % 10 == 0 else None,
            )
            session.add(document)
            documents.append(document)
        session.flush()
        versions = []
        for document in documents:
            version = DocumentVersion(
                organization_id=organization,
                document_id=document.id,
                number=1,
                status="ready",
                filename="d.txt",
                media_type="text/plain",
                size=1,
                sha256=uuid.uuid4().hex * 2,
                storage_key=uuid.uuid4().hex,
            )
            session.add(version)
            versions.append(version)
        session.flush()
        for document, version in zip(documents, versions, strict=True):
            document.current_version_id = version.id
        ids = [uuid.uuid4() for _ in range(count)]
        raw: Any = session.connection().connection.driver_connection
        with raw.cursor() as cursor:
            columns = "id, organization_id, index_id, document_id, version_id, ordinal, text"
            with cursor.copy(
                f"COPY chunk ({columns}, context, headings, char_start, char_end, terms, length, "
                "created_at) FROM STDIN"
            ) as copy:
                now = time.strftime("%Y-%m-%d %H:%M:%S+00")
                for number, chunk in enumerate(ids):
                    parent = number // 20 % len(documents)
                    owner = (documents[parent].id, versions[parent].id, number)
                    body = words(180)
                    row = (chunk, organization, index.id, *owner, body)
                    copy.write_row((*row, "", "{}", 0, len(body), "", 180, now))
            terms = lexical.terms_sql("text", "simple")
            cursor.execute(f"UPDATE chunk SET terms = {terms}")  # noqa: S608
            with cursor.copy(
                "COPY chunk_vector (chunk_id, index_id, embedding) FROM STDIN"
            ) as copy:
                for start in range(0, count, 2000):
                    part = ids[start : start + 2000]
                    for chunk, vector in zip(part, vectors(len(part)), strict=True):
                        literal = "[" + ",".join(f"{value:.6f}" for value in vector) + "]"
                        copy.write_row((chunk, index.id, literal))
        reference = IndexRef(index.id, dimensions, False)
        visibility = {
            name: Visibility(organization, principals)
            for name, principals in (("sin identidad", ()), ("con identidad", ("ana",)))
        }
    with engine().connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text("VACUUM ANALYZE"))

    queries = vectors(QUERIES)
    # Las cien palabras más frecuentes hacen de «el», «de» o «que»: en español no se indexan.
    phrases = {
        "con palabras muy comunes": [words(6) for _ in range(QUERIES)],
        "sin ellas": [
            " ".join(random.choice(vocabulary[100:5000], 4).tolist()) for _ in range(QUERIES)
        ],
    }

    def semantic(reference: IndexRef, visible: Visibility) -> Callable[[int], set[uuid.UUID]]:
        def search(number: int) -> set[uuid.UUID]:
            with transaction() as session:
                vector = queries[number].tolist()
                hits = STORE.search(session, reference, vector, limit=10, visibility=visible)
                return {hit.chunk_id for hit in hits}

        return search

    def words_only(phrases: list[str]) -> Callable[[int], int]:
        def search(number: int) -> int:
            with transaction() as session:
                options = {"limit": 50, "visibility": visibility["sin identidad"]}
                return len(lexical.search(session, index.id, "simple", phrases[number], **options))

        return search

    print(f"{count} fragmentos de 180 palabras, {dimensions} dimensiones, {QUERIES} consultas\n")
    print("| Búsqueda | Mediana (ms) | p95 (ms) | Recall@10 |\n|---|---|---|---|")
    for name, chosen in phrases.items():
        print(f"| BM25, {name} | {timed(words_only(chosen))[0]} | — |")
    exact = {}
    for name, visible in visibility.items():
        line, exact[name] = timed(semantic(reference, visible))
        print(f"| Vectorial exacta, {name} | {line} | 1.000 |")
    started = time.perf_counter()
    STORE.optimize(reference)
    built = time.perf_counter() - started
    approximate = IndexRef(reference.id, dimensions, True)
    for name, visible in visibility.items():
        line, found = timed(semantic(approximate, visible))
        recall = statistics.mean(
            len(a & b) / len(a) for a, b in zip(exact[name], found, strict=True)
        )
        print(f"| Vectorial HNSW, {name} | {line} | {recall:.3f} |")
    # PostgreSQL publica sus estadísticas, como mucho, una vez por segundo y al cerrar una consulta.
    time.sleep(1.5)
    semantic(approximate, visibility["sin identidad"])(0)
    with engine().connect() as connection:
        used = connection.scalar(
            text("SELECT idx_scan FROM pg_stat_user_indexes WHERE indexrelname LIKE 'hnsw%'")
        )
    print(f"\nHNSW construido en {built:.1f} s. PostgreSQL lo usó {used} veces.")
    engine().dispose()


if __name__ == "__main__":
    database = f"kronrag_measure_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(f"{SERVER}/postgres", autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{database}"')
    os.environ["KRONRAG_DATABASE_URL"] = f"{SERVER}/{database}"
    try:
        with tempfile.TemporaryDirectory() as folder:
            os.environ["KRONRAG_DATA_DIR"] = folder
            main(*(int(value) for value in (sys.argv[1:] + ["5000", "768"][len(sys.argv) - 1 :])))
    finally:
        with psycopg.connect(f"{SERVER}/postgres", autocommit=True) as admin:
            admin.execute(f'DROP DATABASE "{database}" WITH (FORCE)')
