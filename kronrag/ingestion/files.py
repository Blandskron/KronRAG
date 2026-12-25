"""Archivos originales, en el volumen o en S3. Cada versión tiene el suyo: borrar uno no afecta
a otro."""

import os
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple, Protocol

from kronrag.core.config import settings
from kronrag.core.errors import NotFound, StorageError
from kronrag.core.s3 import Bucket

_MISSING = "El archivo original no está en el almacén."


class Stored(NamedTuple):
    size: int
    modified: datetime


def key_for(organization_id: uuid.UUID, version_id: uuid.UUID) -> str:
    return f"{organization_id}/{version_id.hex[-2:]}/{version_id}"


def path_for(key: str) -> Path:
    # Sin mirar el disco: en Windows, resolve() falla a veces si la carpeta se crea a la vez.
    root = Path(os.path.abspath(settings().files_dir))
    path = Path(os.path.abspath(root / key))
    if not path.is_relative_to(root):
        raise ValueError(key)
    return path


class Store(Protocol):
    def save(self, key: str, data: bytes) -> None: ...

    @contextmanager
    def local(self, key: str) -> Iterator[Path]:
        """Una ruta que otro proceso pueda abrir mientras dure el bloque."""
        ...

    def remove(self, key: str) -> None: ...

    def listing(self) -> dict[str, Stored]: ...


class Volume:
    def save(self, key: str, data: bytes) -> None:
        path = path_for(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".part")
        with temporary.open("wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)

    @contextmanager
    def local(self, key: str) -> Iterator[Path]:
        path = path_for(key)
        if not path.exists():
            raise NotFound(_MISSING)
        yield path

    def remove(self, key: str) -> None:
        path_for(key).unlink(missing_ok=True)

    def listing(self) -> dict[str, Stored]:
        root = settings().files_dir
        found = (p for p in root.rglob("*") if p.is_file()) if root.exists() else ()
        return {
            path.relative_to(root).as_posix(): Stored(
                (status := path.stat()).st_size, datetime.fromtimestamp(status.st_mtime, UTC)
            )
            for path in found
        }


class S3:
    def __init__(self) -> None:
        config = settings()
        self._prefix = f"{config.s3_prefix.strip('/')}/" if config.s3_prefix.strip("/") else ""
        self._bucket = Bucket(
            config.s3_address,
            config.s3_bucket,
            config.s3_region,
            config.s3_access_key_id,
            config.s3_secret_access_key.get_secret_value(),
        )

    def save(self, key: str, data: bytes) -> None:
        self._bucket.put(self._prefix + key, data)

    @contextmanager
    def local(self, key: str) -> Iterator[Path]:
        with tempfile.TemporaryDirectory(prefix="kronrag-") as folder:
            path = Path(folder) / "original"
            with self._bucket.get(self._prefix + key) as parts, path.open("wb") as file:
                if parts is None:
                    raise NotFound(_MISSING)
                for part in parts:
                    file.write(part)
            yield path

    def remove(self, key: str) -> None:
        self._bucket.delete(self._prefix + key)

    def listing(self) -> dict[str, Stored]:
        return {
            key.removeprefix(self._prefix): Stored(size, modified)
            for key, size, modified in self._bucket.list(self._prefix)
        }


def store() -> Store:
    return S3() if settings().s3_bucket else Volume()


def move_to_s3() -> tuple[int, int]:
    """Copia el volumen a S3. Devuelve cuántos copió y cuántos ya estaban.

    No borra el volumen, y repetirla sigue donde se quedó.
    """
    if not settings().s3_bucket:
        raise StorageError("Falta KRONRAG_S3_BUCKET.", code="no_bucket")
    volume, bucket = Volume(), S3()
    there, copied = bucket.listing(), 0
    here = {key: item for key, item in volume.listing().items() if not key.endswith(".part")}
    for key, item in here.items():
        if key not in there or there[key].size != item.size:
            bucket.save(key, path_for(key).read_bytes())
            copied += 1
    arrived = bucket.listing()
    missing = sum(k not in arrived or arrived[k].size != here[k].size for k in here)
    if missing:
        raise StorageError(f"No llegaron {missing} archivos. Repite la orden.")
    return copied, len(here) - copied
