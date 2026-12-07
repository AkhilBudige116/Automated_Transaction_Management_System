"""XLSX export / import (PRD section 13). The database stays the source of truth; workbooks are generated artifacts.

Export rules: one row per transaction, an explicit opening-balance row, numeric cells stay numeric, untrusted text is
escaped against formula injection, and the only formula cell is a clearly-labelled reconciliation check.
"""
from __future__ import annotations

import io
import re
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy.orm import Session

from app.config import get_settings
from app.deps import Ctx
from app.errors import AppError
from app.models import Account, Category, ImportExport, utcnow
from app.services import duplicates, ledger, serializers, transactions as txn_svc
from app.services.common import clean_text, local_bounds, local_date, money, normalize_reference
from app.services.ledger import TxnFilters
from sqlalchemy import select

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_EXPORT_ROWS = 50_000
MAX_IMPORT_ROWS = 5_000
MAX_AMOUNT = Decimal("9999999999.99")
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
LEDGER_COLUMNS = [
    "Transaction Date", "Transaction Time", "Account", "Description", "Counterparty", "Payment Mode", "Reference ID", "Category",
    "Credit", "Debit", "Running Balance", "Currency", "Status", "Transaction ID",
]
HEAD_FILL = PatternFill("solid", fgColor="1F3A5F")
HEAD_FONT = Font(bold=True, color="FFFFFF")
BOLD = Font(bold=True)
MONEY_FMT = '#,##0.00;[Red]-#,##0.00'
THIN = Side(style="thin", color="D0D7E2")


def safe_text(v: Any) -> Any:
    """Neutralise spreadsheet formula injection (OWASP): prefix a single quote to cells that could execute."""
    if isinstance(v, str):
        v = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", v)
        if v and v[0] in FORMULA_PREFIXES:
            return "'" + v
    return v


def _unescape(v: str) -> str:
    """Reverse safe_text when re-importing our own exports."""
    return v[1:] if len(v) > 1 and v[0] == "'" and v[1] in FORMULA_PREFIXES else v


def _style_header(ws: Any, row: int, ncols: int) -> None:
    for c in range(1, ncols + 1):
        cell = ws.cell(row=row, column=c)
        cell.fill, cell.font = HEAD_FILL, HEAD_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = Border(bottom=THIN)


def _to_bytes(wb: Workbook) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _generated(ctx: Ctx) -> str:
    return datetime.now(timezone.utc).astimezone(ctx.tz).strftime("%d-%b-%Y %H:%M:%S") + f" ({ctx.workspace.timezone})"


def _has_row_filters(f: TxnFilters) -> bool:
    return any([f.q, f.counterparty, f.reference_id, f.category_id, f.payment_mode, f.direction, f.status, f.source, f.amount_min is not None, f.amount_max is not None])


