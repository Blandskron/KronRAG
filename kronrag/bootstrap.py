"""Instalación del kit, delegando el alta declarativa al mismo motor que aplica manifiestos."""

import os
import re
import secrets
import subprocess
import sys

from kronrag.apply import API, ApplyError, Manifest, Snapshot, execute, plan, show

URL = "http://127.0.0.1:8060"
SCOPES = ["search", "answers", "documents:read", "documents:write"]


def say(message: str) -> None:
    print(message, file=sys.stderr)


def install(project: str, email: str) -> tuple[str, str]:
    result = subprocess.run(
        [sys.executable, "-m", "kronrag.cli", "setup-code"],
        capture_output=True,
        text=True,
        check=True,
    )
    match = re.search(r"#/setup/(\S+)", result.stdout)
    if match is None:
        raise ApplyError("No se pudo crear el código de instalación.")
    api = API(URL, {"X-KronRAG-Console": "1"})
    try:
        api(
            "POST",
            "/setup",
            {
                "code": match[1],
                "organization": project,
                "name": "Administración",
                "email": email,
                "password": secrets.token_urlsafe(32),
            },
        )
        # La sesión se usa exclusivamente contra el loopback del contenedor.
        # También vale si la URL pública exige una cookie Secure.
        token = api.http.cookies.get("kronrag_session")
        if not token:
            raise ApplyError("El alta no devolvió la sesión de administración.")
        api.http.headers["Cookie"] = f"kronrag_session={token}"
        included = Manifest.model_validate(
            {
                "version": 1,
                "connections": [
                    {
                        "name": "Modelo incluido",
                        "kind": "embedding",
                        "base_url": "builtin",
                        "model": "multilingual-e5-small",
                        "boundary": "local",
                    }
                ],
            }
        )

        def refuse(*_: str) -> None:
            raise ApplyError("El plan del modelo no crea claves.")

        # Se comprueba el modelo incluido antes de declararlo en la base. Una
        # imagen sin el modelo puede funcionar por palabras, como el kit anterior.
        state = Snapshot.read(api)
        steps = plan(included, state)
        show(steps, say)
        embedding = None
        try:
            execute(included, state, steps, api, refuse)
            embedding = "Modelo incluido"
        except ApplyError:
            say("Sin modelo incluido: la base busca por palabras, no por significado.")
        manifest = Manifest.model_validate(
            {
                "version": 1,
                "bases": [{"name": project, "embedding": embedding}],
                "keys": [{"name": project, "scopes": SCOPES, "bases": [project]}],
            }
        )
        generated: list[str] = []

        def sink(_identifier: str, _key_id: str, secret: str) -> None:
            generated.append(secret)

        state = Snapshot.read(api)
        steps = plan(manifest, state)
        show(steps, say)
        execute(manifest, state, steps, api, sink)
        if len(generated) != 1:
            raise ApplyError("El alta no devolvió una clave de aplicación nueva.")
        api("DELETE", "/session", None)
        say("Para entrar en la consola, elige tu contraseña en esta carpeta:")
        say(f"  docker compose exec kronrag kronrag set-password {email}")
        return generated[0], state.bases[project]["id"]
    finally:
        api.close()


def main(project: str = "", email: str = "") -> None:
    key, base = os.environ.get("KRONRAG_API_KEY"), os.environ.get("KRONRAG_BASE")
    if key and base:
        api = API(URL, {"Authorization": f"Bearer {key}"})
        try:
            api("GET", f"/knowledge-bases/{base}", None)
        except ApplyError:
            raise SystemExit("La clave o base de app.env ya no valen.") from None
        finally:
            api.close()
    else:
        api = API(URL, {})
        try:
            needed = api("GET", "/setup", None)["needed"]
        finally:
            api.close()
        if not needed:
            raise SystemExit(
                "KronRAG ya tiene propietario y falta app.env. Crea una clave en la consola."
            )
        if not (project and email):
            raise SystemExit("La primera vez, indica el proyecto y el correo de quien administra.")
        key, base = install(project, email)
    print("# Lo escribe kronrag.sh o kronrag.ps1. Lleva secretos: no lo subas a Git.")
    print(f"KRONRAG_URL={os.environ['KRONRAG_PUBLIC_URL']}")
    print("KRONRAG_INTERNAL_URL=http://kronrag:8060")
    print(f"KRONRAG_API_KEY={key}")
    print(f"KRONRAG_BASE={base}")
