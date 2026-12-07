from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app import idempotency
from app.db import get_db
from app.deps import Ctx, get_ctx, require_editor
from app.models import Notification, ProcessingJob, utcnow
from app.routers.filters import Paging
from app.schemas import ConfirmJobIn, RejectJobIn
from app.services import jobs as svc, serializers

router = APIRouter(tags=["review"])
STATUSES = {"QUEUED", "PROCESSING", "READY_FOR_REVIEW", "NEEDS_REVIEW", "FAILED", "CONFIRMED", "REJECTED"}


@router.get("/processing-jobs")
def list_jobs(
    status: str | None = None, account_id: uuid.UUID | None = None, active: bool = False, paging: Paging = Depends(),
    ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db),
) -> dict:
    conds = [ProcessingJob.workspace_id == ctx.workspace.id]
    if status:
        wanted = [s.strip().upper() for s in status.split(",") if s.strip().upper() in STATUSES]
        conds.append(ProcessingJob.status.in_(wanted or ["__none__"]))
    if active:
        conds.append(ProcessingJob.status.not_in(["CONFIRMED", "REJECTED"]))
    if account_id:
        conds.append(ProcessingJob.account_id == account_id)
    total = db.scalar(select(func.count()).select_from(ProcessingJob).where(*conds)) or 0
    rows = db.scalars(select(ProcessingJob).where(*conds).order_by(ProcessingJob.created_at.desc(), ProcessingJob.id).offset((paging.page - 1) * paging.page_size).limit(paging.page_size)).all()
    return {"items": [svc.job_out(db, ctx, j) for j in rows], "total": total, "page": paging.page, "page_size": paging.page_size}


@router.get("/processing-jobs/{job_id}")
def get_job(job_id: uuid.UUID, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)) -> dict:
    return svc.job_out(db, ctx, svc.load_job(db, ctx, job_id))


@router.post("/processing-jobs/{job_id}/retry")
def retry(job_id: uuid.UUID, ctx: Ctx = Depends(require_editor), db: Session = Depends(get_db)) -> dict:
    job = svc.retry_job(db, ctx, job_id)
    db.commit()
    return svc.job_out(db, ctx, job)


@router.post("/processing-jobs/{job_id}/reject")
def reject(job_id: uuid.UUID, body: RejectJobIn | None = None, ctx: Ctx = Depends(require_editor), db: Session = Depends(get_db)) -> dict:
    job = svc.reject_job(db, ctx, job_id, body.reason if body else None)
    db.commit()
    return svc.job_out(db, ctx, job)


@router.post("/processing-jobs/{job_id}/confirm")
def confirm(
    job_id: uuid.UUID, body: ConfirmJobIn, response: Response, idempotency_key: str | None = Header(default=None),
    ctx: Ctx = Depends(require_editor), db: Session = Depends(get_db),
) -> Any:
    def handler() -> tuple[int, Any]:
        job, txn = svc.confirm_job(db, ctx, job_id, body)
        return 200, {"job": svc.job_out(db, ctx, job), "transaction": serializers.transaction_out(db, ctx, txn)}

    status, data, replayed = idempotency.run(db, ctx, key=idempotency_key, endpoint=f"POST /processing-jobs/{job_id}/confirm", payload=body.model_dump(mode="json"), handler=handler)
    if replayed:
        response.headers["Idempotent-Replay"] = "true"
    return data


@router.get("/notifications")
def notifications(unread_only: bool = False, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)) -> list[dict]:
    q = select(Notification).where(Notification.workspace_id == ctx.workspace.id, Notification.user_id == ctx.user.id)
    if unread_only:
        q = q.where(Notification.read_at.is_(None))
    rows = db.scalars(q.order_by(Notification.created_at.desc()).limit(50)).all()
    return [
        {"id": n.id, "kind": n.kind, "title": n.title, "message": n.message, "job_id": n.job_id, "read": n.read_at is not None, "created_at": n.created_at}
        for n in rows
    ]


@router.post("/notifications/read-all", status_code=204)
def read_all(ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)) -> Response:
    db.execute(update(Notification).where(Notification.workspace_id == ctx.workspace.id, Notification.user_id == ctx.user.id, Notification.read_at.is_(None)).values(read_at=utcnow()))
    db.commit()
    return Response(status_code=204)
