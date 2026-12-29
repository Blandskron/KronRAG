"""Primer propietario, sesiones y claves de API."""

import secrets
import uuid
from datetime import datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from kronrag.access import audit
from kronrag.access.actor import SCOPES, Actor
from kronrag.core.config import settings
from kronrag.core.crypto import digest
from kronrag.core.errors import Conflict, Forbidden, Invalid, NotFound, TooMany, Unauthorized
from kronrag.core.models import (
    ApiKey,
    KnowledgeBase,
    Organization,
    Setting,
    Throttle,
    User,
    UserSession,
    now,
)

_hasher = PasswordHasher()
# Se comprueba cuando la cuenta no existe, para que tarde lo mismo.
_DECOY = _hasher.hash(secrets.token_hex(16))
_SETUP = "setup_code"
_WINDOW = timedelta(minutes=15)
KEY_PREFIX = "krag"


# --- Límite de intentos -------------------------------------------------------------------


def _throttled(session: Session, key: str, limit: int) -> None:
    row = session.get(Throttle, digest(key))
    if row and row.expires_at > now() and row.count >= limit:
        raise TooMany("Demasiados intentos. Espera 15 minutos.")


def _count_failure(session: Session, *keys: str) -> None:
    session.execute(delete(Throttle).where(Throttle.expires_at <= now()))
    for key in keys:
        row = insert(Throttle).values(key=digest(key), count=1, expires_at=now() + _WINDOW)
        session.execute(
            row.on_conflict_do_update(
                index_elements=[Throttle.key], set_={"count": Throttle.count + 1}
            )
        )


# --- Primer propietario -------------------------------------------------------------------


def needs_setup(session: Session) -> bool:
    return session.scalar(select(func.count()).select_from(User)) == 0


def new_setup_code(session: Session) -> str:
    if not needs_setup(session):
        raise Conflict("KronRAG ya tiene propietario.")
    code = secrets.token_urlsafe(24)
    row = insert(Setting).values(key=_SETUP, value=digest(code))
    session.execute(
        row.on_conflict_do_update(index_elements=[Setting.key], set_={"value": row.excluded.value})
    )
    return code


def _valid_password(password: str) -> str:
    if not 12 <= len(password) <= 1000:
        raise Invalid("La contraseña debe tener al menos 12 caracteres.", code="weak_password")
    return _hasher.hash(password)


def create_organization(
    session: Session, *, organization: str, name: str, email: str, password: str
) -> User:
    email = email.strip().lower()
    if session.scalar(select(Organization.id).where(Organization.name == organization)):
        raise Conflict("Ya existe una organización con ese nombre.")
    if session.scalar(select(User.id).where(User.email == email)):
        raise Conflict("Ya existe una cuenta con ese correo.")
    owner = Organization(name=organization)
    session.add(owner)
    session.flush()
    user = User(
        organization_id=owner.id, email=email, name=name, password_hash=_valid_password(password)
    )
    session.add(user)
    session.flush()
    audit.record(session, _user_actor(user), "organization.create", owner.id)
    return user


def setup(
    session: Session, *, code: str, organization: str, name: str, email: str, password: str
) -> User:
    # El bloqueo de la fila hace que, con varios intentos a la vez, nazca un solo propietario.
    stored = session.scalar(select(Setting).where(Setting.key == _SETUP).with_for_update())
    if stored is None or not needs_setup(session):
        raise Conflict("KronRAG ya tiene propietario.", code="already_set_up")
    if not secrets.compare_digest(stored.value, digest(code)):
        raise Forbidden("El código de instalación no es válido.", code="invalid_setup_code")
    user = create_organization(
        session, organization=organization, name=name, email=email, password=password
    )
    session.delete(stored)
    return user


# --- Sesión de la consola -----------------------------------------------------------------


def _user_actor(user: User) -> Actor:
    return Actor(user.organization_id, f"user:{user.id}", SCOPES, name=user.name)


def check_password(session: Session, email: str, password: str, client: str) -> User | None:
    """``None`` si no coincide, ya anotado: quien llama confirma la transacción y luego falla."""
    email = email.strip().lower()
    # Por origen, estricto; por cuenta, holgado: así nadie deja fuera al propietario con facilidad.
    here, anywhere = f"login:{email}:{client}", f"login:{email}"
    _throttled(session, here, 10)
    _throttled(session, anywhere, 100)
    user = session.scalar(select(User).where(User.email == email))
    try:
        _hasher.verify(user.password_hash if user else _DECOY, password)
    except VerificationError:
        user = None
    if user is None:
        _count_failure(session, here, anywhere)
        return None
    session.execute(delete(Throttle).where(Throttle.key == digest(here)))
    if _hasher.check_needs_rehash(user.password_hash):
        user.password_hash = _hasher.hash(password)
    return user


def open_session(session: Session, user: User) -> str:
    session.execute(delete(UserSession).where(UserSession.expires_at <= now()))
    token = secrets.token_urlsafe(32)
    expires = now() + timedelta(hours=settings().session_hours)
    session.add(UserSession(user_id=user.id, token_hash=digest(token), expires_at=expires))
    return token


