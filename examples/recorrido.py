"""Carga un documento, espera a que esté listo y lo consulta."""

import json
import os
import time
import urllib.request

URL = os.environ.get("KRONRAG_URL", "http://localhost:8060")
KEY = os.environ["KRONRAG_API_KEY"]
BASE = os.environ["KRONRAG_BASE"]


def call(method, path, body=None):
    request = urllib.request.Request(
        f"{URL}/api/v1{path}",
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


# Con el mismo external_id, volver a cargarlo crea una versión nueva, no otro documento.
accepted = call(
    "POST",
    f"/knowledge-bases/{BASE}/documents/text",
    {
        "title": "Política de devoluciones",
        "external_id": "politica-devoluciones",
        "format": "markdown",
        "text": "# Devoluciones\n\nEl plazo de devolución es de 30 días desde la entrega.",
        "attributes": {"área": "tienda", "año": 2026},
    },
)
document = accepted["document"]["id"]
for _ in range(120):
    status = call("GET", f"/documents/{document}")["status"]
    if status != "processing":
        break
    time.sleep(0.5)
if status != "ready":
    raise SystemExit(f"El documento quedó en «{status}».")

found = call(
    "POST",
    "/search",
    {
        "query": "¿Cuántos días tengo para devolver algo?",
        "knowledge_base_ids": [BASE],
        "filters": {"año": {"gte": 2025}},
    },
)
for result in found["results"]:
    print(f"{result['title']} [{result['char_start']}-{result['char_end']}]: {result['text']}")
