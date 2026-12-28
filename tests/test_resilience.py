"""Fallos de proveedores, workers que mueren y cambios a la vez."""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from functools import partial

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.usefixtures("consistent")


def _expire():
    from kronrag.core.db import transaction

    with transaction() as session:
        session.execute(text("UPDATE job SET locked_until = now() - interval '1 second'"))


def test_temporary_provider_failure_is_retried(api, provider, work):
    base = api.base(embedding_id=api.connection(provider))
    document = api.text(base, "Contenido.")["document"]["id"]
    provider.failures = [503, 429]
    assert work() == 3
    job = api("GET", "/jobs")["items"][0]
    assert (job["status"], job["attempts"], job["error"]) == ("succeeded", 3, None)
    assert api("GET", f"/documents/{document}")["status"] == "ready"


def test_permanent_failure_stops_and_can_be_retried(api, provider, work):
    base = api.base(embedding_id=api.connection(provider))
    document = api.text(base, "Contenido.")["document"]["id"]
    provider.failures = [401]
    assert work() == 1
    shown = api("GET", f"/documents/{document}")
    assert shown["status"] == "failed"
    assert "credencial" in shown["versions"][0]["error"]
    assert api.search(base, "contenido") == []
    api("POST", f"/documents/{document}/retry", 202)
    work()
    assert api("GET", f"/documents/{document}")["status"] == "ready"
    api("POST", f"/documents/{document}/retry", 409)


def test_retries_run_out(api, provider, work):
    base = api.base(embedding_id=api.connection(provider))
    api.text(base, "Contenido.")
    provider.failures = [503] * 10
    assert work() == 5
    assert api("GET", "/jobs")["items"][0]["status"] == "failed"


def test_dead_worker_loses_nothing_and_duplicates_nothing(api, work):
    from kronrag.ingestion import jobs, pipeline
    from kronrag.ingestion.jobs import LeaseLost

    base = api.base()
    api.text(base, "Texto que sobrevive.")
    dead = jobs.claim()
    assert jobs.claim() is None  # nadie más lo toma mientras dura el arrendamiento
    _expire()
    assert work() == 1
    # El primero vuelve en sí: ya no puede publicar.
    with pytest.raises(LeaseLost):
        pipeline.ingest(dead)
    assert len(api.search(base, "sobrevive")) == 1


