"""BM25, filtros e idioma."""

import math
import uuid

import pytest

from kronrag.core.text import codes
from kronrag.retrieval.fusion import fuse
from kronrag.stores import Hit


@pytest.mark.parametrize(
    ("written", "asked"),
    [
        ("La facturación mensual.", "facturacion"),
        ("La facturacion mensual.", "facturaciones"),
        ("La garantía cubre todo.", "garantias"),
        ("Las políticas internas.", "politica"),
        ("Devoluciones sin coste.", "devolución"),
        ("Aprobado por la comisión.", "comisiones"),
    ],
)
def test_spanish_with_and_without_accents(api, work, written, asked):
    base = api.base()
    api.text(base, written)
    work()
    assert api.search(base, asked), asked


def test_bm25_matches_the_formula(api, work):
    base = api.base(language="simple")
    texts = {"a": "gato gato perro", "b": "gato perro pez loro mirlo", "c": "pez pez"}
    for name, value in texts.items():
        # El título también se indexa: aquí es una palabra más, igual en todos.
        api.text(base, value, external_id=name, title="ficha")
    work()
    lengths = {name: len(value.split()) + 1 for name, value in texts.items()}
    mean = sum(lengths.values()) / 3
    idf = math.log(1 + (3 - 2 + 0.5) / (2 + 0.5))
    expected = {
        name: idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * lengths[name] / mean))
        for name, tf in (("a", 2), ("b", 1))
    }
    found = {r["external_id"]: r["signals"]["lexical"]["score"] for r in api.search(base, "gato")}
    assert found == pytest.approx(expected, abs=1e-5)


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        ({"año": 2024}, {"a"}),
        ({"año": {"gte": 2024}}, {"a", "b"}),
        ({"año": {"gt": 2024, "lt": 2026}}, {"b"}),
        ({"año": {"in": [2025, 1999]}}, {"b"}),
        ({"área": {"ne": "ventas"}}, {"b", "c"}),
        ({"etiquetas": "x"}, {"a", "b"}),
        ({"etiquetas": {"in": ["y"]}}, {"b"}),
        ({"activo": True}, {"c"}),
        ({"año": {"gte": "2024"}}, set()),
        ({"no existe": 1}, set()),
        ({"' OR 1=1 --": 1}, set()),
    ],
)
def test_filters(api, work, filters, expected):
    base = api.base()
    api.text(
        base,
        "nota uno",
        external_id="a",
        attributes={"año": 2024, "área": "ventas", "etiquetas": ["x"]},
    )
    api.text(
        base,
        "nota dos",
        external_id="b",
        attributes={"año": 2025, "área": "legal", "etiquetas": ["x", "y"]},
    )
    api.text(base, "nota tres", external_id="c", attributes={"activo": True})
    work()
    assert {r["external_id"] for r in api.search(base, "nota", filters=filters)} == expected


@pytest.mark.parametrize(
    "filters",
    [{"a": {"like": "x"}}, {"a": {}}, {"a": None}, {"a": {"in": []}}, {"a": {"gt": True}}],
)
def test_bad_filters_are_refused(api, filters):
    base = api.base()
    body = {"query": "x", "knowledge_base_ids": [base], "filters": filters}
    api("POST", "/search", 422, json=body)


def test_odd_queries_do_not_fail(api, work):
    base = api.base()
    api.text(base, "algo normal")
    work()
    for query in ("' OR 1=1", "a & b | !c", "\\", ":*", "de la", "🙂", "x" * 8000, "%s :id"):
        api.search(base, query)


def test_minimum_similarity(api, provider, work):
    base = api.base(embedding_id=api.connection(provider))
    api.text(base, "perros y gatos", title="t")
    work()
    options = {"mode": "semantic", "min_similarity": 0.95}
    assert api.search(base, "submarino nuclear", retrieval=options) == []
    assert api.search(base, "submarino nuclear", retrieval={"mode": "semantic"})


