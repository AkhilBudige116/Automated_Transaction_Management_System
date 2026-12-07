"""Immutable audit trail. (A DB trigger in the initial migration blocks UPDATE/DELETE.)"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.models import AuditEvent


def _jsonable(v: Any) -> Any:
    if isinstance(v, Decimal):
        return f"{v:.2f}"
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    return v


def record(
    db: Session,
    *,
    workspace_id: uuid.UUID | None,
    actor_user_id: uuid.UUID | None,
    entity_type: str,
    entity_id: Any,
    action: str,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    reason: str | None = None,
    request: Any = None,
) -> AuditEvent:
    ip = None
    rid = None
    if request is not None:
        rid = getattr(getattr(request, "state", None), "request_id", None)
        ip = request.client.host if getattr(request, "client", None) else None
    ev = AuditEvent(
        workspace_id=workspace_id,
        actor_user_id=actor_user_id,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        action=action,
        before_json=_jsonable(before) if before is not None else None,
        after_json=_jsonable(after) if after is not None else None,
        reason=reason,
        request_id=rid,
        ip_address=ip,
    )
    db.add(ev)
    return ev


def audit_ctx(db: Session, ctx: Any, entity_type: str, entity_id: Any, action: str, **kw: Any) -> AuditEvent:
    return record(db, workspace_id=ctx.workspace.id, actor_user_id=ctx.user.id, entity_type=entity_type, entity_id=entity_id, action=action, request=ctx.request, **kw)
