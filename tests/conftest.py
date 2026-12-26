"""Cada prueba empieza con una organización y una base de datos vacía, en PostgreSQL real."""

import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from fake_provider import FakeProvider, running

SERVER = os.environ.get("KRONRAG_TEST_DATABASE", "postgresql://postgres@127.0.0.1:55432")
DATABASE = f"kronrag_test_{uuid.uuid4().hex[:8]}"
os.environ["KRONRAG_DATABASE_URL"] = f"{SERVER}/{DATABASE}"
os.environ["KRONRAG_PRIVATE_PROVIDERS"] = "127.0.0.1"
os.environ["KRONRAG_PRIVATE_IDENTITIES"] = "127.0.0.1,localhost"
_DATA = tempfile.TemporaryDirectory(prefix="kronrag-", ignore_cleanup_errors=True)
os.environ["KRONRAG_DATA_DIR"] = _DATA.name

from kronrag.core.config import settings  # noqa: E402

settings()  # Se lee una vez, antes de que una prueba cambie el entorno.

PASSWORD = "una contraseña larga de prueba"


@pytest.fixture(scope="session")
def _database() -> Iterator[None]:
    with psycopg.connect(f"{SERVER}/postgres", autocommit=True) as server:
        server.execute(f'CREATE DATABASE "{DATABASE}"')
    from kronrag.cli import _migrate
    from kronrag.core.db import engine

    _migrate()
    yield
    engine().dispose()
    with psycopg.connect(f"{SERVER}/postgres", autocommit=True) as server:
        server.execute(f'DROP DATABASE "{DATABASE}" WITH (FORCE)')


@pytest.fixture
def database(_database: None) -> Iterator[None]:
    from sqlalchemy import text

    from kronrag.core.db import transaction

    yield
    with transaction() as session:
        session.execute(text("TRUNCATE organization, throttle CASCADE"))
        session.execute(text("DELETE FROM setting WHERE key <> 'master_key'"))


@pytest.fixture
def provider() -> Iterator[FakeProvider]:
    with running() as fake:
        yield fake


class Api:
    """Cliente con una clave. Falla si la respuesta no es la esperada."""

    def __init__(self, client: Any, key: str) -> None:
        self.client = client
        self.key = key

    def __call__(self, method: str, path: str, expect: int = 200, **options: Any) -> Any:
        headers = {"Authorization": f"Bearer {self.key}", **options.pop("headers", {})}
        response = self.client.request(method, f"/api/v1{path}", headers=headers, **options)
        assert response.status_code == expect, response.text
        kind = "" if response.status_code == 204 else response.headers.get("content-type", "")
        return response.json() if "json" in kind else response

    def key_with(self, *scopes: str, **options: Any) -> Api:
        body = {"name": "otra", "scopes": list(scopes), **options}
        return Api(self.client, self("POST", "/api-keys", 201, json=body)["secret"])

    def base(self, name: str = "Base", **options: Any) -> str:
        return str(self("POST", "/knowledge-bases", 201, json={"name": name, **options})["id"])

    def connection(self, provider: FakeProvider, kind: str = "embedding", **options: Any) -> str:
        body = {
            "name": f"{kind}-{uuid.uuid4().hex[:6]}",
            "kind": kind,
            "base_url": provider.url,
            "model": "falso",
            "boundary": "local",
            **options,
        }
        created = self("POST", "/connections", 201, json=body)
        self("POST", f"/connections/{created['id']}/test")
        return str(created["id"])

    def text(self, base: str, text: str, expect: int = 202, **options: Any) -> Any:
        body = {"text": text, "format": "markdown", **options}
        return self("POST", f"/knowledge-bases/{base}/documents/text", expect, json=body)

    def file(self, base: str, name: str, data: bytes, expect: int = 202, **fields: Any) -> Any:
        path = f"/knowledge-bases/{base}/documents"
        return self("POST", path, expect, files={"file": (name, data)}, data=fields)

    def search(self, base: str, query: str, **options: Any) -> list[dict[str, Any]]:
        body = {"query": query, "knowledge_base_ids": [base], **options}
        return list(self("POST", "/search", json=body)["results"])