def test_prefixes_reach_the_model(api, provider, work):
    options = {"query_prefix": "query: ", "document_prefix": "passage: "}
    base = api.base(embedding_id=api.connection(provider, options=options))
    api.text(base, "contenido")
    work()
    assert provider.requests[-1]["input"][0].startswith("passage: ")
    api.search(base, "contenido")
    assert provider.requests[-1]["input"] == ["query: contenido"]


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("RUT 76.543.210-K", "76543210K"),
        ("contrato CT-2024-00123", "CT202400123 2024 00123"),
        ("F001/000457", "F001000457 000457 F001"),
        # Un decimal no es un código, ni una palabra compuesta.
        ("3.5 % en físico-química, y/o -5 grados", ""),
    ],
)
def test_other_ways_to_write_a_code(written, expected):
    assert codes(written) == expected


def test_fusion_adds_positions_by_weight():
    a, b, c = (uuid.UUID(int=n) for n in (1, 2, 3))
    semantic, lexical = [Hit(a, 0.9), Hit(b, 0.8)], [Hit(b, 12.0), Hit(c, 3.0)]
    fused = dict(fuse([(1, semantic), (1, lexical)], k=60))
    assert fused == pytest.approx({a: 1 / 61, b: 1 / 62 + 1 / 61, c: 1 / 62})
    # La puntuación de cada señal no se suma: no son comparables.
    assert list(fused) == [b, a, c]
    assert [chunk for chunk, _ in fuse([(0.1, semantic), (3, lexical)], k=60)] == [b, c, a]
    # Con peso cero en los dos, el empate se resuelve siempre igual.
    assert [chunk for chunk, _ in fuse([(0, semantic), (0, lexical)], k=60)] == [a, b, c]


def test_sources_carry_their_score(api, work):
    base = api.base()
    api.text(base, "El plazo es de 30 días 🙂 naturales.")
    work()
    body = {"query": "plazo", "knowledge_base_ids": [base]}
    [source] = api("POST", "/context", json=body)["sources"]
    [found] = api("POST", "/search", json=body)["results"]
    assert source["score"] == found["score"] > 0
    # Las posiciones cuentan caracteres: el emoji es uno, no dos ni cuatro.
    text = api("GET", f"/documents/{found['document_id']}/text")["text"]
    assert text[found["char_start"] : found["char_end"]] == found["text"]
    assert found["char_end"] == len(text)


def test_ties_do_not_depend_on_the_query_plan(api, work):
    """Sumar decimales en otro orden cambia el último dígito, y con él quién va primero."""
    from sqlalchemy import text

    from kronrag.core.db import transaction
    from kronrag.retrieval import lexical
    from kronrag.stores import Visibility

    base = api.base()
    words = ["agua", "barco", "cobre", "dardo", "fuego", "globo", "humo"]
    # Cada raíz, en un número distinto de textos; todos, igual de largos.
    for n in range(40):
        chosen = [word if n % (k + 2) == 0 else "nada" for k, word in enumerate(words)]
        api.text(base, " ".join([f"ficha{n}", *chosen[n % 7 :], *chosen[: n % 7]]))
    work()
    index = uuid.UUID(api("GET", f"/knowledge-bases/{base}/indexes")["items"][0]["id"])
    found = set()
    for off in ("", "hashjoin", "hashagg", "mergejoin", "nestloop", "hashjoin hashagg"):
        with transaction() as session:
            for name in off.split():
                session.execute(text(f"SET LOCAL enable_{name} = off"))
            organization = session.scalar(text("SELECT organization_id FROM knowledge_base"))
            hits = lexical.search(
                session,
                index,
                "spanish",
                " ".join(words),
                limit=40,
                visibility=Visibility(organization_id=organization),
            )
            found.add(tuple((hit.chunk_id, hit.score) for hit in hits))
    assert len(found) == 1


