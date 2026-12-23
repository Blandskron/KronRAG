"""Métricas de respuesta. El juez es simulado: compara textos, no entiende nada."""

import json
import re

import pytest
from test_evaluation import _set, _start

from kronrag.evaluation import judge as judging
from kronrag.evaluation.judge import Sentence, Verdict

CASES = [
    {"query": "horario", "relevant": ["horario"], "facts": ["de nueve a seis"]},
    {"query": "parking", "relevant": ["parking"], "facts": ["dos euros", "abre de noche"]},
    {"query": "piscina", "relevant": [], "answerable": False},
]


def _verdict(messages):
    data = json.loads(messages[-1]["content"].partition("\n")[2].rpartition("\n")[0])
    return {
        "frases": [
            {
                "n": s["n"],
                "afirma": True,
                "pasajes": [p["n"] for p in data["pasajes"] if s["texto"] in p["texto"]],
            }
            for s in data["frases"]
        ],
        "relevancia": 2,
        "hechos": [
            f["n"] for f in data["hechos"] if any(f["texto"] in s["texto"] for s in data["frases"])
        ],
    }


def _is_judge(messages):
    return "Compruebas si unas frases" in messages[0]["content"]


@pytest.fixture
def base(api, provider, work):
    base = api.base(chat_id=api.connection(provider, "chat", name="Redactor"))
    api.text(
        base, "El horario de atención es de nueve a seis todos los días.", external_id="horario"
    )
    api.text(
        base, "El parking del centro cuesta dos euros cada hora completa.", external_id="parking"
    )
    work()
    return base


@pytest.fixture
def judge(api, provider):
    """Una conexión aparte, con otro modelo, en el mismo servidor simulado."""
    identifier = api.connection(provider, "chat", name="Juez", model="juez-falso")
    cite, provider.judge = provider.reply, lambda m: json.dumps(_verdict(m))
    provider.reply = lambda m: provider.judge(m) if _is_judge(m) else cite(m)
    return identifier


def test_answers_are_measured(api, base, judge, work, provider):
    run = _start(api, _set(api, base, CASES), judge_id=judge)
    work()
    detail = api("GET", f"/evaluation-runs/{run['id']}")
    assert detail["status"] == "succeeded", detail["error"]
    found = detail["metrics"]
    assert (found["fidelity"], found["citations"], found["relevance"]) == (1, 1, 1)
    # Uno de uno y uno de dos. La pregunta sin respuesta no cuenta.
    assert found["coverage"] == 0.75
    assert found["abstention"] == 1
    assert found["recall"] == 1
    first, _, last = detail["results"]
    assert first["sentences"][0]["supported"] == first["sentences"][0]["cited"] == [1]
    assert (last["status"], last["recall"], last["fidelity"]) == ("no_evidence", None, None)
    used = detail["answers"]
    assert (used["model"], used["judge"], used["same_model"]) == ("falso", "juez-falso", False)
    assert used["controls"] == {"questions": 2, "accepts_true": 1, "rejects_false": 1}
    assert detail["usage"]["judge_input_tokens"] > 0
    assert detail["usage"]["output_tokens"] > 0
    # El juez no ve las citas: diría que respaldan lo que ya dicen respaldar.
    asked = [r["messages"] for r in provider.requests if "messages" in r]
    assert any(_is_judge(messages) for messages in asked)
    assert not any(re.search(r"\[\d+\]", m[-1]["content"]) for m in asked if _is_judge(m))
    # Medir no es usar.
    assert api("GET", "/overview")["queries"] == 0


def test_a_complacent_judge_is_exposed(api, base, judge, work, provider):
    """Uno que lo aprueba todo da un diez a cualquiera. Los controles lo delatan."""

    def approve(messages):
        verdict = _verdict(messages)
        for sentence in verdict["frases"]:
            sentence["pasajes"] = [1]
        return json.dumps(verdict)

    provider.judge = approve
    run = _start(api, _set(api, base, CASES), judge_id=judge)
    work()
    controls = api("GET", f"/evaluation-runs/{run['id']}")["answers"]["controls"]
    assert controls == {"questions": 2, "accepts_true": 1, "rejects_false": 0}


def test_an_unreadable_judge_gives_no_score(api, base, judge, work, provider):
    provider.judge = lambda _: "Me parece muy bien."
    run = _start(api, _set(api, base, CASES[:2]), judge_id=judge)
    work()
    detail = api("GET", f"/evaluation-runs/{run['id']}")
    assert (detail["status"], detail["metrics"]) == ("failed", {})
    assert "juez" in detail["error"]


