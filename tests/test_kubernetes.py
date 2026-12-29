"""Lo que se distribuye para Kubernetes, en un clúster que dura lo que esta prueba.

    KRONRAG_TEST_KUBERNETES=kronrag:local uv run pytest tests/test_kubernetes.py

k3s corre en un contenedor, con ``deploy/kubernetes`` tal cual y un PostgreSQL y un S3 efímeros.
"""

import json
import os
import re
import subprocess
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest
from conftest import PASSWORD

ROOT = Path(__file__).resolve().parent.parent
IMAGE = os.environ.get("KRONRAG_TEST_KUBERNETES", "")
K3S = "rancher/k3s:v1.37.4-k3s1"
NEEDED = ("pgvector/pgvector:0.8.7-pg18", "versity/versitygw:v1.12.0")
pytestmark = [
    pytest.mark.kubernetes,
    pytest.mark.skipif(not IMAGE, reason="Falta KRONRAG_TEST_KUBERNETES"),
]


def run(*command: str, data: bytes | None = None, timeout: int = 300) -> str:
    done = subprocess.run(command, input=data, capture_output=True, cwd=ROOT, timeout=timeout)
    assert done.returncode == 0, (done.stdout + done.stderr).decode(errors="replace")
    return done.stdout.decode(errors="replace")


def until(ready: Callable[[], object], seconds: float = 120) -> object:
    limit = time.monotonic() + seconds
    while not (found := ready()):
        assert time.monotonic() < limit, "No llegó a tiempo"
        time.sleep(1)
    return found


class Cluster:
    def __init__(self, name: str) -> None:
        self.name = name

    def __call__(self, *arguments: str, data: bytes | None = None) -> str:
        return run(
            "docker", "exec", "-i", self.name, "kubectl", "-n", "kronrag", *arguments, data=data
        )

    def settle(self, *deployments: str) -> None:
        for name in deployments:
            try:
                self("rollout", "status", f"deployment/{name}", "--timeout=180s")
            except AssertionError as error:
                shown = self("describe", "pods") + self("logs", f"deployment/{name}", "--tail=40")
                raise AssertionError(f"{error}\n{shown[-6000:]}") from None

    def pods(self, component: str) -> list[str]:
        chosen = f"app.kubernetes.io/component={component}"
        return self("get", "pods", "-l", chosen, "-o", "name").split()

    @property
    def url(self) -> str:
        return "http://" + run("docker", "port", self.name, "30080").splitlines()[0].strip()


@pytest.fixture(scope="module")
def cluster() -> Iterator[Cluster]:
    found = Cluster(f"kronrag-test-k3s-{uuid.uuid4().hex[:6]}")
    options = ("--privileged", "--tmpfs", "/run", "--tmpfs", "/var/run", "-p", "127.0.0.1::30080")
    disabled = ("traefik", "metrics-server", "servicelb", "local-storage")
    server = ("server", *(f"--disable={name}" for name in disabled))
    run("docker", "run", "--detach", "--name", found.name, *options, K3S, *server)
    try:
        for _ in range(120):
            if subprocess.run(
                ["docker", "exec", found.name, "kubectl", "get", "serviceaccount", "default"],
                capture_output=True,
            ).returncode:
                time.sleep(1)
                continue
            break
        run("docker", "tag", IMAGE, "docker.io/library/kronrag:test")
        for image in ("docker.io/library/kronrag:test", *NEEDED):
            with subprocess.Popen(["docker", "save", image], stdout=subprocess.PIPE) as saved:
                load = [
                    "docker",
                    "exec",
                    "-i",
                    found.name,
                    "ctr",
                    "-n",
                    "k8s.io",
                    "images",
                    "import",
                ]
                subprocess.run([*load, "-"], stdin=saved.stdout, check=True, capture_output=True)
        yield found
    finally:
        run("docker", "rm", "--force", "--volumes", found.name)


