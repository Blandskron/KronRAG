"""La consola en Chrome, contra ``kronrag serve`` en su propio proceso y con sus workers."""

import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import samples
from conftest import PASSWORD
from fake_identity import AUDIENCE, SECRET, TENANT, running_identity
from test_judge import _is_judge as is_judge
from test_judge import _verdict as verdict

pytestmark = pytest.mark.browser
SHOTS = os.environ.get("KRONRAG_TEST_SCREENS")


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        chrome = playwright.chromium.launch(channel="chrome")
        yield chrome
        chrome.close()


def audit(page: Any, name: str) -> None:
    """Sin fallos de axe, sin desbordar en un móvil, en claro y en oscuro."""
    from axe_playwright_python.sync_playwright import Axe

    # Un aviso que aparece o se va no debe cambiar lo que se mide.
    page.locator("main:not([aria-busy])").wait_for()
    for theme in ("light", "dark"):
        page.evaluate("theme => { document.documentElement.dataset.theme = theme }", theme)
        for width in (375, 1280):
            page.set_viewport_size({"width": width, "height": 860})
            wide = page.evaluate("document.documentElement.scrollWidth")
            assert wide <= width, f"{name} desborda a {width}: {wide}"
            if SHOTS:
                Path(SHOTS).mkdir(parents=True, exist_ok=True)
                page.screenshot(path=f"{SHOTS}/{name}-{theme}-{width}.png", full_page=True)
        violations = Axe().run(page).response["violations"]
        found = [(v["id"], [n["html"][:120] for n in v["nodes"]][:3]) for v in violations]
        assert found == [], f"{name} en {theme}"
    page.evaluate("document.documentElement.dataset.theme = 'light'")


