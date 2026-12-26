"""Conexión y transacciones.

``transaction()`` abre, confirma y cierra. No se llama a un proveedor dentro de una: dejaría
filas bloqueadas y conexiones ocupadas mientras responde.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from kronrag.core import tracing
from kronrag.core.config import settings


def database_url() -> str:
    url = settings().database_url.get_secret_value()
    if not url:
        raise SystemExit("Falta KRONRAG_DATABASE_URL, como postgresql://usuario:clave@host/base.")
    scheme, _, rest = url.partition("://")
    return f"postgresql+psycopg://{rest}" if scheme in ("postgres", "postgresql") else url


@lru_cache
def engine() -> Engine:
    created = create_engine(
        database_url(),
        pool_size=10,
        max_overflow=20,
        pool_pre_ping=True,
        # Un error llevaría a los registros el texto de documentos y consultas.
        hide_parameters=True,
        # Sin sentencias preparadas: el planificador ve los valores y puede usar los índices
        # parciales, y funciona detrás de PgBouncer.
        connect_args={"prepare_threshold": None, "connect_timeout": 10},
    )
    tracing.watch(created)
    return created


@lru_cache
def _factory() -> sessionmaker[Session]:
    return sessionmaker(engine(), expire_on_commit=False)


@contextmanager
def transaction() -> Iterator[Session]:
    with _factory()() as session, session.begin():
        yield session
