"""Comprueba el prototipo únicamente contra datos sintéticos y un PostgreSQL efímero."""

import json
import uuid

import pytest
from sqlalchemy import text

from deploy.measure_bm25 import equivalent
from deploy.segment_bm25 import build, run, sample, segment_sql
from kronrag.core.db import transaction
from kronrag.retrieval import lexical
from kronrag.stores import Visibility


def test_non_block_statement_unchanged():
    assert segment_sql("SELECT 1") == "SELECT 1"


@pytest.fixture
def segment_experiment(database):
    """Las tablas del ensayo nunca deben escapar a otras pruebas de migraciones."""
    yield
    with transaction() as session:
        session.execute(text("DROP TRIGGER IF EXISTS invalidate_segment_state ON lexical_document"))
        session.execute(
            text("DROP TRIGGER IF EXISTS invalidate_segment_postings ON lexical_posting")
        )
        session.execute(text("DROP FUNCTION IF EXISTS invalidate_segment_experiment()"))
        session.execute(
            text(
                "DROP TABLE IF EXISTS segment_posting, segment_catalog, "
                "segment_member, segment_state"
            )
        )


def test_segments_scope_revocation_dirty_rollback(api, organization, work, segment_experiment):
    base = api.base(language="simple")
    doc = uuid.UUID(
        api.text(
            base, "gato gato perro CT-2024-00123", external_id="a", attributes={"region": "norte"}
        )["document"]["id"]
    )
    api.text(base, "gato perro", external_id="b", allowed_principals=["ana"])
    api.text(base, "gato perro", external_id="c")
    other = organization("Otro")
    other.text(other.base(), "gato secreto")
    work()
    index = uuid.UUID(api("GET", f"/knowledge-bases/{base}/indexes")["items"][0]["id"])
    with transaction() as session:
        owner = session.scalar(
            text("SELECT organization_id FROM knowledge_base WHERE id=:id"), {"id": base}
        )
    build(owner, index, size=32)

    def compare(scope, q="gato perro"):
        with transaction() as session:
            reference = lexical.search(session, index, "simple", q, limit=50, visibility=scope)
        found, info, _ = sample(index, scope, q, "segmentos")
        assert equivalent(reference, found)
        return found, info

    for scope in (
        Visibility(owner),
        Visibility(owner, ("ana",)),
        Visibility(owner, filters={"region": {"in": ["norte"]}}),
        Visibility(owner, document_ids=(doc,)),
        Visibility(owner, external_ids=("b",)),
        Visibility(uuid.uuid4()),
    ):
        for q in ("gato perro", "CT202400123", "sin-coincidencias"):
            compare(scope, q)

    # La ACL inicial no se usa para decidir visibilidad. Tras revocar un miembro
    # de un segmento mixto de forma dinámica, solo se recuperan los permitidos.
    with transaction() as session:
        session.execute(
            text("UPDATE document SET allowed_principals=ARRAY['otro'] WHERE id=:id"), {"id": doc}
        )
        assert session.scalar(text("SELECT valid FROM segment_state"))
    compare(Visibility(owner))
    compare(Visibility(owner, ("otro",)))
    # Invalidación transaccional y rollback: no se reutiliza ningún segmento sucio.
    with transaction() as session:
        session.execute(text("UPDATE chunk SET length=length+1 WHERE document_id=:id"), {"id": doc})
        assert not session.scalar(text("SELECT valid FROM segment_state"))
        session.rollback()
    with transaction() as session:
        assert session.scalar(text("SELECT valid FROM segment_state"))
    compare(Visibility(owner, ("otro",)))
    with transaction() as session:
        session.execute(text("UPDATE chunk SET length=length+1 WHERE document_id=:id"), {"id": doc})
        assert not session.scalar(text("SELECT valid FROM segment_state"))
    _, info = compare(Visibility(owner, ("otro",)))
    assert info["fallback"]


def test_segment_report_smoke(segment_experiment, tmp_path):
    output = tmp_path / "segments.json"
    run("repetido", output, count=40, base_count=2, query_count=2, concurrencies=(1,))
    report = json.loads(output.read_text())
    assert report["count_total"] == 60
    assert len(report["equivalence"]) == 6
    assert all(report["equivalence"].values())
    assert len(report["measurements"]) == 4
    assert all(row["ok"] == row["requests"] == 2 for row in report["measurements"])
