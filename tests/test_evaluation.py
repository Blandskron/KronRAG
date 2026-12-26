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


def _start(api, found, **body):
    return api("POST", f"/evaluation-sets/{found['id']}/runs", 202, json=body)


def _set(api, base, cases, name="Preguntas"):
    body = {"name": name, "cases": cases}
    return api("POST", f"/knowledge-bases/{base}/evaluation-sets", 201, json=body)


CASES = [
    {"query": "horario", "relevant": ["horario"]},
    {"query": "parking", "relevant": ["parking"]},
    {"query": "piscina", "relevant": ["piscna"]},
]


@pytest.fixture
def base(api, provider, work):
    base = api.base(embedding_id=api.connection(provider))
    api.text(base, "El horario es de nueve a seis.", external_id="horario")
    api.text(base, "El parking cuesta dos euros.", external_id="parking")
    work()
    return base


def test_two_configurations_side_by_side(api, base, work):
    found = _set(api, base, CASES)
    lexical = _start(api, found, label="Palabras", retrieval={"mode": "lexical"})
    hybrid = _start(api, found, label="Híbrida")
    assert (lexical["status"], lexical["total"]) == ("queued", 3)
    pending = f"/evaluation-runs/{hybrid['id']}/comparison?baseline={lexical['id']}"
    assert api("GET", pending, 409)["code"] == "run_not_finished"
    assert work() == 2

    detail = api("GET", f"/evaluation-runs/{lexical['id']}")
    assert (detail["status"], detail["done"]) == ("succeeded", 3)
    assert detail["metrics"]["recall"] == pytest.approx(2 / 3, abs=1e-4)
    # Un identificador mal escrito se dice: si no, parecería un fallo de la búsqueda.
    assert detail["unknown"] == ["piscna"]
    assert detail["results"][0] == detail["results"][0] | {"query": "horario", "ndcg": 1.0}
    assert detail["index"]["model"] == "falso"
    assert detail["usage"] == {}
    assert api("GET", f"/evaluation-runs/{hybrid['id']}")["usage"]["embedding_tokens"] > 0

    compared = api("GET", pending)
    assert compared["baseline"]["label"] == "Palabras"
    assert compared["metrics"]["recall"]["baseline"] == detail["metrics"]["recall"]
    assert compared["enough"] is False
    # La híbrida es la publicada; la otra, una prueba.
    assert compared["candidate"]["retrieval_version"] == 1
    assert compared["baseline"]["retrieval_version"] is None
    # Medir no cuenta como uso de la base.
    assert api("GET", "/overview")["queries"] == 0


def test_two_indexes_side_by_side(api, base, work):
    """Reindexar no borra con qué se midió antes."""
    found = _set(api, base, CASES[:2])
    before = _start(api, found)
    work()
    chunking = {"strategy": "fixed", "size": 200, "overlap": 0}
    api("PATCH", f"/knowledge-bases/{base}", json={"chunking": chunking})
    api("POST", f"/knowledge-bases/{base}/reindex", 202)
    work()
    after = _start(api, found)
    work()
    path = f"/evaluation-runs/{after['id']}/comparison?baseline={before['id']}"
    compared = api("GET", path)
    assert compared["baseline"]["index"]["number"] == 1
    assert compared["candidate"]["index"]["chunking"]["strategy"] == "fixed"


def test_versions_do_not_change_what_was_measured(api, base, work):
    found = _set(api, base, CASES[:2])
    old = _start(api, found)
    path = f"/evaluation-sets/{found['id']}"
    renewed = api("POST", f"{path}/versions", 201, json={"cases": CASES[:1]})
    assert (renewed["version"], renewed["size"]) == (2, 1)
    new = _start(api, found)
    work()
    assert api("GET", f"/evaluation-runs/{old['id']}")["total"] == 2
    assert api("GET", f"/evaluation-runs/{new['id']}")["version"] == 2
    assert len(api("GET", f"{path}/cases?version=1")["cases"]) == 2
    assert len(api("GET", f"{path}/cases")["cases"]) == 1
    # Distintas preguntas: la diferencia no diría nada.
    api("GET", f"/evaluation-runs/{new['id']}/comparison?baseline={old['id']}", 422)
    api("DELETE", path, 204)
    assert api("GET", f"/knowledge-bases/{base}/evaluation-runs")["items"] == []


def test_invalid_sets(api, base):
    path = f"/knowledge-bases/{base}/evaluation-sets"
    for cases in ([], [{"query": "x", "relevant": []}], [CASES[0], CASES[0]]):
        api("POST", path, 422, json={"name": "malo", "cases": cases})
    wrong = [{**CASES[0], "filters": {"año": {"desde": 1}}}]
    api("POST", path, 422, json={"name": "malo", "cases": wrong})
    _set(api, base, CASES)
    api("POST", path, 409, json={"name": "Preguntas", "cases": CASES})


def test_a_failing_model_never_gives_a_score(api, base, provider, work, monkeypatch):
    """La híbrida respondería solo por palabras: eso no mide la híbrida."""
    from kronrag.core.config import settings

    run = _start(api, _set(api, base, CASES))
    provider.failures = [500] * 200
    work()
    detail = api("GET", f"/evaluation-runs/{run['id']}")
    assert detail["status"] == "failed"
    assert detail["error"]
    assert detail["metrics"] == {}
    assert settings().job_attempts > 1


def test_deleting_a_run_stops_it(api, base, work):
    run = _start(api, _set(api, base, CASES))
    api("DELETE", f"/evaluation-runs/{run['id']}", 204)
    assert work() == 1
    assert api("GET", "/jobs?status=failed")["items"] == []


