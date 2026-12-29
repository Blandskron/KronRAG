"""Una clave gestora crea sus propias bases; listarlas cuesta un número fijo de consultas."""

import uuid
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import event

from kronrag.core.db import engine, transaction
from kronrag.core.models import KnowledgeBase, KnowledgeIndex


def test_manager_controls_only_its_bases(api, organization, work):
    ordinary = api.base()
    other = organization("Otra")
    other_base = other.base()
    manager = api.key_with("bases:manage", "documents:read", "documents:write", "search")
    second = api.key_with("bases:manage")
    assert manager("GET", "/knowledge-bases") == {"items": [], "total": 0}
    manager("POST", "/knowledge-bases", 422, json={"name": "Sin identificador"})
    body = {"name": "Cliente A", "external_id": "cliente/a"}
    created = manager("POST", "/knowledge-bases", 201, json=body)
    first = created["id"]
    assert created["external_id"] == "cliente/a"
    assert manager("POST", "/knowledge-bases", 200, json=body) == created
    # Un reintento no modifica configuración ni nombre.
    assert manager("POST", "/knowledge-bases", 200, json=body | {"name": "Otro"}) == created
    assert api("POST", "/knowledge-bases", 200, json=body) == created
    manager("POST", "/knowledge-bases", 409, json=body | {"external_id": "different"})
    second("POST", "/knowledge-bases", 409, json=body)
    for foreign in (ordinary, other_base, str(uuid.uuid4())):
        manager("GET", f"/knowledge-bases/{foreign}", 404)
        manager("DELETE", f"/knowledge-bases/{foreign}", 404)
        manager("POST", "/search", 404, json={"query": "oficina", "knowledge_base_ids": [foreign]})
    assert second("GET", "/knowledge-bases")["total"] == 0
    second("GET", f"/knowledge-bases/{first}", 404)
    second("DELETE", f"/knowledge-bases/{first}", 404)
    manager("PATCH", f"/knowledge-bases/{first}", 403, json={"name": "Otro"})
    manager("POST", "/api-keys", 403, json={"name": "otra", "scopes": ["admin"]})
    manager("GET", "/api-keys", 403)
    manager("GET", "/connections", 403)
    manager.text(first, "La oficina abre temprano.")
    work()
    assert manager.search(first, "oficina")
    page = manager("GET", "/knowledge-bases")
    assert page["total"] == 1
    assert page["items"] == [manager("GET", f"/knowledge-bases/{first}")]
    assert page["items"][0]["documents"] == 1
    assert page["items"][0]["chunks"] > 0
    manager("DELETE", f"/knowledge-bases/{first}", 204)
    assert manager("GET", "/knowledge-bases")["total"] == 0
    assert api("GET", f"/knowledge-bases/{ordinary}")["id"] == ordinary
    assert other("GET", f"/knowledge-bases/{other_base}")["id"] == other_base
    work()


def test_manager_scope_cannot_be_combined_with_explicit_base_list(api):
    existing = api.base()
    api(
        "POST",
        "/api-keys",
        422,
        json={"name": "gestora", "scopes": ["bases:manage"], "knowledge_base_ids": [existing]},
    )
    manager = api.key_with("bases:manage")
    body = {"name": "Solo gestora", "external_id": "g"}
    created = manager("POST", "/knowledge-bases", 201, json=body)
    base = created["id"]
    assert manager("GET", f"/knowledge-bases/{base}")["id"] == base
    manager("GET", f"/knowledge-bases/{base}/documents", 403)
    manager("POST", "/search", 403, json={"query": "x", "knowledge_base_ids": [base]})
    manager("DELETE", f"/knowledge-bases/{base}", 204)


def test_concurrent_base_creation_is_idempotent(api, organization):
    manager = api.key_with("bases:manage")
    body = {"name": "Cliente A", "external_id": "a"}

    def create(_):
        response = api.client.post(
            "/api/v1/knowledge-bases", json=body, headers={"Authorization": f"Bearer {manager.key}"}
        )
        assert response.status_code in (200, 201), response.text
        return response.status_code, response.json()["id"]

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(create, range(8)))
    assert sum(status == 201 for status, _ in results) == 1
    assert len({identifier for _, identifier in results}) == 1
    assert manager("GET", "/knowledge-bases")["total"] == 1
    foreign = organization("Segunda")
    other = foreign("POST", "/knowledge-bases", 201, json=body)
    assert other["id"] != results[0][1]


def test_base_and_key_pages_do_not_load_per_base(api):
    seed = api.base("0000")
    with transaction() as session:
        seed_row = session.get_one(KnowledgeBase, uuid.UUID(seed))
        indexes = []
        for n in range(1, 1000):
            row = KnowledgeBase(
                organization_id=seed_row.organization_id,
                name=f"{n:04d}",
                language=seed_row.language,
                chunking=seed_row.chunking,
                retrieval=seed_row.retrieval,
                sensitive=seed_row.sensitive,
                external_id=f"cliente:{n}",
            )
            row.id = uuid.uuid7()
            session.add(row)
            indexes.append(
                KnowledgeIndex(
                    organization_id=row.organization_id,
                    knowledge_base_id=row.id,
                    number=1,
                    status="active",
                    language=row.language,
                    chunking=row.chunking,
                )
            )
        session.flush()
        session.add_all(indexes)
    statements = []

    def count(*args):
        statements.append(args[2])

    event.listen(engine(), "before_cursor_execute", count)
    try:
        pages = [api("GET", f"/knowledge-bases?limit=200&offset={n}") for n in range(0, 1000, 200)]
    finally:
        event.remove(engine(), "before_cursor_execute", count)
    assert all(page["total"] == 1000 and len(page["items"]) == 200 for page in pages)
    assert len({x["id"] for page in pages for x in page["items"]}) == 1000
    assert len(statements) <= 60, len(statements)
    assert api("GET", "/knowledge-bases?limit=201", 422)
    assert api("GET", "/knowledge-bases?offset=1000") == {"items": [], "total": 1000}
    for n in range(3):
        api("POST", "/api-keys", 201, json={"name": f"k{n}", "scopes": ["search"]})
    a = api("GET", "/api-keys?limit=2")
    b = api("GET", "/api-keys?limit=2&offset=2")
    assert a["total"] == b["total"] == 4
    assert len({k["id"] for k in a["items"] + b["items"]}) == 4
    api("GET", "/api-keys?limit=201", 422)
