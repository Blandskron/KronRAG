"""Cuotas con dos procesos HTTP independientes y PostgreSQL compartido."""

import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import update

from kronrag.core.db import transaction
from kronrag.core.models import QuotaWindow, now

pytestmark = pytest.mark.usefixtures("consistent")


def key(api, **limits):
    created = api(
        "POST",
        "/api-keys",
        201,
        json={
            "name": "Cuota de prueba",
            "scopes": ["search", "answers", "documents:write", "documents:read"],
        },
    )
    api("PUT", f"/api-keys/{created['id']}/quota", json=limits)
    return type(api)(api.client, created["secret"]), created["id"]


def base_limit(api, base, **limits):
    return api("PUT", f"/knowledge-bases/{base}/quota", json=limits)


def post(api, path, body):
    return api.client.post(
        f"/api/v1{path}", json=body, headers={"Authorization": f"Bearer {api.key}"}
    )


def limited(response, code):
    assert response.status_code == 429, response.text
    assert response.json()["code"] == code
    assert 1 <= int(response.headers["Retry-After"]) <= 60


@pytest.fixture
def two_apis(database, tmp_path):
    """No comparten memoria, motor SQLAlchemy ni pool; solo BD y almacenamiento de pruebas."""
    processes, urls = [], []
    with ExitStack() as stack:
        try:
            for index in range(2):
                with socket.socket() as available:
                    available.bind(("127.0.0.1", 0))
                    port = available.getsockname()[1]
                # Se usa la base y almacenamiento creados por conftest; no se inicia un worker.
                log = tmp_path / f"api-{index}.log"
                output = stack.enter_context(log.open("wb"))
                command = [
                    sys.executable,
                    "-c",
                    "import uvicorn; from kronrag.api.app import create_app; "
                    f"uvicorn.run(create_app(), host='127.0.0.1', port={port}, "
                    "log_level='warning')",
                ]
                process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT)
                processes.append(process)
                url = f"http://127.0.0.1:{port}"
                for _ in range(100):
                    assert process.poll() is None, log.read_text("utf-8")
                    try:
                        if httpx.get(f"{url}/health/live", timeout=1).status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.1)
                else:
                    pytest.fail(log.read_text("utf-8"))
                urls.append(url)
            yield urls
        finally:
            for process in processes:
                process.terminate()
            for process in processes:
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def test_query_limit_is_shared_between_processes_and_rolls_back_other_scopes(api, two_apis):
    base, other = api.base("Limitada"), api.base("Otra")
    client, _ = key(api, queries_per_minute=3)
    base_limit(api, base, queries_per_minute=2)
    headers = {"Authorization": f"Bearer {client.key}"}
    body = {"query": "contenido", "knowledge_base_ids": [base]}

    def query(i):
        return httpx.post(
            f"{two_apis[i % 2]}/api/v1/search", json=body, headers=headers, timeout=20
        )

    with ThreadPoolExecutor(max_workers=6) as workers:
        responses = list(workers.map(query, range(6)))
    assert sorted(response.status_code for response in responses) == [200, 200, 429, 429, 429, 429]
    for response in responses:
        if response.status_code == 429:
            limited(response, "rate_limited")
    # Los cuatro rechazos no consumieron la cuota de clave.
    assert (
        post(client, "/context", {"query": "contenido", "knowledge_base_ids": [other]}).status_code
        == 200
    )
    limited(
        post(client, "/answers", {"query": "contenido", "knowledge_base_ids": [other]}),
        "rate_limited",
    )
    with transaction() as session:
        session.execute(update(QuotaWindow).values(expires_at=now() - timedelta(seconds=1)))
    assert query(0).status_code == 200


def test_base_quota_aggregates_different_keys_and_storage_is_transactional(api, two_apis):
    base = api.base()
    one, _ = key(api)
    two, _ = key(api)
    base_limit(api, base, max_documents=1, max_original_bytes=20)
    both = [one, two]

    def upload(i):
        return httpx.post(
            f"{two_apis[i]}/api/v1/knowledge-bases/{base}/documents/text",
            headers={"Authorization": f"Bearer {both[i].key}"},
            json={"text": f"Texto {i}", "external_id": str(i)},
            timeout=20,
        )

    with ThreadPoolExecutor(max_workers=2) as workers:
        responses = list(workers.map(upload, range(2)))
    assert sorted(response.status_code for response in responses) == [202, 429]
    limited(
        next(response for response in responses if response.status_code == 429), "document_quota"
    )
    assert api("GET", f"/knowledge-bases/{base}/documents")["total"] == 1


