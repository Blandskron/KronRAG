"""Rehace las capturas del README y de ``index.html``, contra una instancia vacía.

Uso: ``uv run --with pillow python tests/shots.py http://localhost:8060/#/setup/<código>``
"""

import io
import sys
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parent.parent / "docs" / "images"
DOCUMENTS = {
    "devoluciones.md": """# Política de devoluciones

## Plazo

Puedes devolver un producto en los 30 días naturales siguientes a la entrega.

## Reembolso

El reembolso llega en un plazo de 5 a 10 días hábiles, al mismo medio de pago.
""",
    "garantias.md": """# Garantías

## Electrodomésticos

La garantía dura tres años. Para usarla hace falta la factura.
""",
}


def main(link: str) -> None:
    origin = link.partition("/#")[0]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1280, "height": 860}, reduced_motion="reduce")
        page.goto(link)
        fields = {"Organización": "Tienda", "Tu nombre": "Ada", "Correo": "ada@example.com"}
        for label, value in (fields | {"Contraseña": "solo para la captura"}).items():
            page.get_by_label(label).fill(value)
        page.get_by_role("button", name="Crear y entrar").click()
        page.get_by_role("heading", name="Inicio").wait_for()
        page.goto(f"{origin}/#/bases/new")
        page.get_by_label("Nombre", exact=True).fill("Atención al cliente")
        page.get_by_role("button", name="Crear base").click()
        page.get_by_label("Archivos").set_input_files(
            [
                {"name": name, "mimeType": "text/markdown", "buffer": text.encode()}
                for name, text in DOCUMENTS.items()
            ]
        )
        page.get_by_role("button", name="Cargar", exact=True).click()
        page.get_by_text("Listo", exact=True).nth(1).wait_for()
        page.get_by_role("link", name="Probar", exact=True).click()
        page.get_by_label("Consulta").fill("¿En qué plazo puedo devolver un producto?")
        page.get_by_role("button", name="Consultar").click()
        page.get_by_text("Puedes devolver un producto").wait_for()
        page.locator("#live > *").wait_for(state="detached")
        page.mouse.wheel(0, 340)
        for theme, name in (("light", "probar"), ("dark", "probar-oscuro")):
            page.evaluate("theme => { document.documentElement.dataset.theme = theme }", theme)
            page.wait_for_timeout(300)
            image = Image.open(io.BytesIO(page.screenshot()))
            OUT.mkdir(parents=True, exist_ok=True)
            image.save(OUT / f"{name}.webp", quality=88, method=6)
        browser.close()


if __name__ == "__main__":
    main(sys.argv[1])
