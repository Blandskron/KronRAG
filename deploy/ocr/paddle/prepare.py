"""Descarga durante la construcción; ninguna red durante la inferencia."""

import hashlib
import json
import urllib.request
from pathlib import Path


def main() -> None:
    manifest = json.loads(Path("/experiment/models.json").read_text("utf-8"))
    for entry in manifest.values():
        if entry["license"] != "apache-2.0":
            raise ValueError("Licencia de pesos no autorizada.")
        target = Path("/models") / entry["name"]
        target.mkdir(parents=True)
        for name, expected in entry["files"].items():
            url = (
                f"https://huggingface.co/PaddlePaddle/{entry['name']}"
                f"/resolve/{entry['revision']}/{name}"
            )
            digest = hashlib.sha256()
            size = 0
            with (
                urllib.request.urlopen(url, timeout=120) as source,
                (target / name).open("wb") as out,
            ):
                while data := source.read(1024 * 1024):
                    size += len(data)
                    if size > expected["bytes"]:
                        raise ValueError("Tamaño de modelo inesperado.")
                    digest.update(data)
                    out.write(data)
            if size != expected["bytes"] or digest.hexdigest() != expected["sha256"]:
                raise ValueError("Huella de modelo inesperada.")
        print(f"Modelo verificado: {entry['name']} {entry['revision']}", flush=True)


if __name__ == "__main__":
    main()