@pytest.mark.parametrize("mode", ["lexical", "semantic", "hybrid"])
def test_external_ids_match_uuid_filters_and_respect_scope(api, organization, provider, work, mode):
    embedding_id, chat_id = api.connection(provider), api.connection(provider, "chat")
    base = api.base(embedding_id=embedding_id, chat_id=chat_id)
    other_base = api.base("Otra", embedding_id=embedding_id, chat_id=chat_id)
    foreign = organization("Otra")
    foreign_base = foreign.base()
    chosen = "docs/Guía 'Ñ'.md"
    document = api.text(base, "Oficina abre a las ocho.", external_id=chosen)["document"]["id"]
    api.text(base, "Oficina abre a las nueve.", external_id="not-chosen")
    api.text(base, "Oficina: datos privados.", external_id="private", allowed_principals=["ana"])
    api.text(base, "Oficina sin identificador.")
    api.text(other_base, "Oficina de otra base.", external_id="other-base")
    foreign.text(foreign_base, "Oficina de otra organización.", external_id="other-org")
    work()

    key = api.key_with("search", "answers", knowledge_base_ids=[base])
    body = {"query": "oficina", "knowledge_base_ids": [base], "retrieval": {"mode": mode}}

    def sources(path, **extra):
        data = key("POST", path, json=body | extra)
        if path == "/answers" and not data["sources"]:
            assert data["status"] == "no_evidence"
            assert data["citations"] == []
            assert data["answer"] == ""
        return data["results" if path == "/search" else "sources"]

    for path in ("/search", "/context", "/answers"):
        selected = sources(path, external_ids=[chosen, chosen])
        expected = sources(path, document_ids=[document])
        assert selected == expected
        assert {item["document_id"] for item in selected} == {document}
        assert sources(path, external_ids=[]) == sources(path)
        assert sources(path, external_ids=[chosen], document_ids=[document]) == expected
        assert sources(path, external_ids=[chosen], filters={"sin-atributo": "x"}) == []
        assert sources(path, external_ids=["not-chosen"], document_ids=[document]) == []
        assert sources(path, external_ids=["private"]) == []
        assert sources(path, external_ids=["other-org"]) == []
        assert sources(path, external_ids=["other-base"]) == []
        assert sources(path, external_ids=["missing"]) == []
        assert {
            item["external_id"]
            for item in sources(path, external_ids=["private"], principals=["ana"])
        } == {"private"}
        assert not sources(path, external_ids=[chosen.lower()])


@pytest.mark.parametrize("path", ["/search", "/context", "/answers"])
@pytest.mark.parametrize("ids", [[""], ["a" * 501], ["a\x00b"], ["a"] * 1001])
def test_external_ids_validation(api, path, ids):
    base = api.base()
    api(
        "POST",
        path,
        422,
        json={"query": "oficina", "knowledge_base_ids": [base], "external_ids": ids},
    )


def test_external_ids_in_streaming_answer(api, provider, work):
    base = api.base(chat_id=api.connection(provider, "chat"))
    api.text(base, "Oficina: secreto.", external_id="private", allowed_principals=["ana"])
    api.text(base, "Oficina: abre a las nueve.", external_id="public")
    work()
    body = {"query": "oficina", "knowledge_base_ids": [base], "stream": True}
    response = api("POST", "/answers", json=body | {"external_ids": ["private", "public"]})
    assert "abre a las nueve" in response.text
    assert "secreto" not in response.text
    assert "event: done" in response.text


def test_external_ids_are_sql_parameters_and_compose_with_other_filters():
    from kronrag.stores import Visibility
    from kronrag.stores.visibility import condition

    organization_id, document_id = uuid.uuid4(), uuid.uuid4()
    identifier = "guía' OR 1=1 --"
    statement, args = condition(
        Visibility(
            organization_id,
            principals=("ana",),
            document_ids=(document_id,),
            external_ids=(identifier,),
        )
    )
    assert "d.organization_id = :organization_id" in statement
    assert "d.allowed_principals" in statement
    assert "d.id = ANY(CAST(:document_ids AS uuid[]))" in statement
    assert "d.external_id = ANY(CAST(:external_ids AS text[]))" in statement
    assert identifier not in statement
    assert args["external_ids"] == [identifier]
    assert args["document_ids"] == [document_id]
    assert args["organization_id"] == organization_id
    assert "external_ids" not in condition(Visibility(organization_id))[1]
