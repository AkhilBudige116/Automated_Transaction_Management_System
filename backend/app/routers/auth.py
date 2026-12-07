from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import audit, ratelimit
from app.config import get_settings
from app.db import get_db
from app.deps import current_user
from app.errors import AppError
from app.models import RefreshToken, User, Workspace, WorkspaceMember
from app.schemas import AcceptInviteIn, ChangePasswordIn, LoginIn, RefreshIn, RegisterIn, ResetConfirmIn, ResetRequestIn
from app.security import hash_password, needs_rehash, sha256_hex, validate_password_policy, verify_password
from app.services import identity

router = APIRouter(prefix="/auth", tags=["auth"])
INVALID = AppError("unauthorized", "Invalid email or password", 401)


def _policy(pw: str) -> None:
    msg = validate_password_policy(pw)
    if msg:
        raise AppError("validation_error", msg, 422, [{"field": "password", "message": msg}])


def _registration_open(db: Session) -> bool:
    return get_settings().allow_open_registration or (db.scalar(select(func.count()).select_from(User)) or 0) == 0


@router.get("/registration-status")
def registration_status(db: Session = Depends(get_db)) -> dict:
    return {"registration_open": _registration_open(db)}


@router.post("/register", status_code=201)
def register(body: RegisterIn, request: Request, db: Session = Depends(get_db)) -> dict:
    ratelimit.check(f"register:{ratelimit.client_ip(request)}", 5)
    # Serialize bootstrap and registration decisions. A user-count check alone
    # permits two first users to race past the open-registration policy.
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": 4815162342})
    if not _registration_open(db):
        raise AppError("forbidden", "Registration is closed. Ask a workspace owner to invite you.", 403)
    _policy(body.password)
    email = body.email.lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise AppError("conflict", "An account with this email already exists", 409)
    user = User(email=email, full_name=body.full_name.strip(), password_hash=hash_password(body.password), status="active")
    db.add(user)
    db.flush()
    ws = identity.create_workspace(db, user, body.workspace_name.strip())
    audit.record(db, workspace_id=ws.id, actor_user_id=user.id, entity_type="workspace", entity_id=ws.id, action="workspace.create", after={"name": ws.name}, request=request)
    pair = identity.issue_token_pair(db, user)
    db.commit()
    return pair


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)) -> dict:
    ratelimit.check(f"login:{ratelimit.client_ip(request)}", get_settings().rate_limit_login_per_minute)
    s = get_settings()
    user = db.scalar(select(User).where(User.email == body.email.lower()).with_for_update())
    now = datetime.now(timezone.utc)
    if user and user.locked_until and user.locked_until > now:
        raise AppError("rate_limited", "Too many failed sign-in attempts. Try again later.", 429, headers={"Retry-After": str(int((user.locked_until - now).total_seconds()))})
    ok = verify_password(body.password, user.password_hash if user else None)
    if not user or not ok or user.status != "active":
        if user and user.status == "active":
            user.failed_login_count += 1
            if user.failed_login_count >= s.max_failed_logins:
                user.locked_until = now + timedelta(minutes=s.lockout_minutes)
                user.failed_login_count = 0
            db.commit()
        raise INVALID
    if needs_rehash(user.password_hash or ""):
        user.password_hash = hash_password(body.password)
    user.failed_login_count, user.locked_until, user.last_login_at = 0, None, now
    pair = identity.issue_token_pair(db, user)
    audit.record(db, workspace_id=None, actor_user_id=user.id, entity_type="user", entity_id=user.id, action="auth.login", request=request)
    db.commit()
    return pair


@router.post("/refresh")
def refresh(body: RefreshIn, request: Request, db: Session = Depends(get_db)) -> dict:
    ratelimit.check(f"refresh:{ratelimit.client_ip(request)}", 60)
    tok = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == sha256_hex(body.refresh_token)).with_for_update())
    now = datetime.now(timezone.utc)
    if tok is None or tok.expires_at < now:
        raise AppError("unauthorized", "Session expired. Please sign in again.", 401)
    if tok.revoked_at is not None:
        # a rotated token was replayed: treat as theft and revoke the whole family
        identity.revoke_all_refresh_tokens(db, tok.user_id)
        db.commit()
        raise AppError("unauthorized", "Session expired. Please sign in again.", 401)
    user = db.get(User, tok.user_id)
    if user is None or user.status != "active":
        raise AppError("unauthorized", "Session expired. Please sign in again.", 401)
    tok.revoked_at = now
    pair = identity.issue_token_pair(db, user)
    db.commit()
    return pair


