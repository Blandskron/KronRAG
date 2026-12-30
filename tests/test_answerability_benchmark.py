"""Pre-registro de los cortes y validación estricta de la señal experimental."""

import json

from deploy.calibrate_answerability import SETS, corpus, messages, parse


def test_independent_splits_and_labels():
    all_queries = set()
    for name in SETS:
        previous_ids = set()
        for part in ("ajuste", "prueba"):
            docs, cases = corpus(name, part)
            documents = {doc["external_id"]: doc["text"] for doc in docs}
            assert len(documents) == 5
            assert not (documents.keys() & previous_ids)
            previous_ids.update(documents)
            assert len(cases) == 40
            assert sum(case["answerable"] for case in cases) == 20
            for case in cases:
                assert case["query"] not in all_queries
                all_queries.add(case["query"])
                if case["answerable"]:
                    label = case["passages"][0]
                    assert case["relevant"] == [label["external_id"]]
                    text = documents[label["external_id"]]
                    assert text[label["char_start"] : label["char_end"]] == label["text"]
                else:
                    assert not case["relevant"]
                    assert not case["passages"]


def test_verdict_needs_literal_citation_and_exact_shape():
    hits = [{"text": "Temperatura 19 grados.", "external_id": "secret"}]
    assert parse('{"answerable":true,"source":1,"quote":"19 grados"}', hits)["score"] == 1
    assert parse('{"answerable":false,"source":null,"quote":""}', hits)["score"] == 0
    for bad in (
        "no",
        "{}",
        '{"answerable":true,"source":2,"quote":"19 grados"}',
        '{"answerable":true,"source":1,"quote":"20 grados"}',
        '{"answerable":true,"source":true,"quote":"19 grados"}',
        '{"answerable":false,"source":1,"quote":"19 grados"}',
        '{"answerable":true,"source":1,"quote":""}',
        '{"answerable":false,"source":null,"quote":"","other":true}',
    ):
        assert parse(bad, hits)["score"] is None
    payload = json.loads(messages("¿Temperatura?", hits)[1]["content"])
    assert payload == {
        "pregunta": "¿Temperatura?",
        "pasajes": [{"source": 1, "text": hits[0]["text"]}],
    }
