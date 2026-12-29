"""Permisos y atributos por identificador externo, en una sola transacción."""

import uuid

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from kronrag.api.schemas import DocumentMetadataBatch
from kronrag.core.db import transaction
from kronrag.core.models import AuditEvent, Document, Job, KnowledgeBase


def _patch(api, base, items, expect=200):
    return api("PATCH", f"/knowledge-bases/{base}/documents", expect, json={"items": items})


@pytest.mark.parametrize(
    "items",
    [
        [],
        [{"external_id": "x"}],
        [{"external_id": "x", "attributes": None}],
        [{"external_id": "x", "allowed_principals": []}],
        [{"external_id": "x", "title": "no"}],
        [{"external_id": "x", "attributes": {}}, {"external_id": "x", "allowed_principals": None}],
        [{"external_id": str(i), "attributes": {}} for i in range(1001)],
    ],
)
def test_invalid_batch(items):
    with pytest.raises(ValidationError):
        DocumentMetadataBatch.model_validate({"items": items})


def _counts():
    with transaction() as session:
        return (
            session.scalar(select(func.count()).select_from(Job)),
            session.scalar(
                select(func.count())
                .select_from(AuditEvent)
                .where(AuditEvent.action == "document.update")
            ),
        )


def test_batch_is_atomic_and_changes_search_immediately(api, work, organization):
    base = api.base()
    other = api.base("Otra")
    foreign = organization("Ajena")
    foreign_base = foreign.base()
    api.text(
        base, "Nota confidencial.", external_id="a", allowed_principals=["ana"], attributes={"n": 1}
    )
    api.text(base, "Nota pública.", external_id="b", attributes={"n": 2})
    api.text(other, "Nota ajena.", external_id="otro")
    foreign.text(foreign_base, "Nota ajena.", external_id="a")
    work()
    initial = _counts()
    assert {r["external_id"] for r in api.search(base, "nota", principals=["ana"])} == {"a", "b"}
    changes = [
        {"external_id": "a", "allowed_principals": ["eva", "eva"]},
        {"external_id": "b", "attributes": {"n": 3}},
    ]
    _patch(api, base, [*changes, {"external_id": "otro", "attributes": {}}], 404)
    _patch(api, base, [*changes, {"external_id": "b", "allowed_principals": []}], 422)
    restricted = api.key_with("documents:write", knowledge_base_ids=[other])
    _patch(restricted, base, changes, 404)
    _patch(api.key_with("documents:read"), base, changes, 403)
    _patch(api, foreign_base, changes, 404)
    assert _counts() == initial
    assert {r["external_id"] for r in api.search(base, "nota", principals=["ana"])} == {"a", "b"}
    writer = api.key_with("documents:write", knowledge_base_ids=[base])
    assert _patch(writer, base, changes) == {"updated": 2}
    assert _counts() == (initial[0], initial[1] + 2)
    assert {r["external_id"] for r in api.search(base, "nota", principals=["ana"])} == {"b"}
    assert {
        r["external_id"] for r in api.search(base, "nota", principals=["eva"], filters={"n": 1})
    } == {"a"}
    assert {r["external_id"] for r in api.search(base, "nota", filters={"n": 3})} == {"b"}
    _patch(writer, base, [{"external_id": "a", "allowed_principals": None, "attributes": {}}])
    assert {r["external_id"] for r in api.search(base, "nota")} == {"a", "b"}
    with transaction() as session:
        rows = list(
            session.scalars(select(AuditEvent).where(AuditEvent.action == "document.update"))
        )
        assert len(rows) == 3
        assert all(set(row.detail) == {"fields"} and row.actor.startswith("key:") for row in rows)
        assert {tuple(row.detail["fields"]) for row in rows} == {
            ("allowed_principals",),
            ("attributes",),
            ("allowed_principals", "attributes"),
        }


def test_one_thousand_documents_are_updated_together(api):
    base = api.base()
    ident = uuid.UUID(base)
    with transaction() as session:
        owner = session.get_one(KnowledgeBase, ident).organization_id
        session.add_all(
            Document(
                organization_id=owner,
                knowledge_base_id=ident,
                external_id=f"doc-{i}",
                title="Nota",
                source="text",
                attributes={"n": 0},
            )
            for i in range(1000)
        )
    items = [
        {"external_id": f"doc-{i}", "attributes": {"n": i}, "allowed_principals": ["grupo:lector"]}
        for i in range(1000)
    ]
    initial = _counts()
    _patch(api, base, [*items[:-1], {"external_id": "missing", "attributes": {}}], 404)
    assert _counts() == initial
    with transaction() as session:
        assert all(row.attributes == {"n": 0} for row in session.scalars(select(Document)))
    assert _patch(api, base, items) == {"updated": 1000}
    assert _counts() == (initial[0], initial[1] + 1000)
    with transaction() as session:
        rows = list(session.scalars(select(Document).where(Document.knowledge_base_id == ident)))
        assert {row.external_id: row.attributes for row in rows} == {
            item["external_id"]: item["attributes"] for item in items
        }
        assert all(row.allowed_principals == ["grupo:lector"] for row in rows)
