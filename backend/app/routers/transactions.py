from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, idempotency
from app.db import get_db
from app.deps import Ctx, get_ctx, require_editor
from app.errors import NotFound
from app.models import AuditEvent, EvidenceFile, Transaction
from app.routers.filters import Paging, txn_filters
from app.schemas import LinkEvidenceIn, ReverseIn, TransactionCreateIn, TransactionUpdateIn
from app.services import ledger, serializers, transactions as svc
from app.services.ledger import TxnFilters

router = APIRouter(prefix="/transactions", tags=["transactions"])


@router.get("")
def list_transactions(
    f: TxnFilters = Depends(txn_filters),
    sort: str = Query("date", pattern="^(date|amount|created)$"),
    order: str = Query("desc", pattern="^(asc|desc)$"),
    paging: Paging = Depends(),
    ctx: Ctx = Depends(get_ctx),
    db: Session = Depends(get_db),
) -> dict:
    account = svc.get_account(db, ctx, f.account_id) if f.account_id else None
    rows, total, totals = ledger.query_transactions(db, ctx.workspace.id, ctx.tz, f, account=account, sort=sort, order=order, page=paging.page, page_size=paging.page_size)
    return {"items": serializers.transactions_out(db, ctx, rows), "total": total, "page": paging.page, "page_size": paging.page_size, "totals": totals}


@router.post("", status_code=201)
def create_transaction(
    body: TransactionCreateIn,
    response: Response,
    idempotency_key: str | None = Header(default=None),
    ctx: Ctx = Depends(require_editor),
    db: Session = Depends(get_db),
) -> Any:
    def handler() -> tuple[int, Any]:
        t = svc.post_transaction(db, ctx, **body.model_dump())
        return 201, serializers.transaction_out(db, ctx, t)

    status, data, replayed = idempotency.run(db, ctx, key=idempotency_key, endpoint="POST /transactions", payload=body.model_dump(), handler=handler)
    response.status_code = status
    if replayed:
        response.headers["Idempotent-Replay"] = "true"
    return data


def _get(db: Session, ctx: Ctx, txn_id: uuid.UUID) -> Transaction:
    return svc.load_transaction(db, ctx, txn_id)


@router.get("/{txn_id}")
def get_transaction(txn_id: uuid.UUID, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)) -> dict:
    return serializers.transaction_out(db, ctx, _get(db, ctx, txn_id))


@router.patch("/{txn_id}")
def update_transaction(txn_id: uuid.UUID, body: TransactionUpdateIn, ctx: Ctx = Depends(require_editor), db: Session = Depends(get_db)) -> dict:
    changes = body.model_dump(exclude_unset=True, exclude={"version", "reason", "duplicate_acknowledged"})
    t = svc.update_transaction(db, ctx, txn_id, changes, version=body.version, reason=body.reason, ack=body.duplicate_acknowledged)
    db.commit()
    return serializers.transaction_out(db, ctx, t)


@router.post("/{txn_id}/reverse")
def reverse_transaction(
    txn_id: uuid.UUID, body: ReverseIn, response: Response, idempotency_key: str | None = Header(default=None),
    ctx: Ctx = Depends(require_editor), db: Session = Depends(get_db),
) -> Any:
    def handler() -> tuple[int, Any]:
        orig, rev = svc.reverse_transaction(db, ctx, txn_id, body.reason)
        return 200, {"original": serializers.transaction_out(db, ctx, orig), "reversal": serializers.transaction_out(db, ctx, rev)}

    status, data, replayed = idempotency.run(db, ctx, key=idempotency_key, endpoint=f"POST /transactions/{txn_id}/reverse", payload=body.model_dump(), handler=handler)
    if replayed:
        response.headers["Idempotent-Replay"] = "true"
    return data


@router.post("/{txn_id}/evidence")
def attach_evidence(txn_id: uuid.UUID, body: LinkEvidenceIn, ctx: Ctx = Depends(require_editor), db: Session = Depends(get_db)) -> dict:
    t = _get(db, ctx, txn_id)
    ev = db.scalar(select(EvidenceFile).where(EvidenceFile.id == body.evidence_id, EvidenceFile.workspace_id == ctx.workspace.id))
    if ev is None:
        raise NotFound("Evidence")
    if svc.link_evidence(db, t, ev.id, body.page_number):
        audit.audit_ctx(db, ctx, "transaction", t.id, "transaction.link_evidence", after={"evidence_id": ev.id, "page_number": body.page_number})
    db.commit()
    return serializers.transaction_out(db, ctx, t)


@router.get("/{txn_id}/audit")
def transaction_audit(txn_id: uuid.UUID, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)) -> list[dict]:
    t = _get(db, ctx, txn_id)
    events = db.scalars(
        select(AuditEvent).where(AuditEvent.workspace_id == ctx.workspace.id, AuditEvent.entity_type == "transaction", AuditEvent.entity_id == str(t.id)).order_by(AuditEvent.created_at, AuditEvent.id)
    ).all()
    return serializers.audit_out(db, list(events))
