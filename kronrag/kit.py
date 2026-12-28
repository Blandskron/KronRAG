"""La carpeta ``kronrag/`` para un proyecto: lo que se copia y la guía, de esta misma versión.

Sale en tar por la salida estándar. Escribir en una carpeta montada pediría un usuario distinto en
cada sistema, y las rutas de Windows cambian según el intérprete de órdenes.
"""

import io
import tarfile
import time
from pathlib import Path
from typing import BinaryIO

FOLDER = "kronrag"
# En la imagen. Con el código clonado, cada archivo está en su sitio.
_IMAGE = Path("/opt/kit")
_CLONE = Path(__file__).resolve().parent.parent
FILES = (
    "compose.yaml",
    "deploy/local/.gitignore",
    "deploy/local/kronrag.ps1",
    "deploy/local/kronrag.sh",
    "deploy/local/preparar.py",
    "docs/agente.md",
)


def write(output: BinaryIO) -> None:
    root = _IMAGE if _IMAGE.is_dir() else _CLONE
    now = int(time.time())
    # Entero antes de empezar: a medias, tar habría escrito ya parte de la carpeta.
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        folder = tarfile.TarInfo(FOLDER)
        folder.type, folder.mode, folder.mtime = tarfile.DIRTYPE, 0o755, now
        archive.addfile(folder)
        for name in FILES:
            path = Path(name)
            data = (root / (path.name if root == _IMAGE else path)).read_bytes()
            entry = tarfile.TarInfo(f"{FOLDER}/{path.name}")
            entry.size, entry.mode, entry.mtime = len(data), 0o644, now
            archive.addfile(entry, io.BytesIO(data))
    output.write(buffer.getvalue())
    output.flush()
