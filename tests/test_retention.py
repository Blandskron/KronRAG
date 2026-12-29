"""Lo que caduca se borra de las tablas y del disco, y deja constancia (T4-05)."""

import pytest

from kronrag.core.db import transaction
from kronrag.ingestion import files, retention
from kronrag.ingestion.consistency import check


def age(days, *tables):
    """Hace como si todo lo guardado hasta ahora fuera de hace tantos días."""
    from sqlalchemy import text

    columns = {
        "document_version": ("created_at",),
        "document": ("created_at", "updated_at"),
        "query_record": ("created_at",),
        "audit_event": ("created_at",),
        "job": ("created_at", "finished_at"),
        "evaluation_run": ("created_at", "finished_at"),
    }
    with transaction() as session:
        for table in tables or columns:
            sets = ", ".join(f"{c} = {c} - make_interval(days => :days)" for c in columns[table])
            session.execute(text(f"UPDATE {table} SET {sets}"), {"days": days})  # noqa: S608


def count(table):
    from sqlalchemy import text

    with transaction() as session:
        return session.scalar(text(f"SELECT count(*) FROM {table}"))  # noqa: S608


def events(api, action):
    return [e for e in api("GET", "/audit?limit=200")["items"] if e["action"] == action]


def review(work):
    """La revisión del día, con lo que deja encolado."""
    scheduled = retention.schedule()
    work()
    return scheduled


def test_expired_documents_leave_nothing(api, provider, work, consistent):
    base = api.base(embedding_id=api.connection(provider), documents_days=30)
    keep = api.base("Sin plazo")
    old = api.text(base, "Contrato antiguo de arriendo.", title="Secreto viejo")["document"]["id"]
    api.text(keep, "Contrato que no caduca.")
    work()
    age(40)
    recent = api.text(base, "Contrato nuevo.")["document"]["id"]
    work()
    stored = set(files.store().listing())
    # Antes de la revisión, ``kronrag verify`` lo señala.
    assert "Documentos vencidos sin borrar: 1." in check()
    assert review(work) == 1
    assert check() == []
    api("GET", f"/documents/{old}", 404)
    api("GET", f"/documents/{recent}")
    assert api.search(keep, "contrato")
    assert len(stored - set(files.store().listing())) == 1
    assert count("chunk") == count("chunk_vector") + 1 == 2
    [event] = events(api, "document.expire")
    assert (event["target"], event["actor"], event["detail"]) == (old, "system", {"days": 30})
    assert "Secreto" not in str(event)


def test_loading_again_renews_but_editing_does_not(api, work, consistent):
    base = api.base(documents_days=30)
    renewed = api.text(base, "Uno.", external_id="a")["document"]["id"]
    edited = api.text(base, "Dos.", external_id="b")["document"]["id"]
    work()
    age(40)
    api.text(base, "Uno, revisado.", external_id="a")
    api("PATCH", f"/documents/{edited}", json={"attributes": {"x": 1}})
    work()
    review(work)
    api("GET", f"/documents/{renewed}")
    api("GET", f"/documents/{edited}", 404)


def test_replaced_versions_expire_after_being_replaced(api, work, consistent):
    base = api.base(versions_days=10)
    document = api.text(base, "Tarifa: 10.", external_id="t")["document"]["id"]
    work()
    # Vieja, pero vigente hasta hoy: el plazo empieza al sustituirla.
    age(100)
    api.text(base, "Tarifa: 20.", external_id="t")
    work()
    review(work)
    assert len(api("GET", f"/documents/{document}")["versions"]) == 2
    age(13)
    assert "Versiones vencidas sin borrar: 1." in check()
    review(work)
    assert check() == []
    [version] = api("GET", f"/documents/{document}")["versions"]
    assert version["number"] == 2
    assert len(set(files.store().listing())) >= 1
    [event] = events(api, "version.expire")
    assert event["detail"] == {"document_id": document, "number": 1, "days": 10}
    assert api.search(base, "tarifa")[0]["text"] == "Tarifa: 20."


def test_original_file_by_citation_version(api, work, consistent, organization):
    base = api.base(versions_days=10)
    names = ("primero.txt", "segundo.txt", "tercero.txt")
    contents = (b"Tarifa: 10.", b"Tarifa: 20.", b"Tarifa: 30.")
    citations = []
    for i, (name, content) in enumerate(zip(names, contents, strict=True)):
        api.file(base, name, content, external_id="t")
        work()
        citation = api.search(base, "tarifa")[0]
        citations.append(citation)
        if i == 1:
            age(13)
    document = citations[0]["document_id"]
    path = f"/documents/{document}/file"
    assert api("GET", path).content == contents[-1]
    for citation, name, content in zip(citations, names, contents, strict=True):
        assert citation["document_id"] == document
        params = {"version_id": citation["version_id"]}
        response = api("GET", path, params=params)
        assert response.content == content
        assert name in response.headers["content-disposition"]
        assert response.headers["content-type"] == "application/octet-stream"
        text = api("GET", f"/documents/{document}/text", params=params)["text"]
        assert text[citation["char_start"] : citation["char_end"]] == citation["text"]

    other = api.base("Otra")
    other_doc = api.file(other, "ajeno.txt", b"Otro.")["document"]["id"]
    other_version = api("GET", f"/documents/{other_doc}")["versions"][0]["id"]
    assert api("GET", path, 404, params={"version_id": other_version})["code"] == "not_found"
    foreign = organization("Ajena")
    foreign_base = foreign.base()
    foreign_doc = foreign.file(foreign_base, "ajeno.txt", b"Otro.")["document"]["id"]
    foreign_version = foreign("GET", f"/documents/{foreign_doc}")["versions"][0]["id"]
    assert api("GET", path, 404, params={"version_id": foreign_version})["code"] == "not_found"
    old = {"version_id": citations[0]["version_id"]}
    foreign("GET", path, 404, params=old)
    api.key_with("documents:read", knowledge_base_ids=[other])("GET", path, 404, params=old)
    work()
    assert review(work) == 1
    assert api("GET", path, 404, params=old)["code"] == "version_expired"
    # No se revela la expiración de otro documento, ni de otra organización.
    assert api("GET", f"/documents/{other_doc}/file", 404, params=old)["code"] == "not_found"
    assert foreign("GET", path, 404, params=old)["code"] == "not_found"
    for citation, content in zip(citations[1:], contents[1:], strict=True):
        assert api("GET", path, params={"version_id": citation["version_id"]}).content == content


