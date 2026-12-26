"""Ensaya una copia y su recuperación completas, y dice cuánto tarda cada paso.

Uso: ``uv run python deploy/recovery.py kronrag:local [documentos] [--s3]``

Levanta una instalación con ``compose.yaml``, la llena por la API, la copia con las órdenes de
docs/operacion.md y la recupera en otra vacía, con otra contraseña y otros volúmenes. Falla si
al terminar no responde lo mismo. Los embeddings son de un proveedor simulado: tienen el tamaño
de los de verdad, y aquí solo importa cuánto ocupan. Lo borra todo al acabar.

Con ``--s3``, los archivos están en un servidor S3 que sobrevive al desastre, como estaría uno
de verdad: se copian la base de datos y la clave maestra, y no el contenedor de S3.
"""

import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from pathlib import Path

import httpx

sys.path[:0] = [str(Path(__file__).resolve().parent.parent / "tests")]
DIMENSIONS = 768
FRAGMENTS = 40


def ensure(right: object, detail: object) -> None:
    if not right:
        raise SystemExit(f"El ensayo falló: {detail}")


class Clock:
    def __init__(self) -> None:
        self.steps: list[tuple[str, str, float]] = []

    @contextmanager
    def __call__(self, phase: str, step: str) -> Iterator[None]:
        started = time.monotonic()
        yield
        self.steps.append((phase, step, time.monotonic() - started))
        print(f"  {phase}: {step}, {self.steps[-1][2]:.1f} s", file=sys.stderr, flush=True)

    def total(self, phase: str) -> float:
        return sum(seconds for name, _, seconds in self.steps if name == phase)


def document(number: int) -> str:
    """Cuarenta secciones cortas, cada una de un fragmento."""
    words = random.Random(number)  # noqa: S311
    vocabulary = [f"palabra{n}" for n in range(4000)]
    parts = [f"# Documento {number}"]
    for section in range(FRAGMENTS):
        body = " ".join(words.choices(vocabulary, k=70))
        parts.append(f"## Sección {section}\n\nExpediente EXP-{number:04}-{section:02}. {body}.")
    return "\n\n".join(parts)


@contextmanager
def bucket(name: str) -> Iterator[None]:
    """Un servidor S3 en su propia red, con el contenedor «originales»."""
    from test_image import run

    secrets = ("-e", "ROOT_ACCESS_KEY=cuenta", "-e", "ROOT_SECRET_KEY=secreto-de-prueba")
    run("docker", "network", "create", name)
    try:
        where = ("--network", name, "--volume", "/data")
        command = ("docker", "run", "-d", "--name", name, *where, *secrets)
        run(*command, "versity/versitygw:v1.12.0", "posix", "/data")
        # Para él, una carpeta es un contenedor.
        run("docker", "exec", name, "mkdir", "-p", "/data/originales")
        yield
    finally:
        subprocess.run(["docker", "rm", "--force", "--volumes", name], capture_output=True)
        subprocess.run(["docker", "network", "rm", name], capture_output=True)