def test_key_quota_aggregates_bases(api, two_apis):
    bases = [api.base("A"), api.base("B")]
    client, _ = key(api, max_documents=1, max_original_bytes=20)

    def upload(i):
        return httpx.post(
            f"{two_apis[i]}/api/v1/knowledge-bases/{bases[i]}/documents/text",
            headers={"Authorization": f"Bearer {client.key}"},
            json={"text": f"Texto {i}"},
            timeout=20,
        )

    with ThreadPoolExecutor(max_workers=2) as workers:
        responses = list(workers.map(upload, range(2)))
    assert sorted(response.status_code for response in responses) == [202, 429]
    limited(
        next(response for response in responses if response.status_code == 429), "document_quota"
    )
    assert sum(api("GET", f"/knowledge-bases/{base}/documents")["total"] for base in bases) == 1


def test_original_bytes_count_all_versions_duplicates_are_free_and_deletion_releases(api, work):
    base = api.base()
    client, _ = key(api, max_original_bytes=8)
    base_limit(api, base, max_documents=1, max_original_bytes=10)
    path = f"/knowledge-bases/{base}/documents/text"
    first = client.text(base, "abcd", external_id="one")
    assert client.text(base, "abcd", 200, external_id="one")["duplicate"]
    client.text(base, "efgh", external_id="one")
    limited(post(client, path, {"text": "ijkl", "external_id": "one"}), "storage_quota")
    assert len(api("GET", f"/documents/{first['document']['id']}")["versions"]) == 2
    other, _ = key(api)
    limited(post(other, path, {"text": "xyz", "external_id": "one"}), "storage_quota")
    limited(post(other, path, {"text": "x", "external_id": "two"}), "document_quota")
    api("DELETE", f"/documents/{first['document']['id']}", 204)
    client.text(base, "ijkl", external_id="two")
    work()


def test_uploads_have_independent_rhythm_and_duplicate_requests_count(api):
    base = api.base()
    one, _ = key(api, uploads_per_minute=1)
    base_limit(api, base, uploads_per_minute=2)
    one.text(base, "uno")
    path = f"/knowledge-bases/{base}/documents/text"
    limited(post(one, path, {"text": "uno"}), "rate_limited")
    two, _ = key(api)
    assert two.text(base, "uno", 200)["duplicate"]
    limited(post(two, path, {"text": "otro"}), "rate_limited")
    assert post(one, "/search", {"query": "uno", "knowledge_base_ids": [base]}).status_code == 200


def test_configuration_requires_admin_and_scoped_resources(api, organization):
    base, other = api.base("A"), api.base("B")
    client, identifier = key(api, max_documents=2)
    assert api("GET", f"/knowledge-bases/{base}")["quota"]["max_documents"] is None
    base_limit(api, base, max_documents=1)
    base_path = f"/knowledge-bases/{base}/quota"
    key_path = f"/api-keys/{identifier}/quota"
    client("PUT", base_path, 403, json={})
    client("PUT", key_path, 403, json={})
    restricted = api.key_with("admin", knowledge_base_ids=[other])
    restricted("PUT", base_path, 404, json={})
    restricted("PUT", key_path, 403, json={})
    foreign = organization("Ajena")
    foreign("PUT", base_path, 404, json={})
    foreign("PUT", key_path, 404, json={})
    for bad in (
        {"max_documents": 0},
        {"queries_per_minute": -1},
        {"uploads_per_minute": True},
        {"other": 1},
    ):
        api("PUT", base_path, 422, json=bad)
    # PUT sustituye la política completa; {} elimina todos los límites.
    base_limit(api, base)
    client.text(base, "uno")
    client.text(base, "dos")
    api("PUT", key_path, json={})
    client.text(base, "tres")
    assert api("GET", f"/knowledge-bases/{base}/documents")["total"] == 3


def test_multi_base_query_counts_once_per_key_and_base(api):
    a, b = api.base("A"), api.base("B")
    client, _ = key(api, queries_per_minute=2)
    base_limit(api, a, queries_per_minute=1)
    base_limit(api, b, queries_per_minute=2)
    query = {"query": "x", "knowledge_base_ids": [a, b]}
    assert post(client, "/search", query).status_code == 200
    limited(post(client, "/search", query), "rate_limited")
    assert post(client, "/search", {"query": "x", "knowledge_base_ids": [b]}).status_code == 200
    limited(post(client, "/search", {"query": "x", "knowledge_base_ids": [b]}), "rate_limited")


def test_a_rejected_key_does_not_consume_a_base_window(api):
    a, b = api.base("A"), api.base("B")
    client, _ = key(api, queries_per_minute=1)
    other, _ = key(api)
    base_limit(api, b, queries_per_minute=1)
    query_a = {"query": "x", "knowledge_base_ids": [a]}
    query_b = {"query": "x", "knowledge_base_ids": [b]}
    assert post(client, "/search", query_a).status_code == 200
    # La base B pasa primero; luego la clave agotada revierte también esa admisión.
    limited(post(client, "/search", query_b), "rate_limited")
    assert post(other, "/search", query_b).status_code == 200
    limited(post(other, "/search", query_b), "rate_limited")