def test_the_published_version_stays_if_the_new_one_failed(api, work, consistent):
    base = api.base(versions_days=1)
    fields = {"external_id": "x"}
    document = api.file(base, "a.txt", b"Vale.", **fields)["document"]["id"]
    work()
    api.file(base, "a.pdf", b"%PDF-1.7 roto", **fields)
    work()
    age(5)
    review(work)
    assert len(api("GET", f"/documents/{document}")["versions"]) == 2
    assert api.search(base, "vale")


def test_records_expire_by_organization(organization, work):
    acme, other = organization("Acme"), organization("Otra")
    for api in (acme, other):
        base = api.base()
        created = api.text(base, "Dato.")["document"]["id"]
        work()
        api.search(base, "dato")
        case = {"query": "dato", "relevant": [created]}
        path = f"/knowledge-bases/{base}/evaluation-sets"
        questions = api("POST", path, 201, json={"name": "x", "cases": [case]})["id"]
        api("POST", f"/evaluation-sets/{questions}/runs", 202, json={})
        work()
    body = {"activity_days": 7, "audit_days": 30}
    assert acme("PUT", "/retention", json=body) == body
    assert acme("GET", "/retention") == body
    assert other("GET", "/retention") == {"activity_days": None, "audit_days": None}
    age(20)
    assert len(check()) == 3
    assert review(work) == 1
    assert check() == []
    assert (count("query_record"), count("evaluation_run")) == (1, 1)
    # La actividad tiene su propio plazo, y la limpieza queda en ella.
    assert events(acme, "knowledge_base.create")
    [event] = events(acme, "records.expire")
    assert event["detail"] == {"queries": 1, "jobs": 2, "evaluation_runs": 1}
    age(20)
    review(work)
    assert not events(acme, "knowledge_base.create")
    assert events(other, "knowledge_base.create")


def test_once_a_day_and_only_if_there_is_something_to_expire(api, work):
    api.base("Sin plazo")
    assert retention.schedule() == 0
    api.base("Con plazo", documents_days=1)
    assert retention.schedule() == 1
    assert retention.schedule() == 0
    work()
    assert retention.schedule() == 0
    age(1, "job")
    assert retention.schedule() == 1


def test_a_pending_job_does_not_expire(api, work):
    from sqlalchemy import text

    api("PUT", "/retention", json={"activity_days": 1, "audit_days": None})
    base = api.base()
    retention.schedule()
    api.text(base, "Aún en cola.")
    age(30, "job")
    with transaction() as session:
        session.execute(
            text("UPDATE job SET run_after = now() + interval '1 day' WHERE kind = 'ingest'")
        )
    from kronrag import worker

    assert worker.run_one()
    assert api("GET", "/jobs?status=queued")["total"] == 1


@pytest.mark.parametrize("days", [0, -1, 40_000, "x"])
def test_impossible_terms(api, days):
    api("POST", "/knowledge-bases", 422, json={"name": "x", "documents_days": days})
    api("PUT", "/retention", 422, json={"activity_days": days, "audit_days": None})


def test_a_term_can_be_removed(api):
    base = api.base(documents_days=5, versions_days=5)
    changed = api("PATCH", f"/knowledge-bases/{base}", json={"documents_days": None})
    assert (changed["documents_days"], changed["versions_days"]) == (None, 5)


def test_only_who_administers_everything(api):
    base = api.base()
    limited = api.key_with("admin", knowledge_base_ids=[base])
    limited("GET", "/retention", 403)
    limited("PUT", "/retention", 403, json={"activity_days": 1, "audit_days": 1})


def test_the_worker_schedules_it_by_itself(api):
    import time

    from kronrag.worker import Worker

    api.base("Con plazo", documents_days=1)
    worker = Worker(1)
    worker.start()
    try:
        limit = time.monotonic() + 30
        while api("GET", "/jobs?status=succeeded")["total"] < 1:
            assert time.monotonic() < limit
            time.sleep(0.1)
    finally:
        worker.stop()
    assert api("GET", "/jobs")["items"][0]["kind"] == "retain"
