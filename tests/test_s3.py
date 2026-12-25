"""Archivos originales en S3: siempre con uno simulado y, si hay Docker, con uno de verdad."""

import hashlib
import os
import re
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
import pytest
from pydantic import SecretStr

from kronrag.core import s3
from kronrag.core.config import settings
from kronrag.core.errors import NotFound, StorageError
from kronrag.ingestion import files
from kronrag.ingestion.consistency import check

GATEWAY = "versity/versitygw:v1.12.0"


class FakeS3:
    """En memoria. Vuelve a firmar cada petición y rechaza lo que no cuadre."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.failures: list[int] = []
        self.pages = 0

    def handler(self) -> type[BaseHTTPRequestHandler]:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: object) -> None:
                pass

            def _answer(self, status: int, body: bytes = b"") -> None:
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _handle(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                digest = hashlib.sha256(body).hexdigest()
                expected = s3.sign(
                    self.command,
                    httpx.URL(f"http://{self.headers['Host']}{self.path}"),
                    region="eu-west-1",
                    access_key="cuenta",
                    secret_key="secreto-de-prueba",
                    digest=digest,
                    at=datetime.strptime(self.headers["x-amz-date"], "%Y%m%dT%H%M%SZ"),
                )
                if self.headers["Authorization"] != expected["authorization"]:
                    return self._answer(403, b"<Error>quien-llama</Error>")
                if fake.failures:
                    return self._answer(fake.failures.pop(0))
                url = urlsplit(self.path)
                key = unquote(url.path).removeprefix("/originales").removeprefix("/")
                if self.command == "PUT":
                    fake.objects[key] = body
                    return self._answer(200)
                if self.command == "DELETE":
                    fake.objects.pop(key, None)
                    return self._answer(204)
                if key:
                    found = fake.objects.get(key)
                    return self._answer(404) if found is None else self._answer(200, found)
                asked = {name: value[0] for name, value in parse_qs(url.query).items()}
                names = sorted(k for k in fake.objects if k.startswith(asked.get("prefix", "")))
                start = int(asked.get("continuation-token", 0))
                fake.pages += 1
                items = "".join(
                    f"<Contents><Key>{k}</Key><Size>{len(fake.objects[k])}</Size>"
                    "<LastModified>2020-01-01T00:00:00.000Z</LastModified></Contents>"
                    for k in names[start : start + 2]
                )
                more = start + 2
                token = (
                    ""
                    if more >= len(names)
                    else f"<NextContinuationToken>{more}</NextContinuationToken>"
                )
                space = "http://s3.amazonaws.com/doc/2006-03-01/"
                page = f'<ListBucketResult xmlns="{space}">{items}{token}</ListBucketResult>'
                return self._answer(200, page.encode())

            do_GET = do_PUT = do_DELETE = _handle

        return Handler


def _configure(monkeypatch: pytest.MonkeyPatch, endpoint: str, **changes: object) -> None:
    values = {
        "s3_bucket": "originales",
        "s3_endpoint": endpoint,
        "s3_region": "eu-west-1",
        "s3_access_key_id": "cuenta",
        "s3_secret_access_key": SecretStr("secreto-de-prueba"),
        "s3_prefix": "",
        **changes,
    }
    for name, value in values.items():
        monkeypatch.setattr(settings(), name, value)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeS3]:
    server_state = FakeS3()
    server = ThreadingHTTPServer(("127.0.0.1", 0), server_state.handler())
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _configure(monkeypatch, f"http://127.0.0.1:{server.server_port}")
    yield server_state
    server.shutdown()
    server.server_close()


@pytest.fixture
def gateway(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """versitygw: un servidor S3 que no ha escrito quien escribió el cliente."""
    name = f"kronrag-test-s3-{uuid.uuid4().hex[:6]}"
    where = ("-p", "127.0.0.1::7070", "--tmpfs", "/data")
    account = ("-e", "ROOT_ACCESS_KEY=cuenta", "-e", "ROOT_SECRET_KEY=secreto-de-prueba")
    server = (GATEWAY, "--region", "eu-west-1", "posix", "/data")
    subprocess.run(
        ["docker", "run", "--detach", "--name", name, *where, *account, *server],
        check=True,
        capture_output=True,
    )
    try:
        shown = subprocess.run(["docker", "port", name, "7070"], capture_output=True, text=True)
        port = shown.stdout.split(":")[-1].strip()
        _configure(monkeypatch, f"http://127.0.0.1:{port}")
        # Para él, una carpeta es un contenedor.
        inside = ["docker", "exec", name, "mkdir", "-p", "/data/originales"]
        subprocess.run(inside, check=True, capture_output=True)
        for attempt in range(60):
            try:
                assert files.store().listing() == {}
                break
            except StorageError:
                if attempt == 59:
                    raise
                time.sleep(0.5)
        yield
    finally:
        subprocess.run(["docker", "rm", "--force", name], capture_output=True)


@pytest.fixture(
    params=[
        "fake",
        pytest.param(
            "gateway",
            marks=pytest.mark.skipif("KRONRAG_TEST_S3" not in os.environ, reason="Falta S3"),
        ),
    ]
)
def bucket(request: pytest.FixtureRequest) -> str:
    request.getfixturevalue(request.param)
    return str(request.param)


@pytest.mark.parametrize(
    ("query", "headers", "expected"),
    [
        (
            "test.txt",
            {"Range": "bytes=0-9"},
            "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41",
        ),
        (
            "?max-keys=2&prefix=J",
            {},
            "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7",
        ),
    ],
)
def test_the_signature_is_the_one_in_the_aws_documentation(query, headers, expected):
    signed = s3.sign(
        "GET",
        httpx.URL(f"https://examplebucket.s3.amazonaws.com/{query}"),
        region="us-east-1",
        access_key="AKIAIOSFODNN7EXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        digest=hashlib.sha256(b"").hexdigest(),
        at=datetime(2013, 5, 24, tzinfo=UTC),
        headers=headers,
    )
    assert signed["authorization"].endswith(f"Signature={expected}")


def test_a_document_lives_and_dies_in_s3(bucket, api, work):
    base = api.base()
    data = "El plazo de devolución es de 30 días.\n".encode() * 500
    document = api.file(base, "plazos ñ.txt", data)["document"]["id"]
    work()
    assert api.search(base, "plazo de devolución")
    (key,) = files.store().listing()
    assert not files.path_for(key).exists()
    assert files.store().listing()[key].size == len(data)

    shown = api("GET", f"/documents/{document}/file")
    assert shown.content == data
    assert "plazos%20%C3%B1.txt" in shown.headers["content-disposition"]
    part = api("GET", f"/documents/{document}/file", 206, headers={"Range": "bytes=0-1"})
    assert part.content == data[:2]
    assert check() == []

    api("DELETE", f"/documents/{document}", 204)
    work()
    assert files.store().listing() == {}


def test_the_volume_moves_to_s3(bucket, api, work, monkeypatch):
    name = settings().s3_bucket
    monkeypatch.setattr(settings(), "s3_bucket", "")
    base = api.base()
    for n in range(5):
        api.text(base, f"Documento número {n}.")
    work()
    here = files.store().listing()
    monkeypatch.setattr(settings(), "s3_bucket", name)
    monkeypatch.setattr(settings(), "s3_prefix", "/kronrag/uno/")
    assert len([p for p in check() if p.startswith("Falta el archivo")]) == 5

    copied, already = files.move_to_s3()
    assert copied >= 5
    assert already == 0
    assert files.move_to_s3() == (0, copied)
    assert set(here) <= set(files.store().listing())
    # El volumen sigue entero: volver atrás es quitar la variable.
    assert set(files.Volume().listing()) >= set(here)
    api("POST", f"/knowledge-bases/{base}/reindex", 202)
    work()
    assert not [p for p in check() if p.startswith("Falta")]


def test_a_failing_store_is_a_retry_and_not_a_loss(fake, api, work):
    base = api.base()
    fake.failures = [500]
    refused = api.text(base, "Uno.", 503)
    assert refused["code"] == "storage_error"
    assert api("GET", f"/knowledge-bases/{base}/documents")["total"] == 0
    document = api.text(base, "Dos.")["document"]["id"]
    fake.failures = [503, 503]
    work()
    assert api("GET", f"/documents/{document}")["status"] == "ready"
    fake.objects.clear()
    api("GET", f"/documents/{document}/file", 404)
    assert len(check()) == 1


def test_errors_carry_neither_the_key_nor_what_the_server_says(fake, api, monkeypatch, caplog):
    monkeypatch.setattr(settings(), "s3_secret_access_key", SecretStr("clave-equivocada"))
    shown = api.text(api.base(), "Uno.", 503)
    for secret in ("clave-equivocada", "quien-llama", "cuenta"):
        assert secret not in str(shown) + caplog.text
    assert "403" in shown["detail"]
    assert "clave-equivocada" not in repr(files.S3()._bucket)


def test_a_missing_file_does_not_retry(fake, api, work):
    document = api.text(api.base(), "Uno.")["document"]["id"]
    fake.objects.clear()
    assert work() == 1
    shown = api("GET", f"/documents/{document}")
    assert shown["status"] == "failed"
    with pytest.raises(NotFound), files.store().local("no/está"):
        pass


def test_only_the_configured_address_may_be_private(fake):
    from kronrag.core import net
    from kronrag.core.errors import BlockedAddress

    assert net.resolve(httpx.URL(settings().s3_endpoint), "storage") == "127.0.0.1"
    with pytest.raises(BlockedAddress):
        net.resolve(httpx.URL("http://127.0.0.1:1/"), "storage")


def test_the_list_has_pages(fake):
    store = files.store()
    for n in range(5):
        store.save(f"a/{n}", b"x")
    assert len(store.listing()) == 5
    assert fake.pages == 3
    assert re.fullmatch(r"https://s3\.eu-west-1\.amazonaws\.com", s3_default())


def s3_default() -> str:
    from kronrag.core.config import Settings

    return Settings(s3_region="eu-west-1").s3_address
