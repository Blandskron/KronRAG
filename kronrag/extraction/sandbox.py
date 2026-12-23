"""Extrae en un proceso aparte: sin secretos en su entorno, con tiempo y memoria limitados.

Es el mismo usuario del sistema, no un aislamiento fuerte (ADR-13). El límite de memoria no
existe en Windows, que solo se admite para desarrollar.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

from kronrag.core.config import settings
from kronrag.extraction.model import Block, Extracted, ExtractionError

_KEPT = ("PATH", "SYSTEMROOT", "LANG", "LC_ALL", "TMPDIR", "TEMP")


def extract_file(path: Path, media_type: str) -> Extracted:
    config = settings()
    arguments = [str(path), media_type, str(config.max_document_chars)]
    arguments += [str(config.extraction_memory_mb), str(config.extraction_timeout)]
    try:
        done = subprocess.run(  # noqa: S603
            [sys.executable, "-I", "-m", "kronrag.extraction.runner", *arguments],
            capture_output=True,
            timeout=config.extraction_timeout,
            env={name: os.environ[name] for name in _KEPT if name in os.environ},
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        detail = f"La extracción superó {config.extraction_timeout} segundos."
        raise ExtractionError("extraction_timeout", detail) from error
    try:
        result = json.loads(done.stdout)
    except ValueError as error:
        detail = "La extracción terminó de golpe: el documento está dañado o pide demasiado."
        raise ExtractionError("extraction_crashed", detail) from error
    if "error" in result:
        raise ExtractionError(result["error"]["code"], result["error"]["detail"])
    document = result["document"]
    document["blocks"] = [Block(**block) for block in document["blocks"]]
    return Extracted(**document)
