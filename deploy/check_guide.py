"""Sigue docs/agente.md desde un proyecto vacío, con la imagen que se descarga.

Uso: ``python deploy/check_guide.py new`` y ``python deploy/check_guide.py upgrade``

Ejecuta las órdenes que están escritas en la guía, no una copia: si la guía se equivoca, falla.
``new`` instala, carga, consulta, para y vuelve a arrancar. ``upgrade`` instala la 0.2.0 como
mandaba su guía, la llena y la actualiza como dice docs/operacion.md. Son independientes y pueden
ir a la vez. Lo borran todo al acabar y dejan por la salida estándar una fila por paso.

Desde «Arranca» manda la guía que trae la imagen. Con ``--guide``, la de este repositorio, para
probar un cambio antes de publicarlo.

Solo usa la biblioteca estándar, para ejecutarse en un equipo recién instalado con Docker, Git y
curl. En Windows, las órdenes van en PowerShell y, las que la guía solo da para sh, en Git Bash.
"""

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WINDOWS = os.name == "nt"
IMAGE = "blandskron/kronrag"
# El commit de main con el que se publicó la 0.2.0, cuya guía descargaba archivos sueltos.
OLD = "https://raw.githubusercontent.com/Blandskron/KronRAG/b95ff2f"
EMAIL = "ada@example.com"
CLEAN = {k: v for k, v in os.environ.items() if not k.startswith("KRONRAG_")}
DOCUMENTS = {
    "docs/envíos.md": "# Envíos\n\nLos envíos a Punta Arenas tardan nueve días hábiles.",
    "docs/guías/devoluciones.md": "# Devoluciones\n\nSe puede devolver una compra en 30 días.",
    "docs/guías/garantía.txt": "La garantía de las bicicletas eléctricas dura dos años.",
}
QUESTIONS = {
    "¿Cuánto tarda un pedido a Punta Arenas?": "docs/envíos.md",
    "¿Hasta cuándo puedo devolver lo que compré?": "docs/guías/devoluciones.md",
    "¿Cuánto dura la garantía de una bici eléctrica?": "docs/guías/garantía.txt",
}


def ensure(right, detail):
    if not right:
        raise SystemExit(f"La guía falló: {detail}")


@contextmanager
def step(name):
    started = time.monotonic()
    yield
    print(f"| {name} | {time.monotonic() - started:.1f} s |", flush=True)


def git_bash():
    # El ``bash`` del PATH de Windows puede ser el de WSL.
    paths = (folder / "bin" / "bash.exe" for folder in Path(shutil.which("git")).parents)
    return str(next(path for path in paths if path.exists()))