def test_a_failure_does_not_pay_twice(api, base, judge, work, provider, monkeypatch):
    monkeypatch.setattr("kronrag.evaluation.runs._ANSWER_STEP", 1)
    verdict, calls = provider.judge, []

    def flaky(messages):
        calls.append(1)
        if len(calls) == 2:
            provider.failures = [503]
        return verdict(messages)

    provider.judge = flaky
    run = _start(api, _set(api, base, CASES[:2]), judge_id=judge)
    work()
    detail = api("GET", f"/evaluation-runs/{run['id']}")
    assert (detail["status"], detail["done"]) == ("succeeded", 2), detail["error"]
    asked = [r["messages"][-1]["content"] for r in provider.requests if "messages" in r]
    assert sum("Pregunta:" in text for text in asked) == 2


def test_a_model_changed_midway_is_not_mixed(api, base, judge, work, provider):
    run = _start(api, _set(api, base, CASES[:2]), judge_id=judge)
    other = api.connection(provider, "chat", name="Otro", model="otro")
    api("PATCH", f"/knowledge-bases/{base}", json={"chat_id": other, "instructions": "Grita."})
    work()
    detail = api("GET", f"/evaluation-runs/{run['id']}")
    assert (detail["status"], detail["metrics"]) == ("failed", {})
    assert "cambió" in detail["error"]


def test_what_is_needed_to_judge(api, provider, work):
    base = api.base()
    found = _set(api, base, CASES)
    path = f"/evaluation-sets/{found['id']}/runs"
    chat = api.connection(provider, "chat", name="Redactor")
    assert api("POST", path, 409, json={"judge_id": chat})["code"] == "no_chat_model"
    api("PATCH", f"/knowledge-bases/{base}", json={"chat_id": chat})
    vectors = api.connection(provider, name="Vectores")
    api("POST", path, 422, json={"judge_id": vectors})
    assert _start(api, found, judge_id=chat)["answers"]["same_model"] is True
    wrong = [{"query": "x", "relevant": []}, {**CASES[2], "facts": ["algo"]}]
    for case in wrong:
        body = {"name": "malo", "cases": [case]}
        api("POST", f"/knowledge-bases/{base}/evaluation-sets", 422, json=body)


def test_different_judges_are_not_compared(api, base, judge, work, provider):
    found = _set(api, base, CASES)
    other = api.connection(provider, "chat", name="Otro juez", model="otro")
    runs = [_start(api, found, judge_id=one)["id"] for one in (judge, judge, other)]
    plain = _start(api, found)["id"]
    work()

    def compare(candidate):
        return api("GET", f"/evaluation-runs/{candidate}/comparison?baseline={runs[0]}")

    same = compare(runs[1])
    assert same["metrics"]["fidelity"]["questions"] == 2
    assert same["warnings"] == []
    mixed = compare(runs[2])
    assert "fidelity" not in mixed["metrics"]
    assert mixed["metrics"]["abstention"]["change"] == 0
    assert "modelos distintos" in mixed["warnings"][0]
    assert set(compare(plain)["metrics"]) == {"recall", "precision", "mrr", "ndcg"}


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("Abre a las 9 [1]. Cierra a las 18 [2].", ["Abre a las 9 [1].", "Cierra a las 18 [2]."]),
        ("Abre a las 9. [1]\nCierra a las 18. [2]", ["Abre a las 9. [1]", "Cierra a las 18. [2]"]),
        ("- Cuesta 3.5 euros [1]\n- Es gratis [2]", ["Cuesta 3.5 euros [1]", "Es gratis [2]"]),
        ("...", []),
    ],
)
def test_sentences_keep_their_citations(answer, expected):
    assert judging.split(answer) == expected


def test_scores():
    verdict = Verdict(
        sentences=[
            Sentence("Bien citada", [1], True, [1, 2]),
            Sentence("Cierta, pero cita otro pasaje", [3], True, [1]),
            Sentence("Cierta y sin cita", [], True, [2]),
            Sentence("Inventada", [1], True, []),
            Sentence("Hola", [], False, []),
        ],
        relevance=0.5,
        facts=[1],
    )
    assert judging.scores(verdict, 2) == {
        "fidelity": 0.75,
        "citations": 0.25,
        "relevance": 0.5,
        "coverage": 0.5,
    }


@pytest.mark.parametrize(
    "text",
    [
        "nada",
        '{"frases": [], "relevancia": 2}',
        '{"frases": [{"n": 1, "afirma": true, "pasajes": [9]}], "relevancia": 2}',
        '{"frases": [{"n": 1, "afirma": true, "pasajes": [1]}], "relevancia": 7}',
        '{"frases": [{"n": 1, "afirma": true, "pasajes": [1]}], "relevancia": 2, "hechos": [4]}',
    ],
)
def test_a_wrong_verdict_is_refused(text):
    assert judging._parse(text, 1, 2, 1) is None


def test_reasoning_and_fences_around_the_verdict():
    good = '{"frases": [{"n": 1, "afirma": true, "pasajes": [1]}], "relevancia": 1}'
    assert judging._parse(f"<think>{{dudo}}</think>```json\n{good}\n```", 1, 1, 0)