def test_two_workers_do_not_take_the_same_job(api):
    from kronrag.ingestion import jobs

    base = api.base()
    for n in range(20):
        api.text(base, f"Documento {n}")
    taken, lock = [], threading.Lock()

    def take():
        while claimed := jobs.claim():
            with lock:
                taken.append(claimed.id)

    threads = [threading.Thread(target=take) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(taken) == len(set(taken)) == 20


def test_simultaneous_uploads_create_one_document(api):
    base = api.base()
    results = []

    def send():
        body = {"text": "Lo mismo a la vez.", "external_id": "uno"}
        path = f"/knowledge-bases/{base}/documents/text"
        results.append(
            api.client.post(
                f"/api/v1{path}", json=body, headers={"Authorization": f"Bearer {api.key}"}
            ).status_code
        )

    threads = [threading.Thread(target=send) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == [200, 200, 200, 200, 202]
    assert api("GET", f"/knowledge-bases/{base}/documents")["total"] == 1


def test_document_deleted_while_processing(api, provider, work):
    base = api.base(embedding_id=api.connection(provider))
    document = api.text(base, "Efímero.")["document"]["id"]
    provider.on_embed = lambda: api("DELETE", f"/documents/{document}", 204)
    work()
    assert api("GET", "/jobs?status=failed")["items"] == []
    assert api.search(base, "efímero") == []


def test_reindex_with_another_model(api, provider, work):
    base = api.base(embedding_id=api.connection(provider))
    for n in range(3):
        api.text(base, f"Documento número {n} sobre facturas.")
    work()
    provider.dimensions = 32
    other = api.connection(provider, model="otro")
    changed = api("PATCH", f"/knowledge-bases/{base}", json={"embedding_id": other})
    assert changed["needs_reindex"] is True
    provider.dimensions = 64
    assert len(api.search(base, "facturas")) == 3  # sigue respondiendo con el índice anterior
    provider.dimensions = 32
    api("POST", f"/knowledge-bases/{base}/reindex", 202)
    assert api("POST", f"/knowledge-bases/{base}/reindex", 409)["code"] == "reindexing"

    # Llega un documento a mitad de la reindexación: entra en los dos índices.
    provider.on_embed = lambda: api.text(base, "Documento tardío sobre facturas.")
    work()
    shown = api("GET", f"/knowledge-bases/{base}")
    assert (shown["documents"], shown["needs_reindex"]) == (4, False)
    results = api("POST", "/search", json={"query": "facturas", "knowledge_base_ids": [base]})
    assert results["warnings"] == []
    assert len(results["results"]) == 4
    indexes = api("GET", f"/knowledge-bases/{base}/indexes")["items"]
    assert [(i["number"], i["status"], i["dimensions"]) for i in indexes] == [(2, "active", 32)]


def test_failed_reindex_leaves_the_base_working(api, provider, work):
    base = api.base(embedding_id=api.connection(provider))
    api.text(base, "Un documento.")
    work()
    api("PATCH", f"/knowledge-bases/{base}", json={"chunking": {"strategy": "fixed"}})
    api("POST", f"/knowledge-bases/{base}/reindex", 202)
    provider.failures = [400]
    work()
    indexes = api("GET", f"/knowledge-bases/{base}/indexes")["items"]
    assert [i["status"] for i in indexes] == ["failed", "active"]
    assert api.search(base, "documento")
    api("POST", f"/knowledge-bases/{base}/reindex", 202)
    work()
    assert api("GET", f"/knowledge-bases/{base}")["needs_reindex"] is False


def test_hybrid_search_survives_without_embeddings(api, provider, work):
    base = api.base(embedding_id=api.connection(provider))
    api.text(base, "Contenido recuperable.")
    work()
    provider.failures = [500]
    found = api("POST", "/search", json={"query": "recuperable", "knowledge_base_ids": [base]})
    assert found["results"]
    assert found["warnings"][0].startswith("Sin búsqueda semántica")
    provider.failures = [500]
    body = {"query": "x", "knowledge_base_ids": [base], "retrieval": {"mode": "semantic"}}
    assert api("POST", "/search", 502, json=body)["code"] == "provider_error"


def test_model_that_changes_dimension_is_not_mixed(api, provider, work):
    base = api.base(embedding_id=api.connection(provider))
    provider.dimensions = 16
    document = api.text(base, "Contenido.")["document"]["id"]
    work()
    version = api("GET", f"/documents/{document}")["versions"][0]
    assert version["error_code"] == "dimensions_changed"


def test_approximate_index_gives_the_same_results(api, provider, work, monkeypatch):
    from kronrag.core.config import settings
    from kronrag.core.db import transaction

    base = api.base(embedding_id=api.connection(provider))
    for n in range(12):
        api.text(base, f"Ficha {n}: tema {'agua' if n % 2 else 'fuego'}.", attributes={"n": n})
    work()
    options = {"retrieval": {"mode": "semantic", "top_k": 5}, "filters": {"n": {"gte": 3}}}
    exact = [r["chunk_id"] for r in api.search(base, "tema agua", **options)]
    monkeypatch.setattr(settings(), "hnsw_threshold", 5)
    api.text(base, "Otra cosa distinta.")
    work()
    index = api("GET", f"/knowledge-bases/{base}/indexes")["items"][0]
    assert index["approximate"] is True
    assert [r["chunk_id"] for r in api.search(base, "tema agua", **options)] == exact
    with transaction() as session:
        names = "SELECT count(*) FROM pg_indexes WHERE indexname LIKE 'hnsw_%'"
        assert session.scalar(text(names)) == 1
    api("DELETE", f"/knowledge-bases/{base}", 204)
    work()
    with transaction() as session:
        assert session.scalar(text(names)) == 0


def test_workers_do_not_block_each_other_building_indexes(api, provider, work, monkeypatch):
    """PostgreSQL da por interbloqueados dos CREATE INDEX CONCURRENTLY en la misma tabla."""
    from kronrag.core.config import settings
    from kronrag.core.db import transaction
    from kronrag.ingestion.pipeline import maybe_optimize
    from kronrag.stores.pgvector import STORE

    connection = api.connection(provider)
    bases = [api.base(name, embedding_id=connection) for name in ("Una", "Otra")]
    for base in bases:
        for n in range(6):
            api.text(base, f"Ficha {n}.")
    work()
    indexes = [
        uuid.UUID(api("GET", f"/knowledge-bases/{base}/indexes")["items"][0]["id"])
        for base in bases
    ]
    monkeypatch.setattr(settings(), "hnsw_threshold", 5)
    tasks = [partial(maybe_optimize, index) for index in indexes for _ in range(3)]
    tasks.append(partial(STORE.drop, uuid.uuid4()))
    start = threading.Barrier(len(tasks))

    def run(task):
        start.wait()
        task()

    with ThreadPoolExecutor(len(tasks)) as pool:
        for done in [pool.submit(run, task) for task in tasks]:
            done.result(timeout=60)
    for base in bases:
        index = api("GET", f"/knowledge-bases/{base}/indexes")["items"][0]
        assert index["approximate"] is True
    with transaction() as session:
        valid = (
            "SELECT count(*) FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
            "WHERE c.relname LIKE 'hnsw_%' AND i.indisvalid"
        )
        assert session.scalar(text(valid)) == 2


def test_a_deleted_index_is_not_built(api, provider):
    from kronrag.core.db import transaction
    from kronrag.stores import IndexRef
    from kronrag.stores.pgvector import STORE

    index = uuid.uuid4()
    assert STORE.optimize(IndexRef(index, 64, True)) is False
    with transaction() as session:
        names = "SELECT count(*) FROM pg_indexes WHERE indexname = :name"
        assert session.scalar(text(names), {"name": f"hnsw_{index.hex}"}) == 0


def test_jobs_due_at_the_same_time_run_in_order(api):
    from kronrag.core.db import transaction
    from kronrag.ingestion import jobs

    base = api.base()
    for n in range(6):
        api.text(base, f"Ficha {n}.")
    with transaction() as session:
        expected = list(session.scalars(text("SELECT id FROM job ORDER BY id")))
        # Reescribirlos al revés cambia el orden en que PostgreSQL los encuentra.
        for job in reversed(expected):
            change = "UPDATE job SET run_after = '2020-01-01Z' WHERE id = :id"
            session.execute(text(change), {"id": job})
    claimed = [jobs.claim() for _ in expected]
    assert [job.id for job in claimed if job] == expected
