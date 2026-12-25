"""Las alertas y el panel hablan de métricas que existen, y Prometheus y Grafana los aceptan."""

import base64
import json
import os
import re
import subprocess
import time
import uuid
from pathlib import Path

import httpx
import pytest

FOLDER = Path(__file__).resolve().parent.parent / "deploy" / "observability"
PROMETHEUS = "prom/prometheus:v3.17.0"
GRAFANA = "grafana/grafana:13.0"
real = pytest.mark.skipif(
    "KRONRAG_TEST_OBSERVABILITY" not in os.environ, reason="Falta KRONRAG_TEST_OBSERVABILITY"
)


def _expressions() -> list[str]:
    board = json.loads((FOLDER / "grafana.json").read_text("utf-8"))
    shown = [target["expr"] for panel in board["panels"] for target in panel["targets"]]
    return [*shown, (FOLDER / "alerts.yaml").read_text("utf-8")]


def test_every_metric_and_label_exists():
    from prometheus_client import generate_latest

    from kronrag.core import metrics

    metrics.HTTP.labels("GET", "/x", 200)
    metrics.SEARCH.labels("total")
    metrics.ANSWERS.labels("grounded")
    metrics.JOB_SECONDS.labels("ingest")
    metrics.QUEUE.labels("queued")
    metrics.TOKENS.labels("chat")
    exposed: dict[str, set[str]] = {}
    for line in generate_latest().decode().splitlines():
        if found := re.match(r"(kronrag_\w+)(?:\{(.*)\})? ", line):
            labels = set(re.findall(r"(\w+)=\"", found[2] or ""))
            exposed.setdefault(found[1], set()).update(labels)
    used = [
        (name, set(re.findall(r"(\w+)=~?\"", selector)))
        for expression in _expressions()
        for name, selector in re.findall(r"(kronrag_\w+)(?:\{([^}]*)\})?", expression)
    ]
    assert len(used) > 20
    for name, labels in used:
        assert labels <= exposed[name], name


def test_the_first_failure_is_visible():
    from prometheus_client import generate_latest

    from kronrag import worker

    # Un contador que nace ya en 1 no «crece»: la alerta callaría justo la primera vez.
    shown = generate_latest().decode()
    for kind in worker._RUN:
        assert f'kronrag_jobs_total{{kind="{kind}",result="failed"}}' in shown


def _docker(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *arguments], capture_output=True, encoding="utf-8")


@real
@pytest.mark.parametrize(
    "check",
    [
        ("check", "config", "--syntax-only", "prometheus.yaml"),
        ("test", "rules", "alerts.test.yaml"),
    ],
)
def test_prometheus_accepts_and_proves_the_rules(check):
    name = f"kronrag-test-promtool-{uuid.uuid4().hex[:6]}"
    _docker(
        "create", "--name", name, "--workdir=/work", "--entrypoint=promtool", PROMETHEUS, *check
    )
    try:
        assert _docker("cp", f"{FOLDER}/.", f"{name}:/work").returncode == 0
        done = _docker("start", "--attach", name)
        assert done.returncode == 0, done.stdout + done.stderr
    finally:
        _docker("rm", "--force", name)


@real
def test_grafana_loads_the_board():
    name = f"kronrag-test-grafana-{uuid.uuid4().hex[:6]}"
    offline = ("GF_ANALYTICS_REPORTING_ENABLED=false", "GF_ANALYTICS_CHECK_FOR_UPDATES=false")
    settings = [part for item in offline for part in ("-e", item)]
    _docker("run", "--detach", "--name", name, "-p", "127.0.0.1::3000", *settings, GRAFANA)
    try:
        port = _docker("port", name, "3000").stdout.split(":")[-1].strip()
        # La cuenta de fábrica de un contenedor que dura lo que esta prueba.
        login = base64.b64encode(b"admin:admin").decode()
        headers = {"Authorization": f"Basic {login}"}
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", headers=headers) as grafana:
            for _ in range(120):
                try:
                    if grafana.get("/api/health").status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(1)
            board = json.loads((FOLDER / "grafana.json").read_text("utf-8"))
            saved = grafana.post("/api/dashboards/db", json={"dashboard": board})
            assert saved.status_code == 200, saved.text
            shown = grafana.get("/api/dashboards/uid/kronrag").json()["dashboard"]
        assert [panel["title"] for panel in shown["panels"]] == [
            panel["title"] for panel in board["panels"]
        ]
    finally:
        _docker("rm", "--force", "--volumes", name)