def build_ledger_workbook(db: Session, ctx: Ctx, account: Account, f: TxnFilters) -> tuple[bytes, int]:
    f.account_id = account.id
    start, end = local_bounds(f.date_from, f.date_to, ctx.tz)
    rows, total, totals = ledger.query_transactions(db, ctx.workspace.id, ctx.tz, f, account=account, sort="date", order="asc", page=1, page_size=MAX_EXPORT_ROWS + 1)
    if total > MAX_EXPORT_ROWS:
        raise AppError("business_rule", f"This export has {total} rows; narrow the date range (limit {MAX_EXPORT_ROWS}).", 422)
    opening = ledger.balance_before(db, account, start) if start else money(account.opening_balance)
    closing = ledger.balance_before(db, account, end) if end else ledger.current_balance(db, account)
    items = serializers.transactions_out(db, ctx, rows)

    wb = Workbook()
    ws = wb.active
    ws.title = "Ledger"
    period = f"{f.date_from.isoformat() if f.date_from else 'start'} to {f.date_to.isoformat() if f.date_to else 'latest'}"
    meta = [("Workspace", ctx.workspace.name), ("Account", account.name), ("Period", period), ("Generated", _generated(ctx)), ("Currency", account.currency),
            ("Note", "Filters applied: running balance is the true account balance after each transaction." if _has_row_filters(f) else "Complete ledger for the period.")]
    ws.cell(row=1, column=1, value="Transaction Ledger").font = Font(bold=True, size=14)
    for i, (k, v) in enumerate(meta, start=2):
        ws.cell(row=i, column=1, value=k).font = BOLD
        ws.cell(row=i, column=2, value=safe_text(v))
    header_row = len(meta) + 3
    for c, name in enumerate(LEDGER_COLUMNS, start=1):
        ws.cell(row=header_row, column=c, value=name)
    _style_header(ws, header_row, len(LEDGER_COLUMNS))

    r = header_row + 1
    ws.cell(row=r, column=4, value="Opening balance").font = BOLD
    ws.cell(row=r, column=11, value=float(opening)).number_format = MONEY_FMT
    ws.cell(row=r, column=11).font = BOLD
    ws.cell(row=r, column=12, value=account.currency)
    open_row = r
    first_tx = r + 1
    for t in items:
        r += 1
        d = date.fromisoformat(t["transaction_date_local"])
        ws.cell(row=r, column=1, value=d).number_format = "DD-MMM-YYYY"
        ws.cell(row=r, column=2, value=t["transaction_time_local"] or "")
        ws.cell(row=r, column=3, value=safe_text(t["account_name"]))
        ws.cell(row=r, column=4, value=safe_text(t["description"] or ""))
        ws.cell(row=r, column=5, value=safe_text(t["counterparty"] or ""))
        ws.cell(row=r, column=6, value=safe_text(t["payment_mode"] or ""))
        ws.cell(row=r, column=7, value=safe_text(t["reference_id"] or ""))
        ws.cell(row=r, column=8, value=safe_text(t["category_name"] or ""))
        if t["credit"] is not None:
            ws.cell(row=r, column=9, value=float(t["credit"])).number_format = MONEY_FMT
        if t["debit"] is not None:
            ws.cell(row=r, column=10, value=float(t["debit"])).number_format = MONEY_FMT
        ws.cell(row=r, column=11, value=float(t["running_balance"])).number_format = MONEY_FMT
        ws.cell(row=r, column=12, value=t["currency"])
        ws.cell(row=r, column=13, value=t["status"])
        ws.cell(row=r, column=14, value=str(t["id"]))
    last_tx = r
    r += 1
    ws.cell(row=r, column=4, value="Total (rows listed)").font = BOLD
    ws.cell(row=r, column=9, value=float(totals["credits"])).number_format = MONEY_FMT
    ws.cell(row=r, column=10, value=float(totals["debits"])).number_format = MONEY_FMT
    r += 1
    ws.cell(row=r, column=4, value="Closing balance").font = BOLD
    ws.cell(row=r, column=11, value=float(closing)).number_format = MONEY_FMT
    ws.cell(row=r, column=11).font = BOLD
    ws.cell(row=r, column=12, value=account.currency)
    close_row = r
    r += 2
    ws.cell(row=r, column=4, value="Reconciliation difference (should be 0.00)").font = BOLD
    if _has_row_filters(f):
        ws.cell(row=r, column=11, value="n/a (row filters applied)")
    else:  # the single formula cell: opening + credits - debits - closing
        ws.cell(row=r, column=11, value=f"=ROUND(K{open_row}+SUM(I{first_tx}:I{last_tx})-SUM(J{first_tx}:J{last_tx})-K{close_row},2)").number_format = MONEY_FMT
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
    ws.auto_filter.ref = f"A{header_row}:{get_column_letter(len(LEDGER_COLUMNS))}{last_tx}" if items else None
    for col, w in zip("ABCDEFGHIJKLMN", [13, 10, 18, 34, 24, 15, 24, 20, 14, 14, 16, 9, 10, 38]):
        ws.column_dimensions[col].width = w
    return _to_bytes(wb), len(items)


