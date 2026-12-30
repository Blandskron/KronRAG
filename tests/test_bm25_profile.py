"""El perfil conserva los resultados y registra todas las etapas."""

import json
import uuid

from sqlalchemy import text

from deploy.measure_bm25 import equivalent
from deploy.profile_bm25 import VARIANTS, aggregate, measure, sample
from kronrag.core.db import transaction
from kronrag.retrieval import lexical
from kronrag.stores import Visibility


def test_profile_aggregate_keeps_failures_and_fallbacks():
    report = aggregate(
        [
            {
                "ms": 20,
                "status": 200,
                "ids": ["x"],
                "stages": {"blocks": 10, "uuid": 2},
                "occurrences": 10,
                "candidates": 1,
                "fallback": False,
            },
            {"ms": 50, "status": 500, "ids": [], "error": "timeout"},
            {
                "ms": 30,
                "status": 200,
                "ids": ["y"],
                "stages": {"blocks": 5, "exact": 20},
                "fallback": True,
            },
        ],
        1,
    )
    assert report["requests"] == 3
    assert report["ok"] == 2
    assert report["errors"] == ["timeout"]
    assert report["fallbacks"] == 1
    assert report["p95_ms"] == 50
    assert report["stages"]["blocks"]["requests"] == 2
    assert report["stages"]["uuid"]["p95_ms"] == 2
    assert report["max_occurrences"] == 10


def test_real_profile_and_visibility(api, organization, work, tmp_path):
    base = api.base(language="simple")
    doc = uuid.UUID(
        api.text(
            base, "gato gato perro CT-2024-00123", external_id="a", attributes={"region": "norte"}
        )["document"]["id"]
    )
    api.text(base, "gato perro", external_id="b", allowed_principals=["ana"])
    api.text(base, "gato perro", external_id="c")
    other = organization("Otra")
    other.text(other.base(), "gato secreto")
    work()
    index = uuid.UUID(api("GET", f"/knowledge-bases/{base}/indexes")["items"][0]["id"])
    with transaction() as session:
        owner = session.scalar(
            text("SELECT organization_id FROM knowledge_base WHERE id=:id"), {"id": base}
        )
    for scope in (
        Visibility(owner),
        Visibility(owner, ("ana",)),
        Visibility(owner, filters={"region": {"in": ["norte"]}}),
        Visibility(owner, document_ids=(doc,)),
        Visibility(owner, external_ids=("b",)),
        Visibility(uuid.uuid4()),
    ):
        for q in ("gato perro", "CT202400123", "sin-coincidencias"):
            with transaction() as session:
                expected = lexical.search(session, index, "simple", q, limit=50, visibility=scope)
            for variant in VARIANTS:
                result, recorded, _ = sample(index, scope, q, variant)
                assert equivalent(expected, result)
                assert not recorded["fallback"]
    output = tmp_path / "profile.json"
    report = {"storage": {}, "equivalence": {}, "plans": {}, "measurements": []}
    measure(
        index,
        owner,
        ["gato", "CT202400123"],
        output,
        report,
        query_count=2,
        concurrencies=(1,),
        cluster=True,
    )
    assert json.loads(output.read_text()) == report
    assert len(report["equivalence"]) == 18
    assert all(report["equivalence"].values())
    assert len(report["measurements"]) == 12
    assert all(row["ok"] == row["requests"] for row in report["measurements"])
    assert all("blocks" in plan for plan in report["plans"].values())
    with transaction() as session:
        session.execute(text("UPDATE chunk SET length=length+1 WHERE document_id=:id"), {"id": doc})
        expected = lexical.search(
            session, index, "simple", "gato", limit=50, visibility=Visibility(owner)
        )
    for variant in VARIANTS:
        found, recorded, _ = sample(index, Visibility(owner), "gato", variant)
        assert equivalent(expected, found)
        assert recorded["fallback"]
