"""``kronrag load``: una carpeta y una base que acaban iguales."""

import os
import subprocess
import sys

import httpx
import pytest
from conftest import PASSWORD

from kronrag import load


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "docs" / "guías").mkdir(parents=True)
    (tmp_path / "docs" / "envíos.md").write_text("Los envíos tardan tres días.", "utf-8")
    (tmp_path / "docs" / "guías" / "pagos.txt").write_text("Se paga con tarjeta.", "utf-8")
    return tmp_path / "docs"


@pytest.fixture
def sync(api, client, work, monkeypatch, folder):
    """La orden, contra la API de estas pruebas. Mientras espera, trabajan los workers."""
    # Lo mínimo que tiene la clave que crea el kit.
    key = api.key_with("documents:read", "documents:write").key
    monkeypatch.setenv("KRONRAG_API_KEY", key)
    monkeypatch.setattr(load.time, "sleep", lambda _: work())

    def connect(_, key):
        headers = {"Authorization": f"Bearer {key}"}
        return httpx.Client(
            transport=client._transport, base_url="http://localhost:8060", headers=headers
        )

    def run(base, **options):
        report = load.run(folder, url="", base=base, connect=connect, **options)
        return dict(report.counts), report.failures

    return run


def _documents(api, base):
    found = api("GET", f"/knowledge-bases/{base}/documents")["items"]
    return {document["external_id"]: document for document in found}


def test_repeating_it_only_loads_what_changed(api, sync, folder):
    base = api.base()
    assert sync(base) == ({"nuevo": 2}, [])
    assert set(_documents(api, base)) == {"envíos.md", "guías/pagos.txt"}
    assert "tres días" in api.search(base, "envíos")[0]["text"]
    assert sync(base) == ({"igual": 2}, [])
    (folder / "envíos.md").write_text("Los envíos tardan cinco días.", "utf-8")
    assert sync(base) == ({"igual": 1, "cambiado": 1}, [])
    assert "cinco días" in api.search(base, "envíos")[0]["text"]


def test_a_changed_file_keeps_its_permissions_and_attributes(api, sync, folder):
    """La API quita lo que no se repite: un documento restringido quedaría a la vista de todos."""
    base = api.base()
    sync(base)
    document = _documents(api, base)["envíos.md"]
    change = {"allowed_principals": ["grupo:almacén"], "attributes": {"área": "logística"}}
    api("PATCH", f"/documents/{document['id']}", json=change)
    (folder / "envíos.md").write_text("Los envíos tardan cinco días.", "utf-8")
    assert sync(base)[0]["cambiado"] == 1
    now = _documents(api, base)["envíos.md"]
    assert {name: now[name] for name in change} == change
    assert api.search(base, "envíos") == []
    assert len(api.search(base, "envíos", principals=["grupo:almacén"])) == 1


def test_delete_only_touches_its_prefix_and_files(api, sync, folder):
    base = api.base()
    api.file(base, "otro.txt", b"De otra carpeta.", external_id="otra/pagos.txt")
    api.file(base, "suelto.txt", b"Sin identificador.")
    api.text(base, "Una fila de una tabla.", external_id="docs/fila-7")
    sync(base, prefix="docs")
    (folder / "guías" / "pagos.txt").unlink()
    # Sin pedirlo, no se borra. Al ensayar, tampoco.
    assert sync(base, prefix="docs") == ({"igual": 1}, [])
    assert sync(base, prefix="docs", delete=True, dry=True) == ({"igual": 1, "borrado": 1}, [])
    assert "docs/guías/pagos.txt" in _documents(api, base)
    assert sync(base, prefix="/docs/", delete=True) == ({"igual": 1, "borrado": 1}, [])
    assert set(_documents(api, base)) == {"docs/envíos.md", "otra/pagos.txt", "docs/fila-7", None}


def test_nothing_is_deleted_by_mistake(api, sync, folder):
    base = api.base()
    sync(base, prefix="docs")
    with pytest.raises(SystemExit, match="--prefix"):
        sync(base, delete=True)
    # Lo que se ve cuando la carpeta no se montó bien.
    for path in (folder / "envíos.md", folder / "guías" / "pagos.txt"):
        path.unlink()
    with pytest.raises(SystemExit, match="No hay archivos"):
        sync(base, prefix="docs", delete=True)
    assert len(_documents(api, base)) == 2


