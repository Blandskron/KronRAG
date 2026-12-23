"""Rehace ``kronrag/console/vendor`` desde versiones exactas publicadas en npm, sin Node.

Uso: ``uv run python deploy/update_vendor.py``

Comprueba la integridad SHA-512 fijada aquí y escribe ``origin.json`` con los SHA-256, que
revisan las pruebas. Las copias no se editan.
"""

import base64
import hashlib
import io
import json
import shutil
import tarfile
import urllib.request
from pathlib import Path
from urllib.parse import quote

TARGET = Path(__file__).resolve().parent.parent / "kronrag" / "console" / "vendor"
REGISTRY = "https://registry.npmjs.org"
# Paquete, versión, integridad y archivos: destino → origen.
PACKAGES = [
    (
        "@blandskron/design-system",
        "0.1.0-alpha.1",
        "sha512-tDcyC95MRZ17oBBC6Iv07jyiE8eaqtE8wTa+8iQG7xX+/RLIYgDh23sUPz6xn/nZVKKVZuyGGLdgOyNwfbz5iw==",
        {
            "kds/LICENSE": "LICENSE",
            "kds/core.css": "dist/core.css",
            "kds/brands/blandskron.css": "dist/brands/blandskron.css",
            "kds/assets/inter.woff2": "dist/assets/inter.woff2",
            "kds/assets/inter.LICENSE": "dist/assets/inter.LICENSE",
            "kds/assets/jetbrains-mono.woff2": "dist/assets/jetbrains-mono.woff2",
            "kds/assets/jetbrains-mono.LICENSE": "dist/assets/jetbrains-mono.LICENSE",
        },
    ),
    (
        "swagger-ui-dist",
        "5.36.0",
        "sha512-Lt6/Kb0gXmLdiabLhvso4VdJP9V7qJWB0zh0gzeXUV3+CMOTzMmvpJRSXN7EAjfwixwmoi9ezDbLHiexC7lA9A==",
        {
            "swagger/LICENSE": "LICENSE",
            "swagger/swagger-ui-bundle.js": "swagger-ui-bundle.js",
            "swagger/swagger-ui.css": "swagger-ui.css",
        },
    ),
    (
        "redoc",
        "3.4.2",
        "sha512-ciRhK/aJcEIEZNnKntyDSrYMKpFX6bRPIOBuBkUu2lR0CfUKRJmRPTps3tVNP0sYkwvIdS+i6sVHHLfVGzOgnA==",
        {
            "redoc/LICENSE": "LICENSE",
            "redoc/redoc.standalone.js": "bundles/redoc.standalone.js",
        },
    ),
]


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        return bytes(response.read())


def main() -> None:
    copies: dict[str, bytes] = {}
    origin = []
    for package, version, integrity, files in PACKAGES:
        meta = json.loads(fetch(f"{REGISTRY}/{quote(package, safe='@')}/{version}"))
        tarball = fetch(meta["dist"]["tarball"])
        found = "sha512-" + base64.b64encode(hashlib.sha512(tarball).digest()).decode()
        if found != integrity:
            raise SystemExit(f"{package} {version} no coincide con su integridad: {found}")
        hashes = {}
        with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as archive:
            for name, source in files.items():
                member = archive.extractfile(f"package/{source}")
                if member is None:
                    raise SystemExit(f"{package} no trae {source}")
                copies[name] = member.read()
                hashes[name] = hashlib.sha256(copies[name]).hexdigest()
        origin.append(
            {"package": package, "version": version, "integrity": integrity, "sha256": hashes}
        )
    # Solo se sustituye cuando todo ha salido bien.
    shutil.rmtree(TARGET, ignore_errors=True)
    for name, data in copies.items():
        path = TARGET / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    text = json.dumps(origin, indent=2) + "\n"
    (TARGET / "origin.json").write_text(text, "ascii", newline="\n")


if __name__ == "__main__":
    main()
