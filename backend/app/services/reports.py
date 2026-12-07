"""Dashboard and monthly reports. Built on the ledger SQL primitives so totals reconcile with the ledger (AC-08)."""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select

from app.deps import Ctx
from app.errors import AppError, NotFound
from app.models import Account, Category, ProcessingJob, Transaction
from app.services import ledger, serializers
from app.services.common import ZERO, add_months, local_bounds, money, month_range
from app.services.ledger import CREDIT_AMT, DEBIT_AMT, TxnFilters
from sqlalchemy.orm import Session

MAX_REPORT_MONTHS = 60


def _month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def _grouped_months(db: Session, ctx: Ctx, account_ids: list[uuid.UUID], start_utc, end_utc) -> dict[tuple[uuid.UUID, str], tuple[Decimal, Decimal, int]]:
    month = func.date_trunc("month", func.timezone(ctx.workspace.timezone, Transaction.transaction_date))
    q = select(Transaction.account_id, month, func.coalesce(func.sum(CREDIT_AMT), 0), func.coalesce(func.sum(DEBIT_AMT), 0), func.count()).where(
        Transaction.workspace_id == ctx.workspace.id, Transaction.account_id.in_(account_ids)
    )
    if start_utc:
        q = q.where(Transaction.transaction_date >= start_utc)
    if end_utc:
        q = q.where(Transaction.transaction_date < end_utc)
    q = q.group_by(Transaction.account_id, month)
    return {(a, _month_key(m.date())): (money(cr), money(dr), n) for a, m, cr, dr, n in db.execute(q).all()}


def _accounts(db: Session, ctx: Ctx, account_id: uuid.UUID | None, include_archived: bool) -> list[Account]:
    q = select(Account).where(Account.workspace_id == ctx.workspace.id)
    if account_id:
        q = q.where(Account.id == account_id)
    elif not include_archived:
        q = q.where(Account.status == "active")
    rows = list(db.scalars(q.order_by(Account.name)))
    if account_id and not rows:
        raise NotFound("Account")
    return rows


def monthly_report(db: Session, ctx: Ctx, date_from: date, date_to: date, account_id: uuid.UUID | None) -> dict[str, Any]:
    if date_from > date_to:
        raise AppError("validation_error", "date_from must not be after date_to", 422)
    n_months = (date_to.year - date_from.year) * 12 + date_to.month - date_from.month + 1
    if n_months > MAX_REPORT_MONTHS:
        raise AppError("validation_error", f"Choose a range of at most {MAX_REPORT_MONTHS} months", 422)
    start, end = local_bounds(date_from, date_to, ctx.tz)
    accts = _accounts(db, ctx, account_id, include_archived=True)
    grouped = _grouped_months(db, ctx, [a.id for a in accts], start, end)
    months = [add_months(date(date_from.year, date_from.month, 1), i) for i in range(n_months)]

    out_accounts = []
    for a in accts:
        has_txn = any(k[0] == a.id for k in grouped)
        if a.status == "archived" and not has_txn and not account_id:
            continue
        opening_total = ledger.balance_before(db, a, start)
        running = opening_total
        rows = []
        tc = td = ZERO
        for m in months:
            cr, dr, n = grouped.get((a.id, _month_key(m)), (ZERO, ZERO, 0))
            opening = running
            running = money(opening + cr - dr)
            tc, td = tc + cr, td + dr
            rows.append({"month": _month_key(m), "opening_balance": opening, "credits": cr, "debits": dr, "net": money(cr - dr), "closing_balance": running, "transaction_count": n})
        out_accounts.append({
            "account_id": a.id, "account_name": a.name, "currency": a.currency, "opening_balance": opening_total, "total_credits": money(tc),
            "total_debits": money(td), "net": money(tc - td), "closing_balance": running, "months": rows,
        })

    cat = (
        select(Transaction.currency, Transaction.category_id, func.coalesce(func.sum(CREDIT_AMT), 0), func.coalesce(func.sum(DEBIT_AMT), 0), func.count())
        .where(Transaction.workspace_id == ctx.workspace.id, Transaction.account_id.in_([a.id for a in accts]))
    )
    if start:
        cat = cat.where(Transaction.transaction_date >= start)
    if end:
        cat = cat.where(Transaction.transaction_date < end)
    cat_rows = db.execute(cat.group_by(Transaction.currency, Transaction.category_id)).all()
    names = {c.id: c for c in db.scalars(select(Category).where(Category.workspace_id == ctx.workspace.id))}
    categories = []
    for cur, cid, cr, dr, n in cat_rows:
        c = names.get(cid)
        categories.append({
            "category_id": cid, "category_name": c.name if c else "Uncategorised", "category_type": c.type if c else "other", "currency": cur,
            "credits": money(cr), "debits": money(dr), "net": money(cr - dr), "transaction_count": n,
        })
    categories.sort(key=lambda r: (r["currency"], -(r["credits"] + r["debits"])))
    return {"date_from": date_from, "date_to": date_to, "timezone": ctx.workspace.timezone, "accounts": out_accounts, "categories": categories}


