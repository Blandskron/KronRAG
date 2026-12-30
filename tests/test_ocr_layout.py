import pytest
from PIL import Image
from pypdf import PdfReader

from deploy.ocr_fourth_corpus import FONTS, render_fourth
from deploy.ocr_layout import extract, pixels


def box(left, t, r, b, origin="TOPLEFT"):
    return {"l": left, "t": t, "r": r, "b": b, "coord_origin": origin}


def test_coordinate_origins_and_invalid_origin():
    assert pixels(box(10, 20, 60, 70), (100, 100), (200, 300)) == (20, 60, 120, 210)
    assert pixels(box(10, 80, 60, 30, "BOTTOMLEFT"), (100, 100), (200, 300)) == (20, 60, 120, 210)
    with pytest.raises(ValueError, match="Origen"):
        pixels(box(10, 20, 60, 70, "unknown"), (100, 100), (200, 300))


def doc():
    def prov(rectangle):
        return [{"page_no": 1, "bbox": rectangle}]

    cells = []
    for r in range(2):
        for c in range(2):
            cells.append(
                {
                    "start_row_offset_idx": r,
                    "end_row_offset_idx": r + 1,
                    "start_col_offset_idx": c,
                    "end_col_offset_idx": c + 1,
                    "bbox": box(c * 50, 20 + r * 20, c * 50 + 50, 40 + r * 20),
                    "text": "no usar",
                }
            )
    return {
        "pages": {"1": {"size": {"width": 100, "height": 100}}},
        "body": {
            "children": [{"$ref": "#/texts/0"}, {"$ref": "#/tables/0"}, {"$ref": "#/texts/1"}]
        },
        "texts": [
            {"self_ref": "#/texts/0", "prov": prov(box(0, 0, 100, 15))},
            {"self_ref": "#/texts/1", "prov": prov(box(0, 70, 100, 85))},
        ],
        "tables": [
            {
                "self_ref": "#/tables/0",
                "prov": prov(box(0, 20, 100, 60)),
                "data": {"num_rows": 2, "num_cols": 2, "table_cells": list(reversed(cells))},
            }
        ],
    }


def test_tree_order_and_cells_use_pixels_not_model_text():
    answers = iter(("Inicio", "D", "C", "", "A", "Fin"))
    text, tables = extract(Image.new("L", (100, 100), 255), doc(), lambda *_: next(answers))
    assert tables == [[["A", ""], ["C", "D"]]]
    assert text == "Inicio A C D Fin"


def test_missing_cell_is_not_invented():
    document = doc()
    document["tables"][0]["data"]["table_cells"].pop()
    with pytest.raises(ValueError, match="Faltan celdas"):
        extract(Image.new("L", (100, 100), 255), document, lambda *_: "")


@pytest.mark.skipif(not all(f.exists() for f in FONTS), reason="Necesita DejaVu")
def test_fourth_is_new_raster_with_empty_and_multiline_cells(tmp_path):
    cases = render_fourth(tmp_path)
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
    assert any("" in row for case in cases if case["table"] for row in case["table"])
    assert any(
        "auxiliar" in cell
        for case in cases
        if case["table"]
        for row in case["table"]
        for cell in row
    )
    assert all(not PdfReader(tmp_path / case["file"]).pages[0].extract_text() for case in cases)
