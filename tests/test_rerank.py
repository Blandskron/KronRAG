"""Reordenar los primeros con un modelo (T2-05): permisos, fallos y lo que se conserva."""

import json
import uuid

import pytest
from sqlalchemy import text

from kronrag.core.db import transaction

TEXTS = {
    "a": "El plazo del plazo: plazo, plazo y plazo.",
    "b": "El plazo de devolución es de 30 días.",
    "c": "El plazo de entrega es de 48 horas.",
}


@pytest.fixture
def ready(api, provider, work):
    """Una base por palabras donde el primero es «a» y el modelo prefiere «b»."""
    provider.score = lambda _, passage: 1.0 if "devolución" in passage else 0.1
    model = _connect(api, provider)
    base = api.base(rerank_id=model, retrieval={"mode": "lexical", "rerank": 10})
    for name, body in TEXTS.items():
        api.text(base, body, external_id=name)
    work()
    return base


def _connect(api, provider, name="orden"):
    body = {"name": name, "kind": "rerank", "base_url": provider.url, "model": "falso"}
    return api("POST", "/connections", 201, json={**body, "boundary": "local"})["id"]


def _order(results):
    return [found["external_id"] for found in results]


def test_the_model_decides_and_the_past_is_kept(api, provider, ready):
    results = api.search(ready, "plazo")
    assert _order(results)[0] == "b"
    first = results[0]["signals"]
    assert first["rerank"] == {"rank": 1, "score": 1.0}
    assert first["fusion"]["rank"] > 1
    assert first["lexical"]["rank"] == first["fusion"]["rank"]
    sent = provider.requests[-1]
    assert sent["query"] == "plazo"
    # Con su título, como al indexar.
    assert sorted(sent["documents"]) == sorted(f"texto\n{body}" for body in TEXTS.values())
    # Solo para esta consulta, sin él.
    plain = api.search(ready, "plazo", retrieval={"rerank": 0})
    assert _order(plain)[0] == "a"
    assert "rerank" not in plain[0]["signals"]


def test_only_the_first_ones_are_sent(api, provider, ready):
    results = api.search(ready, "plazo", retrieval={"rerank": 1})
    assert len(provider.requests[-1]["documents"]) == 1
    # Lo que no se envió sigue detrás, en su orden.
    assert _order(results) == _order(api.search(ready, "plazo", retrieval={"rerank": 0}))
    assert [("rerank" in found["signals"]) for found in results] == [True, False, False]


def test_more_are_read_than_returned(api, provider, ready):
    results = api.search(ready, "plazo", retrieval={"top_k": 1})
    assert _order(results) == ["b"]
    assert len(provider.requests[-1]["documents"]) == 3


@pytest.mark.parametrize("status", [500, 401, 404])
def test_a_failure_answers_with_the_fusion(api, provider, ready, status):
    expected = _order(api.search(ready, "plazo", retrieval={"rerank": 0}))
    provider.failures = [status]
    body = {"query": "plazo", "knowledge_base_ids": [ready]}
    found = api("POST", "/search", json=body)
    assert _order(found["results"]) == expected
    assert found["warnings"][0].startswith("Sin reordenar: El proveedor")
    assert "cuenta-secreta" not in json.dumps(found)


@pytest.mark.parametrize(
    "spoil",
    [
        lambda rows: rows[1:],
        lambda rows: [*rows[1:], rows[1]],
        lambda rows: [*rows, {"index": 99, "relevance_score": 9.0}],
        lambda rows: [{**row, "relevance_score": float("nan")} for row in rows],
        lambda rows: [{"index": row["index"]} for row in rows],
    ],
)
def test_an_unreadable_order_is_not_used(api, provider, ready, spoil):
    provider.spoil = spoil
    found = api("POST", "/search", json={"query": "plazo", "knowledge_base_ids": [ready]})
    assert found["warnings"][0].startswith("Sin reordenar")
    assert _order(found["results"])[0] == "a"


