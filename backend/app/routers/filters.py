"""Shared query-parameter parsing for transaction search, ledger and exports."""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import Query

from app.errors import AppError
from app.services.ledger import TxnFilters


def _dec(v: str | None, name: str) -> Decimal | None:
    if v in (None, ""):
        return None
    try:
        return Decimal(v)
    except InvalidOperation:
        raise AppError("validation_error", f"{name} must be a number", 422, [{"field": name, "message": "invalid number"}]) from None


def txn_filters(
    account_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    amount_min: str | None = None,
    amount_max: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    counterparty: str | None = Query(default=None, max_length=200),
    reference_id: str | None = Query(default=None, max_length=64),
    category_id: uuid.UUID | None = None,
    payment_mode: str | None = Query(default=None, max_length=60),
    direction: str | None = Query(default=None, pattern="^(?i:credit|debit)$"),
    status: str | None = Query(default=None, pattern="^(?i:posted|reversed)$"),
    source: str | None = Query(default=None, pattern="^(?i:manual|evidence|import)$"),
) -> TxnFilters:
    if date_from and date_to and date_from > date_to:
        raise AppError("validation_error", "date_from must not be after date_to", 422)
    return TxnFilters(
        account_id=account_id, date_from=date_from, date_to=date_to, amount_min=_dec(amount_min, "amount_min"), amount_max=_dec(amount_max, "amount_max"),
        q=q, counterparty=counterparty, reference_id=reference_id, category_id=category_id, payment_mode=payment_mode, direction=direction, status=status, source=source,
    )


class Paging:
    def __init__(self, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)):
        self.page, self.page_size = page, page_size
