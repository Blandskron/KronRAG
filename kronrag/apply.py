"""Configura por la API, con un plan de cambios antes de mutar y secretos fuera del manifiesto."""

import json
import os
import stat
import tempfile
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Self

import httpx
from pydantic import Field, ValidationError, model_validator

from kronrag.access.quotas import Limits
from kronrag.api import schemas
from kronrag.core.errors import KronRAGError
from kronrag.providers import local
from kronrag.retrieval.lexical import LANGUAGES

Call = Callable[[str, str, dict[str, Any] | None], Any]
SecretSink = Callable[[str, str, str], None]
REFERENCES = {"embedding": "embedding_id", "chat": "chat_id", "rerank": "rerank_id"}
AppScope = Literal["search", "answers", "documents:read", "documents:write"]


class ApplyError(KronRAGError):
    """Un error de planificación no incluye el contenido de un secreto."""


class ConnectionSpec(schemas.ConnectionIn):
    api_key: None = Field(default=None, exclude=True)
    secret_env: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")

    @model_validator(mode="after")
    def no_admin_secret(self) -> Self:
        if self.secret_env in {
            "KRONRAG_ADMIN_KEY",
            "KRONRAG_API_KEY",
            "KRONRAG_DB_PASSWORD",
            "KRONRAG_DATABASE_URL",
        }:
            raise ValueError("Usa una variable dedicada al proveedor.")
        return self

    def wanted(self) -> dict[str, Any]:
        body = self.model_dump(exclude={"secret_env", "api_key"}, mode="json")
        body["base_url"] = self.base_url.strip().rstrip("/")
        if body["base_url"] == local.ADDRESS:
            included = local.MODELS.get(self.model)
            if included is None or self.kind != "embedding" or self.secret_env:
                raise ApplyError("Modelo incluido inválido o con secreto.")
            body["boundary"] = "local"
            body["options"].update(
                query_prefix=included.query_prefix,
                document_prefix=included.document_prefix,
                request_dimensions=None,
            )
        else:
            try:
                address = httpx.URL(body["base_url"])
            except httpx.InvalidURL:
                raise ApplyError("Dirección de conexión inválida.") from None
            if address.username or address.password or address.query or address.fragment:
                raise ApplyError("Separa las credenciales de la dirección del proveedor.")
            if address.scheme not in {"http", "https"} or not address.host:
                raise ApplyError("Indica la URL completa del proveedor.")
            if self.kind != "embedding":
                body["options"] = {}
        return body


class BaseSpec(schemas.In):
    name: schemas.Name
    external_id: str | None = Field(
        default=None, min_length=1, max_length=500, pattern=r"^[^\x00]+$"
    )
    embedding: schemas.Name | None = None
    chat: schemas.Name | None = None
    rerank: schemas.Name | None = None
    settings: schemas.KnowledgeBasePatch = schemas.KnowledgeBasePatch()
    quota: Limits | None = None

    @model_validator(mode="after")
    def valid_settings(self) -> Self:
        fields = self.settings.model_fields_set
        if fields & {"name", "embedding_id", "chat_id", "rerank_id", "identity_id"}:
            raise ValueError("Usa los nombres de la base y de sus conexiones.")
        if self.settings.language is not None and self.settings.language not in LANGUAGES:
            raise ValueError("Idioma de búsqueda no admitido.")
        optional = {"documents_days", "versions_days"}
        if any(getattr(self.settings, field) is None for field in fields - optional):
            raise ValueError("Ese ajuste no acepta null.")
        return self

    def wanted(self, connections: dict[str, dict[str, Any]]) -> dict[str, Any]:
        values = self.settings.model_dump(mode="json")
        body = {field: values[field] for field in self.settings.model_fields_set}
        for field, target in REFERENCES.items():
            if field in self.model_fields_set:
                name = getattr(self, field)
                body[target] = connections[name]["id"] if name else None
        return body