def main(image: str, count: int, s3: bool) -> None:
    os.environ["KRONRAG_TEST_IMAGE"] = image
    from fake_provider import running
    from test_image import Compose, address, key

    storage = f"kronrag-recovery-s3-{uuid.uuid4().hex[:8]}"
    # En Linux, un contenedor llega al equipo por la red de Docker, no por la local.
    host = "0.0.0.0" if sys.platform == "linux" else "127.0.0.1"  # noqa: S104

    clock = Clock()
    asked = [(n * 7 % count, n % FRAGMENTS) for n in range(20)]
    codes = [f"EXP-{number:04}-{section:02}" for number, section in asked]
    # Lo que dice la sección, sin su código: por significado, tiene un vecino claro.
    sections = [document(number).split("\n\n")[2 + 2 * section] for number, section in asked]
    questions = {"lexical": codes, "semantic": [text.split(". ")[1] for text in sections]}

    def answers(http: httpx.Client, base: str, mode: str) -> list[list[tuple[str, float]]]:
        found = []
        for question in questions[mode]:
            retrieval = {"mode": mode}
            body = {"query": question, "knowledge_base_ids": [base], "retrieval": retrieval}
            shown = http.post("/api/v1/search", json=body).raise_for_status().json()
            found.append([(item["text"], round(item["score"], 4)) for item in shown["results"]])
        return found

    with (
        tempfile.TemporaryDirectory(prefix="kronrag-recovery-") as temporary,
        running(host) as provider,
        bucket(storage) if s3 else nullcontext(),
    ):
        folder = Path(temporary)
        provider.dimensions = DIMENSIONS
        stacks: list[Compose] = []

        def create(password: str) -> Compose:
            name = f"kronrag-recovery-{uuid.uuid4().hex[:8]}"
            override, env = folder / f"{name}.yaml", folder / f"{name}.env"
            service: dict[str, object] = {"image": image}
            written: dict[str, object] = {"services": {"kronrag": service}}
            lines = [f"KRONRAG_DB_PASSWORD={password}", "KRONRAG_PORT=0"]
            if s3:
                service["networks"] = ["default", "apps", "s3"]
                written["networks"] = {"s3": {"external": True, "name": storage}}
                lines += [
                    "KRONRAG_S3_BUCKET=originales",
                    f"KRONRAG_S3_ENDPOINT=http://{storage}:7070",
                    "KRONRAG_S3_ACCESS_KEY_ID=cuenta",
                    "KRONRAG_S3_SECRET_ACCESS_KEY=secreto-de-prueba",
                ]
            override.write_text(json.dumps(written), "utf-8")
            env.write_text("\n".join(lines) + "\n", "utf-8")
            files = ("-f", "compose.yaml", "-f", str(override), "--env-file", str(env))
            stacks.append(Compose(("-p", name, *files)))
            return stacks[-1]

        try:
            first = create("una-clave")
            first.up()
            with httpx.Client(base_url=address(first), timeout=120) as http:
                http.headers["Authorization"] = authorization = f"Bearer {key(first, http)}"
                model = {
                    "name": "Simulado",
                    "kind": "embedding",
                    "base_url": f"http://host.docker.internal:{provider.port}/v1",
                    "model": "falso",
                    "boundary": "local",
                    "api_key": "credencial-cifrada",
                }
                made = http.post("/api/v1/connections", json=model).raise_for_status().json()
                tested = http.post(f"/api/v1/connections/{made['id']}/test").json()
                ensure(tested.get("dimensions") == DIMENSIONS, tested)
                body = {"name": "Ensayo", "embedding_id": made["id"]}
                base = http.post("/api/v1/knowledge-bases", json=body).json()["id"]
                path = f"/api/v1/knowledge-bases/{base}/documents/text"

                def load(number: int) -> str:
                    text = {"text": document(number), "format": "markdown"}
                    accepted = http.post(path, json=text).raise_for_status().json()
                    return str(accepted["document"]["id"])

                started = time.monotonic()
                with ThreadPoolExecutor(4) as pool:
                    documents = list(pool.map(load, range(count)))
                while True:
                    state = http.get("/api/v1/overview").raise_for_status().json()
                    if state["documents"] == {"ready": count}:
                        break
                    ensure("failed" not in state["documents"], state)
                    time.sleep(2)
                print(f"  cargado en {time.monotonic() - started:.0f} s", file=sys.stderr)
                ensure(state["chunks"] == count * FRAGMENTS, state)
                before = {mode: answers(http, base, mode) for mode in ("lexical", "semantic")}

            tar = ("run", "--rm", "--no-deps", "-T", "--entrypoint", "tar", "kronrag")
            with clock("Copiar", "Parar KronRAG"):
                first("stop", "kronrag")
            with clock("Copiar", "Base de datos"):
                dump = first.raw("exec", "-T", "db", "pg_dump", "-U", "kronrag", "-Fc", "kronrag")
            files_step = "Clave maestra" if s3 else "Archivos y clave maestra"
            with clock("Copiar", files_step):
                files = first.raw(*tar, "-C", "/data", "-cf", "-", ".")
            with clock("Copiar", "Arrancar KronRAG"):
                first.up()
            # El desastre: ni un volumen de la primera sirve ya.
            first("down", "--volumes", "--timeout", "5")

            second = create("otra-clave")
            with clock("Recuperar", "PostgreSQL vacío"):
                second.up("db")
            with clock("Recuperar", files_step):
                second.raw(*tar, "-C", "/data", "-xf", "-", data=files)
            with clock("Recuperar", "Base de datos, con sus índices"):
                restore = ("pg_restore", "-U", "kronrag", "-d", "kronrag", "--exit-on-error")
                second.raw("exec", "-T", "db", *restore, data=dump)
            with clock("Recuperar", "Arrancar KronRAG"):
                second.up()
            with clock("Recuperar", "kronrag verify"):
                second("exec", "-T", "kronrag", "kronrag", "verify")
            with httpx.Client(base_url=address(second), timeout=120) as http:
                http.headers["Authorization"] = authorization
                after = {mode: answers(http, base, mode) for mode in before}
                # Solo funciona si la credencial se descifra con la clave recuperada.
                tested = http.post(f"/api/v1/connections/{made['id']}/test").json()
                ensure(tested.get("dimensions") == DIMENSIONS, tested)
                ensure(provider.keys[-1] == "Bearer credencial-cifrada", "la credencial")
                original = http.get(f"/api/v1/documents/{documents[-1]}/file").raise_for_status()
                ensure(original.text == document(count - 1), "un archivo original")
            ensure(after["lexical"] == before["lexical"], "por palabras no responde igual")
            for mode, found in after.items():
                hits = sum(code in one[0][0] for code, one in zip(codes, found, strict=True))
                ensure(hits == len(codes), f"{mode}: {hits} de {len(codes)} aciertan la primera")
        finally:
            for stack in stacks:
                stack("down", "--volumes", "--timeout", "5")

    megabytes = f"{len(dump) / 1e6:.0f} MB de base de datos y {len(files) / 1e6:.0f} MB del volumen"
    print(
        f"{count} documentos, {count * FRAGMENTS} fragmentos, {DIMENSIONS} dimensiones: {megabytes}"
    )
    print("\n| | Paso | Segundos |\n|---|---|---|")
    for phase, step, seconds in clock.steps:
        print(f"| {phase} | {step} | {seconds:.0f} |")
    for phase in ("Copiar", "Recuperar"):
        print(f"| **{phase}** | **Total** | **{clock.total(phase):.0f}** |")
    print(f"\nLas {2 * len(codes)} consultas, por palabras y por significado, aciertan la primera.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Ensaya una copia y su recuperación.")
    parser.add_argument("image")
    parser.add_argument("documents", type=int, nargs="?", default=300)
    parser.add_argument("--s3", action="store_true", help="archivos en S3, no en el volumen")
    options = parser.parse_args()
    main(options.image, options.documents, options.s3)
