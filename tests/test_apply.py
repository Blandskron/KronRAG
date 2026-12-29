"""Configuración declarativa por la API; dos recorridos sin duplicar claves ni recursos."""

import json
import os
import stat
from concurrent.futures import ThreadPoolExecutor

import pytest

from kronrag import apply


def manifest(provider):
    return {
        "version": 1,
        "connections": [
            {
                "name": "Embeddings",
                "base_url": provider.url,
                "model": "falso",
                "kind": "embedding",
                "boundary": "local",
                "secret_env": "TEST_PROVIDER_KEY",
            }
        ],
        "bases": [
            {
                "name": "Proyecto",
                "external_id": "proyecto",
                "embedding": "Embeddings",
                "settings": {"retrieval": {"top_k": 3}, "sensitive": {"rut": "mask"}},
                "quota": {"max_documents": 10},
            }
        ],
        "keys": [
            {
                "name": "Aplicación",
                "external_id": "app-one",
                "scopes": ["search", "documents:write"],
                "bases": ["Proyecto"],
                "quota": {"queries_per_minute": 10},
            }
        ],
    }


def adapter(api, monkeypatch):
    """El plan usa la API de verdad y las transacciones de PostgreSQL, no recursos simulados."""

    class Client:
        def __init__(self, _url, headers):
            assert headers["Authorization"] == f"Bearer {api.key}"

        def __call__(self, method, path, body=None):
            response = api.client.request(
                method,
                f"/api/v1{path}",
                json=body,
                headers={"Authorization": f"Bearer {api.key}"},
            )
            if response.is_error:
                raise apply.ApplyError(f"HTTP {response.status_code}")
            return response.json() if response.content else None

        def close(self):
            pass

    monkeypatch.setattr(apply, "API", Client)
    monkeypatch.setenv("KRONRAG_ADMIN_KEY", api.key)
    monkeypatch.setenv("TEST_PROVIDER_KEY", "test-provider-secret")


def test_two_applies_no_duplicates(api, provider, tmp_path, monkeypatch, capsys):
    adapter(api, monkeypatch)
    path, keys = tmp_path / "manifest.json", tmp_path / "app.keys.json"
    config = manifest(provider)
    path.write_text(json.dumps(config), "utf-8")
    options = {"url": "http://localhost:8060", "keys_file": keys}
    before = api("GET", "/api-keys")["total"]

    apply.run(path, yes=False, **options)
    shown = capsys.readouterr().out
    assert "create: connection Embeddings" in shown
    assert "test-provider-secret" not in shown
    assert api.key not in shown
    assert not keys.exists()
    assert api("GET", "/connections")["total"] == 0
    assert api("GET", "/knowledge-bases")["total"] == 0
    assert api("GET", "/api-keys")["total"] == before

    apply.run(path, yes=True, **options)
    shown = capsys.readouterr().out
    assert "Aplicado." in shown
    original = keys.read_bytes()
    entry = json.loads(original)["app-one"]
    assert entry["secret"] not in shown
    assert "test-provider-secret" not in shown
    if os.name != "nt":
        assert stat.S_IMODE(keys.stat().st_mode) == 0o600
    assert api("GET", "/connections")["total"] == 1
    assert api("GET", "/knowledge-bases")["total"] == 1
    assert api("GET", "/api-keys")["total"] == before + 1
    base = api("GET", "/knowledge-bases")["items"][0]
    assert base["retrieval"]["top_k"] == 3
    assert base["quota"]["max_documents"] == 10
    client = type(api)(api.client, entry["secret"])
    client("POST", "/search", json={"query": "x", "knowledge_base_ids": [base["id"]]})
    client("POST", "/knowledge-bases", 403, json={"name": "prohibida"})

    # Incluye las opciones por defecto en la comparación, sin publicar otra revisión.
    apply.run(path, yes=True, **options)
    assert capsys.readouterr().out.strip() == "Sin cambios."
    assert original == keys.read_bytes()
    assert api("GET", f"/knowledge-bases/{base['id']}")["retrieval_version"] == 1
    assert api("GET", "/api-keys")["total"] == before + 1

    # La búsqueda sí es mutable, retirar un recurso del manifiesto nunca lo borra.
    config["bases"][0]["settings"]["retrieval"] = {"top_k": 5}
    config["keys"] = []
    config["connections"] = []
    path.write_text(json.dumps(config), "utf-8")
    apply.run(path, yes=True, **options)
    changed = api("GET", f"/knowledge-bases/{base['id']}")
    assert changed["retrieval"]["top_k"] == 5
    assert changed["retrieval_version"] == 2
    assert api("GET", "/connections")["total"] == 1
    assert api("GET", "/api-keys")["total"] == before + 1
    assert keys.read_bytes() == original


def test_conflict_preflights_without_mutating(api, provider, tmp_path, monkeypatch):
    adapter(api, monkeypatch)
    path, keys = tmp_path / "config.json", tmp_path / "app.keys.json"
    config = manifest(provider)
    path.write_text(json.dumps(config), "utf-8")
    opts = {"url": "http://localhost:8060", "keys_file": keys}
    apply.run(path, yes=True, **opts)
    config["bases"].append({"name": "No crear"})
    config["keys"][0]["bases"].append("No crear")
    path.write_text(json.dumps(config), "utf-8")
    with pytest.raises(apply.ApplyError, match="alcances o bases"):
        apply.run(path, yes=True, **opts)
    assert api("GET", "/knowledge-bases")["total"] == 1
    config["keys"][0]["bases"] = ["Proyecto"]
    config["connections"][0]["model"] = "otro"
    path.write_text(json.dumps(config), "utf-8")
    with pytest.raises(apply.ApplyError, match="Cambió la conexión"):
        apply.run(path, yes=True, **opts)
    assert api("GET", "/knowledge-bases")["total"] == 1


