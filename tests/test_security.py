"""Aislamiento, permisos, red y secretos."""

import json
import re
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from conftest import PASSWORD

CONSOLE = {"X-KronRAG-Console": "1"}
PUBLIC = {
    ("GET", "/api/v1/setup"),
    ("POST", "/api/v1/setup"),
    ("POST", "/api/v1/session"),
    ("DELETE", "/api/v1/session"),
}


def _operations(client):
    schema = client.get("/api/v1/openapi.json").json()
    for path, methods in schema["paths"].items():
        for method in methods:
            yield method.upper(), path


def test_every_route_needs_a_credential(client):
    checked = 0
    for method, path in _operations(client):
        if (method, path) in PUBLIC:
            continue
        concrete = re.sub(r"\{\w+\}", str(uuid.uuid4()), path)
        response = client.request(method, concrete, json={})
        assert response.status_code == 401, (method, path)
        assert response.headers["content-type"] == "application/problem+json"
        checked += 1
    assert checked > 25


def test_organizations_do_not_see_each_other(organization, provider, work):
    """Recorre todas las rutas con identificadores de otra organización."""
    victim, attacker = organization("Victima"), organization("Atacante")
    connection = victim.connection(provider)
    base = victim.base(embedding_id=connection)
    document = victim.text(base, "Dato de la víctima.", external_id="victima")["document"]["id"]
    work()
    key = victim("GET", "/api-keys")["items"][0]["id"]
    job = victim("GET", "/jobs")["items"][0]["id"]
    case = {"query": "dato", "relevant": [document]}
    path = f"/knowledge-bases/{base}/evaluation-sets"
    questions = victim("POST", path, 201, json={"name": "x", "cases": [case]})["id"]
    run = victim("POST", f"/evaluation-sets/{questions}/runs", 202, json={})["id"]
    body = {
        "name": "KronIAM",
        "issuer": "http://127.0.0.1:9",
        "client_id": "api",
        "client_secret": "secreto",
        "audience": "https://api.example.org",
        "tenant": "t",
    }
    source = victim("POST", "/identities", 201, json=body)["id"]
    foreign = {
        "identity_id": source,
        "set_id": questions,
        "run_id": run,
        "number": "1",
        "base_id": base,
        "document_id": document,
        "connection_id": connection,
        "key_id": key,
        "job_id": job,
    }
    bodies = {
        ("PUT", "key"): {"api_key": "x"},
        ("PUT", "secret"): {"client_secret": "x"},
        ("PATCH", "knowledge-bases"): {"name": "robada"},
        ("PATCH", "documents"): {"title": "robado"},
        ("POST", "text"): {"text": "intruso"},
        ("POST", "url"): {"url": "http://example.com/"},
        ("POST", "evaluation-sets"): {"name": "x", "cases": [case]},
        ("POST", "versions"): {"cases": [case]},
        ("POST", "runs"): {},
    }
    checked = 0
    for method, path in _operations(attacker.client):
        names = re.findall(r"\{(\w+)\}", path)
        if not names:
            continue
        concrete = path
        for name in names:
            concrete = concrete.replace(f"{{{name}}}", foreign[name])
        options = {}
        for (verb, word), body in bodies.items():
            if verb == method and word in path:
                options = {"json": body}
        if path.endswith("/documents") and method == "POST":
            options = {"files": {"file": ("a.txt", b"intruso")}}
        if path.endswith("/documents") and method == "PATCH":
            options = {"json": {"items": [{"external_id": "victima", "attributes": {"x": 1}}]}}
        if path.endswith("/documents") and method == "DELETE":
            options = {"params": {"external_id": "x", "source_version": 1}}
        if path.endswith("/quota"):
            options = {"json": {}}
        if path.endswith("/comparison"):
            options = {"params": {"baseline": run}}
        attacker(method, concrete.removeprefix("/api/v1"), 404, **options)
        checked += 1
    assert checked >= 18
    for path in ("/knowledge-bases", "/connections", "/identities", "/jobs"):
        assert attacker("GET", path)["items"] == []
    assert len(attacker("GET", "/api-keys")["items"]) == 1
    query = {"query": "víctima", "knowledge_base_ids": [base]}
    for path in ("/search", "/context", "/answers"):
        attacker("POST", path, 404, json=query)
    # Tampoco al crear algo propio que apunte a lo ajeno.
    attacker("POST", "/knowledge-bases", 404, json={"name": "x", "embedding_id": connection})
    attacker("POST", "/knowledge-bases", 404, json={"name": "x", "identity_id": source})
    body = {"name": "x", "scopes": ["search"], "knowledge_base_ids": [base]}
    attacker("POST", "/api-keys", 404, json=body)
    mine = attacker.base()
    body = {"query": "víctima", "knowledge_base_ids": [mine], "document_ids": [document]}
    assert attacker("POST", "/search", json=body)["results"] == []
    assert victim.search(base, "víctima")