def test_a_new_owner_reaches_a_cited_answer(server, browser, provider):
    from playwright.sync_api import expect

    url, link = server
    page = browser.new_page(base_url=url)
    page.set_default_timeout(10_000)
    problems: list[str] = []
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.on("console", lambda m: problems.append(m.text) if "Content Security" in m.text else None)

    page.goto(link)
    audit(page, "setup")
    page.get_by_label("Organización").fill("Acme")
    page.get_by_label("Tu nombre").fill("Ada")
    page.get_by_label("Correo").fill("ada@example.com")
    page.get_by_label("Contraseña").fill(PASSWORD)
    page.get_by_role("button", name="Crear y entrar").click()
    expect(page.get_by_role("heading", name="Inicio")).to_be_visible()
    audit(page, "home-empty")

    page.get_by_role("link", name="Modelos", exact=True).click()
    # Fuera de la imagen no viene: lo dice y no deja una conexión a medias.
    page.get_by_role("button", name="Usar el modelo incluido").click()
    expect(page.get_by_text("El modelo incluido no está en esta instalación.")).to_be_visible()
    expect(page.get_by_role("cell", name="Modelo incluido")).to_have_count(0)
    for name, kind in (("Vectores", "embedding"), ("Redactor", "chat"), ("Orden", "rerank")):
        page.get_by_label("Nombre", exact=True).fill(name)
        page.get_by_label("Uso").select_option(kind)
        page.get_by_label("Dirección").fill(provider.url)
        page.get_by_role("textbox", name="Modelo").fill("falso")
        page.get_by_label("El contenido").select_option("local")
        page.get_by_role("button", name="Conectar y probar").click()
        expect(page.get_by_role("cell", name=name, exact=True)).to_be_visible()
    audit(page, "models")

    page.get_by_role("link", name="Bases", exact=True).click()
    page.get_by_role("link", name="Crear base").click()
    page.get_by_label("Nombre", exact=True).fill("Atención al cliente")
    page.get_by_label("Modelo de embeddings").select_option(index=1)
    page.get_by_label("Modelo de respuestas").select_option(index=1)
    page.get_by_label("Modelo para reordenar").select_option(index=1)
    audit(page, "base-new")
    page.get_by_role("button", name="Crear base").click()

    manual = "# Devoluciones\n\n## Plazo\n\nEl plazo de devolución es de 30 días.\n".encode()
    page.get_by_label("Archivos").set_input_files(
        [
            {"name": "manual.md", "mimeType": "text/markdown", "buffer": manual},
            {"name": "contrato.docx", "mimeType": "", "buffer": samples.docx()},
        ]
    )
    page.get_by_role("button", name="Cargar", exact=True).click()
    # Se refresca sola hasta que terminan.
    expect(page.get_by_text("Listo", exact=True)).to_have_count(2, timeout=30_000)
    audit(page, "documents")

    page.get_by_role("link", name="Devoluciones").click()
    expect(page.get_by_text("El plazo de devolución es de 30 días.")).to_be_visible()
    audit(page, "document")
    page.go_back()

    page.get_by_role("link", name="Probar", exact=True).click()
    page.get_by_label("Consulta").fill("¿Cuál es el plazo de devolución?")
    page.get_by_role("button", name="Consultar").click()
    expect(page.get_by_text("El plazo de devolución es de 30 días.").first).to_be_visible()
    page.get_by_label("Qué obtener").select_option("answer")
    page.get_by_role("button", name="Consultar").click()
    expect(page.get_by_text("Con citas", exact=True)).to_be_visible()
    audit(page, "answer")

    page.get_by_role("link", name="Evaluar", exact=True).click()
    page.get_by_label("Nombre", exact=True).fill("Preguntas")
    questions = (
        '{"query": "devolución", "relevant": ["x"]}\n{"query": "contrato", "relevant": ["y"]}'
    )
    file = {"name": "p.jsonl", "mimeType": "", "buffer": questions.encode()}
    page.get_by_label("Archivo", exact=True).set_input_files([{**file, "buffer": b"{}\nno"}])
    page.get_by_role("button", name="Importar").click()
    expect(page.get_by_text("Línea 2: no es JSON válido.")).to_be_visible()
    page.get_by_label("Archivo", exact=True).set_input_files([file])
    page.get_by_role("button", name="Importar").click()
    page.get_by_role("checkbox", name="Léxica").check()
    page.get_by_role("button", name="Medir").click()
    expect(page.get_by_text("Hecho", exact=True)).to_have_count(2, timeout=30_000)
    audit(page, "evaluate")
    page.get_by_role("link", name="Híbrida, índice 1").click()
    expect(page.get_by_text("No están en la base y bajan la nota: x, y")).to_be_visible()
    audit(page, "run")
    page.get_by_role("button", name="Comparar").click()
    expect(page.get_by_text("Con 2 preguntas la diferencia puede ser casualidad")).to_be_visible()
    audit(page, "comparison")

    page.go_back()
    page.go_back()
    cite = provider.reply

    def answer_and_judge(messages):
        if is_judge(messages):
            return json.dumps(verdict(messages))
        return f"{cite(messages)}\nAdemás, el envío es gratis."

    provider.reply = answer_and_judge
    page.get_by_label("Respuestas", exact=True).select_option(index=1)
    page.get_by_label("Etiqueta").fill("Con juez")
    page.get_by_role("button", name="Medir").click()
    page.get_by_role("link", name="Con juez").click()
    expect(page.get_by_text("tiende a aprobarse")).to_be_visible(timeout=30_000)
    expect(page.get_by_text("Respondió falso y juzgó falso.")).to_be_visible()
    expect(page.get_by_text("sin respaldo").first).to_be_visible()
    audit(page, "run-answers")
    provider.reply = cite
    page.go_back()
    page.get_by_role("link", name="Léxica, índice 1").click()
    page.get_by_role("button", name="Publicar", exact=True).click()
    versions = page.get_by_role("region", name="Versiones de la búsqueda")
    expect(versions.get_by_role("row").nth(1)).to_contain_text("Léxica, 8 resultados")
    expect(versions.get_by_role("row").nth(1)).to_contain_text("En uso")
    audit(page, "search-versions")
    page.get_by_role("button", name="Volver a la 1").click()
    expect(versions.get_by_role("row").nth(2)).to_contain_text("En uso")
    page.get_by_label("Resultados", exact=True).fill("4")
    page.get_by_label("Reordenar los primeros").fill("5")
    page.get_by_role("button", name="Publicar", exact=True).click()
    expect(versions.get_by_role("row").nth(1)).to_contain_text("Híbrida, 4 resultados")
    expect(versions.get_by_role("row").nth(1)).to_contain_text("reordena 5")
    page.get_by_role("link", name="Probar", exact=True).click()
    page.get_by_label("Consulta").fill("¿Cuál es el plazo de devolución?")
    page.get_by_role("button", name="Consultar").click()
    expect(page.get_by_text("reordenado").first).to_be_visible()

    page.get_by_role("link", name="Claves de API").click()
    expect(page.get_by_role("heading", name="Claves de API", level=1)).to_be_visible()
    page.get_by_label("Nombre", exact=True).fill("Web")
    page.get_by_role("button", name="Crear clave").click()
    secret = page.locator("code", has_text="krag_").first.inner_text()
    expect(page.get_by_role("button", name="Revocar")).to_be_visible()
    audit(page, "keys")
    bases = httpx.get(f"{url}/api/v1/knowledge-bases", headers={"Authorization": secret})
    assert bases.status_code == 401
    bearer = {"Authorization": f"Bearer {secret}"}
    base = page.request.get("/api/v1/knowledge-bases").json()["items"][0]["id"]
    body = {"query": "plazo", "knowledge_base_ids": [base]}
    assert httpx.post(f"{url}/api/v1/search", headers=bearer, json=body).json()["results"]

    for name, title in (("Trabajos", "jobs"), ("Actividad", "audit"), ("Inicio", "home")):
        page.get_by_role("link", name=name, exact=True).click()
        expect(page.get_by_role("heading", name=name, level=1)).to_be_visible()
        audit(page, title)

    page.goto(f"/#/bases/{base}/settings")
    page.get_by_label("Tamaño").fill("600")
    page.get_by_role("button", name="Guardar", exact=True).click()
    page.get_by_role("button", name="Reindexar", exact=True).click()
    expect(page.get_by_text("Activo", exact=True)).to_be_visible(timeout=30_000)
    expect(page.get_by_text("structure, 600/150")).to_be_visible()
    audit(page, "settings")

    with running_identity() as kroniam:
        page.get_by_role("link", name="Privacidad", exact=True).click()
        page.get_by_label("Días de consultas").fill("90")
        with page.expect_response("**/api/v1/retention"):
            page.get_by_role("button", name="Guardar plazos").click()
        page.reload()
        expect(page.get_by_label("Días de consultas")).to_have_value("90")
        fields = {
            "Nombre": "KronIAM",
            "Emisor": kroniam.url,
            "Identificador del cliente": "api",
            "Secreto del cliente": SECRET,
            "Audiencia": AUDIENCE,
            "Organización": TENANT,
        }
        for label, value in fields.items():
            page.get_by_label(label, exact=True).fill(value)
        page.get_by_role("button", name="Registrar y probar").click()
        expect(page.get_by_text("KronIAM responde y acepta el cliente.")).to_be_visible()
        expect(page.get_by_role("cell", name="KronIAM", exact=True)).to_be_visible()
        audit(page, "privacy")

        page.goto(f"/#/bases/{base}/settings")
        page.get_by_label("Quién pregunta").select_option(index=1)
        page.get_by_label("Correos", exact=True).select_option("mask")
        page.get_by_label("Días que dura un documento").fill("365")
        page.get_by_role("button", name="Guardar privacidad").click()
        page.get_by_role("button", name="Procesarlos de nuevo").click()
        # Lleva a los trabajos, que se refrescan solos.
        expect(page.get_by_role("heading", name="Trabajos", level=1)).to_be_visible()
        expect(page.get_by_text(re.compile("^(En cola|En curso)$"))).to_have_count(
            0, timeout=30_000
        )
        page.goto(f"/#/bases/{base}/settings")
        expect(page.get_by_label("Días que dura un documento")).to_have_value("365")
        expect(page.get_by_role("button", name="Procesarlos de nuevo")).to_have_count(0)
        audit(page, "settings-privacy")
        assert httpx.post(f"{url}/api/v1/search", headers=bearer, json=body).status_code == 401

        page.get_by_role("link", name="Probar", exact=True).click()
        page.get_by_label("Consulta").fill("¿Cuál es el plazo de devolución?")
        page.get_by_label("Token de la persona").fill("inventado")
        page.get_by_role("button", name="Consultar").click()
        expect(page.get_by_text("El token de la persona no es válido.")).to_be_visible()
        page.get_by_label("Token de la persona").fill(kroniam.token("de-ana"))
        page.get_by_role("button", name="Consultar").click()
        expect(page.get_by_text("El plazo de devolución es de 30 días.").first).to_be_visible()
        audit(page, "try-token")
    page.goto(f"/#/bases/{base}/settings")

    page.get_by_role("button", name="Eliminar base").click()
    page.get_by_role("dialog").get_by_role("button", name="Eliminar base").click()
    expect(page.get_by_text("Todavía no hay ninguna.")).to_be_visible()

    page.get_by_role("button", name="Salir").click()
    expect(page.get_by_role("heading", name="Entrar")).to_be_visible()
    audit(page, "login")
    page.get_by_label("Correo").fill("ada@example.com")
    page.get_by_label("Contraseña").fill("otra contraseña cualquiera")
    page.get_by_role("button", name="Entrar").click()
    expect(page.get_by_role("alert")).not_to_be_empty()
    assert problems == []


def test_api_reference_renders_without_external_requests(server, browser):
    """ReDoc pide su logotipo a un CDN: la política de contenido lo impide."""
    url, _ = server
    page = browser.new_page()
    page.set_default_timeout(10_000)
    outside: list[str] = []
    page.on(
        "requestfinished",
        lambda r: None if r.url.startswith((url, "data:", "blob:")) else outside.append(r.url),
    )
    page.goto(f"{url}/api/docs")
    page.get_by_text("/api/v1/search").first.wait_for()
    page.goto(f"{url}/api/redoc")
    page.get_by_text("Conocimiento y recuperación").first.wait_for()
    assert outside == []
