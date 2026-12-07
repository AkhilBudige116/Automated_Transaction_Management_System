"""Evidence upload and access. Files are private: reachable only via short-lived HMAC-signed links."""
from __future__ import annotations

import io
import re
import uuid
from datetime import datetime, timezone
from typing import Any

import pypdfium2 as pdfium
from fastapi import APIRouter, Depends, File, Form, Header, Query, Response, UploadFile
from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, idempotency, ratelimit
from app.config import get_settings
from app.db import get_db
from app.deps import Ctx, get_ctx, require_editor
from app.errors import AppError, NotFound
from app.models import EvidenceFile, ProcessingJob
from app.security import sha256_hex, sign_link, verify_link
from app.services import duplicates, jobs as jobs_svc, serializers, transactions as txn_svc, uploads
from app.storage import get_storage

router = APIRouter(prefix="/evidence", tags=["evidence"])
MAX_FILES_PER_REQUEST = 10


def _load(db: Session, ctx: Ctx, evidence_id: uuid.UUID) -> EvidenceFile:
    ev = db.scalar(select(EvidenceFile).where(EvidenceFile.id == evidence_id, EvidenceFile.workspace_id == ctx.workspace.id))
    if ev is None:
        raise NotFound("Evidence")
    return ev


@router.post("/upload")
def upload(
    response: Response,
    account_id: uuid.UUID = Form(...),
    files: list[UploadFile] = File(...),
    idempotency_key: str | None = Header(default=None),
    ctx: Ctx = Depends(require_editor),
    db: Session = Depends(get_db),
) -> Any:
    s = get_settings()
    if not files:
        raise AppError("validation_error", "Attach at least one file", 422)
    if len(files) > MAX_FILES_PER_REQUEST:
        raise AppError("validation_error", f"Upload at most {MAX_FILES_PER_REQUEST} files at a time", 422)
    for _ in files:
        ratelimit.check(f"upload:{ctx.user.id}", s.rate_limit_upload_per_minute)

    blobs: list[tuple[str, bytes | None, AppError | None]] = []
    for f in files:
        data = f.file.read(s.max_upload_bytes + 1)  # never buffer more than limit+1 bytes
        err = AppError("file_rejected", f"The file is larger than the {s.max_upload_mb} MB limit", 413) if len(data) > s.max_upload_bytes else None
        blobs.append((f.filename or "upload", None if err else data, err))

    payload = {"account_id": str(account_id), "files": [{"n": n, "h": sha256_hex(d) if d else None} for n, d, _ in blobs]}
    storage = get_storage()
    stored: list[str] = []

    def handler() -> tuple[int, Any]:
        acct = txn_svc.get_account(db, ctx, account_id, for_posting=True)
        items: list[dict[str, Any]] = []
        try:
            for name, data, pre_err in blobs:
                if pre_err is not None or data is None:
                    e = pre_err or AppError("file_rejected", "Empty file", 400)
                    items.append({"filename": uploads.sanitize_filename(name), "evidence": None, "job": None, "duplicate_of_evidence_id": None, "error": {"code": e.code, "message": e.message}})
                    continue
                try:
                    info = uploads.validate_upload(name, data)
                except AppError as e:
                    items.append({"filename": uploads.sanitize_filename(name), "evidence": None, "job": None, "duplicate_of_evidence_id": None, "error": {"code": e.code, "message": e.message}})
                    audit.audit_ctx(db, ctx, "evidence", None, "evidence.upload_rejected", after={"filename": uploads.sanitize_filename(name), "reason": e.message})
                    continue
                key = uploads.storage_key(ctx.workspace.id, info.mime)
                storage.put(key, data)
                stored.append(key)
                ev = EvidenceFile(
                    workspace_id=ctx.workspace.id, uploaded_by=ctx.user.id, storage_key=key, original_name=info.original_name, mime_type=info.mime,
                    size_bytes=info.size, sha256=info.sha256, perceptual_hash=info.phash, page_count=info.page_count,
                )
                db.add(ev)
                db.flush()
                job = ProcessingJob(workspace_id=ctx.workspace.id, evidence_id=ev.id, account_id=acct.id, created_by=ctx.user.id, status="QUEUED")
                db.add(job)
                db.flush()
                same = [d for d in duplicates.find_evidence_duplicates(db, workspace_id=ctx.workspace.id, evidence=ev) if d["kind"] == "sha256"]
                audit.audit_ctx(db, ctx, "evidence", ev.id, "evidence.upload", after={"name": info.original_name, "mime": info.mime, "size": info.size, "sha256": info.sha256, "job_id": job.id, "duplicate_of": str(same[0]["evidence"].id) if same else None})
                items.append({
                    "filename": info.original_name, "evidence": serializers.evidence_out(ev), "job": jobs_svc.job_out(db, ctx, job),
                    "duplicate_of_evidence_id": same[0]["evidence"].id if same else None, "error": None,
                })
        except Exception:
            for k in stored:
                storage.delete(k)
            raise
        return 200, {"items": items}

    try:
        status, data, replayed = idempotency.run(db, ctx, key=idempotency_key, endpoint="POST /evidence/upload", payload=payload, handler=handler)
    except Exception:
        for k in stored:
            storage.delete(k)
        raise
    response.status_code = status
    if replayed:
        response.headers["Idempotent-Replay"] = "true"
    return data