class KeySpec(schemas.In):
    name: schemas.Name
    external_id: str | None = Field(
        default=None, min_length=1, max_length=500, pattern=r"^[^\x00]+$"
    )
    scopes: list[AppScope] = Field(min_length=1)
    bases: list[schemas.Name] = Field(min_length=1)
    expires_at: datetime | None = None
    quota: Limits | None = None

    def identifier(self) -> str:
        return self.external_id or f"apply:{self.name}"

    def wanted(self, bases: dict[str, dict[str, Any]]) -> dict[str, Any]:
        return {
            "name": self.name,
            "external_id": self.identifier(),
            "scopes": sorted(set(self.scopes)),
            "knowledge_base_ids": sorted({bases[name]["id"] for name in self.bases}),
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
        }


class Manifest(schemas.In):
    version: Literal[1]
    connections: list[ConnectionSpec] = Field(default_factory=list)
    bases: list[BaseSpec] = Field(default_factory=list)
    keys: list[KeySpec] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique(self) -> Self:
        for items in (self.connections, self.bases, self.keys):
            if len({row.name for row in items}) != len(items):
                raise ValueError("Los nombres de cada tipo deben ser únicos.")
        for identifiers in (
            [row.external_id for row in self.bases if row.external_id is not None],
            [row.identifier() for row in self.keys],
        ):
            if len(set(identifiers)) != len(identifiers):
                raise ValueError("Los identificadores externos deben ser únicos.")
        return self


def parse(path: Path) -> Manifest:
    def pairs(values: list[tuple[str, Any]]) -> dict[str, Any]:
        found: dict[str, Any] = {}
        for name, value in values:
            if name in found:
                raise ValueError("Campo repetido.")
            found[name] = value
        return found

    try:
        return Manifest.model_validate(json.loads(path.read_text("utf-8"), object_pairs_hook=pairs))
    except OSError, ValueError, ValidationError:
        # ValidationError puede traer el valor recibido, incluso si era un secreto.
        raise ApplyError(
            "Manifiesto inválido; revisa campos y tipos. No incluyas secretos."
        ) from None


def _environment(name: str) -> str:
    value = os.environ.get(name)
    if not value or len(value) > 4000:
        raise ApplyError(f"Falta una variable de secreto válida: {name}.")
    return value


