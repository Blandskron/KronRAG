"""KronRAG con un KronIAM real, en un contenedor propio (T4-04).

    KRONRAG_TEST_KRONIAM=blandskron/kroniam:1.0.1 uv run pytest tests/test_kroniam.py

La persona entra por el formulario, da su permiso y la aplicación canjea el código con PKCE.
"""

import base64
import hashlib
import os
import re
import secrets
import socket
import subprocess
import time
import uuid
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest

from kronrag.access import identity

IMAGE = os.environ.get("KRONRAG_TEST_KRONIAM", "")
pytestmark = [
    pytest.mark.kroniam,
    pytest.mark.skipif(not IMAGE, reason="Falta KRONRAG_TEST_KRONIAM"),
]

HEADER = "X-KronRAG-User-Token"
EMAIL = "ada@example.org"  # El mismo que en ``SETUP``.
AUDIENCE = "https://buscador.example.org"
CALLBACK = "http://localhost:9/callback"
MANIFEST = """
code = "{code}"
name = "{code}"
resource = "{resource}"

[[roles]]
code = "ventas"
name = "Ventas"

[[clients]]
name = "web"
kind = "web"
redirect_uris = ["http://localhost:9/callback"]
secret_file = "{code}-web.secret"

[[clients]]
name = "api"
kind = "api"
secret_file = "{code}-api.secret"
"""
# De una vez: cada orden de KronIAM arranca Django entero. No hay ninguna para conceder un rol,
# así que se hace como la consola, con sus propios servicios.
SETUP = """
import sys
from django.core.management import call_command
from accounts.models import User
from applications import roles
from applications.models import Application, ApplicationRole, Client
from organizations.models import Organization

def command(*arguments):
    call_command(*arguments, stdout=sys.stderr)

command("create_owner", "--email=ada@example.org", "--name=Ada", "--password-file=/tmp/p")
for code in ("buscador", "otra"):
    command("register_application", f"/tmp/{code}.toml")
ada, home = User.objects.get(), Organization.objects.get()
app = Application.objects.across_organizations().get(code="buscador")
role = ApplicationRole.objects.get(application=app, code="ventas")
roles.grant(ada, role, ada, home)
print("sub", ada.pk)
print("tenant", home.pk)
for client in Client.objects.select_related("application"):
    name = f"{client.application.code}-{client.name}"
    print(name, client.client_id, open(f"/tmp/{name}.secret").read().strip())
"""


def docker(*arguments, stdin=""):
    done = subprocess.run(
        ["docker", *arguments], input=stdin, capture_output=True, encoding="utf-8", timeout=120
    )
    assert done.returncode == 0, done.stderr
    return done.stdout + (done.stderr if arguments[0] == "logs" else "")


class KronIAM:
    def __init__(self, name, port):
        self.name = name
        self.url = f"http://localhost:{port}"
        self.password = secrets.token_urlsafe(24)

    def run(self, *arguments, stdin=""):
        return docker("exec", "-i", self.name, *arguments, stdin=stdin)

    def sign_in(self, code, resource=AUDIENCE):
        """El token de acceso de la persona, como lo obtiene una aplicación web."""
        client, secret = self.clients[f"{code}-web"]
        verifier = secrets.token_urlsafe(48)
        digest = hashlib.sha256(verifier.encode()).digest()
        query = {
            "client_id": client,
            "response_type": "code",
            "redirect_uri": CALLBACK,
            "scope": "openid roles",
            "state": "s",
            "nonce": "n",
            "code_challenge": base64.urlsafe_b64encode(digest).decode().rstrip("="),
            "code_challenge_method": "S256",
        }
        if resource:
            query["resource"] = resource
        with httpx.Client(base_url=self.url, timeout=30, trust_env=False) as browser:
            page = self._follow(browser, browser.get(f"/oauth/authorize?{urlencode(query)}"))
            if "/login/" in str(page.url):
                fields = {"email": EMAIL, "password": self.password}
                page = self._follow(browser, self._submit(browser, page, fields))
            if CALLBACK not in str(page.headers.get("location", "")):
                page = self._follow(browser, self._submit(browser, page, {"decision": "allow"}))
            place = page.headers.get("location") or re.search(
                rf"{re.escape(CALLBACK)}\?[^\"'<\s]+", page.text
            )[0].replace("&amp;", "&")
            code = parse_qs(urlsplit(place).query)["code"][0]
            answer = browser.post(
                "/oauth/token",
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": CALLBACK,
                    "code_verifier": verifier,
                },
                auth=(client, secret),
            )
        assert answer.status_code == 200, answer.text
        return answer.json()["access_token"]

    @staticmethod
    def _follow(browser, page):
        while page.is_redirect and not page.headers["location"].startswith(CALLBACK):
            page = browser.get(page.url.join(page.headers["location"]))
        return page

    @staticmethod
    def _submit(browser, page, fields):
        hidden = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', page.text))
        hidden = {name: value.replace("&amp;", "&") for name, value in hidden.items()}
        return browser.post(str(page.url), data={**hidden, **fields})


