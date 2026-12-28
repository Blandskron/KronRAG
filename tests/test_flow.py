"""El recorrido completo por la API."""

import pytest

pytestmark = pytest.mark.usefixtures("consistent")

MANUAL = """# Manual de devoluciones

Bienvenida al manual de la tienda.

## Plazos

El plazo para devolver un producto es de 30 días naturales desde la entrega.

## Garantía

La garantía de los electrodomésticos dura tres años.

| Producto | Garantía |
|---|---|
| Lavadora | 36 meses |
| Tostadora | 24 meses |
"""


def test_from_nothing_to_a_cited_answer(api, provider, work):
    embeddings, chat = api.connection(provider), api.connection(provider, "chat")
    base = api.base(embedding_id=embeddings, chat_id=chat)
    accepted = api.text(base, MANUAL, external_id="manual", attributes={"área": "tienda"})
    assert accepted["duplicate"] is False
    assert api.search(base, "plazo") == []  # aún no se ha procesado
    assert work() == 1

    document = api("GET", f"/documents/{accepted['document']['id']}")
    assert document["status"] == "ready"
    assert document["title"] == "Manual de devoluciones"

    top = api.search(base, "¿Qué plazo hay para devolver?")[0]
    assert "30 días" in top["text"]
    assert top["headings"] == ["Manual de devoluciones", "Plazos"]
    assert set(top["signals"]) == {"semantic", "lexical"}
    assert top["trust"] == "untrusted"
    # La cita se puede comprobar contra el texto extraído de esa versión.
    text = api("GET", f"/documents/{top['document_id']}/text")
    assert text["version_id"] == top["version_id"]
    assert text["text"][top["char_start"] : top["char_end"]] == top["text"]

    body = {"query": "¿Qué plazo hay para devolver?", "knowledge_base_ids": [base]}
    answer = api("POST", "/answers", json=body)
    assert answer["status"] == "grounded"
    assert answer["citations"][0]["number"] == 1
    assert answer["usage"]["input_tokens"] == 50

    overview = api("GET", "/overview")
    assert overview["documents"] == {"ready": 1}
    assert overview["queries"] == 3


def test_lexical_base_needs_no_model(api, work):
    base = api.base()
    api.text(base, MANUAL)
    work()
    found = api("POST", "/search", json={"query": "garantia", "knowledge_base_ids": [base]})
    assert found["warnings"] == []
    assert "garantía" in found["results"][0]["text"].lower()
    body = {"query": "x", "knowledge_base_ids": [base], "retrieval": {"mode": "semantic"}}
    assert api("POST", "/search", 409, json=body)["code"] == "no_embeddings"
    assert api("POST", "/answers", 409, json=body)["code"] == "no_chat_model"


def test_new_version_replaces_only_when_ready(api, work):
    base = api.base()
    first = api.text(base, "El precio es de 10 euros.", external_id="tarifa")
    work()
    second = api.text(base, "El precio es de 25 euros.", external_id="tarifa")
    assert second["document"]["id"] == first["document"]["id"]
    assert "10 euros" in api.search(base, "precio")[0]["text"]
    work()
    results = api.search(base, "precio")
    assert [r["text"] for r in results] == ["El precio es de 25 euros."]
    versions = api("GET", f"/documents/{first['document']['id']}")["versions"]
    assert [(v["number"], v["status"]) for v in versions] == [(2, "ready"), (1, "superseded")]


def test_failed_version_keeps_the_previous_one(api, work):
    base = api.base()
    first = api.file(base, "a.json", b'{"clave": "valor inicial"}', external_id="x")
    work()
    api.file(base, "a.json", b"{esto no es json", external_id="x")
    work()
    document = api("GET", f"/documents/{first['document']['id']}")
    assert document["status"] == "ready"
    assert document["versions"][0]["error_code"] == "invalid_document"
    assert api.search(base, "inicial")
    job = api("GET", "/jobs?status=failed")["items"][0]
    assert job["error"] == "El JSON no es válido."
    assert job["attempts"] == 1  # repetir no lo arregla


