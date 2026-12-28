"""Arquitectura, esquema, migraciones, archivos incluidos y contrato de la API."""

import ast
import hashlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "kronrag"

# Cada módulo y lo que puede importar. ``cli`` y ``worker`` componen: nadie los importa.
ALLOWED = {
    "core": set(),
    "extraction": {"core"},
    "chunking": {"extraction"},
    "providers": {"core"},
    "stores": {"core"},
    "access": {"core"},
    "catalog": {"core", "access", "providers"},
    "retrieval": {"core", "access", "catalog", "providers", "stores"},
    "generation": {"core", "access", "catalog", "providers", "retrieval"},
    "ingestion": {
        "core",
        "access",
        "catalog",
        "providers",
        "stores",
        "extraction",
        "chunking",
        "retrieval",
    },
    "evaluation": {
        "core",
        "access",
        "catalog",
        "providers",
        "ingestion",
        "retrieval",
        "generation",
    },
    "migrations": {"core"},
    "api": {
        "core",
        "access",
        "catalog",
        "ingestion",
        "retrieval",
        "generation",
        "evaluation",
        "chunking",
    },
}
WEB = {"fastapi", "starlette", "uvicorn"}


def _imports(path):
    for node in ast.walk(ast.parse(path.read_text("utf-8"))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module
            if node.module == "kronrag":
                yield from (f"kronrag.{alias.name}" for alias in node.names)


def test_dependencies_go_one_way():
    found = {path.name for path in PACKAGE.iterdir() if (path / "__init__.py").exists()}
    assert found == set(ALLOWED)
    for module, allowed in ALLOWED.items():
        for path in (PACKAGE / module).rglob("*.py"):
            for name in _imports(path):
                parts = name.split(".")
                if parts[0] == "kronrag" and len(parts) > 1 and parts[1] in ALLOWED:
                    assert parts[1] in allowed | {module}, f"{path} importa {name}"
                if parts[0] in WEB:
                    assert module == "api", f"{path} importa {name}"


def test_only_one_way_out_to_the_network():
    """Solo ``core.net`` abre conexiones. Lo que mide o carga desde fuera no es del servicio."""
    names = ("evaluation/runner.py", "load.py", "cli.py")
    outside = {PACKAGE / name for name in names}
    for path in set(PACKAGE.rglob("*.py")) - outside - {PACKAGE / "core" / "net.py"}:
        source = path.read_text("utf-8")
        for word in ("httpx.Client(", "httpx.get", "httpx.post", "urlopen", "socket."):
            assert word not in source, f"{path}: {word}"


def test_migrations_match_the_models(database):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from sqlalchemy.types import NullType

    from kronrag.core.db import engine
    from kronrag.core.models import Base

    with engine().connect() as connection:
        # PostgreSQL devuelve un tipo que SQLAlchemy no conoce de fábrica.
        connection.dialect.ischema_names["vector"] = NullType
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []


def test_every_customer_row_has_an_organization():
    from kronrag.core.models import Base

    instance = {"organization", "setting", "throttle"}
    # Cuelgan de una fila que sí la lleva.
    owned = {"user_session": "user_account", "chunk_vector": "chunk"}
    for name, table in Base.metadata.tables.items():
        if name in instance:
            continue
        if name in owned:
            targets = {key.column.table.name for key in table.foreign_keys}
            assert owned[name] in targets
        else:
            assert not table.columns["organization_id"].nullable, name


def test_openapi_has_not_changed(client):
    """Si el cambio es intencionado: ``uv run python deploy/openapi.py`` y anótalo."""
    schema = client.get("/api/v1/openapi.json").json()
    saved = json.loads((ROOT / "docs" / "openapi.json").read_text("utf-8"))
    schema["info"].pop("version")
    saved["info"].pop("version")
    assert schema == saved


def test_vendored_files_are_intact():
    static = PACKAGE / "console"
    origin = json.loads((static / "vendor" / "origin.json").read_text("utf-8"))
    vendor = static / "vendor"
    names = {p.relative_to(vendor).as_posix() for p in vendor.rglob("*") if p.is_file()}
    names.remove("origin.json")
    assert names == {name for package in origin for name in package["sha256"]}
    for package in origin:
        for name, expected in package["sha256"].items():
            data = (static / "vendor" / name).read_bytes()
            assert hashlib.sha256(data).hexdigest() == expected, name


@pytest.mark.parametrize("path", ["/", "/api/docs", "/api/redoc"])
def test_pages_load_nothing_from_outside(client, path):
    page = client.get(path)
    assert page.status_code == 200
    for word in ('src="http', 'href="http', "cdn.", "<script>"):
        assert word not in page.text
    policy = page.headers["content-security-policy"]
    assert "script-src 'self';" in policy
    assert "'unsafe-inline'" not in policy or path != "/"


def test_health(client):
    assert client.get("/health/live").json() == {"status": "ok"}
    assert client.get("/health/ready").json() == {"status": "ok"}


def test_compose_uses_this_version():
    import tomllib

    version = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    compose = (ROOT / "compose.yaml").read_text("utf-8")
    assert f"image: blandskron/kronrag:{version}\n" in compose


def test_markdown_links_exist():
    import re

    def anchors(path):
        titles = re.findall(r"^#+ (.+)$", path.read_text("utf-8"), re.MULTILINE)
        return {re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-") for title in titles}

    link = re.compile(r"""\]\(([^)\s]+)\)|(?:src|srcset|href)="([^"]+)\"""")
    pages = [*ROOT.glob("*.md"), *(ROOT / "docs").rglob("*.md"), ROOT / "index.html"]
    for path in pages:
        for found in link.findall(path.read_text("utf-8")):
            target, _, anchor = (found[0] or found[1]).partition("#")
            if "://" in target or target.startswith("mailto:"):
                continue
            linked = path.parent / target if target else path
            assert linked.exists(), f"{path.name} → {target}"
            if anchor and linked.suffix == ".md":
                assert anchor in anchors(linked), f"{path.name} → {target}#{anchor}"


def test_the_docker_hub_page_is_the_readme():
    """Fuera de GitHub no valen ni los enlaces relativos ni las imágenes según el tema."""
    import re
    import runpy

    script = runpy.run_path(str(ROOT / "deploy" / "update_dockerhub.py"))
    page = script["page"]()
    assert page.startswith("# KronRAG by BLANDSKRON")
    assert "<picture>" not in page
    assert "<img" not in page
    links = re.findall(r"\]\(([^)\s]+)\)", page)
    assert f"{script['SOURCE']}docs/integrar.md" in links
    assert all(link.startswith("https://") for link in links)
    assert len(page.encode()) <= script["PAGE_LIMIT"]
    assert len(script["SUMMARY"].encode()) <= script["SUMMARY_LIMIT"]


def test_brand_images_are_served(client):
    page = client.get("/").text
    for name in ("kronrag", "blandskron"):
        for background in ("light", "dark"):
            path = f"/console/brand/{name}-on-{background}.webp"
            assert f'src="{path}"' in page
            assert client.get(path).headers["content-type"] == "image/webp"
    assert client.get("/console/brand/kronrag-icon.png").headers["content-type"] == "image/png"
    assert "KronRAG es un producto de BLANDSKRON." in page