@pytest.fixture(scope="module")
def kroniam():
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    found = KronIAM(f"kronrag-test-kroniam-{uuid.uuid4().hex[:8]}", port)
    docker(
        "run", "--detach", "--name", found.name, f"--publish=127.0.0.1:{port}:8000",
        f"--env=KRONIAM_PUBLIC_URL={found.url}", IMAGE,
    )  # fmt: skip
    try:
        limit = time.monotonic() + 120
        health = ("inspect", "--format", "{{.State.Status}} {{.State.Health.Status}}", found.name)
        while (state := docker(*health).split()) != ["running", "healthy"]:
            assert state[0] == "running", docker("logs", found.name)
            assert time.monotonic() < limit, "KronIAM no arranca a tiempo."
            time.sleep(1)
        found.run("sh", "-c", "cat > /tmp/p", stdin=found.password)
        for code, resource in (("buscador", AUDIENCE), ("otra", "https://otra.example.org")):
            manifest = MANIFEST.format(code=code, resource=resource)
            found.run("sh", "-c", f"cat > /tmp/{code}.toml", stdin=manifest)
        facts = found.run("kroniam", "shell", "--no-imports", "-c", SETUP)
        lines = [line.split() for line in facts.strip().splitlines()]
        found.sub, found.tenant = lines[0][1], lines[1][1]
        found.clients = {name: (client, secret) for name, client, secret in lines[2:]}
        yield found
    finally:
        docker("rm", "--force", "--volumes", found.name)


@pytest.fixture
def base(api, kroniam, work):
    identity.forget()
    client, secret = kroniam.clients["buscador-api"]
    body = {
        "name": "KronIAM",
        "issuer": kroniam.url,
        "client_id": client,
        "client_secret": secret,
        "audience": AUDIENCE,
        "tenant": kroniam.tenant,
    }
    source = api("POST", "/identities", 201, json=body)["id"]
    assert api("POST", f"/identities/{source}/test") == {"ok": True}
    base = api.base(identity_id=source)
    for title, principals in {
        "general": None,
        "suyo": [f"user:{kroniam.sub}"],
        "ventas": ["role:ventas"],
        "ajeno": ["user:otra", "role:rrhh"],
    }.items():
        api.text(base, f"Oficina {title}.", title=title, allowed_principals=principals)
    work()
    return base


def ask(api, base, token=None, expect=200, **options):
    headers = {HEADER: token} if token else {}
    body = {"query": "oficina", "knowledge_base_ids": [base], **options}
    return api("POST", "/search", expect, json=body, headers=headers)


def test_a_person_sees_what_is_theirs(api, base, kroniam):
    token = kroniam.sign_in("buscador")
    found = {result["title"] for result in ask(api, base, token)["results"]}
    assert found == {"general", "suyo", "ventas"}
    assert ask(api, base, token, 422, principals=["role:rrhh"])["code"] == "principals_not_allowed"
    # Al revocarlo deja de valer, en cuanto se vuelve a preguntar.
    client, secret = kroniam.clients["buscador-web"]
    revoked = httpx.post(
        f"{kroniam.url}/oauth/revoke", data={"token": token}, auth=(client, secret), trust_env=False
    )
    assert revoked.status_code == 200
    identity.forget()
    assert ask(api, base, token, 401)["code"] == "invalid_user_token"


def test_without_a_valid_token(api, base, kroniam):
    assert ask(api, base, expect=401)["code"] == "user_token_required"
    assert ask(api, base, "inventado", 401)["code"] == "invalid_user_token"
    # De la misma persona, pero pedido para otra aplicación, o sin decir para cuál.
    other = kroniam.sign_in("otra", "https://otra.example.org")
    assert ask(api, base, other, 401)["code"] == "invalid_user_token"
    assert ask(api, base, kroniam.sign_in("buscador", ""), 401)["code"] == "invalid_user_token"


def test_another_organization_is_refused(api, base, kroniam, work):
    client, secret = kroniam.clients["buscador-api"]
    body = {
        "name": "Otra empresa",
        "issuer": kroniam.url,
        "client_id": client,
        "client_secret": secret,
        "audience": AUDIENCE,
        "tenant": str(uuid.uuid4()),
    }
    source = api("POST", "/identities", 201, json=body)["id"]
    other = api.base("Otra", identity_id=source)
    assert ask(api, other, kroniam.sign_in("buscador"), 401)["code"] == "invalid_user_token"