def test_restricted_documents_need_a_principal(api, provider, work):
    base = api.base(embedding_id=api.connection(provider))
    api.text(base, "Salarios de dirección: confidencial.", allowed_principals=["grupo:rrhh"])
    api.text(base, "Horario de la oficina: de nueve a seis.")
    work()
    for mode in ("lexical", "semantic", "hybrid"):
        options = {"retrieval": {"mode": mode}}
        texts = [r["text"] for r in api.search(base, "salarios dirección", **options)]
        assert not any("Salarios" in text for text in texts), mode
        wrong = api.search(base, "salarios", principals=["grupo:ventas"], **options)
        assert not any("Salarios" in r["text"] for r in wrong), mode
        right = api.search(base, "salarios", principals=["x", "grupo:rrhh"], **options)
        assert any("Salarios" in r["text"] for r in right), mode


def test_term_statistics_do_not_reveal_restricted_documents(api, work):
    base = api.base()
    api.text(base, "alfa beta gamma")
    work()
    before = api.search(base, "alfa")[0]["signals"]["lexical"]["score"]
    for n in range(5):
        api.text(base, f"alfa secreto número {n}", allowed_principals=["otra"])
    work()
    assert api.search(base, "alfa")[0]["signals"]["lexical"]["score"] == before


def test_permission_change_is_immediate(api, work):
    base = api.base()
    document = api.text(base, "Un aviso interno.")["document"]["id"]
    work()
    assert api.search(base, "aviso")
    api("PATCH", f"/documents/{document}", json={"allowed_principals": ["ana"]})
    assert api.search(base, "aviso") == []
    api("PATCH", f"/documents/{document}", json={"allowed_principals": None})
    assert api.search(base, "aviso")
    api("PATCH", f"/documents/{document}", 422, json={"allowed_principals": []})


@pytest.fixture(params=["file", "text", "url"])
def load(request, api, monkeypatch):
    """Cada forma de cargar, con el mismo ``external_id``. Lo que no se pasa no se envía."""
    from kronrag.ingestion import documents

    def file(base, text, expect, **fields):
        sent = {name: json.dumps(value) for name, value in fields.items()}
        return api.file(base, "nota.txt", text.encode(), expect, external_id="nota", **sent)

    def write(base, text, expect, **fields):
        return api.text(base, text, expect, external_id="nota", **fields)

    def url(base, text, expect, **fields):
        page = documents.Incoming(data=text.encode(), filename="nota.txt", source="url")
        monkeypatch.setattr(documents, "download", lambda _: page)
        body = {"url": "https://example.org/nota.txt", "external_id": "nota", **fields}
        return api("POST", f"/knowledge-bases/{base}/documents/url", expect, json=body)

    return {"file": file, "text": write, "url": url}[request.param]


