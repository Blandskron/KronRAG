"""El patrón de OCR y la métrica no dependen del proveedor."""

import hashlib

import pytest
from pypdf import PdfReader

from deploy.compare_ocr import FONT, distance, render_corpus, table_grids


def test_ocr_distance_preserves_accents_order_and_digits():
    assert distance("Válvula 30", "Válvula\n 30") == 0
    assert distance("Válvula 30", "Valvula 31") == 2
    assert distance("ABC DEF", "DEF ABC") > 0


def test_table_shape_requires_real_cells():
    assert table_grids("<p>Artículo Cantidad Válvula 2</p>") == []
    assert table_grids("<table><tr><td colspan='2'>Artículo</td></tr></table>") == []
    html = (
        "<table><tr><th>Artículo</th><th>Cantidad</th></tr>"
        "<tr><td>Válvula</td><td>2</td></tr></table>"
    )
    assert table_grids(html) == [[["Artículo", "Cantidad"], ["Válvula", "2"]]]


@pytest.mark.skipif(not FONT.exists(), reason="El guion de OCR necesita DejaVu Sans")
def test_corpus_is_40_raster_pages_with_ground_truth(tmp_path):
    cases = render_corpus(tmp_path)
    assert len(cases) == 40
    assert [
        sum(case["kind"] == kind for case in cases) for kind in ("simple", "columns", "table")
    ] == [14, 14, 12]
    for case in cases:
        file = tmp_path / case["file"]
        assert hashlib.sha256(file.read_bytes()).hexdigest() == case["sha256"]
        assert len(PdfReader(file).pages) == 1
        assert not PdfReader(file).pages[0].extract_text()
        if case["table"]:
            assert len(case["table"]) == 6
            assert all(len(row) == 4 for row in case["table"])