@router.get("/{evidence_id}/access-link")
def access_link(evidence_id: uuid.UUID, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)) -> dict:
    ev = _load(db, ctx, evidence_id)
    token, exp = sign_link({"e": str(ev.id), "w": str(ev.workspace_id)}, get_settings().signed_url_ttl_seconds)
    audit.audit_ctx(db, ctx, "evidence", ev.id, "evidence.access")
    db.commit()
    base = f"/api/v1/evidence/{ev.id}"
    return {
        "url": f"{base}/file?token={token}", "preview_url": f"{base}/preview?token={token}",
        "expires_at": datetime.fromtimestamp(exp, tz=timezone.utc), "mime_type": ev.mime_type, "page_count": ev.page_count,
    }


def _verified(db: Session, evidence_id: uuid.UUID, token: str) -> EvidenceFile:
    data = verify_link(token)
    if not data or data.get("e") != str(evidence_id):
        raise AppError("unauthorized", "This link is invalid or has expired", 401)
    ev = db.get(EvidenceFile, evidence_id)
    if ev is None or str(ev.workspace_id) != data.get("w"):
        raise NotFound("Evidence")
    return ev


_HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; img-src data:; sandbox", "Cross-Origin-Resource-Policy": "same-site"}


@router.get("/{evidence_id}/file")
def get_file(evidence_id: uuid.UUID, token: str = Query(...), db: Session = Depends(get_db)) -> Response:
    ev = _verified(db, evidence_id, token)
    safe = re.sub(r'[^A-Za-z0-9._ -]', "_", ev.original_name)[:100]
    return Response(get_storage().get(ev.storage_key), media_type=ev.mime_type, headers={**_HEADERS, "Content-Disposition": f'inline; filename="{safe}"'})


@router.get("/{evidence_id}/preview")
def preview(evidence_id: uuid.UUID, token: str = Query(...), page: int = Query(1, ge=1), db: Session = Depends(get_db)) -> Response:
    """Always a PNG (PDF page rendered / image orientation-corrected and bounded), so the browser never has to run a PDF viewer."""
    ev = _verified(db, evidence_id, token)
    data = get_storage().get(ev.storage_key)
    if ev.mime_type == "application/pdf":
        pdf = pdfium.PdfDocument(data)
        try:
            if page > len(pdf):
                raise NotFound("Page")
            img = pdf[page - 1].render(scale=1.6).to_pil()
        finally:
            pdf.close()
    else:
        with Image.open(io.BytesIO(data)) as im:
            img = ImageOps.exif_transpose(im).convert("RGB")
            img.thumbnail((1600, 2400))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Response(buf.getvalue(), media_type="image/png", headers=_HEADERS)
