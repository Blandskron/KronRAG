"""Métricas contra valores calculados a mano, y la orden contra el servicio."""

import json

import pytest

from kronrag.evaluation import metrics


def test_metrics():
    relevant, ranked = {"a", "b"}, ["x", "a", "y", "b"]
    assert metrics.recall_at(relevant, ranked, 2) == 0.5
    assert metrics.precision_at(relevant, ranked, 4) == 0.5
    assert metrics.reciprocal_rank(relevant, ranked, 4) == 0.5
    assert metrics.reciprocal_rank(relevant, ["x"], 4) == 0
    # (1/log2(3) + 1/log2(5)) / (1 + 1/log2(3))
    assert metrics.ndcg_at(relevant, ranked, 4) == pytest.approx(0.650921, abs=1e-6)
    assert metrics.ndcg_at(relevant, ["a", "b"], 4) == 1


def test_runner(api, provider, work, tmp_path, monkeypatch):
    from kronrag.evaluation import runner

    base = api.base(embedding_id=api.connection(provider))
    api.text(base, "El horario es de nueve a seis.", external_id="horario")
    api.text(base, "El parking cuesta dos euros.", external_id="parking")
    work()
    dataset = tmp_path / "casos.jsonl"
    cases = [
        {"query": "horario", "relevant": ["horario"]},
        {"query": "parking", "relevant": ["parking"]},
        {"query": "piscina", "relevant": ["piscina"]},
    ]
    dataset.write_text("\n".join(map(json.dumps, cases)), "utf-8")
    monkeypatch.setenv("KRONRAG_API_KEY", api.key)
    # El mismo cliente de pruebas en lugar de la red.
    api.client.headers["Authorization"] = f"Bearer {api.key}"
    monkeypatch.setattr(runner, "_client", lambda *_: _Same(api.client))
    options = {"base_url": "http://localhost", "knowledge_base": base, "k": 5}
    report = runner.run(dataset=dataset, modes=["lexical", "hybrid"], **options)
    assert report["modes"]["lexical"]["recall"] == pytest.approx(2 / 3, abs=1e-4)
    assert report["modes"]["lexical"]["missed"] == ["piscina"]
    # Si los embeddings fallan, no se da por buena una medición a medias.
    provider.failures = [500]
    with pytest.raises(SystemExit, match="no válida"):
        runner.run(dataset=dataset, modes=["hybrid"], **options)


class _Same:
    def __init__(self, client):
        self.post = client.post

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass
