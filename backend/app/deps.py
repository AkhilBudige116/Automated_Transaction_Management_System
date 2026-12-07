"""Authentication and workspace/role authorization dependencies."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.errors import AppError, Forbidden
from app.models import User, Workspace, WorkspaceMember
from app.security import decode_access_token


@dataclass
class Ctx:
    user: User
    workspace: Workspace
    member: WorkspaceMember
    request: Request

    @property
    def role(self) -> str:
        return self.member.role

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.workspace.timezone)

    @property
    def can_export(self) -> bool:
        return self.member.role != "viewer" or self.member.can_export


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    auth = request.headers.get("authorization", "")
    scheme, _, token = auth.partition(" ")
    unauthorized = AppError("unauthorized", "Authentication required", 401, headers={"WWW-Authenticate": "Bearer"})
    if scheme.lower() != "bearer" or not token:
        raise unauthorized
    uid = decode_access_token(token)
    if uid is None:
        raise unauthorized
    user = db.get(User, uid)
    if user is None or user.status != "active":
        raise unauthorized
    request.state.user_id = str(user.id)
    return user


def get_ctx(
    request: Request,
    x_workspace_id: str | None = Header(default=None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Ctx:
    q = select(WorkspaceMember).where(WorkspaceMember.user_id == user.id, WorkspaceMember.status == "active")
    if x_workspace_id:
        try:
            wid = uuid.UUID(x_workspace_id)
        except ValueError:
            raise AppError("validation_error", "X-Workspace-Id must be a UUID", 422) from None
        member = db.scalar(q.where(WorkspaceMember.workspace_id == wid))
        if member is None:
            raise Forbidden("You are not a member of this workspace")
    else:
        members = db.scalars(q).all()
        if len(members) != 1:
            raise AppError("validation_error", "X-Workspace-Id header is required", 422)
        member = members[0]
    ws = db.get(Workspace, member.workspace_id)
    assert ws is not None
    return Ctx(user=user, workspace=ws, member=member, request=request)


def require_roles(*roles: str):  # type: ignore[no-untyped-def]
    def dep(ctx: Ctx = Depends(get_ctx)) -> Ctx:
        if ctx.role not in roles:
            raise Forbidden()
        return ctx

    return dep


require_owner = require_roles("owner")
require_editor = require_roles("owner", "editor")


def require_export(ctx: Ctx = Depends(get_ctx)) -> Ctx:
    if not ctx.can_export:
        raise Forbidden("Your role does not allow exporting data")
    return ctx
