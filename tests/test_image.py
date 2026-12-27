"""La imagen con ``compose.yaml``: arranque, límites, copia de seguridad y kit para agentes."""

import json
import os
import re
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from conftest import PASSWORD

ROOT = Path(__file__).resolve().parent.parent
IMAGE = os.environ.get("KRONRAG_TEST_IMAGE")
# La última publicada, para comprobar que se actualiza desde ella.
PREVIOUS = os.environ.get("KRONRAG_TEST_PREVIOUS")
# Parecido que da el modelo incluido en amd64 con AVX-512. En otra CPU cambia en milésimas.
SCORE = 0.85
# Sin lo que conftest pone para las demás pruebas: Compose se lo pasaría al contenedor.
CLEAN = {k: v for k, v in os.environ.items() if not k.startswith(("KRONRAG_", "OTEL_"))}
pytestmark = [
    pytest.mark.image,
    pytest.mark.skipif(not IMAGE, reason="Falta KRONRAG_TEST_IMAGE"),
]


def run(*command: str, data: bytes | None = None) -> bytes:
    options = {"capture_output": True, "cwd": ROOT, "env": CLEAN, "timeout": 300}
    result = subprocess.run(command, input=data, **options)
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    return result.stdout


@dataclass
class Compose:
    options: tuple[str, ...]

    def raw(self, *arguments: str, data: bytes | None = None) -> bytes:
        return run("docker", "compose", *self.options, *arguments, data=data)

    def __call__(self, *arguments: str) -> str:
        return self.raw(*arguments).decode("utf-8", "replace")

    def up(self, *services: str) -> None:
        self("up", "-d", "--no-build", "--wait", "--wait-timeout", "90", *services)


@pytest.fixture
def stack(tmp_path: Path) -> Iterator[Callable[..., Compose]]:
    """Levanta instalaciones independientes con el Compose que se distribuye."""
    started: list[Compose] = []

    def create(password: str, image: str | None = IMAGE, name: str = "") -> Compose:
        name = name or f"kronrag-test-{uuid.uuid4().hex[:8]}"
        override = tmp_path / f"{name}.yaml"
        override.write_text(f"services: {{kronrag: {{image: '{image}'}}}}\n", "utf-8")
        env = tmp_path / f"{name}.env"
        env.write_text(f"KRONRAG_DB_PASSWORD={password}\nKRONRAG_PORT=0\n", "utf-8")
        files = ("-f", "compose.yaml", "-f", str(override), "--env-file", str(env))
        started.append(Compose(("-p", name, *files)))
        return started[-1]

    yield create
    for compose in started:
        compose("down", "--volumes", "--timeout", "5")


def address(compose: Compose) -> str:
    return "http://" + compose("port", "kronrag", "8060").strip()


def key(compose: Compose, client: httpx.Client) -> str:
    code = re.search(r"#/setup/(\S+)", compose("logs", "kronrag"))
    assert code
    owner = {"code": code[1], "organization": "Acme", "name": "Ada", "email": "ada@example.com"}
    assert client.post("/api/v1/setup", json=owner | {"password": PASSWORD}).status_code < 300
    body = {"name": "pruebas", "scopes": ["search", "documents:read", "documents:write", "admin"]}
    created = client.post("/api/v1/api-keys", json=body, headers={"X-KronRAG-Console": "1"})
    return str(created.json()["secret"])


def search(client: httpx.Client, base: str) -> list[str]:
    body = {"query": "plazo", "knowledge_base_ids": [base]}
    found = client.post("/api/v1/search", json=body)
    assert found.status_code == 200, found.text
    return [result["text"] for result in found.json()["results"]]