def test_superseded_job_does_not_publish_old_content(api, work):
    base = api.base()
    api.text(base, "contenido viejo", external_id="x")
    api.text(base, "contenido nuevo", external_id="x")
    work()
    assert [r["text"] for r in api.search(base, "contenido")] == ["contenido nuevo"]


def test_duplicates(api, work):
    base = api.base()
    first = api.text(base, "Lo mismo.")
    assert api.text(base, "Lo mismo.", 200)["document"]["id"] == first["document"]["id"]
    refused = api.text(base, "Lo mismo.", 409, allowed_principals=["ana"])
    assert refused["code"] == "duplicate_with_other_access"
    # Ni al revés: sin identificador, pedir que se abra no abre el que ya estaba.
    api.text(base, "Cerrado.", allowed_principals=["ana"])
    kept = api.text(base, "Cerrado.", 200)["document"]
    assert kept["allowed_principals"] == ["ana"]
    refused = api.text(base, "Cerrado.", 409, allowed_principals=None)
    assert refused["code"] == "duplicate_with_other_access"
    # Con identificador propio, son documentos distintos y sus datos se actualizan sin procesar.
    other = api.text(base, "Lo mismo.", external_id="b")
    assert other["document"]["id"] != first["document"]["id"]
    again = api.text(base, "Lo mismo.", 200, external_id="b", attributes={"n": 2})
    assert again["document"]["attributes"] == {"n": 2}
    # La dirección de origen también se conserva, mientras no cambie la forma de cargarlo.
    uri = "https://example.org/b"
    api.text(base, "Lo mismo.", 200, external_id="b", source_uri=uri)
    assert api.text(base, "Otra cosa.", external_id="b")["document"]["source_uri"] == uri
    moved = api.file(base, "b.txt", b"Un archivo.", external_id="b")
    assert moved["document"]["source_uri"] is None
    work()


def test_delete_removes_everything(api, work):
    from kronrag.ingestion import files

    base = api.base()
    document = api.text(base, "Un secreto que olvidar.")["document"]["id"]
    work()
    before = set(files.store().listing())
    api("DELETE", f"/documents/{document}", 204)
    assert api.search(base, "secreto") == []
    api("GET", f"/documents/{document}", 404)
    work()
    assert len(set(files.store().listing())) == len(before) - 1
    api.text(base, "Otro documento.")
    work()
    api("DELETE", f"/knowledge-bases/{base}", 204)
    work()
    api("GET", f"/knowledge-bases/{base}", 404)


def test_title_change_is_indexed(api, work):
    base = api.base()
    document = api.text(base, "Texto sin más.", title="Antiguo")["document"]["id"]
    work()
    assert api.search(base, "antiguo")
    api("PATCH", f"/documents/{document}", json={"title": "Renovado"})
    work()
    assert api.search(base, "renovado")
    assert api.search(base, "antiguo") == []


def test_context_merges_neighbours_and_respects_budget(api, work):
    base = api.base(chunking={"strategy": "fixed", "size": 200, "overlap": 40})
    sentences = " ".join(f"La norma número {n} trata sobre residuos." for n in range(30))
    document = api.text(base, sentences)["document"]["id"]
    work()
    body = {"query": "norma residuos", "knowledge_base_ids": [base], "max_tokens": 5000}
    context = api("POST", "/context", json=body)
    assert context["truncated"] is False
    text = api("GET", f"/documents/{document}/text")["text"]
    for source in context["sources"]:
        assert text[source["char_start"] : source["char_end"]] == source["text"]
    assert any(len(source["chunk_ids"]) > 1 for source in context["sources"])
    small = api("POST", "/context", json={**body, "max_tokens": 100, "retrieval": {"top_k": 1}})
    assert small["estimated_tokens"] <= 100
    tiny = api("POST", "/context", json={**body, "max_tokens": 100})
    assert tiny["truncated"] is True


def test_several_bases_at_once(api, provider, work):
    one = api.base("Una", embedding_id=api.connection(provider))
    two = api.base("Otra")
    api.text(one, "El almacén abre a las ocho.")
    api.text(two, "El almacén cierra a las seis.")
    work()
    body = {"query": "almacén", "knowledge_base_ids": [one, two]}
    results = api("POST", "/search", json=body)["results"]
    assert {r["knowledge_base_id"] for r in results} == {one, two}
