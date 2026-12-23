"""Pone en Docker Hub la descripción y la ficha de ``docs/dockerhub.md``.

Uso: ``uv run python deploy/update_dockerhub.py``, con ``DOCKERHUB_USERNAME`` y ``DOCKERHUB_TOKEN``.
Docker Hub exige un token que permita leer, escribir y borrar para cambiar la ficha.
"""

import os
import sys
from pathlib import Path

import httpx

PAGE = Path(__file__).resolve().parent.parent / "docs" / "dockerhub.md"
SUMMARY = "RAG autohospedable: tus documentos, consultados por API con citas comprobables."
# En bytes, los de Docker Hub.
SUMMARY_LIMIT, PAGE_LIMIT = 100, 25_000


def main() -> int:
    user, secret = (os.environ.get(f"DOCKERHUB_{name}") for name in ("USERNAME", "TOKEN"))
    if not user or not secret:
        raise SystemExit("Faltan DOCKERHUB_USERNAME y DOCKERHUB_TOKEN.")
    page = {"description": SUMMARY, "full_description": PAGE.read_text("utf-8")}
    with httpx.Client(base_url="https://hub.docker.com/v2", timeout=30) as http:
        entered = http.post("/auth/token", json={"identifier": user, "secret": secret})
        if entered.status_code != 200:
            raise SystemExit(f"Docker Hub no acepta el token: {entered.status_code}.")
        headers = {"Authorization": f"Bearer {entered.json()['access_token']}"}
        changed = http.patch("/repositories/blandskron/kronrag/", json=page, headers=headers)
        if changed.status_code != 200:
            raise SystemExit(f"Docker Hub no cambió la ficha: {changed.status_code}.")
    print("Ficha actualizada: https://hub.docker.com/r/blandskron/kronrag")
    return 0


if __name__ == "__main__":
    sys.exit(main())
