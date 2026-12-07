"""Workspace bootstrap, token issuing and outbound email."""
from __future__ import annotations

import logging
import smtplib
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AuthToken, Category, RefreshToken, User, Workspace, WorkspaceMember
from app.security import create_access_token, new_opaque_token, sha256_hex

log = logging.getLogger("app.email")

DEFAULT_CATEGORIES: list[tuple[str, str]] = [
    ("Sales", "income"), ("Salary", "income"), ("Refunds received", "income"), ("Other income", "income"),
    ("Food & Drinks", "expense"), ("Groceries", "expense"), ("Bills & Recharge", "expense"), ("Rent", "expense"),
    ("Transport", "expense"), ("Shopping", "expense"), ("Health", "expense"), ("Education", "expense"),
    ("Entertainment", "expense"), ("Other expense", "expense"), ("Transfer", "transfer"),
]


def create_workspace(db: Session, owner: User, name: str) -> Workspace:
    s = get_settings()
    ws = Workspace(name=name, base_currency=s.default_currency, timezone=s.default_timezone, created_by=owner.id)
    db.add(ws)
    db.flush()
    db.add(WorkspaceMember(workspace_id=ws.id, user_id=owner.id, role="owner", status="active", can_export=True))
    for cname, ctype in DEFAULT_CATEGORIES:
        db.add(Category(workspace_id=ws.id, name=cname, type=ctype))
    db.flush()
    return ws


def issue_token_pair(db: Session, user: User) -> dict[str, Any]:
    s = get_settings()
    access, ttl = create_access_token(user.id)
    refresh = new_opaque_token()
    db.add(RefreshToken(user_id=user.id, token_hash=sha256_hex(refresh), expires_at=datetime.now(timezone.utc) + timedelta(days=s.refresh_token_days)))
    return {"access_token": access, "refresh_token": refresh, "token_type": "bearer", "expires_in": ttl, "user": {"id": user.id, "email": user.email, "full_name": user.full_name}}


def revoke_all_refresh_tokens(db: Session, user_id: uuid.UUID) -> None:
    db.execute(update(RefreshToken).where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None)).values(revoked_at=datetime.now(timezone.utc)))


def create_auth_token(db: Session, user: User, kind: str, ttl: timedelta) -> str:
    # invalidate older unused tokens of the same kind
    db.execute(update(AuthToken).where(AuthToken.user_id == user.id, AuthToken.kind == kind, AuthToken.used_at.is_(None)).values(used_at=datetime.now(timezone.utc)))
    raw = new_opaque_token()
    db.add(AuthToken(user_id=user.id, kind=kind, token_hash=sha256_hex(raw), expires_at=datetime.now(timezone.utc) + ttl))
    return raw


def consume_auth_token(db: Session, raw: str, kind: str) -> User | None:
    tok = db.scalar(select(AuthToken).where(AuthToken.token_hash == sha256_hex(raw), AuthToken.kind == kind).with_for_update())
    now = datetime.now(timezone.utc)
    if tok is None or tok.used_at is not None or tok.expires_at < now:
        return None
    tok.used_at = now
    return db.get(User, tok.user_id)


def send_email(to: str, subject: str, body: str) -> None:
    s = get_settings()
    if s.email_backend == "smtp" and s.smtp_host:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = s.smtp_from, to, subject
        msg.set_content(body)
        try:
            with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as smtp:
                if s.smtp_starttls:
                    smtp.starttls()
                if s.smtp_user:
                    smtp.login(s.smtp_user, s.smtp_password.get_secret_value())
                smtp.send_message(msg)
        except Exception:  # noqa: BLE001 - never fail the request because email failed
            log.exception("failed to send email")
        return
    # Development fallback ONLY: prints the message (including one-time links) to the server log.
    log.warning("EMAIL_BACKEND=console - email to %s | %s\n%s", to, subject, body)
