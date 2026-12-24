"""El modelo de embeddings incluido (T2-09).

La CI no lo descarga para estas pruebas: lo prueba de verdad ``test_image``, en amd64 y arm64. Con
``KRONRAG_MODELS_DIR`` apuntando a la carpeta donde esté, también se prueba aquí.
"""

import os
from pathlib import Path

import pytest

from kronrag.core.config import settings
from kronrag.core.errors import ProviderError
from kronrag.providers import Target
from kronrag.providers.local import MODELS, LocalEmbeddings, _load

ROOT = Path(__file__).resolve().parent.parent
NAME = "multilingual-e5-small"
BODY = {
    "name": "Incluido",
    "kind": "embedding",
    "base_url": "builtin",
    "model": NAME,
    "boundary": "external",
    "api_key": "no-hace-falta",
}


@pytest.fixture
def empty(tmp_path, monkeypatch):
    monkeypatch.setattr(settings(), "models_dir", tmp_path)
    _load.cache_clear()
    yield tmp_path
    _load.cache_clear()


def test_it_is_registered_as_what_it_is(api, empty):
    created = api("POST", "/connections", 201, json=BODY)
    # Lo diga quien lo diga, no sale de aquí ni lleva clave.
    assert (created["boundary"], created["has_key"]) == ("local", False)
    assert created["options"]["query_prefix"] == "query: "
    assert created["options"]["document_prefix"] == "passage: "
    for wrong in ({"model": "otro"}, {"kind": "chat"}, {"kind": "rerank"}):
        api("POST", "/connections", 422, json={**BODY, "name": "x", **wrong})


def test_without_the_files_it_says_so(api, empty):
    created = api("POST", "/connections", 201, json=BODY)
    found = api("POST", f"/connections/{created['id']}/test", 502)
    assert found["code"] == "no_builtin_model"
    assert "imagen de Docker" in found["detail"]


def test_another_file_is_never_loaded(empty):
    folder = empty / MODELS[NAME].folder
    folder.mkdir()
    for file in MODELS[NAME].files:
        (folder / file).write_bytes(b"otra cosa")
    with pytest.raises(ProviderError, match="dañado"):
        LocalEmbeddings(Target("builtin", NAME)).embed(["hola"])


def test_the_image_brings_the_same_files():
    recipe = (ROOT / "Dockerfile").read_text("utf-8")
    # ONNX Runtime manda datos de uso a Microsoft si no se le prohíbe.
    assert "ORT_DISABLE_TELEMETRY=1" in recipe
    for file, digest in MODELS[NAME].files.items():
        assert f"--checksum=sha256:{digest}" in recipe
        assert f"/opt/models/{MODELS[NAME].folder}/{file}" in recipe


@pytest.mark.skipif("KRONRAG_MODELS_DIR" not in os.environ, reason="Falta KRONRAG_MODELS_DIR")
def test_the_real_model():
    model = LocalEmbeddings(Target("builtin", NAME))
    texts = [
        "passage: El perro duerme en el sofá.",
        "passage: El plazo de devolución es de 30 días.",
        "passage: " + "Texto largo que no cabe entero. " * 400,
        "passage: ",
    ]
    vectors = model.embed(texts)
    # Juntos o de uno en uno, el mismo vector y en su orden.
    for position, text in enumerate(texts):
        alone = model.embed([text])[0]
        assert sum(a * b for a, b in zip(alone, vectors[position], strict=True)) > 0.9999
    query = model.embed(["query: ¿cuánto tiempo tengo para devolver algo?"])[0]
    scores = [sum(a * b for a, b in zip(query, vector, strict=True)) for vector in vectors[:2]]
    assert scores[1] > scores[0]
