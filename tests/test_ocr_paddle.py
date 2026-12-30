import json
import re
import subprocess
import sys

import pytest
from pypdf import PdfReader

from deploy.compare_paddle_ocr import PADDLE, Worker, decode
from deploy.ocr_fifth_corpus import FONTS, render_fifth


def test_decode_preserves_reading_order_and_empty_cells():
    html = "<table><tr><th>A</th><th>B</th></tr><tr><td>uno<br>dos</td><td></td></tr></table>"
    response = {
        "res": {
            "parsing_res_list": [
                {"block_label": "doc_title", "block_content": "Inicio"},
                {"block_label": "table", "block_content": html},
                {"block_label": "text", "block_content": "Final"},
            ],
            "table_res_list": [{"pred_html": html}],
        }
    }
    text, grids, status = decode(response)
    assert grids == [[["A", "B"], ["uno dos", ""]]]
    assert text.split() == ["Inicio", "A", "B", "uno", "dos", "Final"]
    assert status == "success"


@pytest.mark.parametrize(
    "html",
    [
        "<table><tr><td colspan='2'>A</td></tr></table>",
        "<table><tr><td>A</td></tr><tr><td>B</td><td>C</td></tr></table>",
        "<p>sin tabla</p>",
    ],
)
def test_invalid_table_is_not_invented(html):
    with pytest.raises(ValueError, match=r"HTML tabular|Tabla sin|Filas irregulares"):
        decode(
            {
                "parsing_res_list": [{"block_label": "table", "block_content": html}],
                "table_res_list": [{}],
            }
        )


def test_unmatched_table_is_not_discarded():
    with pytest.raises(ValueError, match="no coinciden"):
        decode({"parsing_res_list": [], "table_res_list": [{}]})


@pytest.mark.skipif(not all(f.exists() for f in FONTS), reason="Necesita DejaVu")
def test_fifth_raster_counts_and_tables(tmp_path):
    cases = render_fifth(tmp_path)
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
    assert any("" in row for c in cases if c["table"] for row in c["table"])
    assert any(
        "portátil" in cell for c in cases if c["table"] for row in c["table"] for cell in row
    )
    assert all(not PdfReader(tmp_path / c["file"]).pages[0].extract_text() for c in cases)
    assert len({c["sha256"] for c in cases}) == 40


def test_worker_protocol_ignores_non_protocol_lines_and_buffers():
    with subprocess.Popen(
        [
            sys.executable,
            "-c",
            "print('native log');print('KRON_PADDLE_JSON {\"ready\": true}');"
            "print('KRON_PADDLE_JSON {\"result\": {}}')",
        ],
        stdout=subprocess.PIPE,
    ) as child:
        worker = Worker(child)
        assert worker.receive(10) == {"ready": True}
        assert worker.receive(10) == {"result": {}}


def test_model_manifest_and_wheel_pins():
    manifest = json.loads((PADDLE / "models.json").read_text())
    assert len(manifest) == 10
    assert manifest["text_recognition"]["name"] == "latin_PP-OCRv5_mobile_rec"
    for model in manifest.values():
        assert model["license"] == "apache-2.0"
        assert re.fullmatch(r"[a-f0-9]{40}", model["revision"])
        assert set(model["files"]) == {
            "README.md",
            "config.json",
            "inference.json",
            "inference.yml",
            "inference.pdiparams",
        }
        for file in model["files"].values():
            assert file["bytes"] > 0
            assert re.fullmatch(r"[a-f0-9]{64}", file["sha256"])
    lock = (PADDLE / "requirements.txt").read_text()
    for line in lock.splitlines():
        if line and not line.startswith("#"):
            assert re.search(r" --hash=sha256:[a-f0-9]{64}$", line)
    assert "huggingface-hub @" in lock
