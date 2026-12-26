"""Vectores del modelo incluido, grabados: la CI mide la búsqueda híbrida sin descargarlo.

Cada texto se reconoce por su huella. Si cambian los documentos, las preguntas o cómo se
fragmenta, faltarán vectores y la prueba dirá cómo volver a grabarlos.
"""

import hashlib
import json
import os
import struct
from pathlib import Path

from kronrag.providers import Target
from kronrag.providers.local import ADDRESS, LocalEmbeddings

MODEL = Target(ADDRESS, "multilingual-e5-small")


class Recorded:
    def __init__(self, folder: Path) -> None:
        self._path = folder
        self._live = "KRONRAG_RECORD_VECTORS" in os.environ
        self._used: dict[str, bytes] = {}
        index, data = folder / "vectores.json", folder / "vectores.bin"
        self.dimensions, self._known = 0, {}
        if index.exists():
            described = json.loads(index.read_text("utf-8"))
            self.dimensions = described["dimensions"]
            size = self.dimensions * 2
            raw = data.read_bytes()
            self._known = {
                key: raw[n * size : (n + 1) * size] for n, key in enumerate(described["texts"])
            }

    def __call__(self, texts: list[str]) -> list[list[float]]:
        keys = [hashlib.sha256(text.encode()).hexdigest()[:20] for text in texts]
        missing = [text for text, key in zip(texts, keys, strict=True) if key not in self._known]
        if missing and not self._live:
            raise LookupError(
                f"{len(missing)} textos sin vector grabado. Con el modelo en KRONRAG_MODELS_DIR: "
                "KRONRAG_RECORD_VECTORS=1 uv run pytest tests/test_reference.py"
            )
        if missing:
            self._record(missing)
        self._used |= {key: self._known[key] for key in keys}
        return [list(struct.unpack(f"<{self.dimensions}e", self._known[key])) for key in keys]

    def _record(self, texts: list[str]) -> None:
        for text, vector in zip(texts, LocalEmbeddings(MODEL).embed(texts), strict=True):
            self.dimensions = len(vector)
            key = hashlib.sha256(text.encode()).hexdigest()[:20]
            self._known[key] = struct.pack(f"<{len(vector)}e", *vector)

    def save(self) -> None:
        """Solo al grabar, y solo lo que se usó."""
        if not self._live:
            return
        keys = sorted(self._used)
        described = {"model": MODEL.model, "dimensions": self.dimensions, "texts": keys}
        text = json.dumps(described, indent=0)
        (self._path / "vectores.json").write_text(text + "\n", "utf-8", newline="\n")
        (self._path / "vectores.bin").write_bytes(b"".join(self._used[key] for key in keys))
