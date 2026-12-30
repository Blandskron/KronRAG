"""Equivalencia BM25, límites y consistencia de permisos del motor de producto."""

import math
import struct
import uuid

import pytest
from sqlalchemy import text

from kronrag.core.db import transaction
from kronrag.retrieval import lexical, lexical_packed
from kronrag.retrieval.lexical_packed import Block, score_candidates
from kronrag.stores import Visibility
from kronrag.stores.lexical import refresh


def test_sparse_scores_and_ties():
    numbers = (7, 2**62)
    data = b"".join(struct.pack(">qii", number, 100, 2) for number in numbers)
    block = Block(3, 100.0, 2, data)
    found = score_candidates([block], 1)
    assert found is not None
    assert [number for number, _ in found] == list(numbers)
    expected = math.log(1 + (3 - 2 + 0.5) / (2 + 0.5)) * 2 * 2.2 / (2 + 1.2)
    assert all(score == pytest.approx(expected, abs=1e-12) for _, score in found)
    extra = Block(3, 100.0, 1, struct.pack(">qii", numbers[1], 100, 3))
    assert [n for n, _ in score_candidates([block, extra], 1)] == [numbers[1]]
    # Offset denso muy lejos de cero.
    dense = Block(2, 100.0, 2, struct.pack(">qiiqii", 2**61, 100, 1, 2**61 + 1, 100, 0))
    assert [n for n, _ in score_candidates([dense], 2)] == [2**61, 2**61 + 1]


def test_bounds_fall_back(monkeypatch):
    assert score_candidates([], 10) == []
    invalid = Block(2, 10.0, 2, struct.pack(">qii", 1, 2, 3))
    assert score_candidates([invalid], 1) is None
    assert score_candidates([Block(2, 10.0, 1, struct.pack(">qii", -1, 2, 3))], 1) is None
    block = Block(2, 10.0, 2, struct.pack(">qiiqii", 1, 10, 1, 2, 10, 1))
    monkeypatch.setattr(lexical_packed, "MAX_CANDIDATES", 1)
    assert score_candidates([block], 1) is None
    monkeypatch.setattr(lexical_packed, "MAX_OCCURRENCES", 1)
    assert score_candidates([block], 1) is None


@pytest.mark.parametrize("language", ["simple", "spanish", "english"])
def test_product_bm25_matches_exact(api, organization, work, language, monkeypatch):
    base = api.base(language=language, chunking={"strategy": "fixed", "size": 200, "overlap": 40})
    public = uuid.UUID(
        api.text(
            base,
            "gato gato perro facturaciones CT-2024-00123",
            external_id="a",
            attributes={"region": "norte", "year": 2026},
        )["document"]["id"]
    )
    api.text(base, "gato perro pez factura", external_id="b", attributes={"year": 2024})
    api.text(base, "gato gato gato pez", external_id="c", allowed_principals=["ana"])
    api.text(base, "gato perro pez factura", external_id="igual")
    api.text(base, "gato pez " * 170 + "perro CT-2024-00123", external_id="largo")
    api.text(base, "🙂", external_id="sin-raices")
    other = organization("Otra")
    other.text(other.base(), "gato gato secreto")
    work()
    index = uuid.UUID(api("GET", f"/knowledge-bases/{base}/indexes")["items"][0]["id"])
    with transaction() as session:
        owner = session.scalar(
            text("SELECT organization_id FROM knowledge_base WHERE id=:base"), {"base": base}
        )
    original = lexical.search
    fallbacks = []

    def fallback(*args, **kwargs):
        fallbacks.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(lexical, "search", fallback)

    def check():
        with transaction() as session:
            session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            for scope in (
                Visibility(owner),
                Visibility(owner, ("ana",)),
                Visibility(owner, filters={"region": {"in": ["norte"]}, "year": {"gte": 2025}}),
                Visibility(owner, external_ids=("b",)),
                Visibility(owner, document_ids=(public,)),
                Visibility(uuid.uuid4()),
            ):
                for q in ("gato perro", "CT202400123", "facturacion", "pez", "🙂", "' OR 1=1"):
                    expected = original(session, index, language, q, limit=100, visibility=scope)
                    for limit in (1, 100):
                        actual = lexical_packed.search(
                            session, index, language, q, limit=limit, visibility=scope
                        )
                        assert [h.chunk_id for h in actual] == [
                            h.chunk_id for h in expected[:limit]
                        ]
                        assert [h.score for h in actual] == pytest.approx(
                            [h.score for h in expected[:limit]], abs=1e-9, rel=0
                        )

    check()
    assert not fallbacks
    api("PATCH", f"/documents/{public}", json={"allowed_principals": ["ana"]})
    check()
    assert not fallbacks
    # Estado sucio visible y después ausencia de estado: ninguna ruta omite datos.
    with transaction() as session:
        session.execute(
            text("UPDATE chunk SET length=length+1 WHERE document_id=:doc"), {"doc": public}
        )
    check()
    assert fallbacks
    fallbacks.clear()
    with transaction() as session:
        session.execute(
            text(
                "DELETE FROM lexical_document WHERE organization_id=:org "
                "AND index_id=:idx AND document_id=:doc"
            ),
            {"org": owner, "idx": index, "doc": public},
        )
    check()
    assert fallbacks
    with transaction() as session:
        refresh(session, owner, index, public)
    fallbacks.clear()
    check()
    assert not fallbacks
    monkeypatch.setattr(lexical_packed, "MAX_OCCURRENCES", 1)
    check()
    assert fallbacks


def test_acl_revoked_during_ranking_is_not_returned(api, work, monkeypatch):
    base = api.base(language="simple")
    document = uuid.UUID(api.text(base, "palabra secreta")["document"]["id"])
    work()
    original = lexical_packed.search
    calls = []

    def revoke(session, *args, **kwargs):
        found = original(session, *args, **kwargs)
        assert found
        calls.append(True)
        # Otra conexión confirma un cambio de ACL mientras el ranking tiene su instantánea.
        with transaction() as writer:
            writer.execute(
                text("UPDATE document SET allowed_principals=ARRAY['ana'] WHERE id=:id"),
                {"id": document},
            )
        assert original(session, *args, **kwargs) == found
        return found

    monkeypatch.setattr(lexical_packed, "search", revoke)
    assert api.search(base, "palabra", retrieval={"mode": "lexical"}) == []
    assert calls
