"""Dos workers de verdad en PostgreSQL, cancelación y contabilidad por turno."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from prometheus_client import REGISTRY
from pydantic import SecretStr

from kronrag.core.db import transaction
from kronrag.core.models import Job, now
from kronrag.ingestion import jobs

pytestmark = pytest.mark.usefixtures("consistent")


def test_one_later_job_gets_the_next_free_worker(api, monkeypatch):
    large, small = api.base("Mil"), api.base("Uno")
    for n in range(1000):
        api.text(large, f"Documento de la primera base {n}.", external_id=f"doc-{n}")
    assert api("GET", f"/jobs?knowledge_base_id={large}&status=queued")["total"] == 1000
    before = REGISTRY.get_sample_value("kronrag_job_wait_seconds_count", {"kind": "ingest"}) or 0
    barrier = Barrier(2)

    def claim_together():
        barrier.wait(timeout=10)
        return jobs.claim()

    with ThreadPoolExecutor(max_workers=2) as workers:
        first, second = [
            future.result()
            for future in (workers.submit(claim_together), workers.submit(claim_together))
        ]
        assert first is not None
        assert second is not None
        assert first.id != second.id
        small_job = api.text(small, "Documento de la segunda base.")
        from kronrag.ingestion.pipeline import ingest

        workers.submit(ingest, first).result()
        # El segundo worker sigue ocupado; el libre procesa la carga nueva, no la 998 anterior.
        from kronrag.worker import run_one

        assert workers.submit(run_one).result()
        assert api("GET", f"/jobs/{small_job['job_id']}")["status"] == "succeeded"
        assert api.search(small, "segunda base")
        assert api("GET", f"/jobs/{second.id}")["status"] == "running"
    assert api("GET", f"/jobs?knowledge_base_id={large}&status=queued")["total"] == 998
    from kronrag.core.config import settings

    monkeypatch.setattr(settings(), "metrics_token", SecretStr("test-metrics"))
    response = api.client.get("/metrics", headers={"Authorization": "Bearer test-metrics"})
    assert response.status_code == 200
    shown = response.text
    # En otras pruebas el contador sube; aquí se exige presencia del histograma sin IDs.
    assert 'kronrag_job_wait_seconds_count{kind="ingest"}' in shown
    assert large not in shown
    assert small not in shown
    assert (
        REGISTRY.get_sample_value("kronrag_job_wait_seconds_count", {"kind": "ingest"})
        == before + 3
    )


def test_alternates_when_workers_are_idle_and_recovers_expired_lease(api):
    a, b = api.base("A"), api.base("B")
    first = api.text(a, "uno")["job_id"]
    third = api.text(a, "dos")["job_id"]
    second = api.text(b, "tres")["job_id"]
    from kronrag.ingestion.pipeline import ingest

    for expected in (first, second):
        claimed = jobs.claim()
        assert claimed is not None
        assert str(claimed.id) == expected
        ingest(claimed)
    stale = jobs.claim()
    assert stale is not None
    assert str(stale.id) == third
    with transaction() as session:
        job = session.get_one(Job, stale.id)
        job.locked_until = now() - timedelta(seconds=1)
    recovered = jobs.claim()
    assert recovered is not None
    assert recovered.id == stale.id
    assert recovered.lease != stale.lease
    assert recovered.attempts == 2
    assert not jobs.renew(stale)
    ingest(recovered)


def test_cancel_upload_and_retry_is_idempotent(api, work):
    base = api.base()
    sent = api.text(base, "Primera carga.")
    doc, job = sent["document"]["id"], sent["job_id"]
    path = f"/jobs/{job}/cancel"
    assert api.key_with("documents:read")("POST", path, 403)["code"] == "missing_scope"
    writer = api.key_with("documents:write", knowledge_base_ids=[base])
    cancelled = writer("POST", path)
    assert cancelled["status"] == "cancelled"
    assert cancelled["attempts"] == 0
    assert writer("POST", path) == cancelled
    assert work() == 0
    shown = api("GET", f"/documents/{doc}")
    assert shown["status"] == "failed"
    assert shown["versions"][0]["error_code"] == "cancelled"
    assert (
        len([event for event in api("GET", "/audit")["items"] if event["action"] == "job.cancel"])
        == 1
    )
    api("POST", f"/documents/{doc}/retry", 202)
    assert work() == 1
    assert api("GET", f"/documents/{doc}")["status"] == "ready"


def test_cancel_new_version_keeps_the_current_one(api, work):
    base = api.base()
    first = api.text(base, "Texto publicado sobre agua.", external_id="one")
    work()
    second = api.text(base, "Texto nuevo sobre el fuego.", external_id="one")
    api("POST", f"/jobs/{second['job_id']}/cancel")
    doc = api("GET", f"/documents/{first['document']['id']}")
    assert doc["status"] == "ready"
    assert doc["current_version_id"] == first["version_id"]
    assert api.search(base, "agua")
    assert api.search(base, "fuego", retrieval={"mode": "lexical"}) == []


def test_cancel_requires_ownership_and_does_not_interrupt_worker(organization):
    owner, other = organization("Owner"), organization("Other")
    base, restricted = owner.base("A"), owner.base("B")
    sent = owner.text(base, "En curso.")
    path = f"/jobs/{sent['job_id']}/cancel"
    other("POST", path, 404)
    owner.key_with("documents:write", knowledge_base_ids=[restricted])("POST", path, 404)
    claimed = jobs.claim()
    assert claimed is not None
    assert str(claimed.id) == sent["job_id"]
    assert owner("POST", path, 409)["code"] == "job_not_queued"
    assert jobs.renew(claimed)


def test_cancel_reindex_and_evaluation(api, work):
    base = api.base()
    sent = api.text(base, "Contenido que permanece.")
    work()
    api("PATCH", f"/knowledge-bases/{base}", json={"chunking": {"strategy": "fixed"}})
    reindex = api("POST", f"/knowledge-bases/{base}/reindex", 202)
    path = f"/jobs/{reindex['job_id']}/cancel"
    api.key_with("documents:write")("POST", path, 403)
    administrator = api.key_with("admin")
    assert administrator("POST", path)["status"] == "cancelled"
    assert api.search(base, "contenido")
    assert api("GET", f"/knowledge-bases/{base}/indexes")["items"][0]["status"] == "failed"
    # No deja atascado el índice en construcción.
    next_index = api("POST", f"/knowledge-bases/{base}/reindex", 202)
    api("POST", f"/jobs/{next_index['job_id']}/cancel")
    found = api(
        "POST",
        f"/knowledge-bases/{base}/evaluation-sets",
        201,
        json={
            "name": "Preguntas",
            "cases": [{"query": "contenido", "relevant": [sent["document"]["id"]]}],
        },
    )
    run = api("POST", f"/evaluation-sets/{found['id']}/runs", 202, json={})
    job = next(j for j in api("GET", "/jobs?status=queued")["items"] if j["kind"] == "evaluate")
    assert administrator("POST", f"/jobs/{job['id']}/cancel")["status"] == "cancelled"
    assert api("GET", f"/evaluation-runs/{run['id']}")["status"] == "failed"
    assert work() == 0


def test_mandatory_cleanup_cannot_be_cancelled(api, work):
    base = api.base()
    doc = api.text(base, "Contenido temporal.")["document"]["id"]
    work()
    api("DELETE", f"/documents/{doc}", 204)
    job = next(j for j in api("GET", "/jobs?status=queued")["items"] if j["kind"] == "purge")
    assert api("POST", f"/jobs/{job['id']}/cancel", 409)["code"] == "job_not_cancellable"
    assert work() == 1
    # Los dos borrados sin base comparten un solo turno de mantenimiento.
    second = api.text(base, "Otro contenido temporal.")["document"]["id"]
    work()
    api("DELETE", f"/documents/{second}", 204)
    assert work() == 1


def test_sensitive_reprocessing_cannot_be_cancelled(api, work):
    base = api.base()
    api.text(base, "Ficha de prueba.")
    work()
    path = f"/knowledge-bases/{base}"
    api("PATCH", path, json={"sensitive": {"rut": "mask"}})
    assert api("POST", f"{path}/reprocess", 202) == {"documents": 1}
    job = api("GET", "/jobs?status=queued")["items"][0]
    assert api("POST", f"/jobs/{job['id']}/cancel", 409)["code"] == "job_not_cancellable"
    assert work() == 1
    assert not api("GET", path)["needs_reprocess"]


def test_cancel_races_claim_but_cannot_win_twice(api):
    base = api.base()
    sent = api.text(base, "Carrera de cancelación.")
    path = f"/api/v1/jobs/{sent['job_id']}/cancel"
    barrier = Barrier(2)

    def claim():
        barrier.wait(timeout=10)
        return jobs.claim()

    def cancel():
        barrier.wait(timeout=10)
        return api.client.post(path, headers={"Authorization": f"Bearer {api.key}"})

    with ThreadPoolExecutor(max_workers=2) as workers:
        taken, response = workers.submit(claim), workers.submit(cancel)
        claimed, cancelled = taken.result(), response.result()
    if cancelled.status_code == 200:
        assert claimed is None
        assert api("GET", f"/jobs/{sent['job_id']}")["status"] == "cancelled"
    else:
        assert cancelled.status_code == 409
        assert claimed is not None
        assert str(claimed.id) == sent["job_id"]
        assert jobs.renew(claimed)