def test_loading_again_keeps_what_is_not_sent(api, work, load):
    base = api.base()
    access = {"allowed_principals": ["ana"], "attributes": {"área": "personas"}}
    load(base, "Salario de diez.", 202, **access)
    work()
    # Con otro contenido y con el mismo: ninguna de las dos recargas dice nada de permisos.
    for text, expect in (("Salario de veinte.", 202), ("Salario de veinte.", 200)):
        document = load(base, text, expect)["document"]
        assert {name: document[name] for name in access} == access
        work()
        assert api.search(base, "salario") == []
        assert len(api.search(base, "salario", principals=["ana"])) == 1
    # Uno no arrastra al otro.
    document = load(base, "Salario de veinte.", 200, attributes={"n": 1})["document"]
    assert (document["attributes"], document["allowed_principals"]) == ({"n": 1}, ["ana"])
    document = load(base, "Salario de treinta.", 202, allowed_principals=["eva"])["document"]
    assert (document["attributes"], document["allowed_principals"]) == ({"n": 1}, ["eva"])
    work()
    assert api.search(base, "salario", principals=["ana"]) == []


def test_access_and_attributes_are_removed_only_on_request(api, work, load):
    base = api.base()
    load(base, "Salario de diez.", 202, allowed_principals=["ana"], attributes={"n": 1})
    load(base, "Salario de diez.", 422, allowed_principals=[])
    work()
    assert api.search(base, "salario") == []
    document = load(base, "Salario de diez.", 200, allowed_principals=None, attributes={})
    assert document["document"]["allowed_principals"] is None
    assert document["document"]["attributes"] == {}
    assert len(api.search(base, "salario")) == 1


def test_an_empty_form_field_does_not_open_a_document(api, work):
    base = api.base()
    api.file(base, "a.txt", b"Salario.", external_id="a", allowed_principals='["ana"]')
    sent = {"external_id": "a", "allowed_principals": "", "attributes": ""}
    document = api.file(base, "a.txt", b"Salario nuevo.", **sent)["document"]
    assert document["allowed_principals"] == ["ana"]
    work()
    assert api.search(base, "salario") == []


def test_scopes_and_restricted_keys(api, work):
    one, two = api.base("Una"), api.base("Otra")
    api.text(two, "Contenido de la otra base.")
    work()
    search = api.key_with("search")
    assert search.search(two, "contenido")
    search("GET", "/knowledge-bases", 403)
    search("POST", "/knowledge-bases", 403, json={"name": "x"})
    body = {"query": "x", "knowledge_base_ids": [two]}
    assert search("POST", "/answers", 403, json=body)["code"] == "missing_scope"

    limited = api.key_with("search", "documents:read", "admin", knowledge_base_ids=[one])
    assert [b["id"] for b in limited("GET", "/knowledge-bases")["items"]] == [one]
    limited("POST", "/search", 404, json=body)
    limited("GET", f"/knowledge-bases/{two}/documents", 404)
    assert limited("GET", "/jobs")["items"] == []
    # Una clave limitada no se fabrica otra sin límites.
    new = {"name": "x", "scopes": ["search"]}
    assert limited("POST", "/api-keys", 403, json=new)["code"] == "restricted_key"
    admin = api.key_with("admin")
    admin("POST", "/api-keys", 403, json={"name": "x", "scopes": ["search"]})


def test_expired_and_revoked_keys(api):
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    body = {"name": "x", "scopes": ["search"], "expires_at": past}
    api("POST", "/api-keys", 422, json=body)
    created = api("POST", "/api-keys", 201, json={"name": "x", "scopes": ["documents:read"]})
    other = type(api)(api.client, created["secret"])
    other("GET", "/knowledge-bases")
    api("DELETE", f"/api-keys/{created['id']}", 204)
    assert other("GET", "/knowledge-bases", 401)["code"] == "invalid_api_key"
    assert created["secret"] not in json.dumps(api("GET", "/api-keys"))


