"""Bases que exigen el token de la persona (T4-04), con un KronIAM simulado."""

import json
import time

import pytest
from fake_identity import AUDIENCE, SECRET, TENANT, running_identity

from kronrag.access import identity

HEADER = "X-KronRAG-User-Token"


@pytest.fixture
def kroniam():
    identity.forget()
    with running_identity() as fake:
        yield fake


def register(api, kroniam, expect=201, **changes):
    body = {
        "name": "KronIAM",
        "issuer": kroniam.url,
        "client_id": "api",
        "client_secret": SECRET,
        "audience": AUDIENCE,
        "tenant": TENANT,
        **changes,
    }
    return api("POST", "/identities", expect, json=body)


@pytest.fixture
def base(api, kroniam, work):
    base = api.base(identity_id=register(api, kroniam)["id"])
    api.text(base, "Horario general de la oficina.", title="general")
    api.text(base, "Nómina de Ana en la oficina.", title="ana", allowed_principals=["user:ana"])
    api.text(base, "Plan de la oficina.", title="ventas", allowed_principals=["role:ventas"])
    work()
    return base


def ask(api, base, token=None, expect=200, path="/search", **options):
    headers = {HEADER: token} if token is not None else {}
    body = {"query": "oficina", "knowledge_base_ids": [base], **options}
    return api("POST", path, expect, json=body, headers=headers)


def titles(answer):
    return {result["title"] for result in answer["results"]}


def test_the_person_decides_what_is_found(api, base, kroniam):
    assert titles(ask(api, base, kroniam.token("a"))) == {"general", "ana"}
    seller = kroniam.token("b", sub="luis", roles=["ventas"])
    assert titles(ask(api, base, seller)) == {"general", "ventas"}
    # Un rol o un servicio con el nombre de una persona no es esa persona.
    assert titles(ask(api, base, kroniam.token("c", sub="x", roles=["ana"]))) == {"general"}
    service = kroniam.token("d", sub="ana", subject_type="service")
    assert titles(ask(api, base, service)) == {"general"}


@pytest.mark.parametrize("path", ["/search", "/context", "/answers"])
def test_without_a_token_nobody_asks(api, base, path):
    assert ask(api, base, expect=401, path=path)["code"] == "user_token_required"
    assert ask(api, base, "", 401, path)["code"] == "user_token_required"
    assert ask(api, base, "inventado", 401, path)["code"] == "invalid_user_token"
    # Afirmar quién es no sustituye al token.
    ask(api, base, expect=401, path=path, principals=["user:ana"])


def test_principals_in_the_body_are_refused(api, base, kroniam):
    problem = ask(api, base, kroniam.token("a"), 422, principals=["role:ventas"])
    assert problem["code"] == "principals_not_allowed"


@pytest.mark.parametrize(
    "changes",
    [
        {"active": False},
        {"active": "true"},
        {"iss": "https://otro.example.org"},
        {"aud": ["https://otra.example.org"]},
        {"aud": None},
        {"organization": "22222222-2222-4222-8222-222222222222"},
        {"organization": None},
        {"exp": 1_700_000_000},
        {"exp": None},
        {"sub": None},
        {"sub": ""},
        {"sub": "x" * 300},
        {"subject_type": "desconocido"},
        {"roles": "ventas"},
    ],
    ids=str,
)
def test_a_token_that_is_not_for_here(api, base, kroniam, changes):
    problem = ask(api, base, kroniam.token("t", **changes), 401)
    assert problem["code"] == "invalid_user_token"


def test_the_answer_is_kept_a_minute_and_never_past_its_end(api, base, kroniam, monkeypatch):
    token = kroniam.token("a", exp=int(time.time()) + 90)
    ask(api, base, token)
    ask(api, base, token)
    assert kroniam.asked == [token]
    clock = time.time
    kroniam.tokens.clear()
    ask(api, base, token)
    monkeypatch.setattr(time, "time", lambda: clock() + 61)
    ask(api, base, token, 401)
    short = kroniam.token("b", exp=int(clock()) + 61 + 5)
    ask(api, base, short)
    monkeypatch.setattr(time, "time", lambda: clock() + 61 + 6)
    ask(api, base, short, 401)


def test_if_kroniam_does_not_answer_neither_do_we(api, base, kroniam):
    token = kroniam.token("a")
    kroniam.status = 500
    assert ask(api, base, token, 503)["code"] == "identity_unavailable"
    kroniam.status = 200
    ask(api, base, token)


def test_a_token_where_it_is_not_used_is_an_error(api, kroniam, work):
    base = api.base()
    assert ask(api, base, "x", 422)["code"] == "unexpected_user_token"
    assert ask(api, base)["results"] == []


