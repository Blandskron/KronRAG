"""El candidato experimental debe conservar puntuación, orden y visibilidad."""

import uuid

from sqlalchemy import text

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
    base = api.base(language="simple")
    public = api.text(
        base, "gato gato perro CT-2024-00123", external_id="a", attributes={"region": "norte"}
    )["document"]["id"]
    api.text(base, "gato perro pez", external_id="b", attributes={"region": "sur"})
    api.text(base, "gato gato gato pez", external_id="c", allowed_principals=["ana"])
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
            for method in METHODS:
                proxy = Explain(session)
                candidate(proxy, method, index, "gato", choices[0])
                assert proxy.plan[0]["Execution Time"] >= 0

    try:
        check()
        api("PATCH", f"/documents/{public}", json={"allowed_principals": ["ana"]})
        check()
    finally:
        with transaction() as session:
            session.execute(text("DROP TABLE experiment_bm25"))