@pytest.fixture
def client(database: None) -> Iterator[Any]:
    from fastapi.testclient import TestClient

    from kronrag.api.app import create_app

    with TestClient(create_app(), base_url="http://localhost:8060") as test_client:
        yield test_client


@pytest.fixture
def organization(client: Any) -> Callable[[str], Api]:
    """Crea una organización y devuelve un cliente con todos los alcances."""
    from kronrag.access import services
    from kronrag.access.actor import SCOPES, Actor
    from kronrag.core.db import transaction

    def create(name: str) -> Api:
        with transaction() as session:
            user = services.create_organization(
                session,
                organization=name,
                name="Ada",
                email=f"{name.lower()}@example.com",
                password=PASSWORD,
            )
            actor = Actor(user.organization_id, "test", SCOPES)
            _, key = services.create_key(
                session,
                actor,
                name="pruebas",
                scopes=sorted(SCOPES),
                knowledge_base_ids=None,
                expires_at=None,
            )
        return Api(client, key)

    return create


@pytest.fixture
def api(organization: Callable[[str], Api]) -> Api:
    return organization("Acme")


@pytest.fixture(autouse=True)
def _extraction(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Extrae en este proceso, que es más rápido. ``test_extraction`` prueba el aislado."""
    if request.node.get_closest_marker("sandbox"):
        return
    from kronrag.extraction.formats import extract
    from kronrag.ingestion import pipeline

    monkeypatch.setattr(
        pipeline, "extract_file", lambda path, kind: extract(kind, path.read_bytes())
    )


@pytest.fixture
def work(database: None) -> Callable[[], int]:
    """Ejecuta los trabajos pendientes, también los que esperan un reintento."""
    from sqlalchemy import text

    from kronrag import worker
    from kronrag.core.db import transaction

    def drain(limit: int = 100) -> int:
        done = 0
        while done < limit:
            with transaction() as session:
                session.execute(text("UPDATE job SET run_after = now() WHERE status = 'queued'"))
            if not worker.run_one():
                break
            done += 1
        return done

    return drain


@pytest.fixture
def consistent(database: None) -> Iterator[None]:
    """Al terminar, archivos, fragmentos y vectores deben coincidir."""
    from kronrag.ingestion.consistency import check

    yield
    assert check() == []


@pytest.fixture
def here() -> Path:
    return Path(__file__).resolve().parent


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[str, str]]:
    """Dirección y enlace de instalación, tal como los enseña el contenedor."""
    name = f"kronrag_console_{uuid.uuid4().hex[:8]}"
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    url = f"http://localhost:{port}"
    folder = tmp_path_factory.mktemp("console")
    log = folder / "log.txt"
    environment = os.environ | {
        "KRONRAG_DATABASE_URL": f"{SERVER}/{name}",
        "KRONRAG_DATA_DIR": str(folder / "data"),
        "KRONRAG_PUBLIC_URL": url,
        "KRONRAG_PORT": str(port),
        "KRONRAG_MODELS_DIR": str(folder / "models"),
        "PYTHONIOENCODING": "utf-8",
    }
    with psycopg.connect(f"{SERVER}/postgres", autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    with log.open("wb") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "kronrag.cli", "serve"],
            env=environment,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
    try:
        for _ in range(150):
            try:
                if httpx.get(f"{url}/health/ready").status_code == 200:
                    break
            except httpx.TransportError:
                pass
            assert process.poll() is None, log.read_text("utf-8")
            time.sleep(0.2)
        link = re.search(r"http://\S+/#/setup/\S+", log.read_text("utf-8"))
        assert link, log.read_text("utf-8")
        yield url, link[0]
    finally:
        process.terminate()
        process.wait(30)
        with psycopg.connect(f"{SERVER}/postgres", autocommit=True) as admin:
            admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
