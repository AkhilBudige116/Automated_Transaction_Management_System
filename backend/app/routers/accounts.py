from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import audit
from app.db import get_db
from app.deps import Ctx, get_ctx, require_editor
from app.errors import AppError, BusinessRule, Forbidden
from app.models import Account, Transaction
from app.routers.filters import Paging, txn_filters
from app.schemas import AccountCreateIn, AccountOut, AccountUpdateIn
from app.services import ledger, serializers
from app.services.common import check_currency, local_bounds, local_date
from app.services.transactions import get_account
from app.services.ledger import TxnFilters

router = APIRouter(prefix="/accounts", tags=["accounts"])


def _one(db: Session, a: Account) -> dict:
    return serializers.accounts_out(db, [a])[0]


@router.get("", response_model=list[AccountOut])
def list_accounts(include_archived: bool = False, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)) -> list[dict]:
    q = select(Account).where(Account.workspace_id == ctx.workspace.id).order_by(Account.status, Account.name)
    if not include_archived:
        q = q.where(Account.status == "active")
    return serializers.accounts_out(db, list(db.scalars(q)))


@router.post("", response_model=AccountOut, status_code=201)
def create_account(body: AccountCreateIn, ctx: Ctx = Depends(require_editor), db: Session = Depends(get_db)) -> dict:
    cur = check_currency(body.currency)
    a = Account(workspace_id=ctx.workspace.id, name=body.name, account_type=body.account_type, currency=cur, opening_balance=body.opening_balance, opening_balance_date=body.opening_balance_date)
    db.add(a)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise AppError("conflict", "An account with this name already exists", 409) from None
    audit.audit_ctx(db, ctx, "account", a.id, "account.create", after={"name": a.name, "currency": cur, "opening_balance": a.opening_balance, "opening_balance_date": a.opening_balance_date})
    db.commit()
    return _one(db, a)


@router.get("/{account_id}", response_model=AccountOut)
def get_one(account_id: uuid.UUID, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)) -> dict:
    return _one(db, get_account(db, ctx, account_id))


@router.patch("/{account_id}", response_model=AccountOut)
def update_account(account_id: uuid.UUID, body: AccountUpdateIn, ctx: Ctx = Depends(require_editor), db: Session = Depends(get_db)) -> dict:
    a = get_account(db, ctx, account_id, lock=True)
    data = body.model_dump(exclude_unset=True)
    owner_only = {"status", "opening_balance", "opening_balance_date"} & data.keys()
    if owner_only and ctx.role != "owner":
        raise Forbidden("Only the workspace owner can archive accounts or change opening balances")
    if "status" in data and data["status"] is None:
        data.pop("status")
    if "name" in data and (data["name"] is None or not data["name"].strip()):
        data.pop("name")

    ob_change = ("opening_balance" in data and data["opening_balance"] is not None and data["opening_balance"] != a.opening_balance) or (
        "opening_balance_date" in data and data["opening_balance_date"] is not None and data["opening_balance_date"] != a.opening_balance_date)
    if ob_change:
        if not (data.get("reason") or "").strip() or len(data["reason"].strip()) < 3:
            raise AppError("validation_error", "A reason is required when changing the opening balance or its effective date", 422, [{"field": "reason", "message": "required"}])
        new_date = data.get("opening_balance_date") or a.opening_balance_date
        first = db.scalar(select(func.min(Transaction.transaction_date)).where(Transaction.account_id == a.id))
        if first is not None and local_date(first, ctx.tz) < new_date:
            raise BusinessRule(f"The account has transactions dated {local_date(first, ctx.tz).isoformat()}, before the new opening balance date. Move or reverse them first.")
    before = {k: getattr(a, k) for k in ("name", "account_type", "status", "opening_balance", "opening_balance_date")}
    for k in ("name", "account_type", "status", "opening_balance", "opening_balance_date"):
        if k in data and data[k] is not None:
            setattr(a, k, data[k])
    after = {k: getattr(a, k) for k in before}
    diff_b = {k: v for k, v in before.items() if v != after[k]}
    diff_a = {k: v for k, v in after.items() if v != before[k]}
    if diff_a:
        action = "account.opening_balance_change" if ob_change else "account.archive" if "status" in diff_a else "account.update"
        audit.audit_ctx(db, ctx, "account", a.id, action, before=diff_b, after=diff_a, reason=(data.get("reason") or None))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise AppError("conflict", "An account with this name already exists", 409) from None
    return _one(db, a)


@router.get("/{account_id}/ledger")
def account_ledger(
    account_id: uuid.UUID,
    f: TxnFilters = Depends(txn_filters),
    order: str = Query("asc", pattern="^(asc|desc)$"),
    paging: Paging = Depends(),
    ctx: Ctx = Depends(get_ctx),
    db: Session = Depends(get_db),
) -> dict:
    a = get_account(db, ctx, account_id)
    f.account_id = a.id
    rows, total, _ = ledger.query_transactions(db, ctx.workspace.id, ctx.tz, f, account=a, order=order, page=paging.page, page_size=paging.page_size)
    start, end = local_bounds(f.date_from, f.date_to, ctx.tz)
    opening = ledger.balance_before(db, a, start) if start else a.opening_balance
    closing = ledger.balance_before(db, a, end) if end else ledger.current_balance(db, a)
    credits, debits = ledger.period_totals(db, a, start, end)
    return {
        "account": _one(db, a), "date_from": f.date_from, "date_to": f.date_to, "opening_balance": opening, "closing_balance": closing,
        "total_credits": credits, "total_debits": debits, "items": serializers.transactions_out(db, ctx, rows),
        "total": total, "page": paging.page, "page_size": paging.page_size,
    }
