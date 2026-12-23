"""Guarda el contrato de la API en ``docs/openapi.json``. Una prueba avisa si cambia."""

import json
import os
from pathlib import Path

os.environ.setdefault("KRONRAG_DATABASE_URL", "postgresql://sin-usar")

from kronrag.api.app import create_app

target = Path(__file__).resolve().parent.parent / "docs" / "openapi.json"
schema = json.dumps(create_app().openapi(), ensure_ascii=False, indent=2) + "\n"
target.write_text(schema, "utf-8", newline="\n")
