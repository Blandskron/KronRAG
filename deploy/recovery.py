"""Ensaya una copia y su recuperación completas, y dice cuánto tarda cada paso.

**Sin terminar (T5-09):** falla con un 422 al crear la conexión del modelo simulado.

Uso: ``uv run python deploy/recovery.py kronrag:local [documentos]``

Levanta una instalación con ``compose.yaml``, la llena por la API, la copia con las órdenes de
docs/operacion.md y la recupera en otra vacía, con otra contraseña y otros volúmenes. Falla si
al terminar no responde lo mismo. Los embeddings son de un proveedor simulado: tienen el tamaño
de los de verdad, y aquí solo importa cuánto ocupan. Lo borra todo al acabar.
"""

import os
import random
import re
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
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
    """Unas cuarenta secciones, cada una de un fragmento."""
    words = random.Random(number)  # noqa: S311
    vocabulary = [f"palabra{n}" for n in range(4000)]
    parts = [f"# Documento {number}"]
    for section in range(FRAGMENTS):
        body = " ".join(words.choices(vocabulary, k=150))
        parts.append(f"## Sección {section}\n\nExpediente EXP-{number:04}-{section:02}. {body}.")
    return "\n\n".join(parts)


def main(image: str, count: int) -> None:
    os.environ["KRONRAG_TEST_IMAGE"] = image
    from fake_provider import running
    from test_image import Compose, address, key

    clock = Clock()
    questions = [f"EXP-{n * 7 % count:04}-{n % FRAGMENTS:02}" for n in range(20)]

    def answers(http: httpx.Client, base: str) -> list[list[tuple[str, float]]]:
        found = []
        for question in questions:
            body = {"query": question, "knowledge_base_ids": [base]}
            shown = http.post("/api/v1/search", json=body).raise_for_status().json()
            found.append([(item["text"], round(item["score"], 4)) for item in shown["results"]])
        return found

    with (
        tempfile.TemporaryDirectory(prefix="kronrag-recovery-") as temporary,
        running() as provider,
    ):
        folder = Path(temporary)
        provider.dimensions = DIMENSIONS
        stacks: list[Compose] = []

        def create(password: str) -> Compose:
            name = f"kronrag-recovery-{uuid.uuid4().hex[:8]}"
            override, env = folder / f"{name}.yaml", folder / f"{name}.env"
            override.write_text(f"services: {{kronrag: {{image: '{image}'}}}}\n", "utf-8")
            env.write_text(f"KRONRAG_DB_PASSWORD={password}\nKRONRAG_PORT=0\n", "utf-8")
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

                def load(number: int) -> None:
                    text = {"text": document(number), "format": "markdown"}
                    http.post(path, json=text).raise_for_status()

                started = time.monotonic()
                with ThreadPoolExecutor(4) as pool:
                    list(pool.map(load, range(count)))
                while True:
                    state = http.get("/api/v1/overview").raise_for_status().json()
                    if state["documents"] == {"ready": count}:
                        break
                    ensure("failed" not in state["documents"], state)
                    time.sleep(2)
                print(f"  cargado en {time.monotonic() - started:.0f} s", file=sys.stderr)
                before = answers(http, base)

            tar = ("run", "--rm", "--no-deps", "-T", "--entrypoint", "tar", "kronrag")
            with clock("Copiar", "Parar KronRAG"):
                first("stop", "kronrag")
            with clock("Copiar", "Base de datos"):
                dump = first.raw("exec", "-T", "db", "pg_dump", "-U", "kronrag", "-Fc", "kronrag")
            with clock("Copiar", "Archivos y clave maestra"):
                files = first.raw(*tar, "-C", "/data", "-cf", "-", ".")
            with clock("Copiar", "Arrancar KronRAG"):
                first.up()
            # El desastre: ni un volumen de la primera sirve ya.
            first("down", "--volumes", "--timeout", "5")

            second = create("otra-clave")
            with clock("Recuperar", "PostgreSQL vacío"):
                second.up("db")
            with clock("Recuperar", "Archivos y clave maestra"):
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
                after = answers(http, base)
                # Solo funciona si la credencial se descifra con la clave recuperada.
                tested = http.post(f"/api/v1/connections/{made['id']}/test").json()
                ensure(tested.get("dimensions") == DIMENSIONS, tested)
                ensure(provider.keys[-1] == "Bearer credencial-cifrada", "la credencial")
            same = sum(a == b for a, b in zip(before, after, strict=True))
            first_hit = sum(q in found[0][0] for q, found in zip(questions, after, strict=True))
        finally:
            for stack in stacks:
                stack("down", "--volumes", "--timeout", "5")

    megabytes = f"{len(dump) / 1e6:.0f} MB de base de datos y {len(files) / 1e6:.0f} MB de archivos"
    print(
        f"{count} documentos, {count * FRAGMENTS} fragmentos, {DIMENSIONS} dimensiones: {megabytes}"
    )
    print("\n| | Paso | Segundos |\n|---|---|---|")
    for phase, step, seconds in clock.steps:
        print(f"| {phase} | {step} | {seconds:.0f} |")
    for phase in ("Copiar", "Recuperar"):
        print(f"| **{phase}** | **Total** | **{clock.total(phase):.0f}** |")
    print(f"\n{same} de {len(questions)} consultas dan lo mismo; {first_hit} aciertan la primera.")
    ensure(first_hit == len(questions), "lo recuperado no responde igual")


if __name__ == "__main__":
    if not re.fullmatch(r"[\w./:@-]+", sys.argv[1]):
        raise SystemExit(__doc__)
    main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 400)
