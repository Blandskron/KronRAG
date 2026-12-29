"""Quién llama: clave de API o sesión de la consola."""

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Header, Request, Security
from fastapi.security import APIKeyCookie, HTTPBearer
from fastapi.security.http import HTTPAuthorizationCredentials

from kronrag.access import services
from kronrag.access.actor import Actor, Scope
from kronrag.core.db import transaction
from kronrag.core.errors import Forbidden, Unauthorized

COOKIE = "kronrag_session"
# Un formulario de otro sitio no puede añadir una cabecera propia sin permiso CORS, que no hay.
CONSOLE_HEADER = "X-KronRAG-Console"

_bearer = HTTPBearer(auto_error=False, description="Clave de API: `krag_…`")
_cookie = APIKeyCookie(name=COOKIE, auto_error=False, description="Sesión de la consola")


def current_actor(
    request: Request,
    bearer: Annotated[HTTPAuthorizationCredentials | None, Security(_bearer)],
    cookie: Annotated[str | None, Security(_cookie)],
) -> Actor:
    # Fuera de la transacción de la operación: la conexión no se retiene mientras se responde.
    if bearer is not None:
        with transaction() as session:
            actor = services.actor_for_key(session, bearer.credentials)
    elif cookie is not None:
        if request.method not in ("GET", "HEAD") and CONSOLE_HEADER not in request.headers:
            raise Forbidden(f"Falta la cabecera {CONSOLE_HEADER}.", code="csrf")
        with transaction() as session:
            actor = services.actor_for_session(session, cookie)
    else:
        raise Unauthorized("Hace falta una clave de API o una sesión.")
    request.state.actor = actor
    return actor


def requires(scope: Scope) -> Callable[[Actor], Actor]:
    def check(actor: Annotated[Actor, Depends(current_actor)]) -> Actor:
        actor.require(scope)
        return actor

    check.scope = scope  # type: ignore[attr-defined]
    return check


def manages_bases(actor: Annotated[Actor, Depends(current_actor)]) -> Actor:
    if actor.manager_key_id is None:
        actor.require("admin")
    return actor


def reads_bases(actor: Annotated[Actor, Depends(current_actor)]) -> Actor:
    if actor.manager_key_id is None:
        actor.require("documents:read")
    return actor


def cancels_jobs(actor: Annotated[Actor, Depends(current_actor)]) -> Actor:
    if not actor.scopes.intersection({"admin", "documents:write"}):
        raise Forbidden("Hace falta admin o documents:write.", code="missing_scope")
    return actor


JobCanceller = Annotated[Actor, Depends(cancels_jobs)]
Admin = Annotated[Actor, Depends(requires("admin"))]
BaseManager = Annotated[Actor, Depends(manages_bases)]
BaseReader = Annotated[Actor, Depends(reads_bases)]
Reader = Annotated[Actor, Depends(requires("documents:read"))]
Writer = Annotated[Actor, Depends(requires("documents:write"))]
Searcher = Annotated[Actor, Depends(requires("search"))]
Answerer = Annotated[Actor, Depends(requires("answers"))]
UserToken = Annotated[
    str | None,
    Header(
        alias="X-KronRAG-User-Token",
        description="Token de acceso de la persona, de KronIAM. Solo si la base lo exige.",
    ),
]
