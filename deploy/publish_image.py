"""Publica las imágenes que ya probó la CI, sin construir otras.

Uso: ``uv run python deploy/publish_image.py blandskron/kronrag amd64.tar arm64.tar``

Sube cada arquitectura y las une en la etiqueta de la versión y en ``latest``. Una versión
publicada no se sobrescribe: si ya existe, no hace nada. Necesita ``docker login``.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
ARCHITECTURES = {"amd64", "arm64"}


def docker(*arguments: str) -> str:
    done = subprocess.run(["docker", *arguments], capture_output=True, encoding="utf-8")
    if done.returncode:
        raise SystemExit(f"docker {arguments[0]}: {done.stderr.strip()}")
    return done.stdout.strip()


def published(reference: str) -> bool:
    done = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", reference],
        capture_output=True,
        encoding="utf-8",
    )
    if done.returncode == 0:
        return True
    # Un repositorio que aún no existe responde como uno sin permiso. Si de verdad faltara el
    # permiso, lo dirá la subida.
    if re.search(r"not found|does not exist|insufficient_scope", done.stderr):
        return False
    # Con la red caída no se sabe, y suponer que no existe la sobrescribiría.
    raise SystemExit(f"No se sabe si {reference} ya existe: {done.stderr.strip()}")


def load(archive: Path) -> tuple[str, dict[str, Any]]:
    output = docker("load", "--input", str(archive))
    found = re.search(r"Loaded image(?: ID)?: (\S+)", output)
    if not found:
        raise SystemExit(f"{archive} no contiene una imagen.")
    return found[1], json.loads(docker("image", "inspect", found[1]))[0]


def publish(repository: str, version: str, archives: list[Path]) -> str | None:
    """Devuelve el digest de lo publicado, o nada si esa versión ya estaba."""
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SystemExit(f"{version} no es una versión estable.")
    if published(f"{repository}:{version}"):
        return None
    tags, revisions = {}, set()
    for archive in archives:
        # Las dos llevan la misma etiqueta: se renombra cada una antes de cargar la siguiente.
        name, image = load(archive)
        labels = image["Config"]["Labels"]
        if labels.get("org.opencontainers.image.version") != version:
            raise SystemExit(f"{archive} no es la versión {version}.")
        revisions.add(labels.get("org.opencontainers.image.revision"))
        architecture = image["Architecture"]
        tags[architecture] = f"{repository}:{version}-{architecture}"
        docker("tag", name, tags[architecture])
    if tags.keys() != ARCHITECTURES or len(revisions) != 1:
        raise SystemExit("Hace falta una imagen de cada arquitectura, del mismo commit.")
    for tag in tags.values():
        docker("push", tag)
    # Las dos etiquetas a la vez: «latest» nunca apunta a una versión a medias.
    names = ("--tag", f"{repository}:{version}", "--tag", f"{repository}:latest")
    docker("buildx", "imagetools", "create", *names, *tags.values())
    form = "{{json .Manifest}}"
    index = json.loads(
        docker("buildx", "imagetools", "inspect", f"{repository}:{version}", "--format", form)
    )
    platforms = {item["platform"]["architecture"] for item in index["manifests"]}
    if not platforms >= ARCHITECTURES:
        raise SystemExit(f"Publicada sin todas las arquitecturas: {sorted(platforms)}.")
    return str(index["digest"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repository")
    parser.add_argument("archives", nargs="+", type=Path)
    options = parser.parse_args()
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    version = project["version"]
    digest = publish(options.repository, version, options.archives)
    print(f"{version}: {f'publicada, {digest}' if digest else 'ya estaba publicada'}.")
    if digest and (output := os.environ.get("GITHUB_OUTPUT")):
        with Path(output).open("a", encoding="utf-8") as file:
            file.write(f"digest={digest}\nversion={version}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
