"""Quién pregunta, según KronIAM (ADR-22).

Los tokens de acceso de KronIAM son opacos: no se descifran, se pregunta por ellos (RFC 7662).
Lo que responde vale 60 segundos como mucho, que es el retraso con que se nota una suspensión.
"""

import secrets
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from kronrag.access import audit
from kronrag.access.actor import Actor
from kronrag.core import crypto, net
from kronrag.core.errors import Conflict, IdentityUnavailable, Invalid, NotFound, Unauthorized
from kronrag.core.models import IdentitySource, KnowledgeBase

_TIMEOUT = 10
# Lo que permite el contrato de KronIAM.
_ANSWER_SECONDS = 60
_DISCOVERY_SECONDS = 600
_KEPT = 10_000
_MAX_PRINCIPAL = 200
# Sin ``subject_type``, KronIAM 1.0.1 o anterior: solo había personas.
_SUBJECTS = {"person": "user", "service": "service", "agent": "agent"}


@dataclass(frozen=True, slots=True)
class Source:
    """Lo necesario para preguntar, sin la base de datos."""

    id: uuid.UUID
    issuer: str
    server_url: str
    client_id: str
    secret: str = field(repr=False)
    audience: str
    tenant: str


class _Kept[T]:
    """Respuestas con caducidad, en este proceso."""

    def __init__(self) -> None:
        self._items: dict[Any, tuple[float, T]] = {}
        self._lock = threading.Lock()

    def get(self, key: Any) -> T | None:
        with self._lock:
            found = self._items.get(key)
            return found[1] if found and found[0] > time.time() else None

    def put(self, key: Any, value: T, until: float) -> None:
        with self._lock:
            if len(self._items) >= _KEPT:
                now = time.time()
                self._items = {k: v for k, v in self._items.items() if v[0] > now}
                if len(self._items) >= _KEPT:
                    self._items.clear()
            self._items[key] = (until, value)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


_answers: _Kept[list[str]] = _Kept()
_endpoints: _Kept[str] = _Kept()


def forget() -> None:
    _answers.clear()
    _endpoints.clear()


# --- Preguntar ----------------------------------------------------------------------------


def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError as error:
        raise IdentityUnavailable("KronIAM respondió algo que no es JSON.") from error
    if not isinstance(data, dict):
        raise IdentityUnavailable("KronIAM respondió algo inesperado.")
    return data


def _endpoint(http: httpx.Client, source: Source) -> str:
    """Dónde preguntar. Se lee de su descubrimiento: la dirección puede cambiar."""
    key = (source.server_url, source.issuer)
    if known := _endpoints.get(key):
        return known
    response = http.get(f"{source.server_url}/.well-known/openid-configuration")
    if response.status_code != 200:
        raise IdentityUnavailable(f"KronIAM respondió HTTP {response.status_code}.")
    metadata = _json(response)
    if metadata.get("issuer") != source.issuer:
        raise IdentityUnavailable("Esa dirección es de otro emisor.", code="issuer_mismatch")
    found = metadata.get("introspection_endpoint")
    server = httpx.URL(source.server_url)
    try:
        url = httpx.URL(found) if isinstance(found, str) else None
    except httpx.InvalidURL:
        url = None
    # Ahí van el secreto y el token: solo al servidor que se configuró.
    if url is None or (url.scheme, url.host, url.port) != (server.scheme, server.host, server.port):
        raise IdentityUnavailable(
            "KronIAM no dice dónde comprobar tokens en esa dirección.", code="no_introspection"
        )
    _endpoints.put(key, str(url), time.time() + _DISCOVERY_SECONDS)
    return str(url)


def _introspect(source: Source, token: str) -> dict[str, Any]:
    try:
        with net.client("identity", timeout=_TIMEOUT) as http:
            endpoint = _endpoint(http, source)
            response = http.post(
                endpoint, data={"token": token}, auth=(source.client_id, source.secret)
            )
    except httpx.HTTPError as error:
        raise IdentityUnavailable("No se pudo conectar con KronIAM.") from error
    if response.status_code == 401:
        raise IdentityUnavailable(
            "KronIAM no acepta el cliente o su secreto.", code="identity_credentials"
        )
    if response.status_code != 200:
        raise IdentityUnavailable(f"KronIAM respondió HTTP {response.status_code}.")
    return _json(response)