@router.post("/logout", status_code=204)
def logout(body: RefreshIn, db: Session = Depends(get_db)) -> Response:
    tok = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == sha256_hex(body.refresh_token)))
    if tok and tok.revoked_at is None:
        tok.revoked_at = datetime.now(timezone.utc)
        db.commit()
    return Response(status_code=204)


@router.get("/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    rows = db.execute(
        select(WorkspaceMember, Workspace).join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
        .where(WorkspaceMember.user_id == user.id, WorkspaceMember.status == "active").order_by(Workspace.created_at)
    ).all()
    return {
        "user": {"id": user.id, "email": user.email, "full_name": user.full_name},
        "memberships": [
            {"workspace_id": w.id, "workspace_name": w.name, "role": m.role, "can_export": m.role != "viewer" or m.can_export, "base_currency": w.base_currency, "timezone": w.timezone}
            for m, w in rows
        ],
    }


@router.post("/change-password", status_code=204)
def change_password(body: ChangePasswordIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)) -> Response:
    if not verify_password(body.current_password, user.password_hash):
        raise AppError("validation_error", "Current password is incorrect", 422, [{"field": "current_password", "message": "incorrect"}])
    _policy(body.new_password)
    user.password_hash = hash_password(body.new_password)
    identity.revoke_all_refresh_tokens(db, user.id)
    audit.record(db, workspace_id=None, actor_user_id=user.id, entity_type="user", entity_id=user.id, action="auth.password_change", request=request)
    db.commit()
    return Response(status_code=204)


@router.post("/password-reset/request", status_code=202)
def reset_request(body: ResetRequestIn, request: Request, db: Session = Depends(get_db)) -> dict:
    ratelimit.check(f"reset:{ratelimit.client_ip(request)}", 5)
    s = get_settings()
    user = db.scalar(select(User).where(User.email == body.email.lower(), User.status == "active"))
    if user:
        raw = identity.create_auth_token(db, user, "reset", timedelta(minutes=s.password_reset_minutes))
        db.commit()
        identity.send_email(user.email, "Reset your password", f"Use this link to reset your password (valid {s.password_reset_minutes} minutes):\n{s.frontend_url}/reset-password?token={raw}\n\nIf you did not request this, ignore this email.")
    return {"status": "accepted"}  # identical response whether or not the account exists


@router.post("/password-reset/confirm", status_code=204)
def reset_confirm(body: ResetConfirmIn, request: Request, db: Session = Depends(get_db)) -> Response:
    ratelimit.check(f"reset-confirm:{ratelimit.client_ip(request)}", 10)
    _policy(body.new_password)
    user = identity.consume_auth_token(db, body.token, "reset")
    if user is None or user.status != "active":
        raise AppError("validation_error", "This reset link is invalid or has expired", 422)
    user.password_hash = hash_password(body.new_password)
    user.failed_login_count, user.locked_until = 0, None
    identity.revoke_all_refresh_tokens(db, user.id)
    audit.record(db, workspace_id=None, actor_user_id=user.id, entity_type="user", entity_id=user.id, action="auth.password_reset", request=request)
    db.commit()
    return Response(status_code=204)


@router.post("/accept-invite")
def accept_invite(body: AcceptInviteIn, request: Request, db: Session = Depends(get_db)) -> dict:
    ratelimit.check(f"invite:{ratelimit.client_ip(request)}", 10)
    _policy(body.password)
    user = identity.consume_auth_token(db, body.token, "invite")
    if user is None or user.status == "inactive":
        raise AppError("validation_error", "This invitation is invalid or has expired", 422)
    user.password_hash = hash_password(body.password)
    user.status = "active"
    if body.full_name and body.full_name.strip():
        user.full_name = body.full_name.strip()
    members = db.scalars(select(WorkspaceMember).where(WorkspaceMember.user_id == user.id, WorkspaceMember.status == "invited")).all()
    for m in members:
        m.status = "active"
        audit.record(db, workspace_id=m.workspace_id, actor_user_id=user.id, entity_type="member", entity_id=user.id, action="member.accept_invite", request=request)
    pair = identity.issue_token_pair(db, user)
    db.commit()
    return pair