def test_first_owner_is_created_once(client):
    from kronrag.access import services
    from kronrag.core.db import transaction

    with transaction() as session:
        code = services.new_setup_code(session)
    body = {
        "code": "malo",
        "organization": "Acme",
        "name": "Ada",
        "email": "Ada@Example.com",
        "password": PASSWORD,
    }
    assert client.get("/api/v1/setup").json() == {"needed": True}
    assert client.post("/api/v1/setup", json=body).status_code == 403
    weak = client.post("/api/v1/setup", json={**body, "code": code, "password": "corta"})
    assert weak.json()["code"] == "weak_password"
    created = client.post("/api/v1/setup", json={**body, "code": code})
    assert created.status_code == 204
    cookie = created.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=strict" in cookie
    assert client.post("/api/v1/setup", json={**body, "code": code}).status_code == 409

    # Con la cookie, cambiar algo exige una cabecera que otro sitio no puede poner.
    new = {"name": "Base"}
    assert client.post("/api/v1/knowledge-bases", json=new).json()["code"] == "csrf"
    assert client.post("/api/v1/knowledge-bases", json=new, headers=CONSOLE).status_code == 201
    client.delete("/api/v1/session")
    assert client.get("/api/v1/me").status_code == 401
    login = {"email": "ada@example.com", "password": PASSWORD}
    assert client.post("/api/v1/session", json=login).status_code == 204
    assert client.get("/api/v1/me").json()["organization"] == "Acme"


def test_login_attempts_are_limited(api, client):
    login = {"email": "acme@example.com", "password": "incorrecta"}
    codes = [client.post("/api/v1/session", json=login).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]
    unknown = client.post("/api/v1/session", json={**login, "email": "nadie@example.com"})
    assert unknown.json()["code"] == "bad_credentials"


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://localhost:5432/",
        "http://10.0.0.1/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://[64:ff9b::7f00:1]/",
        "http://169.254.169.254/latest/meta-data/",
        "http://0.0.0.0/",
        "http://2130706433/",
        "http://user:pass@example.com/",
        "file:///etc/passwd",
        "ftp://example.com/",
    ],
)
def test_urls_cannot_reach_private_networks(api, url):
    base = api.base()
    refused = api("POST", f"/knowledge-bases/{base}/documents/url", 422, json={"url": url})
    assert refused["code"] in ("blocked_address", "unresolved")


def test_provider_allowlist_does_not_open_sources(api, provider):
    # El proveedor simulado está en 127.0.0.1, permitido solo para modelos.
    api.connection(provider)
    base = api.base()
    body = {"url": provider.url}
    refused = api("POST", f"/knowledge-bases/{base}/documents/url", 422, json=body)
    assert "KRONRAG_PRIVATE_SOURCES" in refused["detail"]


def test_metadata_is_blocked_even_if_allowed(monkeypatch):
    from kronrag.core import net
    from kronrag.core.config import settings
    from kronrag.core.errors import BlockedAddress

    monkeypatch.setattr(settings(), "private_providers", frozenset({"169.254.169.254"}))
    with pytest.raises(BlockedAddress, match="nunca"):
        net.resolve(httpx.URL("http://169.254.169.254/"), "provider")


def test_mixed_dns_answers_are_refused(monkeypatch):
    from kronrag.core import net
    from kronrag.core.errors import BlockedAddress

    answers = [(2, 1, 6, "", ("93.184.216.34", 80)), (2, 1, 6, "", ("192.168.1.10", 80))]
    monkeypatch.setattr(net.socket, "getaddrinfo", lambda *_, **__: answers)
    with pytest.raises(BlockedAddress):
        net.resolve(httpx.URL("http://rebind.example/"), "source")


