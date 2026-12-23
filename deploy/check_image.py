"""Genera el SBOM de una imagen y falla si tiene vulnerabilidades críticas.

Uso: ``uv run python deploy/check_image.py kronrag:local [--sbom sbom.cdx.json]``

Trivy corre en su propia imagen y lee la nuestra desde un archivo: no recibe acceso al motor de
Docker. No ve el intérprete de Python, que la imagen base compila; se actualiza con su digest.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TRIVY = (
    "aquasec/trivy:0.74.0@sha256:62b1e65e8869bc4b4c6aa4fa2b21595256c7c2f6018a9d9ad61caf87187c1969"
)


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _trivy(folder: Path, *arguments: str) -> int:
    command = ["docker", "run", "--rm", "--volume", f"{folder}:/work"]
    command += ["--volume", "kronrag-trivy-cache:/root/.cache/trivy", TRIVY, "image", "--quiet"]
    return subprocess.run([*command, "--input", "/work/image.tar", *arguments]).returncode


def _installed(image: str) -> set[str]:
    code = "import importlib.metadata as m\nfor d in m.distributions(): print(d.name)"
    command = ["docker", "run", "--rm", "--entrypoint", "python", image, "-c", code]
    done = subprocess.run(command, check=True, capture_output=True, encoding="utf-8")
    return {_normal(name) for name in done.stdout.split()}


def check(image: str, sbom_path: Path | None) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="kronrag-image-") as name:
        folder = Path(name)
        subprocess.run(["docker", "save", "--output", folder / "image.tar", image], check=True)
        if _trivy(folder, "--format", "cyclonedx", "--output", "/work/sbom.json"):
            return ["Trivy no pudo generar el SBOM"]
        sbom = json.loads((folder / "sbom.json").read_text("utf-8"))
        listed = {
            _normal(component["name"])
            for component in sbom["components"]
            if component.get("purl", "").startswith("pkg:pypi/")
        }
        problems = [f"Falta en el SBOM: {name}" for name in sorted(_installed(image) - listed)]
        if sbom_path:
            shutil.copyfile(folder / "sbom.json", sbom_path)
        if _trivy(folder, "--scanners", "vuln", "--severity", "CRITICAL", "--exit-code", "1"):
            problems.append("Hay vulnerabilidades críticas, o falló el análisis")
    return problems


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("image")
    parser.add_argument("--sbom", type=Path, help="dónde guardar el SBOM CycloneDX")
    options = parser.parse_args()
    found = check(options.image, options.sbom)
    print("\n".join(found) or "SBOM completo y sin vulnerabilidades críticas")
    sys.exit(1 if found else 0)