def test_key_identifier_is_unique_under_concurrency(api):
    body = {
        "name": "Declarada",
        "external_id": "apply:declarada",
        "scopes": ["search"],
    }

    def create(_):
        return api.client.post(
            "/api/v1/api-keys", json=body, headers={"Authorization": f"Bearer {api.key}"}
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(create, range(2)))
    assert sorted(response.status_code for response in result) == [201, 409]
    assert (
        next(response for response in result if response.status_code == 409).json()["code"]
        == "key_exists"
    )


def test_missing_secret_file_blocks_before_creation(api, provider, tmp_path, monkeypatch):
    adapter(api, monkeypatch)
    path = tmp_path / "config.json"
    path.write_text(json.dumps(manifest(provider)), "utf-8")
    with pytest.raises(apply.ApplyError, match="keys-file"):
        apply.run(path, yes=True, url="http://localhost:8060", keys_file=None)
    assert api("GET", "/connections")["total"] == 0
    assert api("GET", "/knowledge-bases")["total"] == 0


def test_validation_rejects_literal_secrets_and_duplicate_fields(tmp_path):
    file = tmp_path / "config.json"
    file.write_text(
        '{"version":1,"connections":[{"name":"x","kind":"chat","base_url":"https://example.test/v1",'
        '"model":"x","boundary":"local","api_key":"DO-NOT-PRINT"}]}',
        "utf-8",
    )
    with pytest.raises(apply.ApplyError) as error:
        apply.parse(file)
    assert "DO-NOT-PRINT" not in error.value.detail
    file.write_text('{"version":1,"version":1}', "utf-8")
    with pytest.raises(apply.ApplyError):
        apply.parse(file)


def test_missing_reference_and_private_key_file(tmp_path):
    config = apply.Manifest.model_validate(
        {
            "version": 1,
            "bases": [{"name": "A", "embedding": "missing"}],
        }
    )
    with pytest.raises(apply.ApplyError, match="Falta una conexión"):
        apply.plan(config, apply.Snapshot({}, {}, []))
    path = tmp_path / "private.keys.json"
    with apply.KeyFile(path) as keys:
        keys.save("x", "11111111-1111-1111-1111-111111111111", "not-a-real-secret")
    original = path.read_bytes()
    with apply.KeyFile(path) as keys, pytest.raises(apply.ApplyError):
        keys.save("x", "11111111-1111-1111-1111-111111111111", "replacement")
    assert path.read_bytes() == original
    if os.name != "nt":
        path.chmod(0o644)
        with pytest.raises(apply.ApplyError, match="privado"):
            apply.KeyFile(path)


def test_requires_secure_destination_for_admin_key():
    with pytest.raises(apply.ApplyError, match="HTTPS"):
        apply.API("http://example.test", {"Authorization": "Bearer not-real"})
    with pytest.raises(apply.ApplyError, match="HTTPS"):
        apply.API("https://username:password@example.test", {})


def test_canonical_fields_plan_no_changes():
    config = apply.Manifest.model_validate(
        {
            "version": 1,
            "connections": [
                {
                    "name": "Modelo",
                    "base_url": "builtin",
                    "model": "multilingual-e5-small",
                    "kind": "embedding",
                    "boundary": "local",
                }
            ],
            "bases": [
                {
                    "name": "A",
                    "embedding": "Modelo",
                    "settings": {"retrieval": {"top_k": 3}, "sensitive": {"rut": "mask"}},
                    "quota": {"max_documents": 10},
                }
            ],
            "keys": [{"name": "Aplicación", "scopes": ["search"], "bases": ["A"]}],
        }
    )
    model = config.connections[0]
    state = apply.Snapshot(
        {"Modelo": {**model.wanted(), "id": "model-id", "dimensions": 384, "has_key": False}},
        {},
        [],
    )
    b = config.bases[0]
    state.bases["A"] = {
        **b.wanted(state.connections),
        "id": "base-id",
        "name": "A",
        "quota": {"max_documents": 10},
    }
    state.keys.append(
        {
            **config.keys[0].wanted(state.bases),
            "id": "key-id",
            "revoked_at": None,
            "quota": {},
        }
    )
    assert apply.plan(config, state) == []


def test_operator_client_keeps_credentials_on_original_destination(monkeypatch):
    import httpx

    requests = []
    real_client = httpx.Client

    def receive(request):
        requests.append(request)
        return httpx.Response(307, headers={"Location": "https://other.example.test/steal"})

    def client(**kwargs):
        assert kwargs["follow_redirects"] is False
        assert kwargs["trust_env"] is False
        return real_client(**kwargs, transport=httpx.MockTransport(receive))

    monkeypatch.setattr(httpx, "Client", client)
    api = apply.API("https://kronrag.example.test", {"Authorization": "Bearer token-de-prueba"})
    try:
        with pytest.raises(apply.ApplyError, match="HTTP 307"):
            api("GET", "/connections")
    finally:
        api.close()
    assert len(requests) == 1
    assert requests[0].url == httpx.URL("https://kronrag.example.test/api/v1/connections")
    assert requests[0].headers["Authorization"] == "Bearer token-de-prueba"
