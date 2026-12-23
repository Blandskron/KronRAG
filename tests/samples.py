"""Documentos de cada formato, creados aquí: no hay binarios ajenos en el repositorio."""

import io


def docx() -> bytes:
    import docx as library

    document = library.Document()
    document.core_properties.title = "Contrato marco"
    document.add_heading("Condiciones", 1)
    document.add_paragraph("El contrato dura doce meses.")
    document.add_heading("Renovación", 2)
    document.add_paragraph("Se renueva solo.", style="List Bullet")
    document.add_paragraph("Se avisa con un mes.", style="List Bullet")
    table = document.add_table(rows=2, cols=2)
    for cell, value in zip(
        [c for r in table.rows for c in r.cells], ["Plan", "Precio", "Básico", "10"], strict=True
    ):
        cell.text = value
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def xlsx() -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "Precios"
    for row in (["Producto", "Precio"], ["Mesa", 120.5], [None, None], ["Silla", 45]):
        sheet.append(row)
    hidden = book.create_sheet("Márgenes")
    hidden.append(["Margen secreto", 0.4])
    hidden.sheet_state = "hidden"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def pptx() -> bytes:
    import pptx as library

    deck = library.Presentation()
    for title, body in (
        ("Objetivos", "Crecer un diez por ciento."),
        ("Riesgos", "Falta de stock."),
    ):
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = title
        slide.placeholders[1].text = body
    deck.slides[1].notes_slide.notes_text_frame.text = "Hablar del proveedor."
    out = io.BytesIO()
    deck.save(out)
    return out.getvalue()


def pdf(pages: list[list[str]], *, outline: list[tuple[str, int]] | None = None) -> bytes:
    """PDF mínimo con texto real, una línea por elemento."""
    from pypdf import PdfReader, PdfWriter

    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    add(b"<< /Type /Catalog /Pages 2 0 R >>")
    add(b"")
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    kids = []
    for lines in pages:
        content = b"BT /F1 12 Tf 14 TL 72 760 Td "
        for line in lines:
            escaped = line.encode("cp1252").replace(b"\\", b"\\\\")
            escaped = escaped.replace(b"(", b"\\(").replace(b")", b"\\)")
            content += b"(" + escaped + b") Tj T* "
        content += b"ET"
        stream = add(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content))
        kids.append(
            add(
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R "
                b"/Resources << /Font << /F1 %d 0 R >> >> >>" % (stream, font)
            )
        )
    listed = b" ".join(b"%d 0 R" % kid for kid in kids)
    objects[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (listed, len(kids))
    out, offsets = b"%PDF-1.7\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, start)
    if not outline:
        return out
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(out)))
    for title, page in outline:
        writer.add_outline_item(title=title, page_number=page)
    result = io.BytesIO()
    writer.write(result)
    return result.getvalue()