def test_api_and_workers_run_and_scale_on_their_own(cluster):
    kubectl = ("docker", "exec", cluster.name, "kubectl")
    run(*kubectl, "create", "namespace", "kronrag")
    # El perfil más estricto de Kubernetes: rechazaría un contenedor con privilegios de más.
    enforce = "pod-security.kubernetes.io/enforce=restricted"
    for folder in ("deploy", "tests"):
        run("docker", "exec", cluster.name, "mkdir", "-p", f"/work/{folder}")
        run("docker", "cp", f"{ROOT / folder / 'kubernetes'}", f"{cluster.name}:/work/{folder}/")
    rendered = run(*kubectl, "kustomize", "/work/tests/kubernetes")
    documents = rendered.split("\n---\n")
    ours = [d for d in documents if "app.kubernetes.io/name: kronrag" in d or "kind: Secret" in d]
    others = [d for d in documents if d not in ours]
    assert ours
    assert others
    cluster("apply", "-f", "-", data="\n---\n".join(others).encode())
    cluster.settle("db", "s3")
    run(*kubectl, "label", "namespace", "kronrag", enforce)
    # Dos API y un worker arrancan y migran a la vez sobre una base de datos vacía.
    cluster("apply", "-f", "-", data="\n---\n".join(ours).encode())
    cluster.settle("kronrag-api", "kronrag-worker")
    assert len(cluster.pods("api")) == 2

    port = {"name": "http", "port": 80, "targetPort": "http", "nodePort": 30080}
    outside = json.dumps({"spec": {"type": "NodePort", "ports": [port]}})
    cluster("patch", "service", "kronrag", "-p", outside)
    code = cluster("exec", "deployment/kronrag-api", "--", "kronrag", "setup-code")
    found = re.search(r"#/setup/(\S+)", code)
    assert found
    with httpx.Client(base_url=cluster.url, timeout=30) as http:
        owner = {"code": found[1], "organization": "Acme", "name": "Ada", "email": "a@example.com"}
        until(lambda: http.get("/health/ready").status_code == 200)
        http.post("/api/v1/setup", json=owner | {"password": PASSWORD}).raise_for_status()
        scopes = ["search", "documents:read", "documents:write", "admin"]
        made = http.post(
            "/api/v1/api-keys",
            json={"name": "pruebas", "scopes": scopes},
            headers={"X-KronRAG-Console": "1"},
        )
        http.headers["Authorization"] = f"Bearer {made.json()['secret']}"
        base = http.post("/api/v1/knowledge-bases", json={"name": "B"}).json()["id"]

        def load(count: int) -> None:
            for _ in range(count):
                body = {"text": f"El expediente {uuid.uuid4()} caduca.", "format": "text"}
                path = f"/api/v1/knowledge-bases/{base}/documents/text"
                http.post(path, json=body).raise_for_status()

        def states(what: str) -> dict[str, int]:
            return dict(http.get("/api/v1/overview").json()[what])

        # Sin workers se sigue cargando y respondiendo: lo que llega espera.
        cluster("scale", "deployment/kronrag-worker", "--replicas=0")
        until(lambda: not cluster.pods("worker"))
        load(6)
        time.sleep(3)
        assert states("jobs") == {"queued": 6}
        assert len(cluster.pods("api")) == 2

        # Con tres, en máquinas sin disco común: el original les llega de S3.
        cluster("scale", "deployment/kronrag-worker", "--replicas=3")
        until(lambda: states("documents") == {"ready": 6})
        body = {"query": "expediente", "knowledge_base_ids": [base]}
        assert len(http.post("/api/v1/search", json=body).json()["results"]) == 6

        # Se va una API de golpe y las conexiones nuevas al servicio siguen funcionando.
        # Un socket ya abierto queda ligado a su pod: Kubernetes no lo migra a otra API.
        # No reutilizamos esos sockets; tampoco reintentamos una conexión nueva si falla.
        with httpx.Client(
            base_url=cluster.url,
            headers={"Authorization": http.headers["Authorization"]},
            limits=httpx.Limits(max_keepalive_connections=0),
            timeout=30,
        ) as probe:
            gone = cluster.pods("api")[0]
            cluster("delete", gone, "--wait=false")
            answers = []
            limit = time.monotonic() + 15
            while time.monotonic() < limit:
                response = probe.post("/api/v1/search", json=body)
                answers.append(response.status_code)
                response.raise_for_status()
                assert len(response.json()["results"]) == 6
                time.sleep(0.1)
            assert set(answers) == {200}
        cluster.settle("kronrag-api")

    shown = cluster("exec", "deployment/kronrag-worker", "--", "kronrag", "verify")
    assert "coherentes" in shown
