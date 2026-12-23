"""Configuraciones de búsqueda publicadas, vuelta atrás y cuál usó cada consulta."""

from sqlalchemy import select

from kronrag.core.db import transaction
from kronrag.core.models import QueryRecord


def _publish(api, base, **config):
    return api("PATCH", f"/knowledge-bases/{base}", json={"retrieval": config})


def _versions(api, base):
    return api("GET", f"/knowledge-bases/{base}/retrieval-versions")["items"]


def _search(api, base, **retrieval):
    body = {"query": "horario", "knowledge_base_ids": [base], "retrieval": retrieval}
    return api("POST", "/search", json=body)


def test_publish_and_go_back(api, work):
    base = api.base()
    for hour in ("nueve", "diez", "once"):
        api.text(base, f"El horario empieza a las {hour}.")
    work()
    assert len(_search(api, base)["results"]) == 3
    assert _publish(api, base, top_k=1)["retrieval_version"] == 2
    assert len(_search(api, base)["results"]) == 1

    back = api("POST", f"/knowledge-bases/{base}/retrieval-versions/1/activate")
    assert (back["retrieval_version"], back["retrieval"]["top_k"]) == (1, 8)
    assert len(_search(api, base)["results"]) == 3
    # Volver atrás no reescribe la historia, y lo siguiente no reutiliza un número.
    assert [(row["number"], row["active"]) for row in _versions(api, base)] == [
        (2, False),
        (1, True),
    ]
    assert _publish(api, base, top_k=2)["retrieval_version"] == 3
    assert [row["config"]["top_k"] for row in _versions(api, base)] == [2, 1, 8]

    api("POST", f"/knowledge-bases/{base}/retrieval-versions/9/activate", 404)
    actions = [event["action"] for event in api("GET", "/audit")["items"]]
    assert actions.count("retrieval.publish") == 2
    assert actions.count("retrieval.activate") == 1


def test_updating_keeps_the_configuration_as_version_one(api, work):
    """Una base anterior a las versiones conserva su búsqueda y puede volver a ella."""
    from alembic import command
    from alembic.config import Config

    from kronrag.core.db import engine

    base = api.base(retrieval={"top_k": 3})
    api.text(base, "El horario es de nueve a seis.")
    work()
    _search(api, base)
    alembic = Config()
    alembic.set_main_option("script_location", "kronrag:migrations")
    engine().dispose()
    try:
        command.downgrade(alembic, "0002")
    finally:
        command.upgrade(alembic, "head")
    [version] = _versions(api, base)
    assert (version["number"], version["active"], version["config"]["top_k"]) == (1, True, 3)
    assert _publish(api, base, top_k=4)["retrieval_version"] == 2
    with transaction() as session:
        assert session.scalars(select(QueryRecord.configurations)).all() == [[]]


def test_only_a_real_change_is_a_version(api):
    base = api.base()
    assert _publish(api, base)["retrieval_version"] == 1
    renamed = api("PATCH", f"/knowledge-bases/{base}", json={"name": "Otra"})
    assert renamed["retrieval_version"] == 1
    assert len(_versions(api, base)) == 1


def test_each_query_says_what_it_used(api, provider, work):
    chat = api.connection(provider, "chat", name="Redactor")
    base = api.base(chat_id=chat)
    other = api.base("Otra")
    api.text(base, "El horario es de nueve a seis.")
    work()
    _publish(api, base, top_k=3)
    plain = {"knowledge_base_id": base, "version": 2, "modified": False}
    assert _search(api, base)["configurations"] == [plain]
    # Pedir lo que ya está publicado no es cambiarlo.
    assert _search(api, base, top_k=3)["configurations"] == [plain]
    assert _search(api, base, top_k=4)["configurations"] == [{**plain, "modified": True}]

    body = {"query": "horario", "knowledge_base_ids": [base, other]}
    second = {"knowledge_base_id": other, "version": 1, "modified": False}
    assert api("POST", "/context", json=body)["configurations"] == [plain, second]
    assert api("POST", "/answers", json=body)["configurations"] == [plain, second]
    with transaction() as session:
        rows = session.scalars(select(QueryRecord).order_by(QueryRecord.id)).all()
        kept = [row.configurations for row in rows]
    changed = {**plain, "modified": True}
    assert kept == [[plain], [plain], [changed], [plain, second], [plain, second]]
