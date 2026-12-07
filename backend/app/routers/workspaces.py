from __future__ import annotations

import json
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Response
from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit
from app.config import get_settings
from app.db import get_db
from app.deps import Ctx, current_user, get_ctx, require_owner
from app.errors import AppError, BusinessRule, NotFound
from app.models import Account, AuditEvent, Category, EvidenceFile, ProcessingJob, Transaction, User, Workspace, WorkspaceMember, utcnow
from app.schemas import DeletionRequestIn, MemberInviteIn, MemberUpdateIn, WorkspaceUpdateIn
from app.services import identity
from app.services.common import check_currency, get_tz

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


def _ws_out(ws: Workspace, m: WorkspaceMember) -> dict:
    return {"id": ws.id, "name": ws.name, "base_currency": ws.base_currency, "timezone": ws.timezone, "retention_days": ws.retention_days,
            "evidence_retention_days": ws.evidence_retention_days, "deletion_requested_at": ws.deletion_requested_at, "role": m.role,
            "can_export": m.role != "viewer" or m.can_export}


@router.get("")
def list_workspaces(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(select(WorkspaceMember, Workspace).join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
                      .where(WorkspaceMember.user_id == user.id, WorkspaceMember.status == "active").order_by(Workspace.created_at)).all()
    return [{"id": w.id, "name": w.name, "base_currency": w.base_currency, "timezone": w.timezone, "role": m.role, "can_export": m.role != "viewer" or m.can_export} for m, w in rows]


@router.get("/current")
def current(ctx: Ctx = Depends(get_ctx)) -> dict:
    return _ws_out(ctx.workspace, ctx.member)


@router.patch("/current")
def update_current(body: WorkspaceUpdateIn, ctx: Ctx = Depends(require_owner), db: Session = Depends(get_db)) -> dict:
    ws = ctx.workspace
    before, changes = {}, body.model_dump(exclude_unset=True)
    if "timezone" in changes and changes["timezone"]:
        get_tz(changes["timezone"])
    if "base_currency" in changes and changes["base_currency"]:
        changes["base_currency"] = check_currency(changes["base_currency"])
    for k, v in changes.items():
        if k in ("name", "timezone", "base_currency") and v is None:
            continue
        before[k] = getattr(ws, k)
        setattr(ws, k, v)
    audit.audit_ctx(db, ctx, "workspace", ws.id, "workspace.update", before=before, after=changes)
    db.commit()
    return _ws_out(ws, ctx.member)


def _member_out(m: WorkspaceMember, u: User) -> dict:
    return {"user_id": u.id, "email": u.email, "full_name": u.full_name, "role": m.role, "status": m.status, "can_export": m.role != "viewer" or m.can_export, "last_login_at": u.last_login_at}


@router.get("/current/members")
def members(ctx: Ctx = Depends(require_owner), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(select(WorkspaceMember, User).join(User, User.id == WorkspaceMember.user_id).where(WorkspaceMember.workspace_id == ctx.workspace.id).order_by(User.full_name)).all()
    return [_member_out(m, u) for m, u in rows]


@router.post("/current/members", status_code=201)
def invite_member(body: MemberInviteIn, ctx: Ctx = Depends(require_owner), db: Session = Depends(get_db)) -> dict:
    s = get_settings()
    email = body.email.lower()
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        user = User(email=email, full_name=body.full_name.strip(), status="invited")
        db.add(user)
        db.flush()
    existing = db.get(WorkspaceMember, (ctx.workspace.id, user.id))
    if existing:
        raise AppError("conflict", "This user is already a member of the workspace", 409)
    status = "active" if user.status == "active" else "invited"
    m = WorkspaceMember(workspace_id=ctx.workspace.id, user_id=user.id, role=body.role, status=status, can_export=body.can_export if body.can_export is not None else body.role != "viewer")
    db.add(m)
    token = None
    url = None
    if user.status != "active":
        token = identity.create_auth_token(db, user, "invite", timedelta(days=s.invite_days))
        url = f"{s.frontend_url}/accept-invite?token={token}"
    audit.audit_ctx(db, ctx, "member", user.id, "member.invite", after={"email": email, "role": body.role, "status": status})
    db.commit()
    if url:
        identity.send_email(email, f"You have been invited to {ctx.workspace.name}", f"{ctx.user.full_name} invited you to the workspace '{ctx.workspace.name}'.\nSet your password here (valid {s.invite_days} days):\n{url}")
    return {"member": _member_out(m, user), "invite_token": token, "invite_url": url}


@router.patch("/current/members/{user_id}")
def update_member(user_id: uuid.UUID, body: MemberUpdateIn, ctx: Ctx = Depends(require_owner), db: Session = Depends(get_db)) -> dict:
    m = db.scalar(select(WorkspaceMember).where(WorkspaceMember.workspace_id == ctx.workspace.id, WorkspaceMember.user_id == user_id).with_for_update())
    if m is None:
        raise NotFound("Member")
    before = {"role": m.role, "status": m.status, "can_export": m.can_export}
    new_role = body.role or m.role
    new_status = body.status or m.status
    if m.role == "owner" and m.status == "active" and (new_role != "owner" or new_status != "active"):
        owners = db.scalar(select(func.count()).select_from(WorkspaceMember).where(WorkspaceMember.workspace_id == ctx.workspace.id, WorkspaceMember.role == "owner", WorkspaceMember.status == "active")) or 0
        if owners <= 1:
            raise BusinessRule("The workspace must keep at least one active owner")
    if body.status == "active" and m.status == "invited":
        raise BusinessRule("This user has not accepted the invitation yet")
    m.role, m.status = new_role, new_status
    if body.can_export is not None:
        m.can_export = body.can_export
    audit.audit_ctx(db, ctx, "member", user_id, "member.update", before=before, after={"role": m.role, "status": m.status, "can_export": m.can_export})
    if m.status == "inactive":
        identity.revoke_all_refresh_tokens(db, user_id) if not db.scalar(select(func.count()).select_from(WorkspaceMember).where(WorkspaceMember.user_id == user_id, WorkspaceMember.status == "active")) else None
    db.commit()
    return _member_out(m, db.get(User, user_id))  # type: ignore[arg-type]


@router.get("/current/data-export")
def data_export(ctx: Ctx = Depends(require_owner), db: Session = Depends(get_db)) -> Response:
    ws_id = ctx.workspace.id

    def rows(model, *where):  # type: ignore[no-untyped-def]
        cols = [c.name for c in model.__table__.columns if c.name not in ("password_hash", "storage_key", "ocr_text")]
        return [{c: getattr(r, c) for c in cols} for r in db.scalars(select(model).where(*where))]

    data = {
        "exported_at": utcnow(), "workspace": rows(Workspace, Workspace.id == ws_id), "accounts": rows(Account, Account.workspace_id == ws_id),
        "categories": rows(Category, Category.workspace_id == ws_id), "transactions": rows(Transaction, Transaction.workspace_id == ws_id),
        "evidence_files": rows(EvidenceFile, EvidenceFile.workspace_id == ws_id), "processing_jobs": rows(ProcessingJob, ProcessingJob.workspace_id == ws_id),
        "audit_events": rows(AuditEvent, AuditEvent.workspace_id == ws_id),
    }
    audit.audit_ctx(db, ctx, "workspace", ws_id, "export.data")
    db.commit()
    body = json.dumps(jsonable_encoder(data), indent=2)
    return Response(body, media_type="application/json", headers={"Content-Disposition": 'attachment; filename="workspace-data-export.json"'})


@router.post("/current/deletion-request")
def deletion_request(body: DeletionRequestIn, ctx: Ctx = Depends(require_owner), db: Session = Depends(get_db)) -> dict:
    if body.confirm_name.strip() != ctx.workspace.name:
        raise AppError("validation_error", "Type the exact workspace name to confirm", 422, [{"field": "confirm_name", "message": "does not match"}])
    ctx.workspace.deletion_requested_at = utcnow()
    audit.audit_ctx(db, ctx, "workspace", ctx.workspace.id, "workspace.deletion_request", reason="Owner requested deletion; subject to retention and backup policy")
    db.commit()
    return {"deletion_requested_at": ctx.workspace.deletion_requested_at}
