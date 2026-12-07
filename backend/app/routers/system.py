"""Health, meta/config and audit-event search."""
from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func, select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import Ctx, get_ctx, require_owner
from app.models import AuditEvent
from app.routers.filters import Paging
from app.services import serializers
from app.services.common import CURRENCIES, PAYMENT_MODES, local_bounds
from app.storage import get_storage

router = APIRouter(tags=["system"])

ALLOWED_EXTENSIONS = [".jpg", ".jpeg", ".png", ".webp", ".pdf"]
ALLOWED_MIME = ["image/jpeg", "image/png", "image/webp", "application/pdf"]


@router.get("/health")
def health() -> dict:
    return {"status": "ok"}


@router.get("/health/ready")
def ready(db: Session = Depends(get_db)) -> dict:
    try:
        db.execute(text("SELECT 1"))
        dbs = "ok"
    except Exception:  # noqa: BLE001
        dbs = "error"
    try:
        st = "ok" if get_storage().healthy() else "error"
    except Exception:  # noqa: BLE001
        st = "error"
    return {"status": "ok" if dbs == st == "ok" else "degraded", "database": dbs, "storage": st}


@router.get("/meta/config")
def meta_config(_: Ctx = Depends(get_ctx)) -> dict:
    s = get_settings()
    return {
        "max_upload_mb": s.max_upload_mb, "max_pdf_pages": s.max_pdf_pages, "allowed_extensions": ALLOWED_EXTENSIONS, "allowed_mime_types": ALLOWED_MIME,
        "currencies": sorted(CURRENCIES), "payment_modes": PAYMENT_MODES, "ocr_provider": s.ocr_provider, "ai_provider": s.ai_provider, "auto_posting": False,
    }


@router.get("/audit-events")
def audit_events(
    entity_type: str | None = None, entity_id: str | None = None, action: str | None = None, actor_user_id: uuid.UUID | None = None,
    date_from: date | None = None, date_to: date | None = None, paging: Paging = Depends(),
    ctx: Ctx = Depends(require_owner), db: Session = Depends(get_db),
) -> dict:
    conds = [AuditEvent.workspace_id == ctx.workspace.id]
    if entity_type:
        conds.append(AuditEvent.entity_type == entity_type)
    if entity_id:
        conds.append(AuditEvent.entity_id == entity_id)
    if action:
        conds.append(AuditEvent.action.ilike(f"{action.replace('%', '')}%"))
    if actor_user_id:
        conds.append(AuditEvent.actor_user_id == actor_user_id)
    start, end = local_bounds(date_from, date_to, ctx.tz)
    if start:
        conds.append(AuditEvent.created_at >= start)
    if end:
        conds.append(AuditEvent.created_at < end)
    total = db.scalar(select(func.count()).select_from(AuditEvent).where(and_(*conds))) or 0
    rows = db.scalars(select(AuditEvent).where(and_(*conds)).order_by(AuditEvent.created_at.desc(), AuditEvent.id).offset((paging.page - 1) * paging.page_size).limit(paging.page_size)).all()
    return {"items": serializers.audit_out(db, list(rows)), "total": total, "page": paging.page, "page_size": paging.page_size}
