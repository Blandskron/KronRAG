"""Auditoría: cada cambio se anota en su misma transacción. Sin secretos ni contenido."""

import uuid
from typing import Any

from sqlalchemy.orm import Session

from kronrag.access.actor import Actor
from kronrag.core.models import AuditEvent


def record(session: Session, actor: Actor, action: str, target: uuid.UUID, **detail: Any) -> None:
    session.add(
        AuditEvent(
            organization_id=actor.organization_id,
            actor=actor.label,
            action=action,
            target=str(target),
            detail=detail,
        )
    )
