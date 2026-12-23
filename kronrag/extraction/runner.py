"""Proceso que extrae un documento. Lo lanza ``sandbox``; escribe JSON en la salida estándar."""

import json
import sys
from dataclasses import asdict
from pathlib import Path


def _limit(memory_mb: int, seconds: int) -> None:
    if sys.platform == "win32":
        return
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (memory_mb * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (seconds, seconds))
    # Ni archivos nuevos ni volcados de memoria.
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def main() -> None:
    path, media_type, max_chars, memory_mb, seconds = sys.argv[1:]
    _limit(int(memory_mb), int(seconds))
    from kronrag.extraction.formats import extract
    from kronrag.extraction.model import ExtractionError

    result: dict[str, object]
    try:
        document = extract(media_type, Path(path).read_bytes())
        if sum(len(block.text) for block in document.blocks) > int(max_chars):
            raise ExtractionError("too_long", "El documento tiene demasiado texto.")
        if not any(block.text for block in document.blocks):
            raise ExtractionError("no_text", "El documento no tiene texto.")
        result = {"document": asdict(document)}
    except ExtractionError as error:
        result = {"error": {"code": error.code, "detail": error.detail}}
    except MemoryError:
        result = {"error": {"code": "extraction_memory", "detail": "Hace falta más memoria."}}
    sys.stdout.buffer.write(json.dumps(result).encode("ascii"))


if __name__ == "__main__":
    main()
