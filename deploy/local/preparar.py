"""Deja KronRAG listo para un proyecto. Se ejecuta dentro del contenedor, por su API.

Lo llaman kronrag.sh y kronrag.ps1. Por la salida estándar da solo app.env; los mensajes van por
la de errores. Usa el modelo incluido y, si la imagen no lo trae, busca por palabras.
"""

import json
import os
import re
import secrets
import subprocess
import sys
import urllib.error
import urllib.request

API = "http://127.0.0.1:8060/api/v1"
SCOPES = ["search", "answers", "documents:read", "documents:write"]


def say(message):
    print(message, file=sys.stderr)


class Session:
    def __init__(self, **headers):
        self.headers = headers

    def __call__(self, method, path, body=None):
        request = urllib.request.Request(
            API + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json", **self.headers},
        )
        with urllib.request.urlopen(request, timeout=120) as response:
            if cookie := response.headers.get("Set-Cookie"):
                self.headers["Cookie"] = cookie.partition(";")[0]
            return json.loads(response.read() or b"null")


def included_model(call):
    """El identificador del modelo incluido, o ``None`` si esta imagen no lo trae."""
    model = {"name": "Modelo incluido", "kind": "embedding", "base_url": "builtin"}
    model |= {"model": "multilingual-e5-small", "boundary": "local"}
    try:
        created = call("POST", "/connections", model)["id"]
        call("POST", f"/connections/{created}/test")
    except urllib.error.HTTPError as error:
        code = json.load(error).get("code")
        say(f"Sin modelo incluido ({code}): la base busca por palabras, no por significado.")
        return None
    return created


def install(project, email):
    shown = subprocess.run(["kronrag", "setup-code"], capture_output=True, text=True, check=True)
    code = re.search(r"#/setup/(\S+)", shown.stdout)[1]
    call = Session(**{"X-KronRAG-Console": "1"})
    # Una contraseña al azar que nadie ve: quien administra pone la suya después.
    owner = {"code": code, "organization": project, "name": "Administración", "email": email}
    call("POST", "/setup", {**owner, "password": secrets.token_urlsafe(32)})
    base = call("POST", "/knowledge-bases", {"name": project, "embedding_id": included_model(call)})
    key = {"name": project, "scopes": SCOPES, "knowledge_base_ids": [base["id"]]}
    secret = call("POST", "/api-keys", key)["secret"]
    call("DELETE", "/session")
    say("Para entrar en la consola, elige tu contraseña en esta carpeta:")
    say(f"  docker compose exec kronrag kronrag set-password {email}")
    return secret, base["id"]


def main(project="", email=""):
    key, base = os.environ.get("KRONRAG_API_KEY"), os.environ.get("KRONRAG_BASE")
    if key and base:
        try:
            Session(Authorization=f"Bearer {key}")("GET", f"/knowledge-bases/{base}")
        except urllib.error.HTTPError as error:
            raise SystemExit(
                f"La clave o la base de app.env ya no valen ({error.code})."
            ) from error
    elif Session()("GET", "/setup")["needed"]:
        if not (project and email):
            raise SystemExit("La primera vez, indica el proyecto y el correo de quien administra.")
        key, base = install(project, email)
    else:
        raise SystemExit(
            "KronRAG ya tiene propietario y falta app.env. Crea una clave en la consola, en "
            "«Claves de API», y escribe app.env con KRONRAG_API_KEY y KRONRAG_BASE."
        )
    print("# Lo escribe kronrag.sh o kronrag.ps1. Lleva secretos: no lo subas a Git.")
    print(f"KRONRAG_URL={os.environ['KRONRAG_PUBLIC_URL']}")
    print("KRONRAG_INTERNAL_URL=http://kronrag:8060")
    print(f"KRONRAG_API_KEY={key}")
    print(f"KRONRAG_BASE={base}")


main(*sys.argv[1:])
