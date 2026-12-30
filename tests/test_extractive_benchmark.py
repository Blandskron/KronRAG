"""Pruebas puras de la señal y conjuntos; no prueban calidad del modelo."""

import json
import math
import os
import venv
from pathlib import Path

import pytest

from deploy import calibrate_extractive
from deploy.calibrate_extractive import SETS, Worker, corpus, verified
from deploy.extractive_worker import best_span, confidence


def test_null_margin_only_context_and_literal_offsets():
    starts = [3.0, 50.0, 4.0, 7.0, 1.0]
    ends = [2.0, 50.0, 1.0, 5.0, 1.0]
    mask = [False, False, True, True, False]
    offsets = [(0, 0), (0, 3), (0, 3), (4, 9), (0, 0)]
    assert best_span(starts, ends, mask, offsets, 0) == (7.0, 4, 9)
    assert best_span([math.nan, *starts[1:]], ends, mask, offsets, 0) is None
    assert confidence(-4) < confidence(0) < confidence(4)


def test_verify_literal_only():
    value = {
        "score": 0.8,
        "margin": 1.0,
        "source": 1,
        "start": 0,
        "end": 3,
        "quote": "abc",
        "input_tokens": 3,
    }
    assert verified(json.dumps(value), ["abc def"]) == value
    for other in (
        {"source": 0},
        {"source": True},
        {"quote": "def"},
        {"start": -1},
        {"score": math.nan},
        {"margin": math.inf},
    ):
        assert verified(json.dumps(value | other), ["abc def"])["score"] is None


def test_independent_corpus_and_answer_labels():
    queries = set()
    documents_seen = set()
    for name in SETS:
        for part in ("ajuste", "prueba"):
            docs, cases = corpus(name, part)
            assert len(docs) == 5
            assert len(cases) == 40
            assert sum(case["answerable"] for case in cases) == 20
            for doc in docs:
                assert doc["text"] not in documents_seen
                documents_seen.add(doc["text"])
            for case in cases:
                assert case["query"] not in queries
                queries.add(case["query"])
                if case["answerable"]:
                    assert case["answer"].casefold() in case["passages"][0]["text"].casefold()
                else:
                    assert not case["passages"]
                    assert "answer" not in case


def test_worker_preserves_virtual_environment_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Solo comprueba el lanzamiento del proceso; no simula ninguna inferencia.
    environment = tmp_path / "reader"
    venv.EnvBuilder(with_pip=False, symlinks=(os.name != "nt")).create(environment)
    python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if os.name != "nt":
        assert python.is_symlink()
    script = tmp_path / "deploy/extractive_worker.py"
    script.parent.mkdir()
    script.write_text(
        "import json, sys\nfrom pathlib import Path\n"
        "assert Path(sys.prefix).resolve() == Path(sys.argv[1]).resolve()\n"
        "assert sys.prefix != sys.base_prefix\n"
        "print(json.dumps({'ready': True}), flush=True)\n"
        "sys.stdin.read()\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(calibrate_extractive, "ROOT", tmp_path)
    worker = Worker(python, environment)
    worker.close()
    assert worker.process.returncode == 0
