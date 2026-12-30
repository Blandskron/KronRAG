"""Comprueba el prototipo únicamente contra datos sintéticos y un PostgreSQL efímero."""

import hashlib
import json
import uuid

import pytest
from sqlalchemy import text

from deploy.measure_bm25 import equivalent
from deploy.segment_bm25 import ByteCache, build, manifest_sql, run, sample, segment_sql
from kronrag.core.db import transaction
from kronrag.retrieval import lexical
from kronrag.stores import Visibility


def test_non_block_statement_unchanged():
    assert segment_sql("SELECT 1") == "SELECT 1"
    assert manifest_sql("SELECT 1") == "SELECT 1"


def test_byte_cache_bounds_namespace_digest_and_eviction():
    owner, index = uuid.uuid4(), uuid.uuid4()

    def key(data, org=owner, idx=index):
        return org, idx, len(data) // 16, hashlib.sha256(data).digest()

    cache = ByteCache(byte_limit=32, entry_limit=2)
    a, b, c = b"a" * 16, b"b" * 16, b"c" * 16
    cache.put(key(a), a)
    cache.put(key(b), b)
    assert cache.get(key(a)) == a
    assert cache.get(key(a, org=uuid.uuid4())) is None
    assert cache.get(key(a, idx=uuid.uuid4())) is None
    assert cache.get(key(c)) is None
    cache.put(key(c), c)
    assert cache.get(key(b)) is None
    assert cache.stats() == {"bytes": 32, "peak_bytes": 32, "entries": 2}
    large = b"x" * 48
    cache.put(key(large), large)
    assert cache.get(key(large)) is None
    with pytest.raises(RuntimeError, match="manifiesto"):
        cache.put(key(a), b)
    assert cache.get(key(a)) == a
    one = ByteCache(byte_limit=100, entry_limit=1)
    one.put(key(a), a)
    one.put(key(b), b)
    assert one.stats()["entries"] == 1
    assert one.get(key(a)) is None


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

    cache = ByteCache()

    def compare(scope, q="gato perro", variant="segmentos"):
        with transaction() as session:
            reference = lexical.search(session, index, "simple", q, limit=50, visibility=scope)
        found, info, _ = sample(
            index, scope, q, variant, cache=cache if variant == "cache-caliente" else None
        )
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
            for variant in ("segmentos", "cache-fria", "cache-caliente"):
                compare(scope, q, variant)

    _, warm = compare(Visibility(owner), variant="cache-caliente")
    assert warm["cache"]["hits"] > 0
    assert warm["cache"]["misses"] == 0
    _, denied = compare(Visibility(uuid.uuid4()), variant="cache-caliente")
    assert denied["cache"]["hits"] == denied["cache"]["misses"] == 0
    # La ACL inicial no se usa para decidir visibilidad. Tras revocar un miembro
    # de un segmento mixto de forma dinámica, solo se recuperan los permitidos.
    with transaction() as session:
        session.execute(
            text("UPDATE document SET allowed_principals=ARRAY['otro'] WHERE id=:id"), {"id": doc}
        )
        assert session.scalar(text("SELECT valid FROM segment_state"))
    compare(Visibility(owner))
    _, partial = compare(Visibility(owner), variant="cache-caliente")
    assert partial["cache"]["hits"] == partial["cache"]["misses"] == 0
    assert partial["cache"]["partial_bytes"] > 0
    compare(Visibility(owner, ("otro",)))
    compare(Visibility(owner, ("otro",)), variant="cache-caliente")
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
    _, dirty = compare(Visibility(owner, ("otro",)), variant="cache-caliente")
    assert dirty["fallback"]
    assert dirty["cache"]["hits"] == dirty["cache"]["misses"] == 0


def test_segment_report_smoke(segment_experiment, tmp_path):
    output = tmp_path / "segments.json"
    run("repetido", output, count=40, base_count=2, query_count=2, concurrencies=(1,))
    report = json.loads(output.read_text())
    assert report["count_total"] == 60
    assert len(report["equivalence"]) == 12
    assert all(report["equivalence"].values())
    assert len(report["measurements"]) == 8
    assert all(row["ok"] == row["requests"] == 2 for row in report["measurements"])
    cold = [r for r in report["measurements"] if r["variant"] == "cache-fria"]
    warm = [r for r in report["measurements"] if r["variant"] == "cache-caliente"]
    assert sum(r["cache"]["misses"] for r in cold) > 0
    assert sum(r["cache"]["hits"] for r in warm) > 0
    assert report["cache"]["peak_bytes"] <= report["cache"]["byte_limit"]
