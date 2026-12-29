"""Valida el patrón independiente y la reconstrucción sin ejecutar modelos."""

import pytest
from PIL import Image, ImageDraw
from pypdf import PdfReader

from deploy.compare_ocr import FONT
from deploy.compare_ocr_structure import SERIF, measure, render_holdout
from deploy.ocr_geometry import detect, reconstruct


def test_reconstruct_ruled_table():
    image = Image.new("RGB", (500, 500), "white")
    draw = ImageDraw.Draw(image)
    for x in (60, 200, 360):
        draw.line((x, 90, x, 350), fill="black", width=3)
    for y in (90, 210, 350):
        draw.line((60, y, 360, y), fill="black", width=3)
    tsv = "level\tleft\ttop\twidth\theight\ttext\n"
    tsv += "5\t60\t20\t40\t20\tTítulo\n"
    tsv += "5\t100\t140\t20\t20\tA\n5\t250\t140\t20\t20\tB\n"
    tsv += "5\t100\t260\t20\t20\tC\n5\t250\t260\t20\t20\tD\n"
    assert reconstruct(image, tsv) == ("Título A B C D", [[["A", "B"], ["C", "D"]]])


def test_horizontal_rules_are_not_grid():
    image = Image.new("RGB", (500, 500), "white")
    draw = ImageDraw.Draw(image)
    for y in (90, 210, 350):
        draw.line((60, y, 360, y), fill="black", width=3)
    assert detect(image) == []


@pytest.mark.skipif(not FONT.exists() or not SERIF.exists(), reason="Necesita DejaVu")
def test_holdout(tmp_path):
    cases = render_holdout(tmp_path)
    assert len(cases) == 40
    assert [sum(c["kind"] == k for c in cases) for k in ("simple", "columns", "table")] == [
        12,
        12,
        16,
    ]
    assert [sum(c["style"] == k for c in cases) for k in ("ruled", "horizontal", "borderless")] == [
        8,
        4,
        4,
    ]
    for case in cases:
        assert not PdfReader(tmp_path / case["file"]).pages[0].extract_text()


def test_metrics_count_wrong_shapes_and_false_tables(tmp_path):
    cases = [
        {"file": "a", "text": "A", "kind": "simple", "style": "none", "table": None},
        {"file": "b", "text": "B C", "kind": "table", "style": "ruled", "table": [["B", "C"]]},
    ]
    result = measure(
        cases, tmp_path, lambda path: ("A" if path.name == "a" else "B", [[["B"]]], "success")
    )
    assert result["summary"]["all"]["unexpected_tables"] == 1
    assert result["summary"]["ruled"]["cells_exact"] == 0
    assert result["summary"]["ruled"]["cells_total"] == 2
    assert result["summary"]["ruled"]["tables_shape"] == 0