def test_it_gives_up_on_time(api, provider, ready, monkeypatch):
    import time

    from kronrag.core.config import settings

    monkeypatch.setattr(settings(), "rerank_timeout", 1)
    provider.on_rerank = lambda: time.sleep(3)
    started = time.monotonic()
    body = {"query": "plazo", "knowledge_base_ids": [ready]}
    found = api("POST", "/search", json=body)
    assert time.monotonic() - started < 2.9
    assert found["warnings"] == ["Sin reordenar: El proveedor tardó demasiado."]
    assert len(found["results"]) == 3


def test_the_model_never_sees_what_the_person_cannot(api, provider, ready, work):
    secret = "El plazo del despido es secreto."
    api.text(ready, secret, external_id="s", allowed_principals=["rrhh"])
    work()
    assert "s" not in _order(api.search(ready, "plazo"))
    assert secret not in json.dumps(provider.requests[-1], ensure_ascii=False)
    assert "s" in _order(api.search(ready, "plazo", principals=["rrhh"]))


def test_a_permission_removed_meanwhile_counts(api, provider, ready):
    def restrict():
        with transaction() as session:
            session.execute(
                text("UPDATE document SET allowed_principals = '{rrhh}' WHERE external_id = 'b'")
            )

    provider.on_rerank = restrict
    assert "b" not in _order(api.search(ready, "plazo"))


def test_bases_with_other_models_are_not_mixed(api, provider, ready, work):
    other = api.base("Otra", rerank_id=_connect(api, provider, "dos"), retrieval={"rerank": 5})
    api.text(other, "El plazo de la otra base.")
    work()
    provider.requests.clear()
    body = {"query": "plazo", "knowledge_base_ids": [ready, other]}
    found = api("POST", "/search", json=body)
    assert found["warnings"] == ["Sin reordenar: las bases no usan el mismo modelo."]
    assert provider.requests == []
    assert len(found["results"]) == 4


def test_configuration(api, provider, ready):
    plain = api.base("Sin modelo")
    body = {"query": "plazo", "knowledge_base_ids": [plain], "retrieval": {"rerank": 5}}
    assert api("POST", "/search", 409, json=body)["code"] == "no_rerank_model"
    # Publicado pero sin modelo no hace nada, como la híbrida sin embeddings.
    patch = {"rerank_id": None}
    model = api("GET", f"/knowledge-bases/{ready}")["rerank_id"]
    assert api("DELETE", f"/connections/{model}", 409)["code"] == "in_use"
    api("PATCH", f"/knowledge-bases/{ready}", json=patch)
    assert "rerank" not in api.search(ready, "plazo")[0]["signals"]
    api("DELETE", f"/connections/{model}", 204)
    wrong = api.connection(provider, "chat")
    api("PATCH", f"/knowledge-bases/{ready}", 422, json={"rerank_id": wrong})


def test_the_connection_is_tried_with_something_obvious(api, provider):
    model = _connect(api, provider)
    assert api("POST", f"/connections/{model}/test")["ok"]
    provider.score = lambda *_: 0.5
    assert "no ordena bien" in api("POST", f"/connections/{model}/test", 502)["detail"]


def test_it_is_measured(api, ready, work):
    cases = [{"query": "plazo", "relevant": ["b"]}]
    path = f"/knowledge-bases/{ready}/evaluation-sets"
    found = api("POST", path, 201, json={"name": str(uuid.uuid4()), "cases": cases})["id"]
    runs = []
    for count in (0, 10):
        body = {"k": 5, "retrieval": {"rerank": count}}
        runs.append(api("POST", f"/evaluation-sets/{found}/runs", 202, json=body)["id"])
    work()
    before, after = (api("GET", f"/evaluation-runs/{run}") for run in runs)
    assert before["metrics"]["mrr"] < after["metrics"]["mrr"] == 1
    assert after["index"]["reranker"] == "falso"
    assert after["usage"]["rerank_tokens"] > 0
