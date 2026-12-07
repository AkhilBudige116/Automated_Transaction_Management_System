"""XLSX import: upload -> column mapping + preview (every row validated) -> explicit commit."""
from __future__ import annotations

import os
import uuid
from datetime import date, datetime, time
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Header, Query, Response, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit, idempotency, ratelimit
from app.config import get_settings
from app.db import get_db
from app.deps import Ctx, get_ctx, require_editor
from app.errors import AppError, BusinessRule, NotFound
from app.models import ImportExport
from app.routers.filters import Paging
from app.routers.reports import _download
from app.schemas import ImportCommitIn, ImportMappingIn
from app.services import excel
from app.services.transactions import get_account
from app.storage import get_storage

router = APIRouter(tags=["import-export"])
PREVIEW_ROW_CAP = 500


def _load_batch(db: Session, ctx: Ctx, batch_id: uuid.UUID, *, lock: bool = False) -> ImportExport:
    q = select(ImportExport).where(ImportExport.id == batch_id, ImportExport.workspace_id == ctx.workspace.id, ImportExport.type == "import")
    b = db.scalar(q.with_for_update() if lock else q)
    if b is None:
        raise NotFound("Import")
    return b


def _sheet(batch: ImportExport) -> excel.ParsedSheet:
    return excel.load_sheet(get_storage().get(batch.file_key or ""))


def _cell(v: Any) -> Any:
    if isinstance(v, (datetime, date, time)):
        return v.isoformat()
    return v if v is None or isinstance(v, (int, float, str)) else str(v)


@router.get("/imports/template")
def template(ctx: Ctx = Depends(get_ctx)) -> Response:
    return _download(excel.build_template(), "ledger_import_template.xlsx")


@router.post("/imports")
def start_import(
    account_id: uuid.UUID = Form(...), file: UploadFile = File(...), ctx: Ctx = Depends(require_editor), db: Session = Depends(get_db),
) -> dict:
    s = get_settings()
    ratelimit.check(f"import:{ctx.user.id}", s.rate_limit_heavy_per_minute)
    acct = get_account(db, ctx, account_id, for_posting=True)
    name = os.path.basename(file.filename or "import.xlsx")
    if not name.lower().endswith(".xlsx"):
        raise AppError("file_rejected", "Only .xlsx workbooks are accepted (save as Excel Workbook)", 415)
    data = file.file.read(s.max_upload_bytes + 1)
    if len(data) > s.max_upload_bytes:
        raise AppError("file_rejected", f"The file is larger than the {s.max_upload_mb} MB limit", 413)
    sheet = excel.load_sheet(data)
    key = f"imports/{ctx.workspace.id}/{uuid.uuid4().hex}.xlsx"
    get_storage().put(key, data)
    batch = ImportExport(workspace_id=ctx.workspace.id, user_id=ctx.user.id, type="import", status="UPLOADED", account_id=acct.id, filename=name[:255], file_key=key,
                         row_count=len(sheet.rows), meta={"columns": sheet.columns, "header_row": sheet.header_row})
    db.add(batch)
    db.flush()
    audit.audit_ctx(db, ctx, "import", batch.id, "import.upload", after={"filename": name, "rows": len(sheet.rows), "account_id": acct.id})
    db.commit()
    return {
        "id": batch.id, "status": batch.status, "filename": batch.filename, "row_count": len(sheet.rows), "columns": sheet.columns,
        "sample_rows": [[_cell(c) for c in cells] for _, cells in sheet.rows[:20]], "suggested_mapping": excel.suggest_mapping(sheet.columns),
    }