def close_session(session: Session, token: str) -> None:
    session.execute(delete(UserSession).where(UserSession.token_hash == digest(token)))


def set_password(session: Session, email: str, password: str) -> None:
    user = session.scalar(select(User).where(User.email == email.strip().lower()))
    if user is None:
        raise NotFound("No existe esa cuenta.")
    user.password_hash = _valid_password(password)
    session.execute(delete(UserSession).where(UserSession.user_id == user.id))
    audit.record(session, _user_actor(user), "user.password", user.id)


def actor_for_session(session: Session, token: str) -> Actor:
    user = session.scalar(
        select(User)
        .join(UserSession, UserSession.user_id == User.id)
        .where(UserSession.token_hash == digest(token), UserSession.expires_at > now())
    )
    if user is None:
        raise Unauthorized("La sesión ha caducado.", code="session_expired")
    return _user_actor(user)


# --- Claves de API ------------------------------------------------------------------------


def create_key(
    session: Session,
    actor: Actor,
    *,
    name: str,
    scopes: list[str],
    knowledge_base_ids: list[uuid.UUID] | None,
    expires_at: datetime | None,
    external_id: str | None = None,
) -> tuple[ApiKey, str]:
    actor.require_all_bases()
    if not scopes or not set(scopes) <= SCOPES:
        raise Invalid(f"Alcances admitidos: {', '.join(sorted(SCOPES))}.")
    # Nadie concede lo que no tiene.
    for scope in sorted(set(scopes) - actor.scopes):
        raise Forbidden(f"No puedes conceder «{scope}».", code="missing_scope")
    if "bases:manage" in scopes and "admin" not in scopes and knowledge_base_ids is not None:
        raise Invalid("La clave gestora solo ve las bases que crea.", code="managed_bases")
    if knowledge_base_ids is not None:
        known = session.scalar(
            select(func.count())
            .select_from(KnowledgeBase)
            .where(
                KnowledgeBase.organization_id == actor.organization_id,
                KnowledgeBase.id.in_(knowledge_base_ids),
            )
        )
        if not knowledge_base_ids or known != len(set(knowledge_base_ids)):
            raise NotFound("No existe alguna de esas bases de conocimiento.")
    if expires_at is not None and (expires_at.tzinfo is None or expires_at <= now()):
        raise Invalid("La caducidad debe ser una fecha futura con zona horaria.")
    if external_id is not None:
        # Una clave declarativa no se duplica aunque dos clientes intenten crearla.
        session.execute(
            select(Organization.id)
            .where(Organization.id == actor.organization_id)
            .with_for_update()
        ).scalar_one()
        if session.scalar(
            select(ApiKey.id).where(
                ApiKey.organization_id == actor.organization_id, ApiKey.external_id == external_id
            )
        ):
            raise Conflict("Ya existe una clave con ese identificador.", code="key_exists")
    prefix, secret = secrets.token_hex(4), secrets.token_urlsafe(32)
    full = f"{KEY_PREFIX}_{prefix}_{secret}"
    key = ApiKey(
        organization_id=actor.organization_id,
        external_id=external_id,
        name=name,
        prefix=f"{KEY_PREFIX}_{prefix}",
        secret_hash=digest(full),
        scopes=sorted(set(scopes)),
        knowledge_base_ids=knowledge_base_ids,
        expires_at=expires_at,
    )
    session.add(key)
    session.flush()
    audit.record(session, actor, "api_key.create", key.id, scopes=key.scopes)
    return key, full


def revoke_key(session: Session, actor: Actor, key_id: uuid.UUID) -> None:
    actor.require_all_bases()
    key = session.scalar(
        select(ApiKey).where(ApiKey.id == key_id, ApiKey.organization_id == actor.organization_id)
    )
    if key is None:
        raise NotFound("No existe esa clave.")
    if key.revoked_at is None:
        key.revoked_at = now()
        audit.record(session, actor, "api_key.revoke", key.id)


def actor_for_key(session: Session, presented: str) -> Actor:
    key = session.scalar(select(ApiKey).where(ApiKey.secret_hash == digest(presented)))
    if key is None or key.revoked_at or (key.expires_at and key.expires_at <= now()):
        raise Unauthorized("La clave de API no es válida.", code="invalid_api_key")
    # Una escritura por minuto como mucho: no hace falta más para saber si se usa.
    session.execute(
        text(
            "UPDATE api_key SET last_used_at = now() WHERE id = :id AND "
            "(last_used_at IS NULL OR last_used_at < now() - interval '1 minute')"
        ),
        {"id": key.id},
    )
    bases = None if key.knowledge_base_ids is None else frozenset(key.knowledge_base_ids)
    manager = None
    if "bases:manage" in key.scopes and "admin" not in key.scopes:
        manager = key.id
        owned = frozenset(
            session.scalars(
                select(KnowledgeBase.id).where(
                    KnowledgeBase.organization_id == key.organization_id,
                    KnowledgeBase.manager_key_id == key.id,
                )
            )
        )
        bases = owned if bases is None else owned & bases
    return Actor(
        key.organization_id,
        f"key:{key.id}",
        frozenset(key.scopes),
        bases,
        key.name,
        manager,
        key.id,
    )
