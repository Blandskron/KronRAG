"""Embeddings en este proceso, con el modelo incluido en la imagen (ADR-26).

Sin servicio aparte, cuenta ni red. Es pequeño: para más calidad se conecta otro.
"""

import hashlib
import os
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from kronrag.core import metrics
from kronrag.core.config import settings
from kronrag.core.errors import ProviderError
from kronrag.providers import Target, Usage, call

# En lugar de una dirección.
ADDRESS = "builtin"


@dataclass(frozen=True, slots=True)
class Model:
    folder: str
    files: dict[str, str]
    query_prefix: str
    document_prefix: str
    max_tokens: int


# De intfloat/multilingual-e5-small, revisión 614241f6, licencia MIT. El Dockerfile los trae.
MODELS = {
    "multilingual-e5-small": Model(
        folder="multilingual-e5-small",
        files={
            "model.onnx": "dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88",
            "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
        },
        query_prefix="query: ",
        document_prefix="passage: ",
        max_tokens=512,
    )
}
_THREADS = 4
_loading = threading.Lock()


def _verified(path: Path, expected: str) -> Path:
    try:
        with path.open("rb") as file:
            found = hashlib.file_digest(file, "sha256").hexdigest()
    except OSError as error:
        raise ProviderError(
            "El modelo incluido no está en esta instalación. Viene en la imagen de Docker.",
            code="no_builtin_model",
        ) from error
    if found != expected:
        raise ProviderError("El modelo incluido está dañado.", code="no_builtin_model")
    return path


@lru_cache
def _load(name: str) -> tuple[Any, Any]:
    # ONNX Runtime envía datos de uso a Microsoft si no se le prohíbe antes de cargarlo.
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    import onnxruntime
    from tokenizers import Tokenizer, Truncation

    model = MODELS[name]
    folder = settings().models_dir / model.folder
    paths = {file: _verified(folder / file, digest) for file, digest in model.files.items()}
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = _THREADS
    # Sin ella, la memoria de un texto largo se quedaría reservada para siempre.
    options.enable_cpu_mem_arena = False
    session = onnxruntime.InferenceSession(
        str(paths["model.onnx"]), options, providers=["CPUExecutionProvider"]
    )
    tokenizer = Tokenizer.from_file(str(paths["tokenizer.json"]))
    # Lo que no quepa se queda sin representar: el fragmento por defecto cabe entero.
    tokenizer.truncation = Truncation(model.max_tokens)
    return session, tokenizer.compile()


class LocalEmbeddings:
    def __init__(self, target: Target) -> None:
        if target.model not in MODELS:
            raise ProviderError("Ese modelo no viene incluido.", code="no_builtin_model")
        self._target = target
        self.usage = Usage()

    def embed(self, texts: list[str]) -> list[list[float]]:
        with call("embeddings", self._target, self.usage):
            return self._embed(texts)

    def _embed(self, texts: list[str]) -> list[list[float]]:
        with _loading:
            session, tokenizer = _load(self._target.model)
        names = {given.name for given in session.get_inputs()}
        vectors, tokens = [], 0
        # De uno en uno: en un lote, la cuantización haría depender cada vector de los demás. En
        # CPU no se gana tiempo agrupándolos.
        for text in texts:
            # Un «<s>» escrito en un documento es texto, no una orden para el modelo.
            encoded = tokenizer.encode(text, encode_special_tokens=True).ids
            ids = np.array([encoded], dtype=np.int64)
            given = {"input_ids": ids, "attention_mask": ids * 0 + 1, "token_type_ids": ids * 0}
            hidden = session.run(None, {name: given[name] for name in names})[0]
            mean = hidden[0].mean(axis=0)
            vectors.append((mean / np.linalg.norm(mean)).tolist())
            tokens += len(encoded)
        self.usage.input_tokens = (self.usage.input_tokens or 0) + tokens
        metrics.PROVIDER.labels("embeddings", "ok").inc()
        metrics.TOKENS.labels("embeddings").inc(tokens)
        return vectors