def test_install_restart_backup_and_restore(stack):
    first = stack("una-clave")
    first.up()
    with httpx.Client(base_url=address(first), timeout=30) as client:
        client.headers["Authorization"] = f"Bearer {key(first, client)}"
        # Con el modelo incluido: en las dos arquitecturas, sin red ni otro servicio.
        model = {"name": "Incluido", "kind": "embedding", "base_url": "builtin"}
        model |= {"model": "multilingual-e5-small", "boundary": "local"}
        embedding = client.post("/api/v1/connections", json=model).json()["id"]
        tested = client.post(f"/api/v1/connections/{embedding}/test")
        assert tested.json().get("dimensions") == 384, tested.text
        body = {"name": "Ayuda", "embedding_id": embedding}
        base = client.post("/api/v1/knowledge-bases", json=body).json()["id"]
        # PDF y no texto: así pasa por el proceso aislado de la imagen.
        from samples import pdf

        document = {"file": ("plazos.pdf", pdf([["El plazo es de 30 dias."]]))}
        client.post(f"/api/v1/knowledge-bases/{base}/documents", files=document).raise_for_status()
        for _ in range(60):
            if texts := search(client, base):
                break
            time.sleep(0.5)
        assert "30 dias" in texts[0]
        meaning = {"query": "¿cuánto tiempo tengo?", "retrieval": {"mode": "semantic"}}
        meaning["knowledge_base_ids"] = [base]
        found = client.post("/api/v1/search", json=meaning).json()["results"]
        assert found[0]["signals"]["semantic"]["score"] == pytest.approx(SCORE, abs=0.03)
        authorization = client.headers["Authorization"]

    container = first("ps", "-q", "kronrag").strip()
    limits = json.loads(run("docker", "inspect", container))[0]
    assert limits["Config"]["User"] == "10001:10001"
    assert limits["HostConfig"]["ReadonlyRootfs"] is True
    assert limits["HostConfig"]["CapDrop"] == ["ALL"]
    bindings = limits["HostConfig"]["PortBindings"]["8060/tcp"]
    assert [binding["HostIp"] for binding in bindings] == ["127.0.0.1"]
    assert "krag_" not in first("logs", "kronrag")
    assert "una-clave" not in first("logs", "kronrag")
    # Con su telemetría encendida, ONNX Runtime se queja aquí de no poder guardar su identificador.
    assert "telemetry" not in first("logs", "kronrag").lower()

    # Se detiene por SIGTERM, no porque Docker lo mate.
    started = time.monotonic()
    first("stop", "kronrag")
    assert time.monotonic() - started < 25
    assert json.loads(run("docker", "inspect", container))[0]["State"]["ExitCode"] == 0

    # Los mismos comandos que docs/operacion.md.
    dump = first.raw("exec", "-T", "db", "pg_dump", "-U", "kronrag", "-Fc", "kronrag")
    copy = ("run", "--rm", "--no-deps", "-T", "--entrypoint", "tar", "kronrag")
    files = first.raw(*copy, "-C", "/data", "-cf", "-", ".")

    second = stack("otra-clave")
    second.up("db")
    second.raw(*copy, "-C", "/data", "-xf", "-", data=files)
    restore = ("pg_restore", "-U", "kronrag", "-d", "kronrag", "--exit-on-error")
    second.raw("exec", "-T", "db", *restore, data=dump)
    second.up()
    with httpx.Client(base_url=address(second), timeout=30) as client:
        client.headers["Authorization"] = authorization
        assert search(client, base) == texts
    second("exec", "-T", "kronrag", "kronrag", "verify")


@pytest.mark.skipif(not PREVIOUS, reason="Falta KRONRAG_TEST_PREVIOUS")
def test_upgrade_from_the_previous_version(stack):
    """Lo cargado con la versión publicada sigue ahí, y responde igual, con esta."""
    old = stack("una-clave", PREVIOUS)
    old.up()
    with httpx.Client(base_url=address(old), timeout=30) as client:
        client.headers["Authorization"] = authorization = f"Bearer {key(old, client)}"
        base = client.post("/api/v1/knowledge-bases", json={"name": "Ayuda"}).json()["id"]
        document = {"text": "El plazo es de 30 días.", "external_id": "plazos"}
        documents = f"/api/v1/knowledge-bases/{base}/documents/text"
        client.post(documents, json=document).raise_for_status()
        for _ in range(60):
            if texts := search(client, base):
                break
            time.sleep(0.5)
        assert "30 días" in texts[0]
        settings = client.get(f"/api/v1/knowledge-bases/{base}").json()

    new = stack("una-clave", name=old.options[1])
    new.up()
    with httpx.Client(base_url=address(new), timeout=30) as client:
        client.headers["Authorization"] = authorization
        assert search(client, base) == texts
        # Lo que había no cambia solo; lo nuevo nace apagado.
        now = client.get(f"/api/v1/knowledge-bases/{base}").json()
        assert {k: v for k, v in now.items() if k in settings and k != "retrieval"} == {
            k: v for k, v in settings.items() if k != "retrieval"
        }
        assert now["retrieval"].get("rerank", 0) == 0
        assert (now["identity_id"], now["documents_days"], now["versions_days"]) == (None,) * 3
        # Volver a cargar lo mismo lo reconoce.
        assert client.post(documents, json=document).json()["duplicate"] is True
    new("exec", "-T", "kronrag", "kronrag", "verify")


