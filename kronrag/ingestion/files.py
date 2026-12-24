"""Archivos originales en el volumen. Cada versión tiene el suyo: borrar uno no afecta a otro."""

import os
import uuid
from pathlib import Path

from kronrag.core.config import settings


def key_for(organization_id: uuid.UUID, version_id: uuid.UUID) -> str:
    return f"{organization_id}/{version_id.hex[-2:]}/{version_id}"


def path_for(key: str) -> Path:
    # Sin mirar el disco: en Windows, resolve() falla a veces si la carpeta se crea a la vez.
    root = Path(os.path.abspath(settings().files_dir))
    path = Path(os.path.abspath(root / key))
    if not path.is_relative_to(root):
        raise ValueError(key)
    return path


def save(key: str, data: bytes) -> None:
    path = path_for(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".part")
    with temporary.open("wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)


def remove(key: str) -> None:
    path_for(key).unlink(missing_ok=True)


def stored() -> set[str]:
    root = settings().files_dir
    found = (p for p in root.rglob("*") if p.is_file()) if root.exists() else ()
    return {path.relative_to(root).as_posix() for path in found}
