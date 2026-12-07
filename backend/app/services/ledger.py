"""Ledger engine: exact-decimal balances computed by the database.

Balances are never stored; they are derived from the opening balance and the ordered
transactions, so an edit/backdate/reversal can never leave stale balances behind.
Deterministic ordering: transaction_date, created_at, id (PRD 6.2).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import String, and_, case, cast, func, or_, select
from sqlalchemy.orm import Session

from app.models import Account, Transaction
from app.services.common import ZERO, escape_like, local_bounds, money

SIGNED = case((Transaction.direction == "CREDIT", Transaction.amount), else_=-Transaction.amount)
CREDIT_AMT = case((Transaction.direction == "CREDIT", Transaction.amount), else_=0)
DEBIT_AMT = case((Transaction.direction == "DEBIT", Transaction.amount), else_=0)
ORDER_COLS = (Transaction.transaction_date, Transaction.created_at, Transaction.id)


@dataclass
class TxnFilters:
    account_id: uuid.UUID | None = None
    date_from: date | None = None
    date_to: date | None = None
    amount_min: Decimal | None = None
    amount_max: Decimal | None = None
    q: str | None = None
    counterparty: str | None = None
    reference_id: str | None = None
    category_id: uuid.UUID | None = None
    payment_mode: str | None = None
    direction: str | None = None
    status: str | None = None
    source: str | None = None


def conditions(workspace_id: uuid.UUID, f: TxnFilters, tz: ZoneInfo) -> list[Any]:
    c: list[Any] = [Transaction.workspace_id == workspace_id]
    if f.account_id:
        c.append(Transaction.account_id == f.account_id)
    start, end = local_bounds(f.date_from, f.date_to, tz)
    if start:
        c.append(Transaction.transaction_date >= start)
    if end:
        c.append(Transaction.transaction_date < end)
    if f.amount_min is not None:
        c.append(Transaction.amount >= f.amount_min)
    if f.amount_max is not None:
        c.append(Transaction.amount <= f.amount_max)
    if f.category_id:
        c.append(Transaction.category_id == f.category_id)
    if f.direction:
        c.append(Transaction.direction == f.direction.upper())
    if f.status:
        c.append(Transaction.status == f.status.upper())
    if f.source:
        c.append(Transaction.source == f.source.upper())
    if f.payment_mode:
        c.append(Transaction.payment_mode.ilike(f"%{escape_like(f.payment_mode)}%", escape="\\"))
    if f.counterparty:
        c.append(Transaction.counterparty.ilike(f"%{escape_like(f.counterparty)}%", escape="\\"))
    if f.reference_id:
        c.append(Transaction.reference_id.ilike(f"%{escape_like(f.reference_id)}%", escape="\\"))
    if f.q:
        like = f"%{escape_like(f.q.strip())}%"
        c.append(
            or_(
                Transaction.counterparty.ilike(like, escape="\\"),
                Transaction.description.ilike(like, escape="\\"),
                Transaction.reference_id.ilike(like, escape="\\"),
                Transaction.payment_mode.ilike(like, escape="\\"),
                cast(Transaction.amount, String).ilike(like, escape="\\"),
            )
        )
    return c


def account_balances(db: Session, account_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[Decimal, int]]:
    """account_id -> (sum of signed amounts, transaction count)."""
    if not account_ids:
        return {}
    rows = db.execute(
        select(Transaction.account_id, func.coalesce(func.sum(SIGNED), 0), func.count()).where(Transaction.account_id.in_(account_ids)).group_by(Transaction.account_id)
    ).all()
    return {r[0]: (money(r[1]), r[2]) for r in rows}


def current_balance(db: Session, account: Account) -> Decimal:
    net, _ = account_balances(db, [account.id]).get(account.id, (ZERO, 0))
    return money(account.opening_balance + net)


def balance_before(db: Session, account: Account, before_utc: datetime | None) -> Decimal:
    """Balance immediately before an instant (opening balance if nothing earlier)."""
    q = select(func.coalesce(func.sum(SIGNED), 0)).where(Transaction.account_id == account.id)
    if before_utc is not None:
        q = q.where(Transaction.transaction_date < before_utc)
    return money(account.opening_balance + db.scalar(q))


def period_totals(db: Session, account: Account, start_utc: datetime | None, end_utc: datetime | None) -> tuple[Decimal, Decimal]:
    q = select(func.coalesce(func.sum(CREDIT_AMT), 0), func.coalesce(func.sum(DEBIT_AMT), 0)).where(Transaction.account_id == account.id)
    if start_utc:
        q = q.where(Transaction.transaction_date >= start_utc)
    if end_utc:
        q = q.where(Transaction.transaction_date < end_utc)
    cr, dr = db.execute(q).one()
    return money(cr), money(dr)


def running_balance_subquery(account: Account):  # type: ignore[no-untyped-def]
    return (
        select(
            Transaction.id.label("tid"),
            (account.opening_balance + func.sum(SIGNED).over(order_by=ORDER_COLS, rows=(None, 0))).label("rb"),
        )
        .where(Transaction.account_id == account.id)
        .subquery("rb")
    )


def query_transactions(
    db: Session,
    workspace_id: uuid.UUID,
    tz: ZoneInfo,
    f: TxnFilters,
    *,
    account: Account | None,
    sort: str = "date",
    order: str = "desc",
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[tuple[Transaction, Decimal | None]], int, dict[str, Decimal]]:
    conds = conditions(workspace_id, f, tz)
    direction = (lambda col: col.asc()) if order == "asc" else (lambda col: col.desc())
    if sort == "amount":
        order_by = [direction(Transaction.amount), *[direction(c) for c in ORDER_COLS]]
    elif sort == "created":
        order_by = [direction(Transaction.created_at), direction(Transaction.id)]
    else:
        order_by = [direction(c) for c in ORDER_COLS]

    total = db.scalar(select(func.count()).select_from(Transaction).where(and_(*conds))) or 0
    cr, dr = db.execute(select(func.coalesce(func.sum(CREDIT_AMT), 0), func.coalesce(func.sum(DEBIT_AMT), 0)).where(and_(*conds))).one()
    totals = {"credits": money(cr), "debits": money(dr), "net": money(cr - dr)}

    offset = (page - 1) * page_size
    if account is not None:
        rb = running_balance_subquery(account)
        stmt = select(Transaction, rb.c.rb).join(rb, rb.c.tid == Transaction.id).where(and_(*conds)).order_by(*order_by).offset(offset).limit(page_size)
        rows = [(t, money(b)) for t, b in db.execute(stmt).all()]
    else:
        stmt = select(Transaction).where(and_(*conds)).order_by(*order_by).offset(offset).limit(page_size)
        rows = [(t, None) for t in db.scalars(stmt).all()]
    return rows, total, totals
