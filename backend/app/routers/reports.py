from __future__ import annotations

import re
import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app import audit
from app.db import get_db
from app.deps import Ctx, get_ctx, require_export
from app.errors import AppError
from app.models import ImportExport
from app.routers.filters import txn_filters
from app.services import excel, reports
from app.services.common import month_range
from app.services.ledger import TxnFilters
from app.services.transactions import get_account

router = APIRouter(tags=["reports"])


def _download(data: bytes, filename: str) -> Response:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", filename)
    return Response(data, media_type=excel.XLSX_MIME, headers={"Content-Disposition": f'attachment; filename="{safe}"', "Cache-Control": "private, no-store"})


@router.get("/dashboard")
def dashboard(month: str | None = None, account_id: uuid.UUID | None = None, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)) -> dict:
    if not month:
        from datetime import datetime, timezone

        month = datetime.now(timezone.utc).astimezone(ctx.tz).strftime("%Y-%m")
    month_range(month)
    return reports.dashboard(db, ctx, month, account_id)


@router.get("/reports/monthly")
def monthly(date_from: date, date_to: date, account_id: uuid.UUID | None = None, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)) -> dict:
    return reports.monthly_report(db, ctx, date_from, date_to, account_id)


@router.get("/exports/ledger")
def export_ledger(
    account_id: uuid.UUID = Query(...), f: TxnFilters = Depends(txn_filters), ctx: Ctx = Depends(require_export), db: Session = Depends(get_db),
) -> Response:
    acct = get_account(db, ctx, account_id)
    f.account_id = acct.id
    data, n = excel.build_ledger_workbook(db, ctx, acct, f)
    db.add(ImportExport(workspace_id=ctx.workspace.id, user_id=ctx.user.id, type="export_ledger", status="COMPLETED", account_id=acct.id, row_count=n,
                        filename="ledger.xlsx", meta={"date_from": str(f.date_from or ""), "date_to": str(f.date_to or "")}))
    audit.audit_ctx(db, ctx, "account", acct.id, "export.ledger", after={"rows": n, "date_from": str(f.date_from or ""), "date_to": str(f.date_to or "")})
    db.commit()
    return _download(data, f"ledger_{acct.name}_{f.date_from or 'start'}_{f.date_to or 'latest'}.xlsx")


@router.get("/exports/monthly-summary")
def export_monthly(date_from: date, date_to: date, account_id: uuid.UUID | None = None, ctx: Ctx = Depends(require_export), db: Session = Depends(get_db)) -> Response:
    report = reports.monthly_report(db, ctx, date_from, date_to, account_id)
    data = excel.build_monthly_workbook(ctx, report)
    db.add(ImportExport(workspace_id=ctx.workspace.id, user_id=ctx.user.id, type="export_monthly", status="COMPLETED", account_id=account_id, filename="monthly.xlsx",
                        row_count=sum(len(a["months"]) for a in report["accounts"])))
    audit.audit_ctx(db, ctx, "workspace", ctx.workspace.id, "export.monthly", after={"date_from": str(date_from), "date_to": str(date_to), "account_id": str(account_id or "")})
    db.commit()
    return _download(data, f"monthly_summary_{date_from}_{date_to}.xlsx")