def test_restricted_documents_need_the_principal_of_the_case(api, work):
    base = api.base()
    api.text(base, "Salario del equipo.", external_id="sueldos", allowed_principals=["rrhh"])
    work()
    case = {"query": "salario", "relevant": ["sueldos"]}
    run = _start(api, _set(api, base, [case, {**case, "principals": ["rrhh"]}]))
    work()
    results = api("GET", f"/evaluation-runs/{run['id']}")["results"]
    assert [result["recall"] for result in results] == [0, 1]


def test_the_command_compares_with_a_saved_report(api, base, work, tmp_path, monkeypatch):
    from kronrag import cli
    from kronrag.evaluation import runner

    monkeypatch.setenv("KRONRAG_API_KEY", api.key)
    api.client.headers["Authorization"] = f"Bearer {api.key}"
    monkeypatch.setattr(runner, "_client", lambda *_: _Same(api.client))
    dataset, saved = tmp_path / "p.jsonl", tmp_path / "referencia.json"
    dataset.write_text("\n".join(json.dumps(case) for case in CASES[:2]), "utf-8")

    def evaluate(*options):
        command = ["kronrag", "evaluate", str(dataset), "--knowledge-base", base]
        monkeypatch.setattr("sys.argv", [*command, "--mode", "lexical", *options])
        cli.main()

    evaluate("--output", str(saved), "--min-ndcg", "1")
    evaluate("--baseline", str(saved))
    # Al perder un documento, la misma orden tiene que fallar.
    found = api("GET", f"/knowledge-bases/{base}/documents")["items"]
    lost = next(item["id"] for item in found if item["external_id"] == "parking")
    api("DELETE", f"/documents/{lost}", 204)
    work()
    with pytest.raises(SystemExit, match=r"recall baja de 1\.000 a 0\.500"):
        evaluate("--baseline", str(saved))


def test_difference():
    same = metrics.difference([0.5, 1.0], [0.5, 1.0])
    assert (same.change, same.low, same.high) == (0, 0, 0)
    # Cambios 1, 0, 0, 0: media 0,25 y desviación 0,5; 1,96 · 0,5 / 2 = 0,49.
    found = metrics.difference([0, 0, 0, 0], [1, 0, 0, 0])
    assert (found.change, found.low, found.high) == (0.25, -0.24, 0.74)


def test_regressions():
    from kronrag.evaluation.runner import regressions

    def report(recall, digest="a"):
        return {"digest": digest, "k": 5, "modes": {"lexical": {"recall": recall, "ndcg": 0.8}}}

    options = {"minimum": {}, "max_drop": 0.02}
    assert regressions(report(0.89), baseline=report(0.90), **options) == []
    assert len(regressions(report(0.87), baseline=report(0.90), **options)) == 1
    with pytest.raises(SystemExit, match="otras preguntas"):
        regressions(report(0.9), baseline=report(0.9, "b"), **options)
    assert regressions(report(0.5), minimum={"recall": 0.6}, baseline=None, max_drop=0)


def test_spanish_lexical_search_does_not_get_worse(api, work, here):
    """Gate G7. Textos inventados y sin modelo: mide BM25 en español, no la semántica."""
    base = api.base()
    folder = here / "regression"
    documents = json.loads((folder / "documentos.json").read_text("utf-8"))
    for name, text in documents.items():
        api.text(base, text, external_id=name)
    work()
    lines = (folder / "preguntas.jsonl").read_text("utf-8").splitlines()
    run = _start(api, _set(api, base, [json.loads(line) for line in lines]), k=5)
    work()
    detail = api("GET", f"/evaluation-runs/{run['id']}")
    missed = [result["query"] for result in detail["results"] if result["recall"] < 1]
    assert detail["unknown"] == []
    # Algo por debajo de lo medido el 23-12-2026: recall 0,9625 y nDCG 0,9109.
    assert detail["metrics"]["recall"] >= 0.95, (detail["metrics"], missed)
    assert detail["metrics"]["ndcg"] >= 0.90, detail["metrics"]


def test_codes_are_found_first(api, work, here):
    """Contratos, RUT, SKU y facturas casi iguales, y un documento que intenta salir siempre."""
    base = api.base()
    folder = here / "regression"
    corpus = json.loads((folder / "codigos.json").read_text("utf-8"))
    everyday = json.loads((folder / "documentos.json").read_text("utf-8"))
    for name, body in {**everyday, **corpus["documents"]}.items():
        api.text(base, body, external_id=name)
    work()
    run = _start(api, _set(api, base, corpus["questions"]), k=10)
    work()
    detail = api("GET", f"/evaluation-runs/{run['id']}")
    wrong = [(r["query"], r["found"][:2]) for r in detail["results"] if r["mrr"] < 1]
    assert wrong == []
    assert (detail["metrics"]["recall"], detail["metrics"]["ndcg"]) == (1, 1)


def test_an_outdated_version_is_never_found(api, work):
    base = api.base()
    api.text(base, "La tarifa vigente es de 100 euros, código TAR-2023-001.", external_id="tarifa")
    work()
    api.text(base, "La tarifa vigente es de 120 euros, código TAR-2024-001.", external_id="tarifa")
    work()
    assert [found["text"] for found in api.search(base, "tarifa vigente")] == [
        "La tarifa vigente es de 120 euros, código TAR-2024-001."
    ]
    assert api.search(base, "2023") == []


class _Same:
    def __init__(self, client):
        self.post = client.post

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass
