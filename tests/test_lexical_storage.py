"""Los bloques son reconstruibles y se invalidan junto con los fragmentos."""

import struct
import uuid

from sqlalchemy import text

from kronrag.core.db import transaction
from kronrag.stores.lexical import refresh


def scoped(session, document):
    return session.execute(
        text("SELECT organization_id, index_id FROM chunk WHERE document_id=:doc LIMIT 1"),
        {"doc": document},
    ).one()


def check_blocks(session, document):
    expected = session.execute(
        text("""
            SELECT c.organization_id, c.index_id, t.lexeme, c.lexical_number, c.length,
                   cardinality(t.positions) AS tf
            FROM chunk c CROSS JOIN LATERAL unnest(c.terms) t
            WHERE c.document_id=:doc
            ORDER BY c.organization_id, c.index_id, t.lexeme, c.lexical_number
        """),
        {"doc": document},
    )
    by_term = {}
    for row in expected:
        by_term.setdefault((row.organization_id, row.index_id, row.lexeme), []).append(
            (row.lexical_number, row.length, row.tf)
        )
    found = {}
    for row in session.execute(
        text("""
            SELECT organization_id, index_id, lexeme, df, data FROM lexical_posting
            WHERE document_id=:doc
        """),
        {"doc": document},
    ):
        decoded = list(struct.iter_unpack(">qii", row.data))
        assert len(decoded) == row.df
        found[(row.organization_id, row.index_id, row.lexeme)] = decoded
    assert found == by_term
    states = session.execute(
        text("""
            SELECT l.index_id, l.ready, l.n, l.total_length,
                   count(c.id) AS actual_n, sum(c.length) AS actual_length
            FROM lexical_document l LEFT JOIN chunk c ON c.organization_id=l.organization_id
            AND c.index_id=l.index_id AND c.document_id=l.document_id
            WHERE l.document_id=:doc GROUP BY l.organization_id, l.index_id, l.document_id
        """),
        {"doc": document},
    ).all()
    assert all(s.ready and s.n == s.actual_n and s.total_length == s.actual_length for s in states)
    return found, states


def test_lexical_blocks_follow_ingestion_and_removal(api, organization, work):
    base = api.base(language="simple")
    doc = uuid.UUID(
        api.text(base, "gato perro gato CT-2024-00123", external_id="x")["document"]["id"]
    )
    other = organization("Otra")
    foreign = uuid.UUID(other.text(other.base(), "otro gato restringido")["document"]["id"])
    work()
    with transaction() as session:
        before, states = check_blocks(session, doc)
        assert before
        assert len(states) == 1
        foreign_before, _ = check_blocks(session, foreign)
        assert foreign_before
    api("PATCH", f"/documents/{doc}", json={"allowed_principals": ["ana"]})
    with transaction() as session:
        assert check_blocks(session, doc)[0] == before  # no copia de permisos
    api.text(base, "el pez vive en el mar", external_id="x")
    work()
    with transaction() as session:
        after, _ = check_blocks(session, doc)
        assert after
        assert before != after
        assert check_blocks(session, foreign)[0] == foreign_before
    old_index = states[0].index_id
    api("PATCH", f"/knowledge-bases/{base}", json={"language": "spanish"})
    api("POST", f"/knowledge-bases/{base}/reindex", 202)
    work()
    with transaction() as session:
        new, new_states = check_blocks(session, doc)
        assert new
        assert len(new_states) == 1
        assert new_states[0].index_id != old_index
        assert (
            session.scalar(
                text("SELECT count(*) FROM lexical_document WHERE index_id=:index"),
                {"index": old_index},
            )
            == 0
        )
    api("DELETE", f"/documents/{doc}", 204)
    with transaction() as session:
        assert check_blocks(session, doc) == ({}, [])
        assert check_blocks(session, foreign)[0] == foreign_before


def test_dirty_blocks_are_removed_and_rollback_is_atomic(api, work):
    base = api.base(language="simple")
    doc = uuid.UUID(api.text(base, "gato gato pez", external_id="a")["document"]["id"])
    work()
    with transaction() as session:
        org, idx = scoped(session, doc)
        before, states = check_blocks(session, doc)
        assert before
        assert states
        savepoint = session.begin_nested()
        session.execute(
            text("UPDATE chunk SET length=length+1 WHERE document_id=:doc"),
            {"doc": doc},
        )
        assert session.scalar(
            text("SELECT NOT ready FROM lexical_document WHERE document_id=:doc"), {"doc": doc}
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM lexical_posting WHERE document_id=:doc"), {"doc": doc}
            )
            == 0
        )
        savepoint.rollback()
        assert check_blocks(session, doc)[0] == before

        # Cambios SQL directos no tienen derecho a usar bloques anticuados.
        session.execute(
            text("UPDATE chunk SET length=length+1 WHERE document_id=:doc"),
            {"doc": doc},
        )
    with transaction() as session:
        assert session.scalar(
            text("SELECT NOT ready FROM lexical_document WHERE document_id=:doc"), {"doc": doc}
        )
        assert (
            session.scalar(
                text("SELECT count(*) FROM lexical_posting WHERE document_id=:doc"), {"doc": doc}
            )
            == 0
        )
        refresh(session, org, idx, doc)
        assert check_blocks(session, doc)[0] != before
        session.execute(text("DELETE FROM chunk WHERE document_id=:doc"), {"doc": doc})
        assert check_blocks(session, doc) == ({}, [])


def test_lexical_backfill_preserves_existing_chunks(api, work):
    from alembic import command
    from alembic.config import Config

    from kronrag.core.db import engine

    base = api.base(language="simple")
    doc = uuid.UUID(api.text(base, "horario contrato factura")["document"]["id"])
    work()
    with transaction() as session:
        before = list(
            session.execute(
                text(
                    "SELECT id, terms::text, length FROM chunk WHERE document_id=:doc ORDER BY id"
                ),
                {"doc": doc},
            )
        )
        assert before
        assert check_blocks(session, doc)[0]
    alembic = Config()
    alembic.set_main_option("script_location", "kronrag:migrations")
    engine().dispose()
    try:
        command.downgrade(alembic, "0011")
    finally:
        command.upgrade(alembic, "head")
    with transaction() as session:
        assert (
            list(
                session.execute(
                    text(
                        "SELECT id, terms::text, length FROM chunk "
                        "WHERE document_id=:doc ORDER BY id"
                    ),
                    {"doc": doc},
                )
            )
            == before
        )
        assert check_blocks(session, doc)[0]