class Project:
    def __init__(self, folder, name, port):
        self.folder, self.name = folder, name
        self.env = CLEAN | {"KRONRAG_PORT": str(port)}
        folder.mkdir()
        self.run(["git", "init", "--quiet"])
        for path, text in DOCUMENTS.items():
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_text(text, "utf-8", newline="\n")

    def run(self, command, timeout=600):
        done = subprocess.run(
            command, cwd=self.folder, env=self.env, capture_output=True, timeout=timeout
        )
        shown = (done.stdout + done.stderr).decode("utf-8", "replace")
        ensure(done.returncode == 0, f"{command[-1]}\n{shown}")
        return done.stdout.decode("utf-8", "replace") if command[0] == "git" else shown

    def sh(self, script):
        """Una orden de la guía, como la escribiría quien la sigue."""
        return self.run([git_bash() if WINDOWS else "sh", "-c", self.named(script)])

    def native(self, script):
        script = self.named(script)
        if not WINDOWS:
            return self.run(["sh", "-c", script])
        return self.run(["powershell", "-NoProfile", "-Command", f"{script}\nexit $LASTEXITCODE"])

    def named(self, script):
        return script.replace("miapp", self.name).replace("tu@correo.org", EMAIL)

    @property
    def settings(self):
        lines = (self.folder / "kronrag" / "app.env").read_text("utf-8").splitlines()
        return dict(line.split("=", 1) for line in lines if not line.startswith("#"))

    def api(self, method, path, body=None, raw=False):
        settings = self.settings
        request = urllib.request.Request(
            f"{settings['KRONRAG_URL']}/api/v1{path}",
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {settings['KRONRAG_API_KEY']}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            data = response.read()
        return data if raw else json.loads(data)

    def search(self, query, **more):
        body = {"query": query, "knowledge_base_ids": [self.settings["KRONRAG_BASE"]], **more}
        return self.api("POST", "/search", body)["results"]

    def documents(self):
        base = self.settings["KRONRAG_BASE"]
        items = self.api("GET", f"/knowledge-bases/{base}/documents?limit=200")["items"]
        return {item["external_id"]: item for item in items}

    def wait(self, *names):
        for _ in range(120):
            found = self.documents()
            states = [found[name]["status"] for name in names]
            if "processing" not in states:
                break
            time.sleep(0.5)
        ensure(set(states) == {"ready"}, dict(zip(names, states, strict=True)))

    def questions(self):
        found = {}
        for question, expected in QUESTIONS.items():
            ids = {d["id"]: name for name, d in self.documents().items()}
            results = self.search(question)
            found[question] = [(r["document_id"], r["text"], r["score"]) for r in results]
            names = [ids[r["document_id"]] for r in results[:3]]
            ensure(expected in names, f"«{question}» devuelve {names}")
        return found

    def down(self):
        if (self.folder / "kronrag" / ".env").exists():
            self.native("docker compose -f kronrag/compose.yaml down -v")


def blocks(text):
    """Los bloques de código, por su lenguaje. En Windows, el de PowerShell si lo hay."""

    def find(part, language="bash"):
        for kind, code in re.findall(r"^```(\w+)\n(.*?)^```", text, re.S | re.M):
            if kind == language and part in code:
                return code
        raise SystemExit(f"La guía no tiene un bloque {language} con «{part}».")

    return find


def shell(find, part):
    return find(part, "powershell" if WINDOWS else "bash")


def describe():
    version = "{{.Server.Version}} {{.Server.Os}}/{{.Server.Arch}}"
    docker = subprocess.run(
        ["docker", "version", "--format", version], capture_output=True, text=True, check=True
    )
    print(f"{platform.platform()}, Docker {docker.stdout.strip()}\n\n| Paso | Tiempo |\n|---|---|")


def digest(project):
    shown = project.run(
        ["docker", "image", "inspect", f"{IMAGE}:latest", "--format", "{{json .RepoDigests}}"]
    )
    print(f"\nImagen: `{json.loads(shown)[0]}`", flush=True)


def new(project, own_guide):
    text = (ROOT / "docs" / "agente.md").read_text("utf-8")
    with step("2. Copiar la carpeta"):
        project.native(shell(blocks(text), "init | tar"))
    guide = text if own_guide else (project.folder / "kronrag/agente.md").read_text("utf-8")
    find = blocks(guide)
    load = "sh kronrag/kronrag.sh cargar docs"
    if WINDOWS:
        load = f"powershell -ExecutionPolicy Bypass -File {load[3:].replace('.sh', '.ps1')}"
    ensure(load in guide, f"no dice «{load}»")

    with step("3. Arrancar"):
        shown = project.native(shell(find, "miapp tu@correo.org"))
    settings = project.settings
    ensure("Sin modelo incluido" not in shown, "la imagen no trae el modelo")
    ensure(settings["KRONRAG_API_KEY"] not in shown, "el guion enseña la clave")

    with step("4. Cargar una carpeta"):
        ensure("Hecho: nuevo 3." in (shown := project.native(load)), shown)
    with step("4. Repetir la carga"):
        ensure("Hecho: igual 3." in (shown := project.native(load)), shown)
    with step("4. Cargar por la API"):
        project.sh(find("articulo-7"))
        project.wait("articulo-7")
        ensure(project.documents()["articulo-7"]["title"] == "Envíos", "título estropeado")

    query = find("/api/v1/context")
    with step("5. Pedir contexto"):
        shown = project.sh(f". kronrag/app.env\n{query}")
        ensure("30 días" in shown, shown)
    with step("5. Desde otro contenedor"):
        # El Compose de la guía, con una aplicación que solo pregunta si KronRAG está listo.
        app = "import os, urllib.request as u; u.urlopen(os.environ['KRONRAG_INTERNAL_URL'] + "
        service = f"    image: {IMAGE}\n    entrypoint: [python, -c]\n    command:\n"
        service += f"      - \"{app}'/health/ready')\"\n"
        compose = find("env_file", "yaml").replace("  app:\n", f"  app:\n{service}")
        (project.folder / "compose.yaml").write_text(project.named(compose), "utf-8")
        project.run(["docker", "compose", "-p", f"{project.name}-app", "run", "--rm", "app"])
        project.run(["docker", "compose", "-p", f"{project.name}-app", "down"])

    with step("6. Comprobar"):
        project.sh('. kronrag/app.env\ncurl -fsS "$KRONRAG_URL/health/ready"')
        before = project.questions()
        pending = project.run(["git", "status", "--porcelain", "--untracked-files=all"])
        secrets = [name for name in (".env", "app.env") if f"kronrag/{name}\n" in pending]
        ensure(not secrets, f"Git ve {secrets}")
    with step("7. Parar y volver a arrancar"):
        project.sh("docker compose -f kronrag/compose.yaml stop")
        project.native(shell(find, "miapp tu@correo.org").replace(" miapp tu@correo.org", ""))
        ensure(project.settings == settings, "cambió app.env")
        ensure(project.questions() == before, "responde otra cosa")


def upgrade(project, _):
    kit = project.folder / "kronrag"
    with step("Instalar la 0.2.0 con su kit"):
        kit.mkdir()
        files = ("kronrag.sh", "kronrag.ps1", "preparar.py", ".gitignore")
        for path in ("compose.yaml", *(f"deploy/local/{name}" for name in files)):
            with urllib.request.urlopen(f"{OLD}/{path}", timeout=60) as response:
                (kit / Path(path).name).write_bytes(response.read())
        guide = blocks((ROOT / "docs" / "agente.md").read_text("utf-8"))
        project.native(shell(guide, "miapp tu@correo.org"))
    settings, secrets = project.settings, (kit / ".env").read_bytes()

    with step("Cargarla"):
        base = settings["KRONRAG_BASE"]
        for name in DOCUMENTS:
            project.sh(
                '. kronrag/app.env\ncurl -fsS "$KRONRAG_URL/api/v1/knowledge-bases/'
                '$KRONRAG_BASE/documents" -H "Authorization: Bearer $KRONRAG_API_KEY" '
                f'-F "file=@{name}" -F "external_id={name}"'
            )
        secret = {"external_id": "sueldos", "title": "Sueldos", "text": "El sueldo base sube."}
        secret |= {"allowed_principals": ["ana"], "attributes": {"área": "personas"}}
        project.api("POST", f"/knowledge-bases/{base}/documents/text", secret)
        project.wait(*DOCUMENTS, "sueldos")
    before = project.documents(), project.questions()

    # Lo que dice docs/operacion.md para el kit: repetir ``init`` y arrancar.
    find = blocks((ROOT / "docs" / "agente.md").read_text("utf-8"))
    with step("Actualizar"):
        project.native(shell(find, "init | tar"))
        project.native(shell(find, "miapp tu@correo.org").replace(" miapp tu@correo.org", ""))
    with step("Comprobar que no falta nada"):
        ensure(f"{IMAGE}:0.2.0" not in (kit / "compose.yaml").read_text("utf-8"), "no cambió")
        ensure(project.settings == settings, "cambió app.env")
        ensure((kit / ".env").read_bytes() == secrets, "cambió .env")
        after = project.documents(), project.questions()
        for name, document in before[0].items():
            now = {key: after[0][name][key] for key in document}
            ensure(now == document, f"{name}: {document} y ahora {now}")
        ensure(after[1] == before[1], "responde otra cosa")
        for name, text in DOCUMENTS.items():
            data = project.api("GET", f"/documents/{after[0][name]['id']}/file", raw=True)
            ensure(data == text.encode(), f"el original de {name} no es el mismo")
        ids = [r["document_id"] for r in project.search("sueldo base")]
        ensure(after[0]["sueldos"]["id"] not in ids, "se ve un documento restringido")
        ids = [r["document_id"] for r in project.search("sueldo base", principals=["ana"])]
        ensure(after[0]["sueldos"]["id"] in ids, "quien puede verlo ya no lo encuentra")
        project.sh("docker compose -f kronrag/compose.yaml exec -T kronrag kronrag verify")


def main():
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("what", choices=["new", "upgrade"])
    parser.add_argument("--port", type=int)
    parser.add_argument("--guide", action="store_true", help="la guía de este repositorio")
    options = parser.parse_args()
    port = options.port or {"new": 8060, "upgrade": 8070}[options.what]
    describe()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        # Con un espacio, como tantas carpetas de verdad.
        project = Project(Path(folder) / "mi proyecto", f"guia-{uuid.uuid4().hex[:6]}", port)
        try:
            {"new": new, "upgrade": upgrade}[options.what](project, options.guide)
            digest(project)
        finally:
            project.down()


if __name__ == "__main__":
    main()