def test_what_fails_is_said_and_tried_again(api, sync, folder, capsys):
    base = api.base()
    (folder / "roto.pdf").write_bytes(b"no es un pdf")
    (folder / "roto.json").write_text("{", "utf-8")
    (folder / "foto.png").write_bytes(b"\x89PNG")
    (folder / ".env").write_text("SECRETO=1", "utf-8")
    counts, failures = sync(base)
    assert counts == {"nuevo": 3, "no admitido": 1}
    # Uno lo rechaza la API y otro falla al procesarse.
    assert sorted(failures) == ["roto.json", "roto.pdf"]
    shown = capsys.readouterr()
    assert "no es un PDF" in shown.err
    assert ".env" not in shown.out + shown.err
    counts, failures = sync(base)
    assert counts == {"igual": 2, "reintentado": 1, "no admitido": 1}
    assert sorted(failures) == ["roto.json", "roto.pdf"]


def test_a_new_version_that_fails_is_not_taken_for_ready(api, sync, folder):
    """Con la anterior publicada, el documento sigue en ``ready``."""
    base = api.base()
    (folder / "datos.json").write_text('{"plazo": 3}', "utf-8")
    assert sync(base)[1] == []
    (folder / "datos.json").write_text("{", "utf-8")
    assert sync(base) == ({"igual": 2, "cambiado": 1}, ["datos.json"])
    assert _documents(api, base)["datos.json"]["status"] == "ready"


def test_temporary_errors_are_retried(monkeypatch, tmp_path):
    slept = []
    monkeypatch.setattr(load.time, "sleep", slept.append)
    answers = [
        httpx.Response(429, headers={"Retry-After": "7"}),
        httpx.Response(503),
        httpx.Response(200, json={"bien": True}),
    ]
    sent = []

    def handle(request):
        sent.append(request.read())
        return answers[len(sent) - 1]

    path = tmp_path / "a.txt"
    path.write_bytes(b"contenido entero")
    with httpx.Client(transport=httpx.MockTransport(handle), base_url="http://kronrag") as http:
        assert load._call(http, "POST", "/x", file=path, data={"a": "b"}) == {"bien": True}
        assert slept == [7, 2]
        # Cada intento manda el archivo desde el principio.
        assert all(b"contenido entero" in body for body in sent)
        answers.append(httpx.Response(403, json={"detail": "Falta un alcance."}))
        with pytest.raises(load.Rejected, match="Falta un alcance"):
            load._call(http, "GET", "/x")
    assert len(sent) == 4


def test_links_are_not_followed(tmp_path):
    secret = tmp_path / "fuera"
    secret.mkdir()
    (secret / "clave.txt").write_text("secreto", "utf-8")
    inside = tmp_path / "docs"
    inside.mkdir()
    (inside / "a.txt").write_text("a", "utf-8")
    try:
        (inside / "carpeta").symlink_to(secret, target_is_directory=True)
        (inside / "clave.txt").symlink_to(secret / "clave.txt")
    except OSError:
        pytest.skip("Este sistema no deja crear enlaces")
    assert [name for name, _ in load._files(inside)] == ["a.txt"]


def test_the_command_itself(server, folder):
    url, link = server
    with httpx.Client(base_url=f"{url}/api/v1", headers={"X-KronRAG-Console": "1"}) as console:
        owner = {"organization": "Acme", "name": "Ada", "email": "ada@example.com"}
        code = link.rpartition("/")[2]
        done = console.post("/setup", json={**owner, "code": code, "password": PASSWORD})
        assert done.is_success, done.text
        base = console.post("/knowledge-bases", json={"name": "Ayuda"}).json()["id"]
        key = {"name": "carga", "scopes": ["documents:read", "documents:write"]}
        secret = console.post("/api-keys", json=key).json()["secret"]
    settings = {"KRONRAG_URL": url, "KRONRAG_API_KEY": secret, "KRONRAG_BASE": base}

    def run(*options):
        return subprocess.run(
            [sys.executable, "-m", "kronrag.cli", "load", folder, *options],
            env=os.environ | settings | {"PYTHONIOENCODING": "utf-8"},
            capture_output=True,
            encoding="utf-8",
            timeout=90,
        )

    done = run()
    assert (done.returncode, done.stdout.splitlines()[-1]) == (0, "Hecho: nuevo 2."), done.stderr
    assert secret not in done.stdout + done.stderr
    (folder / "roto.json").write_text("{", "utf-8")
    done = run("--prefix", "docs")
    assert done.returncode == 1
    assert done.stderr.splitlines()[-1] == "1 con error."
    done = run("--knowledge-base", "00000000-0000-0000-0000-000000000000")
    assert done.returncode == 1
    assert "No existe" in done.stderr