def dashboard(db: Session, ctx: Ctx, month: str, account_id: uuid.UUID | None) -> dict[str, Any]:
    first, last = month_range(month)
    start, end = local_bounds(first, last, ctx.tz)
    accts = _accounts(db, ctx, account_id, include_archived=False)
    balances = ledger.account_balances(db, [a.id for a in accts])
    acc_rows = []
    totals: dict[str, dict[str, Decimal]] = {}
    for a in accts:
        opening = ledger.balance_before(db, a, start)
        cr, dr = ledger.period_totals(db, a, start, end)
        closing = money(opening + cr - dr)
        net_all, _ = balances.get(a.id, (ZERO, 0))
        acc_rows.append({
            "id": a.id, "name": a.name, "currency": a.currency, "opening_balance": opening, "credits": cr, "debits": dr, "net": money(cr - dr),
            "closing_balance": closing, "current_balance": money(a.opening_balance + net_all),
        })
        t = totals.setdefault(a.currency, {"opening_balance": ZERO, "credits": ZERO, "debits": ZERO, "closing_balance": ZERO})
        t["opening_balance"] += opening
        t["credits"] += cr
        t["debits"] += dr
        t["closing_balance"] += closing
    totals_out = [{"currency": c, "opening_balance": money(t["opening_balance"]), "credits": money(t["credits"]), "debits": money(t["debits"]),
                   "net": money(t["credits"] - t["debits"]), "closing_balance": money(t["closing_balance"])} for c, t in sorted(totals.items())]

    trend_accts = accts if account_id else [a for a in accts if a.currency == ctx.workspace.base_currency]
    trend_months = [add_months(first, -i) for i in range(5, -1, -1)]
    t_start, t_end = local_bounds(trend_months[0], last, ctx.tz)
    grouped = _grouped_months(db, ctx, [a.id for a in trend_accts], t_start, t_end) if trend_accts else {}
    trend = []
    for m in trend_months:
        k = _month_key(m)
        cr = sum((v[0] for (_, mk), v in grouped.items() if mk == k), ZERO)
        dr = sum((v[1] for (_, mk), v in grouped.items() if mk == k), ZERO)
        trend.append({"month": k, "credits": money(cr), "debits": money(dr)})

    single = accts[0] if account_id and accts else None
    f = TxnFilters(account_id=single.id if single else None)
    rows, _, _ = ledger.query_transactions(db, ctx.workspace.id, ctx.tz, f, account=single, order="desc", page=1, page_size=10)
    jobs = dict(db.execute(select(ProcessingJob.status, func.count()).where(ProcessingJob.workspace_id == ctx.workspace.id, ProcessingJob.status.in_(["READY_FOR_REVIEW", "NEEDS_REVIEW", "FAILED"])).group_by(ProcessingJob.status)).all())
    return {
        "month": month, "timezone": ctx.workspace.timezone, "accounts": acc_rows, "totals_by_currency": totals_out, "trend": trend,
        "recent_transactions": serializers.transactions_out(db, ctx, rows),
        "pending_review_count": jobs.get("READY_FOR_REVIEW", 0) + jobs.get("NEEDS_REVIEW", 0), "failed_jobs_count": jobs.get("FAILED", 0),
    }