def test_url_document_and_redirects(api, work, monkeypatch):
    """Descarga de un servidor local, autorizado; una redirección a otro sitio, no."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from kronrag.core.config import settings

    class Site(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path == "/interno":
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.2:1/")
                self.end_headers()
                return
            data = b"<title>Ayuda</title><p>Horario de atenci\xc3\xb3n.</p>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(data)

    server = HTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        host = f"127.0.0.1:{server.server_port}"
        monkeypatch.setattr(settings(), "private_sources", frozenset({host}))
        base = api.base()
        path = f"/knowledge-bases/{base}/documents/url"
        first = api("POST", path, 202, json={"url": f"http://{host}/ayuda"})
        work()
        found = api.search(base, "horario")[0]
        assert found["title"] == "Ayuda"
        assert found["source_uri"] == f"http://{host}/ayuda"
        again = api("POST", path, 200, json={"url": f"http://{host}/ayuda"})
        assert again["document"]["id"] == first["document"]["id"]
        refused = api("POST", path, 422, json={"url": f"http://{host}/interno"})
        assert refused["code"] == "blocked_address"
    finally:
        server.shutdown()
        server.server_close()


def test_secrets_never_come_back(api, provider, client, caplog):
    secret = "sk-credencial-muy-secreta"
    connection = api.connection(provider, api_key=secret)
    assert provider.keys[-1] == f"Bearer {secret}"
    listed = json.dumps(api("GET", "/connections"))
    assert secret not in listed
    assert '"has_key": true' in listed
    assert secret not in json.dumps(api("GET", "/audit"))
    # El texto del proveedor puede llevar datos de la cuenta: no se reenvía.
    provider.failures = [401]
    failed = api("POST", f"/connections/{connection}/test", 502)
    assert "cuenta-secreta" not in json.dumps(failed)
    # Un error de validación no devuelve lo recibido.
    bad = client.post("/api/v1/session", json={"email": "a", "password": secret, "otro": secret})
    assert bad.status_code == 422
    assert secret not in bad.text
    assert secret not in caplog.text


def test_credentials_are_bound_to_their_row(database):
    from kronrag.core import crypto

    data = crypto.encrypt("secreto", context="connection:1")
    assert crypto.decrypt(data, context="connection:1") == "secreto"
    with pytest.raises(crypto.KeyProblem):
        crypto.decrypt(data, context="connection:2")


def test_another_master_key_is_refused(database, monkeypatch, tmp_path):
    from kronrag.cli import _migrate
    from kronrag.core.config import settings

    monkeypatch.setattr(settings(), "master_key_file", tmp_path / "otra.key")
    with pytest.raises(SystemExit, match="no es la de esta base"):
        _migrate()
    assert not (tmp_path / "otra.key").exists()


def test_large_requests_are_refused(api, monkeypatch):
    from kronrag.core.config import settings

    base = api.base()
    monkeypatch.setattr(settings(), "max_upload_mb", 1)
    just_over = api.file(base, "a.txt", b"a" * (1024 * 1024 + 1), 413)
    assert just_over["code"] == "too_large"
    assert api.file(base, "a.txt", b"a" * (3 * 1024 * 1024), 413)["code"] == "too_large"


def test_downloads_are_never_rendered(api, work):
    base = api.base()
    document = api.file(base, "a.html", b"<script>alert(1)</script><p>Hola</p>")["document"]["id"]
    work()
    response = api("GET", f"/documents/{document}/file")
    assert response.headers["content-disposition"].startswith("attachment")
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_metrics_need_a_token(client, monkeypatch):
    from pydantic import SecretStr

    from kronrag.core.config import settings

    assert client.get("/metrics").status_code == 404
    monkeypatch.setattr(settings(), "metrics_token", SecretStr("abc"))
    assert client.get("/metrics").status_code == 401
    shown = client.get("/metrics", headers={"Authorization": "Bearer abc"})
    assert "kronrag_http_seconds" in shown.text


def test_database_errors_do_not_log_content(database):
    """PostgreSQL y SQLAlchemy citan en el error los valores de la sentencia."""
    import logging
    import sys

    from sqlalchemy import text

    from kronrag.core.db import transaction
    from kronrag.core.logs import JsonFormatter

    # Fuera del «try»: el registro sí lleva las líneas de código por las que pasa.
    content = {"v": "RUT 76.543.210-K"}
    try:
        with transaction() as session:
            session.execute(text("SELECT CAST(:v AS uuid)"), content)
    except Exception as error:
        try:
            raise RuntimeError("falló") from error
        except RuntimeError:
            record = logging.LogRecord("x", logging.ERROR, "", 0, "Falló", None, sys.exc_info())
    line = JsonFormatter().format(record)
    assert "76.543" not in line
    assert "SQLSTATE 22P02" in line
    assert "RuntimeError: falló" in line


def test_stored_files_never_leave_their_folder():
    from kronrag.ingestion import files

    assert files.path_for("a/b/c").parts[-4:] == ("files", "a", "b", "c")
    for wrong in ("../fuera", "a/../../fuera", "/etc/passwd"):
        with pytest.raises(ValueError, match=r"fuera|passwd"):
            files.path_for(wrong)
