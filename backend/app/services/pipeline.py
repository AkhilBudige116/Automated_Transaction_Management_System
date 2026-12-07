"""OCR -> AI/rules extraction -> deterministic validation -> review routing (PRD section 7).

Nothing here posts to the ledger: a job only ever ends in READY_FOR_REVIEW / NEEDS_REVIEW / FAILED.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.ai import SCHEMA_VERSION, LLMError, LLMOutputError, get_extractor
from app.ai.grounding import merge
from app.ai.providers import redact
from app.config import get_settings
from app.models import Account, Category, EvidenceFile, Notification, ProcessingJob, utcnow
from app.ocr import OCRPage, get_ocr_provider
from app.services.extraction import Candidate, extract_candidate, suggest_category_name
from app.storage import get_storage

log = logging.getLogger("atms.pipeline")
MANDATORY = ("amount", "transaction_date", "direction_candidate")
_OCR_CACHE_MAX = 128
_ocr_cache: OrderedDict[tuple[str, str, int], object] = OrderedDict()
_ocr_cache_lock = threading.Lock()


def _cached_ocr(provider: object, data: bytes, digest: str, mime: str, max_pages: int):
    key = (digest, mime, max_pages)
    with _ocr_cache_lock:
        cached = _ocr_cache.get(key)
        if cached is not None:
            _ocr_cache.move_to_end(key)
            return cached, True
    doc = provider.extract(data, mime, max_pages)  # type: ignore[attr-defined]
    with _ocr_cache_lock:
        _ocr_cache[key] = doc
        _ocr_cache.move_to_end(key)
        while len(_ocr_cache) > _OCR_CACHE_MAX:
            _ocr_cache.popitem(last=False)
    return doc, False


def _rules_are_reliable(cand: Candidate, page: OCRPage) -> bool:
    return not cand.conflicts and all(cand.field_confidence.get(f, 0.0) >= get_settings().confidence_high for f in MANDATORY) and all(
        (cand.amount is not None, bool(cand.transaction_date), cand.direction_candidate in ("CREDIT", "DEBIT"))
    ) and (page.mean_conf is None or page.mean_conf >= 65)


def route_candidate(cand: Candidate, page: OCRPage | None, account_currency: str) -> tuple[str, str, list[str], list[str]]:
    """Returns (status, review_level, flagged_fields, warnings) following the PRD 7.3 routing table."""
    s = get_settings()
    warnings = list(cand.warnings)
    present = {
        "amount": cand.amount is not None,
        "transaction_date": bool(cand.transaction_date),
        "direction_candidate": cand.direction_candidate in ("CREDIT", "DEBIT"),
    }
    conf = lambda f: cand.field_confidence.get(f, 0.0)  # noqa: E731
    flagged: list[str] = []
    manual = False

    for f in cand.conflicts:  # competing evidence -> never one-click
        flagged.append(f)
        manual = True
    for f in MANDATORY:
        if present[f] and conf(f) < s.confidence_low and f not in flagged:
            flagged.append(f)
            manual = True
    if cand.payment_status in ("PENDING", "FAILED", "REVERSED"):
        if "payment_status" not in flagged:
            flagged.append("payment_status")
        manual = True

    mean = page.mean_conf if page is not None else None
    if mean is not None and mean < 55:
        warnings.append("The image quality is low; extracted values may be wrong. A clearer upload is recommended.")
        if mean < 40:
            manual = True
    if page is not None:
        warnings.extend(w for w in page.warnings if w not in warnings)
    if not any(present.values()) and not cand.amount_candidates:
        warnings.append("Nothing could be read reliably from this file. Check the evidence and enter the details manually, or upload a clearer image.")
        manual = True

    if cand.currency and cand.currency != account_currency:
        warnings.append(f"The evidence shows {cand.currency} but the selected account is in {account_currency}; verify the amount and account.")
        if "amount" not in flagged:
            flagged.append("amount")
        manual = True
    if cand.amount is not None and cand.amount > Decimal("10000000"):
        warnings.append("This amount is unusually large; verify it.")
        if "amount" not in flagged:
            flagged.append("amount")
    if cand.transaction_date:
        try:
            d = datetime.fromisoformat(cand.transaction_date[:10]).date()
            if d > (datetime.now(timezone.utc) + timedelta(days=1)).date():
                warnings.append("The extracted date is in the future.")
                flagged.append("transaction_date") if "transaction_date" not in flagged else None
                manual = True
            elif d < (datetime.now(timezone.utc) - timedelta(days=365 * 5)).date():
                warnings.append("The extracted date is more than five years old; verify it.")
                flagged.append("transaction_date") if "transaction_date" not in flagged else None
        except ValueError:
            warnings.append("The extracted date could not be understood.")
            manual = True

    if manual:
        return "NEEDS_REVIEW", "manual_correction", flagged, warnings
    missing = [f for f in MANDATORY if not present[f]]
    medium = [f for f in MANDATORY if present[f] and conf(f) < s.confidence_high]
    if missing or medium:
        return "NEEDS_REVIEW", "needs_review", [f for f in medium if f not in flagged] + flagged, warnings
    return "READY_FOR_REVIEW", "ready", flagged, warnings


def _notify(db: Session, job: ProcessingJob, ev: EvidenceFile) -> None:
    if not job.created_by:
        return
    kinds = {
        "READY_FOR_REVIEW": ("job_ready", "Ready for review", f"{ev.original_name} was read successfully. Please verify and confirm."),
        "NEEDS_REVIEW": ("job_review", "Needs your attention", f"{ev.original_name} has uncertain fields that need your review."),
        "FAILED": ("job_failed", "Processing failed", f"{ev.original_name} could not be processed. You can retry from the review queue."),
    }
    if job.status in kinds:
        kind, title, msg = kinds[job.status]
        db.add(Notification(workspace_id=job.workspace_id, user_id=job.created_by, kind=kind, title=title, message=msg[:500], job_id=job.id))


def _category_id(db: Session, workspace_id: uuid.UUID, cand: Candidate) -> uuid.UUID | None:
    name = suggest_category_name(cand.counterparty, cand.direction_candidate)
    if not name:
        return None
    return db.scalar(select(Category.id).where(Category.workspace_id == workspace_id, Category.name == name, Category.status == "active"))


def _apply(db: Session, job: ProcessingJob, ev: EvidenceFile, cand: Candidate, page: OCRPage | None, acct_currency: str, meta: dict) -> None:
    status, level, flagged, warnings = route_candidate(cand, page, acct_currency)
    job.status, job.review_level = status, level
    job.flagged_fields = flagged
    job.validation_warnings = warnings
    job.ocr_text = page.text if page is not None else None
    job.extracted_json = {"candidate": cand.to_json(), **meta}
    job.suggested_category_id = _category_id(db, job.workspace_id, cand)
    job.error_code = job.error_message = None
    job.completed_at = utcnow()
    job.locked_at = None
    job.next_attempt_at = None
    _notify(db, job, ev)


def process_job(db: Session, job: ProcessingJob) -> None:
    """Runs OCR + extraction for a claimed job. Raises OCRError/LLMError (retryable) or UnreadableFile (permanent)."""
    s = get_settings()
    ev = db.get(EvidenceFile, job.evidence_id)
    acct = db.get(Account, job.account_id)
    assert ev is not None and acct is not None
    started = time.perf_counter()
    data = get_storage().get(ev.storage_key)
    provider = get_ocr_provider()
    ocr_started = time.perf_counter()
    doc, cache_hit = _cached_ocr(provider, data, ev.sha256, ev.mime_type, s.max_pdf_pages)
    ocr_ms = (time.perf_counter() - ocr_started) * 1000
    extractor = get_extractor()

    results: list[tuple[OCRPage, Candidate, dict]] = []
    for page in doc.pages:
        if job.page_number is not None and page.number != job.page_number:
            continue
        cand = extract_candidate(page.lines, date_order=s.date_order)
        ai_meta: dict = {"provider": "rules", "model": "rules-1"}
        ai_started = time.perf_counter()
        ai_called = False
        if extractor is not None and page.text.strip() and not _rules_are_reliable(cand, page):
            try:
                ai_called = True
                llm = extractor.extract(redact(page.text))  # may raise LLMError -> retry/backoff
                cand = merge(cand, llm, page.text, s.date_order)
                ai_meta = {"provider": extractor.name, "model": extractor.model}
            except LLMOutputError:
                cand.warnings.append("The AI mapping returned an unusable answer; showing text-analysis results only.")
        log.info("job=%s stage=ocr duration_ms=%.1f cache_hit=%s stage=ai duration_ms=%.1f called=%s", job.id, ocr_ms, cache_hit, (time.perf_counter() - ai_started) * 1000, ai_called)
        results.append((page, cand, {"ocr": {"provider": doc.provider, "version": doc.version, "source": page.source, "mean_conf": page.mean_conf, "rotation": page.rotation}, "ai": ai_meta}))

    if not results:  # requested page vanished (re-processing an old page job)
        page = doc.pages[0]
        results.append((page, extract_candidate(page.lines, date_order=s.date_order), {"ocr": {"provider": doc.provider, "version": doc.version}, "ai": {"provider": "rules", "model": "rules-1"}}))

    has_amount = [r for r in results if r[1].amount is not None or r[1].amount_candidates]
    primary = (has_amount or results)[0]
    job.provider = f"{doc.provider}+{primary[2]['ai']['provider']}"
    job.model_version = f"{doc.version}/{primary[2]['ai']['model']}"
    job.schema_version = SCHEMA_VERSION
    if ev.mime_type == "application/pdf":
        job.page_number = primary[0].number
    _apply(db, job, ev, primary[1], primary[0], acct.currency, primary[2])
    log.info("job=%s stage=total duration_ms=%.1f pages=%d status=%s", job.id, (time.perf_counter() - started) * 1000, len(doc.pages), job.status)

    # multi-transaction PDFs: one independent review job per further candidate page (PRD 16)
    if job.parent_job_id is None and ev.mime_type == "application/pdf":
        existing = set(db.scalars(select(ProcessingJob.page_number).where(ProcessingJob.evidence_id == ev.id, ProcessingJob.page_number.is_not(None))))
        for page, cand, meta in has_amount:
            if page.number == job.page_number or page.number in existing:
                continue
            child = ProcessingJob(
                workspace_id=job.workspace_id, evidence_id=ev.id, account_id=job.account_id, parent_job_id=job.id, created_by=job.created_by,
                page_number=page.number, status="PROCESSING", attempts=1, provider=job.provider, model_version=job.model_version, schema_version=SCHEMA_VERSION,
            )
            db.add(child)
            db.flush()
            _apply(db, child, ev, cand, page, acct.currency, meta)
    db.flush()


def mark_failed(db: Session, job: ProcessingJob, code: str, message: str) -> None:
    job.status, job.error_code, job.error_message = "FAILED", code, message[:500]
    job.completed_at, job.locked_at, job.next_attempt_at = utcnow(), None, None
    ev = db.get(EvidenceFile, job.evidence_id)
    if ev:
        _notify(db, job, ev)
    audit.record(db, workspace_id=job.workspace_id, actor_user_id=None, entity_type="job", entity_id=job.id, action="job.failed", after={"error_code": code, "attempts": job.attempts})


def requeue_with_backoff(job: ProcessingJob, message: str) -> None:
    job.status = "QUEUED"
    job.error_message = message[:500]
    job.locked_at = None
    job.next_attempt_at = utcnow() + timedelta(seconds=min(300, 5 * 2 ** max(0, job.attempts - 1)))


__all__ = ["process_job", "route_candidate", "mark_failed", "requeue_with_backoff", "LLMError"]
