"""Adaptador de PostgreSQL con pgvector 0.8 o posterior."""

import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from kronrag.core.db import engine
from kronrag.stores import Hit, IndexRef, VectorStore, Visibility
from kronrag.stores.visibility import condition

# Límites de HNSW en pgvector: por encima, la búsqueda sigue siendo exacta.
_VECTOR_LIMIT = 2000
_HALFVEC_LIMIT = 4000


def _literal(vector: list[float]) -> str:
    return "[" + ",".join(map(repr, vector)) + "]"


def _type(dimensions: int) -> str:
    return "vector" if dimensions <= _VECTOR_LIMIT else "halfvec"


def _name(index_id: uuid.UUID) -> str:
    return f"hnsw_{index_id.hex}"


class PgVectorStore:
    def add(
        self, session: Session, index: IndexRef, rows: list[tuple[uuid.UUID, list[float]]]
    ) -> None:
        if not rows:
            return
        session.execute(
            text(
                "INSERT INTO chunk_vector (chunk_id, index_id, embedding) "
                "VALUES (:chunk_id, :index_id, CAST(:embedding AS vector))"
            ),
            [
                {"chunk_id": chunk, "index_id": index.id, "embedding": _literal(vector)}
                for chunk, vector in rows
            ],
        )

    def search(
        self,
        session: Session,
        index: IndexRef,
        vector: list[float],
        *,
        limit: int,
        visibility: Visibility,
    ) -> list[Hit]:
        visible, values = condition(visibility)
        size, kind = int(index.dimensions), _type(index.dimensions)
        # La conversión y el identificador literal son los del índice parcial: sin ellos,
        # PostgreSQL no lo usaría. Un UUID y un entero no pueden llevar otra cosa.
        distance = (
            f"(v.embedding::{kind}({size})) <=> CAST(:vector AS {kind}({size}))"
            if index.approximate
            else "v.embedding <=> CAST(:vector AS vector)"
        )
        if index.approximate:
            # Con filtros, HNSW sigue buscando hasta completar el límite.
            session.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
            session.execute(text(f"SET LOCAL hnsw.ef_search = {min(max(limit * 2, 100), 1000)}"))
        rows = session.execute(
            text(
                f"SELECT v.chunk_id, {distance} AS distance "  # noqa: S608
                "FROM chunk_vector v JOIN chunk c ON c.id = v.chunk_id "
                "JOIN document d ON d.id = c.document_id "
                f"WHERE v.index_id = '{index.id}' AND {visible} "
                "ORDER BY distance LIMIT :limit"
            ),
            {**values, "vector": _literal(vector), "limit": limit},
        )
        return [Hit(row.chunk_id, 1.0 - float(row.distance)) for row in rows]

    def optimize(self, index: IndexRef) -> bool:
        if index.dimensions > _HALFVEC_LIMIT:
            return False
        kind, name = _type(index.dimensions), _name(index.id)
        with engine().connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            # Uno a medias, de un intento anterior, no sirve y estorba.
            valid = connection.scalar(
                text(
                    "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                    "WHERE c.relname = :name"
                ),
                {"name": name},
            )
            if valid:
                return True
            connection.execute(text(f"DROP INDEX CONCURRENTLY IF EXISTS {name}"))
            connection.execute(
                text(
                    f"CREATE INDEX CONCURRENTLY {name} ON chunk_vector USING hnsw "
                    f"((embedding::{kind}({int(index.dimensions)})) {kind}_cosine_ops) "
                    f"WHERE index_id = '{index.id}'"
                )
            )
        return True

    def drop(self, index_id: uuid.UUID) -> None:
        with engine().connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            connection.execute(text(f"DROP INDEX CONCURRENTLY IF EXISTS {_name(index_id)}"))


# El único motor de la 0.1. Con el segundo (T5-01) lo elegirá la configuración.
STORE: VectorStore = PgVectorStore()