@router.post("/imports/{batch_id}/preview")
def preview(batch_id: uuid.UUID, body: ImportMappingIn, ctx: Ctx = Depends(require_editor), db: Session = Depends(get_db)) -> dict:
    batch = _load_batch(db, ctx, batch_id)
    if batch.status != "UPLOADED":
        raise BusinessRule("This import was already committed", 409)
    acct = get_account(db, ctx, batch.account_id)  # type: ignore[arg-type]
    results = excel.validate_rows(db, ctx, acct, _sheet(batch), body.mapping)
    counts = {k: sum(1 for r in results if r.status == k) for k in ("valid", "error", "duplicate")}
    batch.error_summary = {"valid": counts["valid"], "error": counts["error"], "duplicate": counts["duplicate"]}
    audit.audit_ctx(db, ctx, "import", batch.id, "import.preview", after=batch.error_summary)
    db.commit()
    shown = results[:PREVIEW_ROW_CAP]
    return {
        "valid_count": counts["valid"], "error_count": counts["error"], "duplicate_count": counts["duplicate"], "truncated": len(results) > PREVIEW_ROW_CAP,
        "rows": [{"row_number": r.row_number, "status": r.status, "errors": r.errors, "data": r.data, "duplicates": r.duplicates} for r in shown],
    }


@router.post("/imports/{batch_id}/commit")
def commit(
    batch_id: uuid.UUID, body: ImportCommitIn, response: Response, idempotency_key: str | None = Header(default=None),
    ctx: Ctx = Depends(require_editor), db: Session = Depends(get_db),
) -> Any:
    def handler() -> tuple[int, Any]:
        batch = _load_batch(db, ctx, batch_id, lock=True)  # lock: concurrent commits cannot double-import
        if batch.status != "UPLOADED":
            raise BusinessRule("This import was already committed", 409)
        acct = get_account(db, ctx, batch.account_id, for_posting=True)  # type: ignore[arg-type]
        results = excel.validate_rows(db, ctx, acct, _sheet(batch), body.mapping)
        out = excel.commit_rows(db, ctx, batch, acct, results, set(body.include_duplicate_rows))
        batch.status = "COMMITTED"
        batch.error_summary = {**(batch.error_summary or {}), **out}
        audit.audit_ctx(db, ctx, "import", batch.id, "import.commit", after={**out, "account_id": acct.id})
        return 200, {**out, "batch_id": batch.id}

    status, data, replayed = idempotency.run(db, ctx, key=idempotency_key, endpoint=f"POST /imports/{batch_id}/commit", payload=body.model_dump(), handler=handler)
    if replayed:
        response.headers["Idempotent-Replay"] = "true"
    return data


@router.get("/imports/{batch_id}/errors")
def error_report(batch_id: uuid.UUID, mapping: str | None = None, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)) -> Response:
    import json

    batch = _load_batch(db, ctx, batch_id)
    sheet = _sheet(batch)
    try:
        m = json.loads(mapping) if mapping else excel.suggest_mapping(sheet.columns)
    except ValueError:
        raise AppError("validation_error", "mapping must be JSON", 422) from None
    acct = get_account(db, ctx, batch.account_id)  # type: ignore[arg-type]
    return _download(excel.build_error_report(sheet, excel.validate_rows(db, ctx, acct, sheet, m)), f"import_{batch.id}_errors.xlsx")


@router.get("/imports-exports")
def history(type: str | None = Query(default=None, pattern="^(import|export_ledger|export_monthly)$"), paging: Paging = Depends(), ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)) -> dict:
    conds = [ImportExport.workspace_id == ctx.workspace.id]
    if type:
        conds.append(ImportExport.type == type)
    total = db.scalar(select(func.count()).select_from(ImportExport).where(*conds)) or 0
    rows = db.scalars(select(ImportExport).where(*conds).order_by(ImportExport.created_at.desc()).offset((paging.page - 1) * paging.page_size).limit(paging.page_size)).all()
    return {
        "items": [{"id": r.id, "type": r.type, "status": r.status, "filename": r.filename, "row_count": r.row_count, "error_summary": r.error_summary, "created_at": r.created_at, "user_id": r.user_id} for r in rows],
        "total": total, "page": paging.page, "page_size": paging.page_size,
    }