def test_mixed_bases(api, base, kroniam, work):
    free = api.base("Libre")
    api.text(free, "La oficina libre.", title="libre")
    work()
    both = {"knowledge_base_ids": [free, base]}
    ask(api, base, expect=401, **both)
    assert titles(ask(api, base, kroniam.token("a"), **both)) == {"general", "ana", "libre"}
    other = api.base("Otra", identity_id=register(api, kroniam, name="Otro")["id"])
    problem = ask(api, base, kroniam.token("a"), 422, knowledge_base_ids=[base, other])
    assert problem["code"] == "identity_mismatch"


def test_the_service_enforces_it_too(api, base):
    """Un camino nuevo que se salte la capa HTTP tampoco puede consultar."""
    import uuid

    from sqlalchemy import select

    from kronrag.access.actor import SCOPES, Actor
    from kronrag.core.db import transaction
    from kronrag.core.errors import Unauthorized
    from kronrag.core.models import KnowledgeBase
    from kronrag.retrieval import service

    with transaction() as session:
        organization = session.scalar(select(KnowledgeBase.organization_id))
    query = service.Query("oficina", [uuid.UUID(base)], principals=["user:ana"])
    with pytest.raises(Unauthorized):
        service.search(Actor(organization, "x", SCOPES), query)


def test_it_is_measured_as_someone(api, base, work):
    """Quien administra mide con los principales de cada pregunta: no tiene tokens de nadie."""
    documents = api("GET", f"/knowledge-bases/{base}/documents")["items"]
    mine = next(d["id"] for d in documents if d["title"] == "ana")
    case = {"query": "nómina", "relevant": [mine], "principals": ["user:ana"]}
    path = f"/knowledge-bases/{base}/evaluation-sets"
    created = api("POST", path, 201, json={"name": "x", "cases": [case]})
    run = api("POST", f"/evaluation-sets/{created['id']}/runs", 202, json={})
    work()
    assert api("GET", f"/evaluation-runs/{run['id']}")["metrics"]["recall"] == 1


def test_registering_and_testing(api, kroniam):
    created = register(api, kroniam)
    assert SECRET not in json.dumps(created)
    assert "client_secret" not in created
    path = f"/identities/{created['id']}"
    assert api("POST", f"{path}/test") == {"ok": True}
    api("PUT", f"{path}/secret", 204, json={"client_secret": "otro"})
    assert api("POST", f"{path}/test", 503)["code"] == "identity_credentials"
    assert register(api, kroniam, 409)["code"] == "conflict"
    base = api.base(identity_id=created["id"])
    assert api("DELETE", path, 409)["code"] == "in_use"
    api("PATCH", f"/knowledge-bases/{base}", json={"identity_id": None})
    api("DELETE", path, 204)


def test_the_secret_only_goes_to_the_configured_server(api, kroniam):
    path = f"/identities/{register(api, kroniam)['id']}/test"
    kroniam.metadata = {"introspection_endpoint": "http://127.0.0.1:1/oauth/introspect"}
    assert api("POST", path, 503)["code"] == "no_introspection"
    kroniam.metadata = {"issuer": "https://otro.example.org"}
    assert api("POST", path, 503)["code"] == "issuer_mismatch"
    assert kroniam.asked == []


def test_an_internal_address_keeps_the_public_issuer(api, kroniam, work):
    kroniam.metadata = {"issuer": "https://id.example.org"}
    created = register(api, kroniam, issuer="https://id.example.org/", server_url=kroniam.url)
    base = api.base(identity_id=created["id"])
    ask(api, base, kroniam.token("a", iss="https://id.example.org"))


def test_never_without_encryption_outside_the_private_network(api, kroniam):
    problem = register(api, kroniam, 422, issuer="http://example.com")
    assert problem["code"] == "blocked_address"
    assert "https://" in problem["detail"]
    # Permitir un modelo local no permite un KronIAM local, ni al revés.
    problem = register(api, kroniam, 422, issuer="https://10.0.0.1")
    assert "KRONRAG_PRIVATE_IDENTITIES" in problem["detail"]


def test_only_who_administers_everything(api, kroniam):
    register(api, kroniam)
    base = api.base()
    api.key_with("search", "documents:read")("GET", "/identities", 403)
    limited = api.key_with("admin", knowledge_base_ids=[base])
    limited("GET", "/identities", 403)
    register(limited, kroniam, 403, name="otra")


def test_the_token_is_not_written_anywhere(api, base, kroniam, caplog):
    caplog.set_level("DEBUG")
    ask(api, base, kroniam.token("token-muy-secreto"))
    ask(api, base, "otro-token-secreto", 401)
    written = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "token-muy-secreto" not in written
    assert "otro-token-secreto" not in written
    assert SECRET not in written
