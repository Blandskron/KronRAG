"""Los ejemplos, tal como se distribuyen, contra una instancia que corre."""

import os
import shutil
import subprocess
import sys

import httpx
import pytest
from conftest import PASSWORD


def test_examples_run(server, provider, here):
    url, link = server
    with httpx.Client(base_url=f"{url}/api/v1", headers={"X-KronRAG-Console": "1"}) as console:

        def post(path: str, **body: object) -> dict[str, str]:
            response = console.post(path, json=body)
            assert response.is_success, response.text
            return dict(response.json()) if response.content else {}

        owner = {"organization": "Acme", "name": "Ada", "email": "ada@example.com"}
        post("/setup", code=link.rpartition("/")[2], password=PASSWORD, **owner)
        model = {"base_url": provider.url, "model": "falso", "boundary": "local"}
        ids = {}
        for kind in ("embedding", "chat"):
            ids[f"{kind}_id"] = post("/connections", name=kind, kind=kind, **model)["id"]
            post(f"/connections/{ids[f'{kind}_id']}/test")
        base = post("/knowledge-bases", name="Ayuda", **ids)["id"]
        scopes = ["search", "answers", "documents:read", "documents:write"]
        key = post("/api-keys", name="ejemplos", scopes=scopes)["secret"]

    settings = {"KRONRAG_URL": url, "KRONRAG_API_KEY": key, "KRONRAG_BASE": base}
    node = shutil.which("node")
    if not node:
        pytest.skip("Falta Node.js")
    commands = {
        "recorrido.py": (sys.executable, "30 días"),
        "agente.py": (sys.executable, "30 días"),
        "respuesta.mjs": (node, "[1] Política de devoluciones"),
    }
    for name, (program, expected) in commands.items():
        done = subprocess.run(
            [program, here.parent / "examples" / name],
            env=os.environ | settings | {"PYTHONIOENCODING": "utf-8"},
            capture_output=True,
            encoding="utf-8",
            timeout=90,
        )
        assert done.returncode == 0, f"{name}: {done.stderr}"
        assert expected in done.stdout, name