class API:
    """Cliente de la API de KronRAG; no envía credenciales a redirecciones."""

    def __init__(self, url: str, headers: dict[str, str]) -> None:
        try:
            address = httpx.URL(url)
        except httpx.InvalidURL:
            raise ApplyError("La dirección de KronRAG no es válida.") from None
        if (
            address.username
            or address.password
            or address.query
            or address.fragment
            or address.scheme not in {"https", "http"}
            or (
                address.scheme == "http"
                and address.host not in {"localhost", "127.0.0.1", "::1", "kronrag"}
            )
        ):
            raise ApplyError("Usa HTTPS para configurar una instancia remota.")
        self.http = httpx.Client(
            base_url=url.rstrip("/") + "/api/v1",
            headers=headers,
            timeout=120,
            follow_redirects=False,
            trust_env=False,
        )

    def __call__(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        try:
            response = self.http.request(method, path.lstrip("/"), json=body)
        except httpx.HTTPError:
            raise ApplyError("No responde la API de KronRAG.") from None
        if not response.is_success:
            # No incluir cuerpos de error de proveedores o URLs con credenciales.
            raise ApplyError(f"La API rechazó {method} {path} (HTTP {response.status_code}).")
        try:
            return response.json() if response.content else None
        except ValueError:
            raise ApplyError("La API no devolvió JSON.") from None

    def close(self) -> None:
        self.http.close()


def _list(call: Call, path: str, paged: bool) -> list[dict[str, Any]]:
    if not paged:
        return list(call("GET", path, None)["items"])
    rows: list[dict[str, Any]] = []
    while True:
        result = call("GET", f"{path}?limit=200&offset={len(rows)}", None)
        batch = result["items"]
        rows.extend(batch)
        if len(rows) >= result["total"]:
            return rows
        if not batch:
            raise ApplyError("La lista cambió mientras se preparaba el plan; repite.")


@dataclass(slots=True)
class Snapshot:
    connections: dict[str, dict[str, Any]]
    bases: dict[str, dict[str, Any]]
    keys: list[dict[str, Any]]

    @classmethod
    def read(cls, call: Call) -> Self:
        return cls(
            {row["name"]: row for row in _list(call, "/connections", False)},
            {row["name"]: row for row in _list(call, "/knowledge-bases", True)},
            _list(call, "/api-keys", True),
        )


@dataclass(frozen=True, slots=True)
class Step:
    group: str
    verb: str
    name: str
    fields: tuple[str, ...] = ()


def _changed(wanted: dict[str, Any], current: dict[str, Any]) -> tuple[str, ...]:
    return tuple(sorted(name for name, value in wanted.items() if current.get(name) != value))


def _quota_diff(limits: Limits | None, current: dict[str, Any] | None) -> bool:
    return limits is not None and limits != Limits.model_validate(
        current.get("quota", {}) if current else {}
    )


def _own_key(spec: KeySpec, rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    matched = [key for key in rows if key.get("external_id") == spec.identifier()]
    if not matched:
        if any(key["name"] == spec.name for key in rows):
            raise ApplyError(f"Ya hay una clave homónima no gestionada: {spec.name}.")
        return None
    key = matched[0]
    if (
        key["revoked_at"]
        or key["name"] != spec.name
        or (
            key["expires_at"]
            and datetime.fromisoformat(key["expires_at"]) <= datetime.now().astimezone()
        )
    ):
        raise ApplyError(f"La clave {spec.name} está revocada, caducó o tiene otro nombre.")
    return key


def _compare_key(wanted: dict[str, Any], current: dict[str, Any]) -> bool:
    def time(value: str | None) -> datetime | None:
        return datetime.fromisoformat(value) if value else None

    return (
        wanted["name"] == current["name"]
        and wanted["scopes"] == sorted(current["scopes"])
        and wanted["knowledge_base_ids"] == sorted(current["knowledge_base_ids"] or [])
        and time(wanted["expires_at"]) == time(current["expires_at"])
    )


def plan(manifest: Manifest, state: Snapshot) -> list[Step]:
    """Valida las referencias y detecta divergencias antes de cualquier escritura."""
    steps: list[Step] = []
    connections = dict(state.connections)
    bases = dict(state.bases)
    for spec in manifest.connections:
        existing = connections.get(spec.name)
        body = spec.wanted()
        if existing is None:
            if spec.secret_env:
                _environment(spec.secret_env)
            steps.append(Step("connection", "create", spec.name))
            connections[spec.name] = {"id": f"@connection:{spec.name}", "kind": spec.kind}
        else:
            differences = _changed(body, existing)
            if differences:
                raise ApplyError(f"Cambió la conexión {spec.name}; declara un nombre nuevo.")
            if spec.secret_env and not existing["has_key"]:
                _environment(spec.secret_env)
                steps.append(Step("connection", "set_key", spec.name))
        if spec.kind == "embedding" and (existing is None or existing["dimensions"] is None):
            steps.append(Step("connection", "test", spec.name))
    declared = {spec.name for spec in manifest.connections}
    for base_spec in manifest.bases:
        for field in REFERENCES:
            connection_name = getattr(base_spec, field)
            if connection_name is not None:
                connection = connections.get(connection_name)
                if connection is None or connection["kind"] != field:
                    raise ApplyError(f"Falta una conexión de tipo {field} para {base_spec.name}.")
                if (
                    field == "embedding"
                    and connection_name not in declared
                    and connection.get("dimensions") is None
                ):
                    raise ApplyError(
                        f"Declara o prueba primero los embeddings de {base_spec.name}."
                    )
        current = bases.get(base_spec.name)
        if base_spec.external_id is not None:
            if current and current["external_id"] != base_spec.external_id:
                raise ApplyError(f"Otro identificador externo para la base {base_spec.name}.")
            if any(
                row.get("external_id") == base_spec.external_id and row["name"] != base_spec.name
                for row in state.bases.values()
            ):
                raise ApplyError(f"Ya existe el identificador de la base {base_spec.name}.")
        wanted = base_spec.wanted(connections)
        if current is None:
            steps.append(Step("base", "create", base_spec.name))
            bases[base_spec.name] = {"id": f"@base:{base_spec.name}", "name": base_spec.name}
        elif differences := _changed(wanted, current):
            steps.append(Step("base", "update", base_spec.name, differences))
        if _quota_diff(base_spec.quota, current):
            steps.append(Step("base", "quota", base_spec.name))
    for key_spec in manifest.keys:
        if any(name not in bases for name in key_spec.bases):
            raise ApplyError(f"Falta una base de la clave {key_spec.name}.")
        current = _own_key(key_spec, state.keys)
        if current is None:
            if key_spec.expires_at and (
                key_spec.expires_at.tzinfo is None
                or key_spec.expires_at <= datetime.now(key_spec.expires_at.tzinfo)
            ):
                raise ApplyError(f"Caducidad inválida para {key_spec.name}.")
            steps.append(Step("key", "create", key_spec.name))
        elif not _compare_key(key_spec.wanted(bases), current):
            raise ApplyError(
                f"Cambiaron los alcances o bases de {key_spec.name}; "
                "usa otro nombre e identificador."
            )
        if _quota_diff(key_spec.quota, current):
            steps.append(Step("key", "quota", key_spec.name))
    return steps


def execute(
    manifest: Manifest, state: Snapshot, steps: list[Step], call: Call, save: SecretSink
) -> Snapshot:
    """Aplica el plan en orden. Ninguna operación borra ni revoca recursos."""
    connections = state.connections
    bases = state.bases
    keys = state.keys
    connection_specs = {spec.name: spec for spec in manifest.connections}
    base_specs = {spec.name: spec for spec in manifest.bases}
    key_specs = {spec.name: spec for spec in manifest.keys}
    for step in steps:
        name = step.name
        if step.group == "connection":
            connection = connection_specs[name]
            if step.verb == "create":
                body = connection.wanted()
                if connection.secret_env:
                    body["api_key"] = _environment(connection.secret_env)
                connections[name] = call("POST", "/connections", body)
            elif step.verb == "set_key":
                if connection.secret_env is None:
                    raise ApplyError("Falta variable de secreto.")
                call(
                    "PUT",
                    f"/connections/{connections[name]['id']}/key",
                    {"api_key": _environment(connection.secret_env)},
                )
            else:
                call("POST", f"/connections/{connections[name]['id']}/test", None)
        elif step.group == "base":
            base = base_specs[name]
            if step.verb == "create":
                body = {"name": name, "external_id": base.external_id, **base.wanted(connections)}
                created = call("POST", "/knowledge-bases", body)
                if created["name"] != name or _changed(base.wanted(connections), created):
                    raise ApplyError("La base cambió durante el alta; prepara otro plan.")
                bases[name] = created
            elif step.verb == "update":
                wanted = base.wanted(connections)
                bases[name] = call(
                    "PATCH",
                    f"/knowledge-bases/{bases[name]['id']}",
                    {field: wanted[field] for field in step.fields},
                )
            elif base.quota is not None:
                call("PUT", f"/knowledge-bases/{bases[name]['id']}/quota", base.quota.model_dump())
        else:
            key = key_specs[name]
            if step.verb == "create":
                created = call("POST", "/api-keys", key.wanted(bases))
                secret = created.pop("secret")
                save(key.identifier(), created["id"], secret)
                keys.append(created)
            elif key.quota is not None:
                existing = _own_key(key, keys)
                if existing is None:
                    raise ApplyError("No se encontró la clave del plan.")
                call("PUT", f"/api-keys/{existing['id']}/quota", key.quota.model_dump())
    return state


def show(steps: list[Step], say: Callable[[str], None] = print) -> None:
    if not steps:
        say("Sin cambios.")
    for step in steps:
        fields = f" ({', '.join(step.fields)})" if step.fields else ""
        say(f"{step.verb}: {step.group} {step.name}{fields}")


class KeyFile:
    """Archivo separado, privado y persistido después de cada creación de clave."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = path.with_name(path.name + ".lock")
        self.entries: dict[str, dict[str, str]] = {}
        if path.exists() or path.is_symlink():
            if (
                path.is_symlink()
                or not path.is_file()
                or (os.name != "nt" and stat.S_IMODE(path.stat().st_mode) & 0o077)
            ):
                raise ApplyError("El archivo de claves debe ser privado y no un enlace.")
            try:
                data = json.loads(path.read_text("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError
                for record in data.values():
                    if set(record) != {"id", "secret"} or not all(
                        isinstance(value, str) and value for value in record.values()
                    ):
                        raise ValueError
                    uuid.UUID(record["id"])
                self.entries = data
            except OSError, ValueError, TypeError, AttributeError:
                raise ApplyError("Archivo de claves inválido.") from None

    def __enter__(self) -> Self:
        try:
            descriptor = os.open(self.lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(descriptor)
        except OSError:
            raise ApplyError(
                "No se puede reservar el archivo de claves; revisa su carpeta."
            ) from None
        try:
            # Al adquirir el cerrojo, carga lo que dejó una ejecución anterior.
            current = KeyFile(self.path)
            self.entries = current.entries
        except BaseException:
            self.lock.unlink()
            raise
        return self

    def __exit__(self, *_: object) -> None:
        self.lock.unlink()

    def save(self, identifier: str, key_id: str, secret: str) -> None:
        if identifier in self.entries:
            raise ApplyError("No se reemplaza un secreto existente.")
        self.entries[identifier] = {"id": key_id, "secret": secret}
        temp = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent, delete=False
            ) as stream:
                temp = Path(stream.name)
                json.dump(self.entries, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, self.path)
        except OSError:
            raise ApplyError(
                "Clave creada, pero no se pudo guardar su secreto. No se duplicará al repetir."
            ) from None
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)


def run(path: Path, *, url: str, yes: bool, keys_file: Path | None) -> None:
    manifest = parse(path)
    if keys_file is not None and keys_file.resolve() == path.resolve():
        raise ApplyError("Los secretos no van en el manifiesto.")
    api = API(url, {"Authorization": f"Bearer {_environment('KRONRAG_ADMIN_KEY')}"})
    try:

        def apply(secured: KeyFile | None) -> None:
            state = Snapshot.read(api)
            steps = plan(manifest, state)
            show(steps)
            if not yes:
                return
            if secured is not None:
                for spec in manifest.keys:
                    record = secured.entries.get(spec.identifier())
                    current = _own_key(spec, state.keys)
                    if record and (current is None or record["id"] != current["id"]):
                        raise ApplyError(f"El archivo tiene otra clave para {spec.name}.")
                    if current and not record:
                        print(f"Clave existente {spec.name}: el secreto no se vuelve a mostrar.")
            if (
                secured is None
                and manifest.keys
                and not any(step.group == "key" and step.verb == "create" for step in steps)
            ):
                print("Las claves existentes no se vuelven a mostrar.")
            if not steps:
                return
            creates = any(step.group == "key" and step.verb == "create" for step in steps)
            if creates and secured is None:
                raise ApplyError("Indica --keys-file para guardar las claves nuevas.")

            def refuse(*_: str) -> None:
                raise ApplyError("Falta el archivo de claves.")

            execute(manifest, state, steps, api, secured.save if secured else refuse)
            for base in manifest.bases:
                shown = state.bases[base.name]
                if shown.get("needs_reindex"):
                    print(f"{base.name}: requiere reindexar; no se inicia automáticamente.")
            print("Aplicado.")

        if yes and keys_file is not None:
            with KeyFile(keys_file) as secured:
                apply(secured)
        else:
            apply(None)
    finally:
        api.close()
