"""BM25, filtros e idioma."""

import math

import pytest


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
