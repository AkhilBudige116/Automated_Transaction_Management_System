"""Transaction posting, editing and reversal. Services never commit; routers/idempotency do."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.deps import Ctx
from app.errors import AppError, BusinessRule, NotFound
from app.models import Account, Category, Transaction, TransactionEvidence, utcnow
from app.services import duplicates, serializers
from app.services.common import check_amount_precision, local_date, normalize_reference, normalize_provider_transaction_id, parse_txn_datetime

FUTURE_TOLERANCE = timedelta(days=1)


def get_account(db: Session, ctx: Ctx, account_id: uuid.UUID, *, lock: bool = False, for_posting: bool = False) -> Account:
    q = select(Account).where(Account.id == account_id, Account.workspace_id == ctx.workspace.id)
    if lock:
        q = q.with_for_update()
    acct = db.scalar(q)
    if acct is None:
        raise NotFound("Account")
    if for_posting and acct.status != "active":
        raise BusinessRule("This account is archived; transactions can no longer be added to it")
    return acct


def get_category(db: Session, ctx: Ctx, category_id: uuid.UUID | None) -> Category | None:
    if category_id is None:
        return None
    cat = db.scalar(select(Category).where(Category.id == category_id, Category.workspace_id == ctx.workspace.id))
    if cat is None:
        raise AppError("validation_error", "Category not found in this workspace", 422, [{"field": "category_id", "message": "unknown category"}])
    if cat.status != "active":
        raise AppError("validation_error", "Category is archived", 422, [{"field": "category_id", "message": "archived category"}])
    return cat


def validate_date(acct: Account, when: datetime, ctx: Ctx) -> None:
    if when > datetime.now(timezone.utc) + FUTURE_TOLERANCE:
        raise AppError("validation_error", "Transaction date cannot be in the future", 422, [{"field": "transaction_date", "message": "date is in the future"}])
    if local_date(when, ctx.tz) < acct.opening_balance_date:
        raise AppError(
            "validation_error",
            f"Transaction date is before the account's opening balance date ({acct.opening_balance_date.isoformat()}). Change the opening balance date first (owner only).",
            422,
            [{"field": "transaction_date", "message": "before opening balance date"}],
        )


def _dup_check(db: Session, ctx: Ctx, *, acct: Account, amount: Decimal, direction: str, when: datetime, time_known: bool, ref_norm: str | None, counterparty: str | None, payment_mode: str | None, exclude_id: uuid.UUID | None, ack: bool) -> bool:
    """Raises possible_duplicate unless acknowledged. Returns True if an exact reference duplicate was overridden."""
    dups = duplicates.find_transaction_duplicates(
        db, workspace_id=ctx.workspace.id, account_id=acct.id, amount=amount, direction=direction, when=when, time_known=time_known,
        tz=ctx.tz, reference_norm=ref_norm, counterparty=counterparty, payment_mode=payment_mode, exclude_id=exclude_id,
    )
    if dups and not ack:
        raise AppError("possible_duplicate", "This looks like a transaction that is already in the ledger", 409, {"duplicates": serializers.duplicates_out(db, ctx, dups)})
    return any(d["level"] == "exact" for d in dups)


def post_transaction(
    db: Session,
    ctx: Ctx,
    *,
    account_id: uuid.UUID,
    transaction_date: str,
    amount: Decimal,
    direction: str,
    counterparty: str | None = None,
    payment_mode: str | None = None,
    reference_id: str | None = None,
    provider_transaction_id: str | None = None,
    category_id: uuid.UUID | None = None,
    description: str | None = None,
    duplicate_acknowledged: bool = False,
    source: str = "MANUAL",
    import_batch_id: uuid.UUID | None = None,
    created_at: datetime | None = None,
    skip_duplicate_check: bool = False,
    audit_action: str = "transaction.create",
    audit_extra: dict[str, Any] | None = None,
) -> Transaction:
    acct = get_account(db, ctx, account_id, for_posting=True)
    get_category(db, ctx, category_id)
    check_amount_precision(amount, acct.currency)
    when, time_known = parse_txn_datetime(transaction_date, ctx.tz)
    validate_date(acct, when, ctx)
    ref_norm = normalize_reference(reference_id)
    provider_norm = normalize_provider_transaction_id(provider_transaction_id)
    override = False
    if not skip_duplicate_check:
        override = _dup_check(db, ctx, acct=acct, amount=amount, direction=direction, when=when, time_known=time_known, ref_norm=ref_norm,
                              counterparty=counterparty, payment_mode=payment_mode, exclude_id=None, ack=duplicate_acknowledged)
    elif ref_norm:
        # caller already made an explicit duplicate decision; avoid tripping the partial unique index
        override = bool(db.scalar(select(Transaction.id).where(Transaction.account_id == acct.id, Transaction.reference_norm == ref_norm, Transaction.status == "POSTED", Transaction.reversal_of_id.is_(None)).limit(1)))
    t = Transaction(
        workspace_id=ctx.workspace.id, account_id=acct.id, transaction_date=when, time_known=time_known, amount=amount, currency=acct.currency,
        direction=direction, counterparty=counterparty, payment_mode=payment_mode, reference_id=reference_id, reference_norm=ref_norm,
        provider_transaction_id=provider_transaction_id, provider_transaction_id_norm=provider_norm,
        category_id=category_id, description=description, status="POSTED", source=source, import_batch_id=import_batch_id,
        duplicate_override=override, created_by=ctx.user.id, created_at=created_at or utcnow(),
    )
    db.add(t)
    db.flush()
    audit.audit_ctx(db, ctx, "transaction", t.id, audit_action, after={**serializers.txn_snapshot(t), "source": source, **(audit_extra or {})})
    return t


def load_transaction(db: Session, ctx: Ctx, txn_id: uuid.UUID, *, lock: bool = False) -> Transaction:
    q = select(Transaction).where(Transaction.id == txn_id, Transaction.workspace_id == ctx.workspace.id)
    if lock:
        q = q.with_for_update()
    t = db.scalar(q)
    if t is None:
        raise NotFound("Transaction")
    return t


_EDITABLE = ("account_id", "transaction_date", "amount", "direction", "counterparty", "payment_mode", "reference_id", "provider_transaction_id", "category_id", "description")


def update_transaction(db: Session, ctx: Ctx, txn_id: uuid.UUID, changes: dict[str, Any], *, version: int, reason: str, ack: bool) -> Transaction:
    t = load_transaction(db, ctx, txn_id, lock=True)
    if t.version != version:
        raise AppError("version_conflict", "This transaction was changed by someone else. Refresh and try again.", 409, {"current_version": t.version})
    if t.status != "POSTED" or t.reversal_of_id is not None:
        raise BusinessRule("Reversed transactions and reversal entries cannot be edited")
    before = serializers.txn_snapshot(t)

    acct = get_account(db, ctx, changes.get("account_id") or t.account_id, for_posting="account_id" in changes and changes["account_id"] != t.account_id)
    if acct.id != t.account_id and acct.currency != t.currency:
        raise BusinessRule("Transactions can only be moved to an account with the same currency")
    if "category_id" in changes:
        get_category(db, ctx, changes["category_id"])
    if "amount" in changes and changes["amount"] is not None:
        check_amount_precision(changes["amount"], acct.currency)
    when, time_known = t.transaction_date, t.time_known
    if changes.get("transaction_date"):
        when, time_known = parse_txn_datetime(changes["transaction_date"], ctx.tz)
    validate_date(acct, when, ctx)

    new_amount = changes.get("amount") or t.amount
    new_dir = changes.get("direction") or t.direction
    new_ref = changes["reference_id"] if "reference_id" in changes else t.reference_id
    new_provider_id = changes["provider_transaction_id"] if "provider_transaction_id" in changes else t.provider_transaction_id
    new_cp = changes["counterparty"] if "counterparty" in changes else t.counterparty
    new_pm = changes["payment_mode"] if "payment_mode" in changes else t.payment_mode
    ref_norm = normalize_reference(new_ref)
    key_changed = any(k in changes for k in ("account_id", "transaction_date", "amount", "direction", "reference_id"))
    override = t.duplicate_override
    if key_changed:
        found_exact = _dup_check(db, ctx, acct=acct, amount=new_amount, direction=new_dir, when=when, time_known=time_known, ref_norm=ref_norm,
                                 counterparty=new_cp, payment_mode=new_pm, exclude_id=t.id, ack=ack)
        override = found_exact or override

    t.account_id, t.transaction_date, t.time_known = acct.id, when, time_known
    t.amount, t.direction = new_amount, new_dir
    t.counterparty, t.payment_mode, t.reference_id, t.reference_norm = new_cp, new_pm, new_ref, ref_norm
    t.provider_transaction_id = new_provider_id
    t.provider_transaction_id_norm = normalize_provider_transaction_id(new_provider_id)
    if "category_id" in changes:
        t.category_id = changes["category_id"]
    if "description" in changes:
        t.description = changes["description"]
    t.duplicate_override = override
    db.flush()
    after = serializers.txn_snapshot(t)
    diff_before = {k: v for k, v in before.items() if k != "version" and before[k] != after[k]}
    diff_after = {k: v for k, v in after.items() if k != "version" and before[k] != after[k]}
    if not diff_after:
        raise BusinessRule("No changes were made", 422)
    audit.audit_ctx(db, ctx, "transaction", t.id, "transaction.update", before=diff_before, after=diff_after, reason=reason)
    return t


def reverse_transaction(db: Session, ctx: Ctx, txn_id: uuid.UUID, reason: str) -> tuple[Transaction, Transaction]:
    t = load_transaction(db, ctx, txn_id, lock=True)
    if t.status != "POSTED" or t.reversal_of_id is not None:
        raise BusinessRule("Only posted transactions that have not been reversed can be reversed")
    now = max(utcnow(), t.transaction_date)
    rev = Transaction(
        workspace_id=t.workspace_id, account_id=t.account_id, transaction_date=now, time_known=True, amount=t.amount, currency=t.currency,
        direction="DEBIT" if t.direction == "CREDIT" else "CREDIT", counterparty=t.counterparty, payment_mode=t.payment_mode, reference_id=None,
        reference_norm=None, category_id=t.category_id, description=f"Reversal of transaction {str(t.id)[:8]}: {reason}"[:1000], status="POSTED",
        reversal_of_id=t.id, source=t.source, created_by=ctx.user.id, created_at=utcnow(),
    )
    before = serializers.txn_snapshot(t)
    t.status = "REVERSED"
    db.add(rev)
    db.flush()
    audit.audit_ctx(db, ctx, "transaction", t.id, "transaction.reverse", before=before, after={**serializers.txn_snapshot(t), "reversal_id": rev.id}, reason=reason)
    audit.audit_ctx(db, ctx, "transaction", rev.id, "transaction.create", after={**serializers.txn_snapshot(rev), "reversal_of_id": t.id}, reason=reason)
    return t, rev


def link_evidence(db: Session, txn: Transaction, evidence_id: uuid.UUID, page_number: int | None) -> bool:
    exists = db.scalar(
        select(TransactionEvidence.id).where(TransactionEvidence.transaction_id == txn.id, TransactionEvidence.evidence_id == evidence_id,
                                             (TransactionEvidence.page_number == page_number) if page_number is not None else TransactionEvidence.page_number.is_(None))
    )
    if exists:
        return False
    db.add(TransactionEvidence(transaction_id=txn.id, evidence_id=evidence_id, page_number=page_number))
    db.flush()
    return True
