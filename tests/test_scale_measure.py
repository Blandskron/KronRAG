"""Pruebas pequeñas del formato binario, de las métricas y de la ruta medida."""

import json
import struct
import uuid

import numpy as np

from deploy.measure_scale import Pattern, run, summary, vector_row


def test_binary_vector_row():
    chunk, index = uuid.uuid4(), uuid.uuid4()
    row = vector_row(chunk, index, np.array([1.0, -2.0], dtype=np.float32))
    assert row[:6] == struct.pack("!hi", 3, 16)
    assert row[6:22] == chunk.bytes
    assert row[22:26] == struct.pack("!i", 16)
    assert row[26:42] == index.bytes
    assert struct.unpack("!ihhff", row[42:]) == (12, 2, 0, 1.0, -2.0)


def test_percentiles_include_errors():
    entries = [
        {"status": 200, "ms": 10, "ids": ["a"], "error": None},
        {"status": 503, "ms": 40, "ids": [], "error": "timeout"},
    ]
    result = summary(entries, 1)
    assert result["p50_ms"] == 25
    assert result["p95_ms"] == 40
    assert result["ok"] == 1
    assert result["errors"] == ["timeout"]


def test_pattern_dimensions_and_determinism():
    first, second = Pattern(), Pattern()
    assert first.templates == second.templates
    assert first.query_vectors == second.query_vectors
    assert len(first.embed(["ping"])[0]) == 384


def test_real_small_scale(database, tmp_path):
    report = run(40, 2, tmp_path / "report.json", workers=(1, 2), query_count=4)
    assert json.loads((tmp_path / "report.json").read_text()) == report
    assert isinstance(report["hnsw_scans"], int)
    assert report["chunk_count_verified"] == 60
    assert report["bases"] == 2
    assert report["recall_at_10"] >= 0.9
    assert len(report["loads"]) == 12
    assert all(row["ok"] == row["requests"] for row in report["loads"])
