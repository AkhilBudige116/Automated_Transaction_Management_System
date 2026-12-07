"""Background job worker (DB-backed queue using SELECT ... FOR UPDATE SKIP LOCKED).

Run standalone and scale horizontally:   python -m app.worker
Or run inline inside the API process (WORKER_INLINE=true, the default for local development).
"""
from __future__ import annotations

import logging
import signal
import threading
import uuid
from datetime import timedelta

from sqlalchemy import or_, select

from app.ai import LLMError
from app.config import get_settings
from app.db import SessionLocal
from app.models import ProcessingJob, utcnow
from app.ocr import OCRError, UnreadableFile
from app.services import pipeline

log = logging.getLogger("atms.worker")


def claim_next() -> uuid.UUID | None:
    s = get_settings()
    now = utcnow()
    with SessionLocal() as db:
        # recover jobs whose worker died mid-flight
        stuck = db.scalars(
            select(ProcessingJob).where(ProcessingJob.status == "PROCESSING", ProcessingJob.locked_at < now - timedelta(minutes=s.job_stuck_minutes)).with_for_update(skip_locked=True)
        ).all()
        for j in stuck:
            if j.attempts >= s.job_max_attempts:
                pipeline.mark_failed(db, j, "worker_timeout", "Processing did not finish. Please retry.")
            else:
                j.status, j.locked_at = "QUEUED", None
        job = db.scalar(
            select(ProcessingJob)
            .where(ProcessingJob.status == "QUEUED", or_(ProcessingJob.next_attempt_at.is_(None), ProcessingJob.next_attempt_at <= now))
            .order_by(ProcessingJob.created_at)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if job is None:
            db.commit()
            return None
        job.status, job.locked_at, job.attempts = "PROCESSING", now, job.attempts + 1
        db.commit()
        return job.id


def run_job(job_id: uuid.UUID) -> None:
    s = get_settings()
    with SessionLocal() as db:
        job = db.get(ProcessingJob, job_id)
        if job is None or job.status != "PROCESSING":
            return
        try:
            pipeline.process_job(db, job)
        except UnreadableFile as e:
            db.rollback()
            job = db.get(ProcessingJob, job_id)
            pipeline.mark_failed(db, job, "unreadable_file", f"The file could not be read: {e}")
        except (OCRError, LLMError) as e:
            db.rollback()
            job = db.get(ProcessingJob, job_id)
            transient = getattr(e, "transient", True)
            code = "ai_error" if isinstance(e, LLMError) else "ocr_error"
            msg = str(e)[:300] or "A processing service failed"
            if transient and job.attempts < s.job_max_attempts:
                pipeline.requeue_with_backoff(job, msg)
            else:
                pipeline.mark_failed(db, job, code, msg)
        except Exception as e:  # noqa: BLE001
            db.rollback()
            log.error("job %s crashed: %s", job_id, type(e).__name__, exc_info=True)  # type only: never log payment data
            job = db.get(ProcessingJob, job_id)
            if job.attempts < s.job_max_attempts:
                pipeline.requeue_with_backoff(job, "Unexpected processing error")
            else:
                pipeline.mark_failed(db, job, "processing_error", "An unexpected error occurred while processing this file. Please retry.")
        db.commit()


def process_one() -> bool:
    jid = claim_next()
    if jid is None:
        return False
    run_job(jid)
    return True


def drain(limit: int = 100) -> int:
    """Process all currently runnable jobs (used by tests and one-shot CLI runs)."""
    n = 0
    while n < limit and process_one():
        n += 1
    return n


def run_loop(stop: threading.Event) -> None:
    s = get_settings()
    log.info("worker started")
    while not stop.is_set():
        try:
            if not process_one():
                stop.wait(s.job_poll_seconds)
        except Exception:  # noqa: BLE001
            log.error("worker loop error", exc_info=True)
            stop.wait(s.job_poll_seconds * 2)
    log.info("worker stopped")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ev = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: ev.set())
    run_loop(ev)