def test_agent_kit(tmp_path):
    """Lo que manda docs/agente.md: copiar los archivos, arrancar y usar ``app.env``."""
    kit = tmp_path / "mi proyecto" / "kronrag"
    given = run("docker", "run", "--rm", IMAGE, "init")
    kit.parent.mkdir()
    # Con el tar del sistema, como la guía: en Windows no es el mismo programa.
    subprocess.run(["tar", "-xf", "-"], input=given, cwd=kit.parent, check=True)
    override = f"services: {{kronrag: {{image: '{IMAGE}'}}}}\n"
    (kit / "compose.override.yaml").write_text(override, "utf-8")
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    name = f"kit-{uuid.uuid4().hex[:8]}"

    def script(*arguments: str) -> str:
        done = subprocess.run(
            ["sh", kit / "kronrag.sh", *arguments],
            env=CLEAN | {"KRONRAG_PORT": str(port)},
            cwd=kit.parent,
            capture_output=True,
            encoding="utf-8",
            timeout=150,
        )
        assert done.returncode == 0, done.stderr
        return done.stdout + done.stderr

    def start(*arguments: str) -> tuple[dict[str, str], str]:
        shown = script(*arguments)
        lines = (kit / "app.env").read_text("utf-8").splitlines()
        return dict(line.split("=", 1) for line in lines[1:]), shown

    try:
        settings, shown = start(name, "ada@example.com")
        assert settings["KRONRAG_API_KEY"] not in shown
        assert "Sin modelo incluido" not in shown
        done = subprocess.run(
            [sys.executable, ROOT / "examples" / "recorrido.py"],
            env=CLEAN | settings | {"PYTHONIOENCODING": "utf-8"},
            capture_output=True,
            encoding="utf-8",
            timeout=90,
        )
        assert "30 días" in done.stdout, done.stderr
        # La clave es de la aplicación: no administra.
        headers = {"Authorization": f"Bearer {settings['KRONRAG_API_KEY']}"}
        bases = f"http://localhost:{port}/api/v1/knowledge-bases"
        assert httpx.post(bases, json={"name": "otra"}, headers=headers).status_code == 403
        # La red para las aplicaciones no enseña la base de datos.
        network = json.loads(run("docker", "network", "inspect", f"{name}-kronrag_apps"))[0]
        assert [c["Name"] for c in network["Containers"].values()] == [f"{name}-kronrag-kronrag-1"]
        # Una carpeta, con la clave de la aplicación. Solo la lee quien la carga.
        folder = kit.parent / "mis guías"
        folder.mkdir()
        (folder / "envíos.md").write_text("Los envíos tardan tres días.", "utf-8")
        (folder / "pagos.txt").write_text("Se paga con tarjeta.", "utf-8")
        (folder / "pagos.txt").chmod(0o600)
        assert "Hecho: nuevo 2." in script("cargar", "mis guías")
        (folder / "pagos.txt").unlink()
        assert "Hecho: borrado 1, igual 1." in script("cargar", "mis guías", "--delete")
        # Repetirlo no crea otra clave ni otra base.
        assert start()[0] == settings
    finally:
        if (kit / ".env").exists():
            down = ["docker", "compose", "down", "--volumes", "--timeout", "5"]
            subprocess.run(down, cwd=kit, env=CLEAN, capture_output=True, timeout=60, check=True)


def test_recovery_with_files_in_s3():
    """El ensayo de deploy/recovery.py, en pequeño. Con el volumen, es la primera prueba."""
    done = subprocess.run(
        [sys.executable, ROOT / "deploy" / "recovery.py", IMAGE, "3", "--s3"],
        env=CLEAN | {"PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        encoding="utf-8",
        timeout=240,
    )
    assert done.returncode == 0, done.stderr
    assert "120 fragmentos" in done.stdout
