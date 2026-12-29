"""El candidato experimental debe conservar puntuación, orden y visibilidad."""

import math
import struct
import uuid

import pytest
from sqlalchemy import text

from deploy.bm25_compact import TABLES
from deploy.bm25_vectorized import PACKED_TABLE, Block, score_candidates
from deploy.measure_bm25 import METHODS, Explain, candidate, equivalent, prepare
from kronrag.core.db import transaction
from kronrag.stores import Hit, Visibility


def test_equivalence_checks_order_and_score():
    first, second = uuid.uuid4(), uuid.uuid4()
    original = [Hit(first, 0.4), Hit(second, 0.3)]
    assert equivalent(original, list(original))
    assert not equivalent(original, list(reversed(original)))
    assert not equivalent(original, [Hit(first, 0.41), Hit(second, 0.3)])
    assert not equivalent(original, original[:1])


def test_candidates_with_current_permissions(api, organization, work):
    base = api.base(language="simple", chunking={"strategy": "fixed", "size": 200, "overlap": 40})
    public = api.text(
        base, "gato gato perro CT-2024-00123", external_id="a", attributes={"region": "norte"}
    )["document"]["id"]
    api.text(base, "gato perro pez", external_id="b", attributes={"region": "sur"})
    api.text(base, "gato gato gato pez", external_id="c", allowed_principals=["ana"])
    api.text(base, "gato perro pez", external_id="igual")
    api.text(base, "gato pez " * 170 + "perro CT-2024-00123", external_id="largo")
    api.text(base, "🙂", external_id="sin-raices")
    other = organization("Otra")
    other.text(other.base(), "gato gato secreto")
    work()
    index = uuid.UUID(api("GET", f"/knowledge-bases/{base}/indexes")["items"][0]["id"])
    with transaction() as session:
        owner = session.scalar(
            text("SELECT organization_id FROM knowledge_base WHERE id=:base"),
            {"base": base},
        )
        prepare(session)
        # Confirma múltiples fragmentos y longitudes distintas, no solo el corpus de 180.
        assert (
            session.scalar(
                text("SELECT count(DISTINCT length) FROM chunk WHERE index_id=:index"),
                {"index": index},
            )
            > 1
        )
        assert (
            session.scalar(
                text("SELECT max(n) FROM experiment_bm25_docs WHERE index_id=:index"),
                {"index": index},
            )
            > 1
        )

    def check():
        with transaction() as session:
            choices = (
                Visibility(owner),
                Visibility(owner, ("ana",)),
                Visibility(owner, filters={"region": {"in": ["norte"]}}),
                Visibility(owner, external_ids=("b",)),
                Visibility(owner, document_ids=(uuid.UUID(public),)),
                Visibility(uuid.uuid4()),
            )
            for visible in choices:
                for q in ("gato perro", "CT202400123", "pez", "🙂", "' OR 1=1"):
                    reference = candidate(session, "actual", index, q, visible)
                    for method in METHODS[1:]:
                        assert equivalent(reference, candidate(session, method, index, q, visible))
                        first = candidate(session, method, index, q, visible, limit=1)
                        assert equivalent(reference[:1], first)
            for method in METHODS:
                proxy = Explain(session, run=method == "vectorizado")
                candidate(proxy, method, index, "gato", choices[0])
                assert proxy.plan[0]["Execution Time"] >= 0

    try:
        check()
        api("PATCH", f"/documents/{public}", json={"allowed_principals": ["ana"]})
        check()
    finally:
        with transaction() as session:
            for table in (*TABLES, PACKED_TABLE):
                session.execute(text(f"DROP TABLE {table}"))
            session.execute(text("DROP TABLE experiment_bm25"))


def test_vectorized_scores_and_ties():
    # 3 visibles, un término en dos documentos de longitud igual y otro aislado.
    data = struct.pack(">iiiiii", 2, 100, 2, 4, 100, 2)
    one = Block(n=3, mean=100.0, df=2, data=data)
    assert score_candidates([], 10) == []
    ranked = score_candidates([one], 1)
    assert [n for n, _ in ranked] == [2, 4]  # ambos deben llegar al desempate SQL
    expected = math.log(1 + (3 - 2 + 0.5) / (2 + 0.5)) * 2 * 2.2 / (2 + 1.2)
    assert all(abs(score - expected) < 1e-12 for _, score in ranked)
    extra = Block(n=3, mean=100.0, df=1, data=struct.pack(">iii", 4, 100, 3))
    assert [n for n, _ in score_candidates([one, extra], 1)] == [4]


def test_vectorized_rejects_inconsistent_blocks():
    with pytest.raises(ValueError, match="inconsistente"):
        score_candidates([Block(n=2, mean=10.0, df=2, data=struct.pack(">iii", 1, 2, 3))], 1)
    with pytest.raises(ValueError, match="inválidos"):
        score_candidates([Block(n=2, mean=10.0, df=1, data=struct.pack(">iii", -1, 2, 3))], 1)