def build_monthly_workbook(ctx: Ctx, report: dict[str, Any]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Account summary"
    ws.cell(row=1, column=1, value="Monthly Summary").font = Font(bold=True, size=14)
    for i, (k, v) in enumerate([("Workspace", ctx.workspace.name), ("Period", f"{report['date_from']} to {report['date_to']}"), ("Generated", _generated(ctx))], start=2):
        ws.cell(row=i, column=1, value=k).font = BOLD
        ws.cell(row=i, column=2, value=safe_text(v))
    heads = ["Account", "Currency", "Month", "Opening Balance", "Credits", "Debits", "Net Movement", "Closing Balance", "Transactions"]
    hr = 6
    for c, h in enumerate(heads, 1):
        ws.cell(row=hr, column=c, value=h)
    _style_header(ws, hr, len(heads))
    r = hr
    for a in report["accounts"]:
        for m in a["months"]:
            r += 1
            vals = [safe_text(a["account_name"]), a["currency"], m["month"], m["opening_balance"], m["credits"], m["debits"], m["net"], m["closing_balance"], m["transaction_count"]]
            for c, v in enumerate(vals, 1):
                cell = ws.cell(row=r, column=c, value=float(v) if isinstance(v, Decimal) else v)
                if isinstance(v, Decimal):
                    cell.number_format = MONEY_FMT
    ws.freeze_panes = ws.cell(row=hr + 1, column=1)
    for i, w in enumerate([24, 9, 10, 16, 14, 14, 15, 16, 12], 1):
        ws.column_dimensions[get_column_letter(i)].width = w

    cs = wb.create_sheet("Category summary")
    cheads = ["Category", "Type", "Currency", "Credits", "Debits", "Net", "Transactions"]
    for c, h in enumerate(cheads, 1):
        cs.cell(row=1, column=c, value=h)
    _style_header(cs, 1, len(cheads))
    for i, row in enumerate(report["categories"], start=2):
        vals = [safe_text(row["category_name"]), row["category_type"], row["currency"], row["credits"], row["debits"], row["net"], row["transaction_count"]]
        for c, v in enumerate(vals, 1):
            cell = cs.cell(row=i, column=c, value=float(v) if isinstance(v, Decimal) else v)
            if isinstance(v, Decimal):
                cell.number_format = MONEY_FMT
    for i, w in enumerate([26, 11, 10, 15, 15, 15, 13], 1):
        cs.column_dimensions[get_column_letter(i)].width = w
    return _to_bytes(wb)


def build_template() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Ledger template"
    heads = ["Transaction Date", "Transaction Time", "Description", "Counterparty", "Payment Mode", "Reference ID", "Category", "Credit", "Debit"]
    for c, h in enumerate(heads, 1):
        ws.cell(row=1, column=c, value=h)
        ws.column_dimensions[get_column_letter(c)].width = 20
    _style_header(ws, 1, len(heads))
    ws.freeze_panes = "A2"
    info = wb.create_sheet("Instructions")
    lines = [
        "How to use this template",
        "1. One row per transaction on the 'Ledger template' sheet. Delete nothing in the header row.",
        "2. Transaction Date is required (e.g. 02-Nov-2026, 2026-11-02 or 02/11/2026 - day first). Transaction Time is optional (HH:MM).",
        "3. Enter the amount in Credit (money in) OR Debit (money out). Never both on one row. Amounts are positive numbers with up to 2 decimals.",
        "   Alternative layout: a single 'Amount' column (positive = credit, negative = debit) or Amount + Direction (CREDIT/DEBIT).",
        "4. Category must match an existing category name in the workspace (see Settings). Leave blank for uncategorised.",
        "5. Reference ID is the exact UPI/bank reference, used for duplicate detection.",
        "6. Rows labelled 'Opening balance', 'Closing balance' or 'Total' (as in exports) are ignored.",
        "7. You will map columns, preview every row and confirm before anything is imported. Duplicates are flagged and skipped by default.",
    ]
    for i, ln in enumerate(lines, 1):
        info.cell(row=i, column=1, value=ln).font = BOLD if i == 1 else Font()
    info.column_dimensions["A"].width = 130
    return _to_bytes(wb)


# ------------------------------------------------------------------------- import
IMPORT_FIELDS = ["transaction_date", "transaction_time", "description", "counterparty", "payment_mode", "reference_id", "category", "credit", "debit", "amount", "direction"]
ALIASES: dict[str, list[str]] = {
    "transaction_date": ["transaction date", "date", "txn date", "value date", "posting date", "transaction_date"],
    "transaction_time": ["transaction time", "time", "transaction time (if known)", "txn time"],
    "description": ["description", "narration", "particulars", "details", "note", "remarks", "memo"],
    "counterparty": ["counterparty", "party", "payee", "payer", "name", "merchant", "paid to", "received from"],
    "payment_mode": ["payment mode", "mode", "payment method", "method", "channel"],
    "reference_id": ["reference id", "reference", "ref no", "ref", "utr", "txn id", "transaction id", "upi ref", "cheque no", "reference_id"],
    "category": ["category"],
    "credit": ["credit", "credit (₹)", "deposit", "deposits", "cr", "money in", "income"],
    "debit": ["debit", "debit (₹)", "withdrawal", "withdrawals", "dr", "money out", "expense"],
    "amount": ["amount", "amt", "transaction amount"],
    "direction": ["direction", "type", "dr/cr", "cr/dr", "transaction type"],
}
SUMMARY_ROW = re.compile(r"^\s*(opening|closing)\s+balance|^\s*total\b|^\s*reconciliation", re.I)


@dataclass
class ParsedSheet:
    columns: list[str]
    rows: list[tuple[int, list[Any]]]  # (excel row number, cells)
    header_row: int


@dataclass
class RowResult:
    row_number: int
    status: str  # valid | error | duplicate
    errors: list[str] = field(default_factory=list)
    data: dict[str, Any] | None = None
    duplicates: list[dict[str, Any]] = field(default_factory=list)
    raw: list[Any] = field(default_factory=list)


def _norm_header(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip().lower()


def load_sheet(data: bytes) -> ParsedSheet:
    bad = AppError("file_rejected", "This is not a valid .xlsx workbook", 400)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            if "xl/workbook.xml" not in names:
                raise bad
            if any(n.lower().endswith("vbaproject.bin") for n in names):
                raise AppError("file_rejected", "Macro-enabled workbooks are not accepted", 415)
            if sum(i.file_size for i in z.infolist()) > 200 * 1024 * 1024 or len(names) > 500:
                raise AppError("file_rejected", "The workbook is too large when unpacked", 413)
    except zipfile.BadZipFile:
        raise bad from None
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        all_rows: list[tuple[int, list[Any]]] = []
        for i, row in enumerate(ws.iter_rows(values_only=True), start=1):
            all_rows.append((i, list(row)))
            if i > MAX_IMPORT_ROWS + 60:
                raise AppError("file_rejected", f"The sheet has more than {MAX_IMPORT_ROWS} rows; split the file", 413)
        wb.close()
    except AppError:
        raise
    except Exception:  # noqa: BLE001
        raise bad from None

    alias_set = {a for al in ALIASES.values() for a in al}
    header_idx = None
    for idx, (_, cells) in enumerate(all_rows[:30]):
        hits = sum(1 for c in cells if _norm_header(c) in alias_set)
        if hits >= 2:
            header_idx = idx
            break
    if header_idx is None:
        header_idx = next((i for i, (_, cells) in enumerate(all_rows) if any(c not in (None, "") for c in cells)), None)
    if header_idx is None:
        raise AppError("file_rejected", "The sheet is empty", 400)
    hdr = all_rows[header_idx][1]
    width = max(i for i, c in enumerate(hdr) if c not in (None, "")) + 1 if any(c not in (None, "") for c in hdr) else 0
    seen: dict[str, int] = {}
    cols: list[str] = []
    for i in range(width):
        name = str(hdr[i]).strip() if hdr[i] not in (None, "") else f"Column {get_column_letter(i + 1)}"
        seen[name] = seen.get(name, 0) + 1
        cols.append(name if seen[name] == 1 else f"{name} ({seen[name]})")
    body = [(n, (cells + [None] * width)[:width]) for n, cells in all_rows[header_idx + 1 :]]
    while body and all(c in (None, "") for c in body[-1][1]):
        body.pop()
    if len(body) > MAX_IMPORT_ROWS:
        raise AppError("file_rejected", f"The sheet has more than {MAX_IMPORT_ROWS} rows; split the file", 413)
    return ParsedSheet(columns=cols, rows=body, header_row=all_rows[header_idx][0])


def suggest_mapping(columns: list[str]) -> dict[str, str | None]:
    out: dict[str, str | None] = {f: None for f in IMPORT_FIELDS}
    used: set[str] = set()
    for fld in IMPORT_FIELDS:
        for col in columns:
            if col not in used and _norm_header(col) in ALIASES[fld]:
                out[fld], _ = col, used.add(col)
                break
    return out


def check_mapping(mapping: dict[str, str | None], columns: list[str]) -> None:
    for fld, col in mapping.items():
        if fld not in IMPORT_FIELDS:
            raise AppError("validation_error", f"Unknown import field '{fld}'", 422)
        if col is not None and col not in columns:
            raise AppError("validation_error", f"Column '{col}' does not exist in the file", 422, [{"field": fld, "message": "unknown column"}])
    if not mapping.get("transaction_date"):
        raise AppError("validation_error", "Map a column to Transaction Date", 422, [{"field": "transaction_date", "message": "required"}])
    if not (mapping.get("credit") or mapping.get("debit") or mapping.get("amount")):
        raise AppError("validation_error", "Map Credit/Debit columns, or an Amount column", 422, [{"field": "amount", "message": "required"}])


def _parse_date(v: Any, order: str) -> tuple[date | None, time | None]:
    if isinstance(v, datetime):
        return v.date(), (v.time().replace(second=0, microsecond=0) if v.time() != time(0, 0) else None)
    if isinstance(v, date):
        return v, None
    s = str(v or "").strip()
    if not s:
        return None, None
    t: time | None = None
    m = re.search(r"[ T](\d{1,2}):(\d{2})(?::\d{2})?\s*([AaPp][Mm])?$", s)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if m.group(3):
            h = h % 12 + (12 if m.group(3).lower() == "pm" else 0)
        if h < 24 and mi < 60:
            t = time(h, mi)
        s = s[: m.start()].strip()
    fmts = ["%Y-%m-%d", "%d-%b-%Y", "%d %b %Y", "%d-%B-%Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y"]
    fmts += ["%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y"] if order == "DMY" else ["%m/%d/%Y", "%m-%d-%Y", "%m/%d/%y"]
    for fmt in fmts:
        try:
            return datetime.strptime(s, fmt).date(), t
        except ValueError:
            continue
    return None, None


def _parse_time(v: Any) -> time | None:
    if isinstance(v, datetime):
        return v.time().replace(second=0, microsecond=0)
    if isinstance(v, time):
        return v.replace(second=0, microsecond=0)
    s = str(v or "").strip()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::\d{2})?\s*([AaPp][Mm])?", s)
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if m.group(3):
        h = h % 12 + (12 if m.group(3).lower() == "pm" else 0)
    return time(h, mi) if h < 24 and mi < 60 else None


def _parse_money(v: Any) -> Decimal | None:
    """None -> empty cell. Raises ValueError for unparseable values."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    if isinstance(v, bool):
        raise ValueError("not a number")
    if isinstance(v, (int, float, Decimal)):
        d = Decimal(str(v))
    else:
        s = str(v).strip().replace(",", "").replace("₹", "").replace("Rs.", "").replace("Rs", "").replace("INR", "").strip()
        neg = s.startswith("(") and s.endswith(")")
        s = s.strip("()").strip()
        if s.endswith("-") and s[:-1].replace(".", "", 1).isdigit():
            neg, s = True, s[:-1]
        if s in ("-", "—", ""):
            return None
        try:
            d = Decimal(s)
        except InvalidOperation:
            raise ValueError(f"'{str(v)[:30]}' is not a number") from None
        d = -d if neg else d
    if not d.is_finite():
        raise ValueError("not a finite number")
    return d


def _direction(v: Any) -> str | None:
    s = str(v or "").strip().lower()
    if s in ("credit", "cr", "c", "in", "income", "deposit", "received"):
        return "CREDIT"
    if s in ("debit", "dr", "d", "out", "expense", "withdrawal", "paid"):
        return "DEBIT"
    return None


def validate_rows(db: Session, ctx: Ctx, account: Account, sheet: ParsedSheet, mapping: dict[str, str | None]) -> list[RowResult]:
    check_mapping(mapping, sheet.columns)
    idx = {fld: sheet.columns.index(col) for fld, col in mapping.items() if col}
    date_order = get_settings().date_order
    cats = {c.name.lower(): c for c in db.scalars(select(Category).where(Category.workspace_id == ctx.workspace.id))}

    def cell(cells: list[Any], fld: str) -> Any:
        return cells[idx[fld]] if fld in idx else None

    def text(cells: list[Any], fld: str, n: int) -> str | None:
        v = cell(cells, fld)
        if v is None:
            return None
        return clean_text(_unescape(str(v)), n)

    results: list[RowResult] = []
    seen_ref: dict[str, int] = {}
    seen_key: dict[tuple, int] = {}
    for rownum, cells in sheet.rows:
        if all(c in (None, "") or (isinstance(c, str) and not c.strip()) for c in cells):
            continue
        d_raw = cell(cells, "transaction_date")
        desc_raw = str(cell(cells, "description") or "")
        if d_raw in (None, "") and SUMMARY_ROW.search(desc_raw or " ".join(str(c) for c in cells if isinstance(c, str))):
            continue  # opening/closing/total rows from our own exports
        errs: list[str] = []
        d, t_in_date = _parse_date(d_raw, date_order)
        if d is None:
            errs.append("Transaction date is missing or not a recognised date")
        t = _parse_time(cell(cells, "transaction_time")) if "transaction_time" in idx and cell(cells, "transaction_time") not in (None, "") else t_in_date
        credit = debit = None
        try:
            credit = _parse_money(cell(cells, "credit"))
            debit = _parse_money(cell(cells, "debit"))
            amt = _parse_money(cell(cells, "amount"))
        except ValueError as e:
            errs.append(f"Amount: {e}")
            amt = None
        direction: str | None = None
        amount: Decimal | None = None
        if "credit" in idx or "debit" in idx:
            if credit and debit:
                errs.append("Both Credit and Debit have values; use only one")
            elif credit:
                direction, amount = "CREDIT", credit
            elif debit:
                direction, amount = "DEBIT", debit
        if direction is None and amount is None and "amount" in idx and amt is not None:
            if "direction" in idx:
                direction = _direction(cell(cells, "direction"))
                if direction is None:
                    errs.append("Direction must be CREDIT or DEBIT")
                amount = amt
            else:
                direction, amount = ("CREDIT", amt) if amt > 0 else ("DEBIT", -amt)
        if amount is None and not any("Amount" in e or "Both" in e for e in errs):
            errs.append("No amount found (fill Credit or Debit)")
        if amount is not None:
            if amount <= 0:
                errs.append("Amount must be greater than zero")
            elif amount != amount.quantize(Decimal("0.01")):
                errs.append("Amount has more than 2 decimal places")
            elif amount > MAX_AMOUNT:
                errs.append("Amount is too large")
        cat = None
        cname = text(cells, "category", 120)
        if cname:
            cat = cats.get(cname.lower())
            if cat is None:
                errs.append(f"Unknown category '{cname}'")
            elif cat.status != "active":
                errs.append(f"Category '{cname}' is archived")
        when_iso = None
        when_dt = None
        if d is not None:
            when_iso = d.isoformat() if t is None else f"{d.isoformat()}T{t.strftime('%H:%M')}:00"
            try:
                when_dt, _known = txn_svc.parse_txn_datetime(when_iso, ctx.tz)
                txn_svc.validate_date(account, when_dt, ctx)
            except AppError as e:
                errs.append(e.message)
                when_dt = None
        ref = text(cells, "reference_id", 64)
        data = {
            "transaction_date": when_iso, "amount": f"{amount:.2f}" if amount is not None and amount > 0 else None, "direction": direction,
            "description": text(cells, "description", 1000), "counterparty": text(cells, "counterparty", 200), "payment_mode": text(cells, "payment_mode", 60),
            "reference_id": ref, "category_id": str(cat.id) if cat else None, "category": cname,
        }
        res = RowResult(row_number=rownum, status="error" if errs else "valid", errors=errs, data=data, raw=cells)
        if not errs and amount is not None and direction and when_dt is not None:
            rnorm = normalize_reference(ref)
            dups = duplicates.find_transaction_duplicates(
                db, workspace_id=ctx.workspace.id, account_id=account.id, amount=amount, direction=direction, when=when_dt, time_known=t is not None,
                tz=ctx.tz, reference_norm=rnorm, counterparty=data["counterparty"], payment_mode=data["payment_mode"],
            )
            res.duplicates = serializers.duplicates_out(db, ctx, dups)
            key = (amount, direction, local_date(when_dt, ctx.tz), rnorm)
            if rnorm and rnorm in seen_ref:
                res.errors.append(f"Same reference ID as row {seen_ref[rnorm]} in this file")
            elif not rnorm and key in seen_key:
                res.errors.append(f"Same amount, direction and date as row {seen_key[key]} in this file")
            if rnorm:
                seen_ref.setdefault(rnorm, rownum)
            seen_key.setdefault(key, rownum)
            if res.errors or res.duplicates:
                res.status = "duplicate"
        results.append(res)
    return results


def commit_rows(db: Session, ctx: Ctx, batch: ImportExport, account: Account, results: list[RowResult], include_duplicates: set[int]) -> dict[str, int]:
    to_post = [r for r in results if r.status == "valid" or (r.status == "duplicate" and r.row_number in include_duplicates)]
    base = utcnow()
    for i, r in enumerate(to_post):
        d = r.data or {}
        txn_svc.post_transaction(
            db, ctx, account_id=account.id, transaction_date=d["transaction_date"], amount=Decimal(d["amount"]), direction=d["direction"],
            counterparty=d["counterparty"], payment_mode=d["payment_mode"], reference_id=d["reference_id"],
            category_id=uuid.UUID(d["category_id"]) if d["category_id"] else None, description=d["description"], source="IMPORT",
            import_batch_id=batch.id, created_at=base + timedelta(microseconds=i), skip_duplicate_check=True, audit_extra={"import_batch_id": batch.id, "row": r.row_number},
        )
    return {
        "imported": len(to_post),
        "skipped_duplicates": sum(1 for r in results if r.status == "duplicate" and r.row_number not in include_duplicates),
        "skipped_errors": sum(1 for r in results if r.status == "error"),
    }


def build_error_report(sheet: ParsedSheet, results: list[RowResult]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Import errors"
    heads = ["Row", "Status", "Issues", *sheet.columns]
    for c, h in enumerate(heads, 1):
        ws.cell(row=1, column=c, value=h)
    _style_header(ws, 1, len(heads))
    r = 1
    for res in results:
        if res.status == "valid":
            continue
        r += 1
        issues = list(res.errors) + [f"Possible duplicate: {', '.join(d['reasons'])}" for d in res.duplicates]
        vals = [res.row_number, res.status, "; ".join(issues)] + [("" if v is None else v) for v in res.raw]
        for c, v in enumerate(vals, 1):
            ws.cell(row=r, column=c, value=safe_text(v.isoformat() if isinstance(v, (datetime, date, time)) else v))
    ws.column_dimensions["C"].width = 70
    ws.freeze_panes = "A2"
    return _to_bytes(wb)
