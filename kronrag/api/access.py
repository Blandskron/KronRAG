"""Instalación, sesión y claves de API."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Query, Request, Response
from sqlalchemy import func, select

from kronrag import __version__
from kronrag.access import quotas, services
from kronrag.access.actor import Actor
from kronrag.api import schemas
from kronrag.api.deps import COOKIE, Admin, current_actor
from kronrag.core.config import settings
from kronrag.core.db import transaction
from kronrag.core.errors import NotFound, Unauthorized
from kronrag.core.models import ApiKey, Organization

router = APIRouter()


def _start(response: Response, token: str) -> None:
    response.set_cookie(
        COOKIE,
        token,
        max_age=settings().session_hours * 3600,
        httponly=True,
        samesite="strict",
        secure=settings().secure_cookies,
        path="/",
    )


@router.get("/setup", tags=["Acceso"], summary="¿Falta crear el propietario?")
def setup_status() -> schemas.SetupStatus:
    with transaction() as session:
        return schemas.SetupStatus(needed=services.needs_setup(session))


@router.post("/setup", tags=["Acceso"], status_code=204, summary="Crear el primer propietario")
def setup(body: schemas.SetupIn, response: Response) -> None:
    with transaction() as session:
        user = services.setup(session, **body.model_dump())
        _start(response, services.open_session(session, user))


@router.post("/session", tags=["Acceso"], status_code=204, summary="Entrar en la consola")
def login(body: schemas.LoginIn, request: Request, response: Response) -> None:
    client = request.client.host if request.client else ""
    with transaction() as session:
        user = services.check_password(session, body.email, body.password, client)
        token = services.open_session(session, user) if user else None
    # Después de confirmar: el intento fallido debe quedar contado.
    if token is None:
        raise Unauthorized("El correo o la contraseña no son correctos.", code="bad_credentials")
    _start(response, token)


@router.delete("/session", tags=["Acceso"], status_code=204, summary="Salir")
def logout(
    response: Response,
    kronrag_session: Annotated[str | None, Cookie(include_in_schema=False)] = None,
) -> None:
    if kronrag_session:
        with transaction() as session:
            services.close_session(session, kronrag_session)
    response.delete_cookie(COOKIE, path="/")


@router.get("/me", tags=["Acceso"], summary="Quién soy y qué puedo hacer")
def me(actor: Annotated[Actor, Depends(current_actor)]) -> schemas.Me:
    with transaction() as session:
        organization = session.get_one(Organization, actor.organization_id)
        return schemas.Me(
            name=actor.name,
            organization=organization.name,
            scopes=sorted(actor.scopes),
            version=__version__,
        )


@router.get("/api-keys", tags=["Claves de API"], summary="Listar claves")
def list_keys(
    actor: Admin,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> schemas.Page[schemas.ApiKeyOut]:
    actor.require_all_bases()
    with transaction() as session:
        query = select(ApiKey).where(ApiKey.organization_id == actor.organization_id)
        total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
        keys = session.scalars(
            query.order_by(ApiKey.created_at.desc(), ApiKey.id.desc()).limit(limit).offset(offset)
        )
        items = [schemas.ApiKeyOut.model_validate(key) for key in keys]
    return schemas.Page(items=items, total=total)


@router.post("/api-keys", tags=["Claves de API"], status_code=201, summary="Crear una clave")
def create_key(body: schemas.ApiKeyIn, actor: Admin) -> schemas.ApiKeyCreated:
    with transaction() as session:
        values = body.model_dump()
        key, secret = services.create_key(session, actor, **values)
        shown = schemas.ApiKeyOut.model_validate(key).model_dump()
    return schemas.ApiKeyCreated(**shown, secret=secret)


@router.delete(
    "/api-keys/{key_id}", tags=["Claves de API"], status_code=204, summary="Revocar una clave"
)
def revoke_key(key_id: uuid.UUID, actor: Admin) -> None:
    with transaction() as session:
        services.revoke_key(session, actor, key_id)


@router.put(
    "/api-keys/{key_id}/quota", tags=["Claves de API"], summary="Configurar cuotas de una clave"
)
def configure_key_quota(key_id: uuid.UUID, body: quotas.Limits, actor: Admin) -> quotas.Limits:
    actor.require_all_bases()
    with transaction() as session:
        key = session.scalar(
            select(ApiKey).where(
                ApiKey.id == key_id, ApiKey.organization_id == actor.organization_id
            )
        )
        if key is None:
            raise NotFound("No existe esa clave.")
        return quotas.configure(session, actor, key, body)
