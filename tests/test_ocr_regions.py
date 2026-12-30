from deploy.ocr_regions import Box, aligned_grid, words


def test_alignment_allows_different_cell_widths_and_row_spacing():
    boxes = [Box(20, 10, 180, 30)]
    for y, widths in [(80, (40, 25, 55)), (130, (60, 45, 30)), (200, (45, 27, 62))]:
        boxes.extend(Box(x, y, x + w, y + 20) for x, w in zip((40, 200, 360), widths, strict=True))
    boxes.append(Box(20, 280, 220, 300))
    grid = aligned_grid(boxes, 500, 400)
    assert grid is not None
    assert len(grid.xs) == len(grid.ys) == 4
    for row, y in enumerate((90, 140, 210)):
        for col, x in enumerate((80, 220, 380)):
            assert grid.cell(x, y) == (row, col)


def test_prose_and_two_columns_are_not_tables():
    boxes = [Box(x, y, x + 40, y + 20) for y in (30, 80, 130) for x in (20, 70, 220, 270)]
    assert aligned_grid(boxes, 500, 400) is None


def test_words_skip_non_word_levels():
    tsv = (
        "level\tleft\ttop\twidth\theight\ttext\n1\t0\t0\t300\t300\tignored\n5\t10\t20\t30\t40\tA\n"
    )
    assert words(tsv) == [Box(10, 20, 40, 60)]


def test_third_corpus_is_raster_and_varied(tmp_path):
    import pytest
    from pypdf import PdfReader

    from deploy.ocr_third_corpus import FONTS, render_third

    if not all(font.exists() for font in FONTS):
        pytest.skip("Necesita las fuentes DejaVu")
    cases = render_third(tmp_path)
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
