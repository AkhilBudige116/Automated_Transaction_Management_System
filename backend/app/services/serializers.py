"""Model -> API dict serialization (money always as 2dp strings)."""
from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.deps import Ctx
from app.models import Account, AuditEvent, Category, EvidenceFile, Transaction, TransactionEvidence, User
from app.services import ledger
from app.services.common import money


def fmt(v: Decimal | None) -> str | None:
    return None if v is None else f"{v:.2f}"


def evidence_out(e: EvidenceFile) -> dict[str, Any]:
    return {
        "id": e.id, "original_name": e.original_name, "mime_type": e.mime_type, "size_bytes": e.size_bytes,
        "sha256": e.sha256, "page_count": e.page_count, "created_at": e.created_at, "uploaded_by": e.uploaded_by,
    }


def accounts_out(db: Session, accounts: list[Account]) -> list[dict[str, Any]]:
    bal = ledger.account_balances(db, [a.id for a in accounts])
    out = []
    for a in accounts:
        net, n = bal.get(a.id, (Decimal("0.00"), 0))
        out.append({
            "id": a.id, "name": a.name, "account_type": a.account_type, "currency": a.currency,
            "opening_balance": a.opening_balance, "opening_balance_date": a.opening_balance_date, "status": a.status,
            "current_balance": money(a.opening_balance + net), "transaction_count": n, "created_at": a.created_at,
        })
    return out


def transactions_out(db: Session, ctx: Ctx, rows: list[tuple[Transaction, Decimal | None]]) -> list[dict[str, Any]]:
    if not rows:
        return []
    ids = [t.id for t, _ in rows]
    acct_ids = {t.account_id for t, _ in rows}
    cat_ids = {t.category_id for t, _ in rows if t.category_id}
    accts = {a.id: a.name for a in db.scalars(select(Account).where(Account.id.in_(acct_ids)))}
    cats = {c.id: c.name for c in db.scalars(select(Category).where(Category.id.in_(cat_ids)))} if cat_ids else {}
    reversed_by = dict(db.execute(select(Transaction.reversal_of_id, Transaction.id).where(Transaction.reversal_of_id.in_(ids))).all())
    ev: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for te, e in db.execute(select(TransactionEvidence, EvidenceFile).join(EvidenceFile, EvidenceFile.id == TransactionEvidence.evidence_id).where(TransactionEvidence.transaction_id.in_(ids))).all():
        ev.setdefault(te.transaction_id, []).append({"evidence_id": e.id, "original_name": e.original_name, "page_number": te.page_number})
    tz = ctx.tz
    out = []
    for t, rb in rows:
        local = t.transaction_date.astimezone(tz)
        out.append({
            "id": t.id, "account_id": t.account_id, "account_name": accts.get(t.account_id, ""),
            "transaction_date": t.transaction_date, "transaction_date_local": local.date().isoformat(),
            "transaction_time_local": local.strftime("%H:%M") if t.time_known else None, "time_known": t.time_known,
            "amount": t.amount, "currency": t.currency, "direction": t.direction, "counterparty": t.counterparty,
            "payment_mode": t.payment_mode, "reference_id": t.reference_id, "provider_transaction_id": t.provider_transaction_id, "category_id": t.category_id,
            "category_name": cats.get(t.category_id), "description": t.description, "status": t.status,
            "reversal_of_id": t.reversal_of_id, "reversed_by_id": reversed_by.get(t.id), "source": t.source,
            "import_batch_id": t.import_batch_id, "version": t.version, "created_by": t.created_by,
            "created_at": t.created_at, "updated_at": t.updated_at, "running_balance": rb,
            "credit": t.amount if t.direction == "CREDIT" else None, "debit": t.amount if t.direction == "DEBIT" else None,
            "evidence": ev.get(t.id, []),
        })
    return out


def transaction_out(db: Session, ctx: Ctx, t: Transaction, rb: Decimal | None = None) -> dict[str, Any]:
    return transactions_out(db, ctx, [(t, rb)])[0]


def duplicates_out(db: Session, ctx: Ctx, dups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    outs = transactions_out(db, ctx, [(d["transaction"], None) for d in dups])
    return [{"transaction_id": d["transaction"].id, "level": d["level"], "reasons": d["reasons"], "score": d["score"], "transaction": o} for d, o in zip(dups, outs)]


def audit_out(db: Session, events: list[AuditEvent]) -> list[dict[str, Any]]:
    uids = {e.actor_user_id for e in events if e.actor_user_id}
    names = {u.id: u.full_name or u.email for u in db.scalars(select(User).where(User.id.in_(uids)))} if uids else {}
    return [
        {"id": e.id, "actor_user_id": e.actor_user_id, "actor_name": names.get(e.actor_user_id), "entity_type": e.entity_type, "entity_id": e.entity_id,
         "action": e.action, "before": e.before_json, "after": e.after_json, "reason": e.reason, "created_at": e.created_at}
        for e in events
    ]


def txn_snapshot(t: Transaction) -> dict[str, Any]:
    return {
        "account_id": t.account_id, "transaction_date": t.transaction_date, "time_known": t.time_known, "amount": t.amount, "currency": t.currency,
        "direction": t.direction, "counterparty": t.counterparty, "payment_mode": t.payment_mode, "reference_id": t.reference_id,
        "provider_transaction_id": t.provider_transaction_id,
        "category_id": t.category_id, "description": t.description, "status": t.status, "version": t.version,
    }
