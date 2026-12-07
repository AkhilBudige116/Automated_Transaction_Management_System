"""Money, currency, date/timezone and text helpers shared across services."""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.errors import AppError

# currency -> minor-unit exponent (MVP is single-currency per account; no conversion)
CURRENCIES: dict[str, int] = {"INR": 2, "USD": 2, "EUR": 2, "GBP": 2, "AED": 2, "SGD": 2, "AUD": 2, "CAD": 2, "JPY": 0}
PAYMENT_MODES = ["UPI", "Google Pay", "PhonePe", "Paytm", "BHIM", "Amazon Pay", "Bank transfer", "NEFT", "IMPS", "RTGS", "Cash", "Card", "Cheque", "Other"]
ZERO = Decimal("0.00")


def money(v: Decimal | int | str | None) -> Decimal:
    return Decimal(v or 0).quantize(Decimal("0.01"))


def check_currency(code: str) -> str:
    code = code.upper()
    if code not in CURRENCIES:
        raise AppError("validation_error", f"Unsupported currency '{code}'. Supported: {', '.join(sorted(CURRENCIES))}", 422, [{"field": "currency", "message": "unsupported currency"}])
    return code


def check_amount_precision(amount: Decimal, currency: str) -> None:
    exp = CURRENCIES.get(currency, 2)
    if amount != amount.quantize(Decimal(1).scaleb(-exp)):
        raise AppError("validation_error", f"{currency} amounts allow at most {exp} decimal places", 422, [{"field": "amount", "message": "too many decimal places"}])


def get_tz(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        raise AppError("validation_error", f"Unknown timezone '{name}'", 422, [{"field": "timezone", "message": "unknown timezone"}]) from None


def normalize_reference(ref: str | None) -> str | None:
    """Uppercase alphanumerics only, for matching; the exact text is stored separately."""
    if not ref:
        return None
    n = re.sub(r"[^A-Za-z0-9]", "", ref).upper()
    return n or None


def normalize_provider_transaction_id(value: str | None) -> str | None:
    """Normalize a provider-issued transaction ID independently of UTR/RRN."""
    return normalize_reference(value)


def parse_txn_datetime(value: str, tz: ZoneInfo) -> tuple[datetime, bool]:
    """Returns (utc_datetime, time_known). Date-only input -> local midnight, time unknown."""
    v = (value or "").strip()
    if not v:
        raise AppError("validation_error", "transaction_date is required", 422, [{"field": "transaction_date", "message": "required"}])
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            d = date.fromisoformat(v)
            return datetime.combine(d, time(0, 0), tzinfo=tz).astimezone(timezone.utc), False
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        raise AppError("validation_error", "transaction_date must be an ISO date (YYYY-MM-DD) or datetime", 422, [{"field": "transaction_date", "message": "invalid date"}]) from None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(timezone.utc), True


def local_date(dt: datetime, tz: ZoneInfo) -> date:
    return dt.astimezone(tz).date()


def local_bounds(d_from: date | None, d_to: date | None, tz: ZoneInfo) -> tuple[datetime | None, datetime | None]:
    """Local inclusive date range -> UTC [start, end) instants (index friendly)."""
    start = datetime.combine(d_from, time(0, 0), tzinfo=tz).astimezone(timezone.utc) if d_from else None
    end = datetime.combine(d_to + timedelta(days=1), time(0, 0), tzinfo=tz).astimezone(timezone.utc) if d_to else None
    return start, end


def month_range(month: str) -> tuple[date, date]:
    try:
        y, m = (int(x) for x in month.split("-"))
        first = date(y, m, 1)
    except (ValueError, AttributeError):
        raise AppError("validation_error", "month must be in YYYY-MM format", 422) from None
    nxt = date(y + (m == 12), (m % 12) + 1, 1)
    return first, nxt - timedelta(days=1)


def add_months(d: date, n: int) -> date:
    idx = d.year * 12 + (d.month - 1) + n
    return date(idx // 12, idx % 12 + 1, 1)


def escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def clean_text(s: str | None, max_len: int | None = None) -> str | None:
    if s is None:
        return None
    s = _CTRL.sub("", str(s)).strip()
    if max_len:
        s = s[:max_len]
    return s or None
