import json

import pytest

from deploy.calibrate_verification import SETS, corpus, nli_result, parse_claim


def test_claim_preserves_literal_answer_and_never_adds_numbers():
    q = "¿Cuánto mide el equipo X1?"
    assert parse_claim('{"claim":"El equipo X1 mide 27 cm."}', q, "27 cm") is not None
    assert parse_claim('{"claim":"El equipo X2 mide 27 cm."}', q, "27 cm") is None
    assert parse_claim('{"claim":"El equipo X1 mide 28 cm."}', q, "27 cm") is None
    assert parse_claim('{"claim":"¿El equipo X1 mide 27 cm?"}', q, "27 cm") is None
    assert parse_claim('{"claim":"27 cm","extra":true}', q, "27 cm") is None
    assert parse_claim("texto inválido", q, "27 cm") is None


def test_nli_validation():
    p = {"entailment": 0.8, "neutral": 0.1, "contradiction": 0.1}
    assert nli_result(json.dumps({"score": 0.8, "probabilities": p}))["score"] == 0.8
    assert nli_result(json.dumps({"score": 0.9, "probabilities": p}))["score"] is None
    assert nli_result('{"score":null}')["score"] is None
    assert nli_result('{"score":1,"probabilities":{"entailment":1}}')["score"] is None


@pytest.mark.parametrize("name", SETS)
def test_reserved_sets_disjoint_and_balanced(name):
    adjust, aq = corpus(name, "ajuste")
    test, tq = corpus(name, "prueba")
    assert len(adjust) == len(test) == 5
    assert not {d["external_id"] for d in adjust} & {d["external_id"] for d in test}
    assert not {d["text"] for d in adjust} & {d["text"] for d in test}
    assert not {r["query"] for r in aq} & {r["query"] for r in tq}
    for docs, questions in ((adjust, aq), (test, tq)):
        assert len(questions) == 40
        assert sum(r["answerable"] for r in questions) == 20
        assert len({r["query"] for r in questions}) == 40
        for item in questions:
            if item["answerable"]:
                passage = item["passages"][0]
                document = next(d for d in docs if d["external_id"] == passage["external_id"])
                assert item["answer"] in passage["text"]
                assert (
                    document["text"][passage["char_start"] : passage["char_end"]] == passage["text"]
                )
            else:
                assert not item["passages"]


def test_combined_uses_only_question_answer_and_cited_passage():
    from deploy.calibrate_verification import Combined

    hits = [{"text": "Pasaje ajeno."}, {"text": "El equipo X1 mide 27 cm."}]

    class Reader:
        def read(self, query, received):
            assert received == hits
            return {"score": 0.8, "quote": "27 cm", "source": 2, "reason": "extractive"}

    class Rewrite:
        usage = None

        def stream(self, messages, max_tokens):
            assert json.loads(messages[1]["content"]) == {
                "question": "¿Cuánto mide X1?",
                "answer": "27 cm",
            }
            return iter(['{"claim":"El equipo X1 mide 27 cm."}'])

    class NLI:
        def classify(self, premise, hypothesis):
            assert premise == hits[1]["text"]
            assert hypothesis == "El equipo X1 mide 27 cm."
            return {"score": 0.5, "reason": "entailment"}

    result = Combined(Reader(), Rewrite(), NLI()).read("¿Cuánto mide X1?", hits)
    assert result["score"] == 0.4
    assert result["qa"]["score"] == 0.8
    assert result["source"] == 2


def test_invalid_rewrite_stays_unknown():
    from deploy.calibrate_verification import Combined

    class Reader:
        def read(self, *_):
            return {"score": 0.9, "quote": "27 cm", "source": 1}

    class Rewrite:
        usage = None

        def stream(self, *_args, **_kwargs):
            return iter(['{"claim":"Mide 28 cm."}'])

    result = Combined(Reader(), Rewrite(), None).read("¿Cuánto mide?", [{"text": "Mide 27 cm."}])
    assert result["score"] is None
    assert result["reason"] == "invalid_claim"