def _principals(source: Source, data: dict[str, Any]) -> list[str]:
    """``user:<sub>`` y ``role:<código>``. Con prefijo, un rol no puede hacerse pasar por nadie."""
    refused = Unauthorized("El token de la persona no es válido.", code="invalid_user_token")
    audience = data.get("aud")
    expires = data.get("exp")
    kind = _SUBJECTS.get(str(data.get("subject_type", "person")))
    subject, roles = data.get("sub"), data.get("roles", [])
    if (
        data.get("active") is not True
        or data.get("iss") != source.issuer
        or source.audience not in (audience if isinstance(audience, list) else [audience])
        # Un rol solo vale en su organización, y otra podría conceder el que quisiera.
        or data.get("organization") != source.tenant
        or not isinstance(expires, int | float)
        or expires <= time.time()
        or kind is None
        or not isinstance(subject, str)
        or not subject
        or not isinstance(roles, list)
    ):
        raise refused
    found = [f"{kind}:{subject}", *(f"role:{role}" for role in roles if isinstance(role, str))]
    if any(len(value) > _MAX_PRINCIPAL for value in found):
        raise refused
    return found


def principals(source: Source, token: str) -> list[str]:
    """Los de la persona, o ``Unauthorized``. Si no se puede preguntar, no se responde."""
    key = (source, crypto.digest(token))
    if (known := _answers.get(key)) is not None:
        return list(known)
    data = _introspect(source, token)
    found = _principals(source, data)
    _answers.put(key, found, min(time.time() + _ANSWER_SECONDS, data["exp"]))
    return list(found)


def test(source: Source) -> None:
    """Pregunta por un token inventado: comprueba la dirección, el emisor y la credencial."""
    if _introspect(source, secrets.token_urlsafe(32)).get("active") is not False:
        raise IdentityUnavailable("KronIAM da por bueno un token inventado.")


# --- Administrar --------------------------------------------------------------------------


def _context(identifier: uuid.UUID) -> str:
    return f"identity:{identifier}"


def get(session: Session, actor: Actor, identity_id: uuid.UUID) -> IdentitySource:
    found = session.scalar(
        select(IdentitySource).where(
            IdentitySource.id == identity_id,
            IdentitySource.organization_id == actor.organization_id,
        )
    )
    if found is None:
        raise NotFound("No existe esa fuente de identidad.")
    return found


def source(session: Session, actor: Actor, identity_id: uuid.UUID) -> Source:
    row = get(session, actor, identity_id)
    return Source(
        id=row.id,
        issuer=row.issuer,
        server_url=row.server_url,
        client_id=row.client_id,
        secret=crypto.decrypt(row.secret, context=_context(row.id)),
        audience=row.audience,
        tenant=row.tenant,
    )


def create(
    session: Session,
    actor: Actor,
    *,
    name: str,
    issuer: str,
    server_url: str | None,
    client_id: str,
    client_secret: str,
    audience: str,
    tenant: str,
) -> IdentitySource:
    actor.require_all_bases()
    issuer = issuer.strip().rstrip("/")
    server = (server_url or issuer).strip().rstrip("/")
    try:
        net.resolve(httpx.URL(server), "identity")
    except httpx.InvalidURL as error:
        raise Invalid("La dirección no es válida.") from error
    taken = select(IdentitySource.id).where(
        IdentitySource.organization_id == actor.organization_id, IdentitySource.name == name
    )
    if session.scalar(taken):
        raise Conflict("Ya existe una fuente de identidad con ese nombre.")
    identifier = uuid.uuid7()
    row = IdentitySource(
        id=identifier,
        organization_id=actor.organization_id,
        name=name,
        issuer=issuer,
        server_url=server,
        client_id=client_id,
        secret=crypto.encrypt(client_secret, context=_context(identifier)),
        audience=audience.strip(),
        tenant=tenant.strip(),
    )
    session.add(row)
    session.flush()
    audit.record(session, actor, "identity.create", row.id, issuer=issuer)
    return row


def replace_secret(
    session: Session, actor: Actor, identity_id: uuid.UUID, client_secret: str
) -> None:
    actor.require_all_bases()
    row = get(session, actor, identity_id)
    row.secret = crypto.encrypt(client_secret, context=_context(row.id))
    audit.record(session, actor, "identity.replace_secret", row.id)


def remove(session: Session, actor: Actor, identity_id: uuid.UUID) -> None:
    actor.require_all_bases()
    row = get(session, actor, identity_id)
    if session.scalar(select(KnowledgeBase.id).where(KnowledgeBase.identity_id == row.id).limit(1)):
        raise Conflict("La exige una base de conocimiento.", code="in_use")
    audit.record(session, actor, "identity.delete", row.id, name=row.name)
    session.delete(row)
