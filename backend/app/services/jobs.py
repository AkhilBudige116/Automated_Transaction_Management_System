"""Review-queue operations. The ONLY path from OCR/AI output to the ledger is confirm_job(),
which requires an explicit human decision (PRD FR-008, FR-011, AC-03)."""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit
from app.deps import Ctx
from app.errors import AppError, BusinessRule, NotFound
from app.models import EvidenceFile, ProcessingJob, Transaction, utcnow
from app.schemas import ConfirmJobIn
from app.services import duplicates, serializers, transactions as txn_svc
from app.services.common import normalize_reference, parse_txn_datetime
from app.services.extraction import Candidate

OPEN = ("READY_FOR_REVIEW", "NEEDS_REVIEW")
CANDIDATE_KEYS = ["amount", "currency", "transaction_date", "time_known", "direction_candidate", "counterparty", "payment_mode", "reference_id", "provider_transaction_id",
                  "payment_status", "amount_candidates", "evidence", "field_confidence", "warnings", "conflicts"]


def load_job(db: Session, ctx: Ctx, job_id: uuid.UUID, *, lock: bool = False) -> ProcessingJob:
    q = select(ProcessingJob).where(ProcessingJob.id == job_id, ProcessingJob.workspace_id == ctx.workspace.id)
    if lock:
        q = q.with_for_update()
    job = db.scalar(q)
    if job is None:
        raise NotFound("Processing job")
    return job


def _candidate_dups(db: Session, ctx: Ctx, job: ProcessingJob, cand: Candidate) -> list[dict[str, Any]]:
    if cand.amount is None or not cand.transaction_date:
        return []
    try:
        when, known = parse_txn_datetime(cand.transaction_date, ctx.tz)
    except AppError:
        return []
    found: dict[uuid.UUID, dict[str, Any]] = {}
    for direction in ([cand.direction_candidate] if cand.direction_candidate in ("CREDIT", "DEBIT") else ["CREDIT", "DEBIT"]):
        for d in duplicates.find_transaction_duplicates(
            db, workspace_id=ctx.workspace.id, account_id=job.account_id, amount=cand.amount, direction=direction, when=when, time_known=known,
            tz=ctx.tz, reference_norm=normalize_reference(cand.reference_id), counterparty=cand.counterparty, payment_mode=cand.payment_mode,
        ):
            found.setdefault(d["transaction"].id, d)
    return sorted(found.values(), key=lambda d: -d["score"])[:5]


def _evidence_dups_out(db: Session, ev: EvidenceFile) -> list[dict[str, Any]]:
    matches = duplicates.find_evidence_duplicates(db, workspace_id=ev.workspace_id, evidence=ev)
    linked_ids = {d["linked_transaction_id"] for d in matches if d["linked_transaction_id"]}
    linked = {t.id: t for t in db.scalars(select(Transaction).where(Transaction.id.in_(linked_ids))).all()} if linked_ids else {}
    return [
        {"evidence_id": d["evidence"].id, "kind": d["kind"], "original_name": d["evidence"].original_name,
         "linked_transaction_id": d["linked_transaction_id"],
         "linked_reference_id": linked[d["linked_transaction_id"]].reference_id if d["linked_transaction_id"] in linked else None}
        for d in matches
    ]


def job_out(db: Session, ctx: Ctx, job: ProcessingJob) -> dict[str, Any]:
    ev = db.get(EvidenceFile, job.evidence_id)
    assert ev is not None
    raw = (job.extracted_json or {}).get("candidate")
    candidate = None
    dups: list[dict[str, Any]] = []
    if raw:
        candidate = {k: raw.get(k) for k in CANDIDATE_KEYS}
        if job.status in OPEN:
            dups = serializers.duplicates_out(db, ctx, _candidate_dups(db, ctx, job, Candidate.from_json(raw)))
    return {
        "id": job.id, "status": job.status, "review_level": job.review_level, "account_id": job.account_id, "page_number": job.page_number,
        "attempts": job.attempts, "provider": job.provider, "model_version": job.model_version, "error_code": job.error_code,
        "error_message": job.error_message, "created_at": job.created_at, "completed_at": job.completed_at,
        "evidence": serializers.evidence_out(ev), "candidate": candidate, "flagged_fields": job.flagged_fields or [],
        "validation_warnings": job.validation_warnings or [], "duplicates": dups,
        "duplicate_evidence": _evidence_dups_out(db, ev) if job.status in OPEN or job.status in ("QUEUED", "PROCESSING") else [],
        "suggested_category_id": job.suggested_category_id, "transaction_id": job.transaction_id,
    }


def _norm(v: str | None) -> str:
    return (v or "").strip().lower()


def confirm_job(db: Session, ctx: Ctx, job_id: uuid.UUID, body: ConfirmJobIn) -> tuple[ProcessingJob, Transaction]:
    job = load_job(db, ctx, job_id, lock=True)  # row lock: two concurrent confirms can never both post
    if job.status == "CONFIRMED":
        raise BusinessRule("This item was already confirmed", 409)
    if job.status not in OPEN:
        raise BusinessRule(f"This item is {job.status.replace('_', ' ').lower()} and cannot be confirmed")
    if not body.direction_confirmed:
        raise BusinessRule("Confirm whether this transaction credits or debits the selected account before posting", details={"fields": ["direction"]})

    cand = Candidate.from_json((job.extracted_json or {}).get("candidate") or {})
    changed: set[str] = set()
    if cand.amount != body.amount:
        changed.add("amount")
    if (cand.transaction_date or "")[:16] != (body.transaction_date or "")[:16]:
        changed.add("transaction_date")
    if cand.direction_candidate != body.direction:
        changed.add("direction_candidate")
    for f in ("counterparty", "payment_mode", "reference_id", "provider_transaction_id"):
        if _norm(getattr(cand, f)) != _norm(getattr(body, f)):
            changed.add(f)
    reviewed = set(body.reviewed_fields) | changed | {"direction_candidate"}  # confirming direction is an explicit review
    reviewed |= {"direction"} if "direction_candidate" in reviewed else set()
    unreviewed = [f for f in (job.flagged_fields or []) if f not in reviewed]
    if unreviewed:
        raise BusinessRule(
            "Please review these flagged fields before confirming: " + ", ".join(f.replace("_", " ") for f in unreviewed),
            details={"fields": unreviewed},
        )

    acct = txn_svc.get_account(db, ctx, body.account_id, for_posting=True)
    ev = db.get(EvidenceFile, job.evidence_id)
    assert ev is not None
    when, known = parse_txn_datetime(body.transaction_date, ctx.tz)
    dups = duplicates.find_transaction_duplicates(
        db, workspace_id=ctx.workspace.id, account_id=acct.id, amount=body.amount, direction=body.direction, when=when, time_known=known, tz=ctx.tz,
        reference_norm=normalize_reference(body.reference_id), counterparty=body.counterparty, payment_mode=body.payment_mode,
    )
    ev_dups = [d for d in duplicates.find_evidence_duplicates(db, workspace_id=ctx.workspace.id, evidence=ev) if d["kind"] == "sha256" and d["linked_transaction_id"]]
    incoming_ref = normalize_reference(body.reference_id)
    # Byte-identical evidence is a useful duplicate candidate, but two different
    # valid UTRs still establish two distinct payments.
    if incoming_ref:
        linked_rows = db.scalars(select(Transaction).where(Transaction.id.in_([d["linked_transaction_id"] for d in ev_dups]))).all() if ev_dups else []
        linked_refs = {t.id: t.reference_norm for t in linked_rows}
        ev_dups = [d for d in ev_dups if not linked_refs.get(d["linked_transaction_id"]) or linked_refs[d["linked_transaction_id"]] == incoming_ref]
    decision = body.duplicate_decision
    if (dups or ev_dups) and decision is None:
        raise AppError(
            "possible_duplicate", "This looks like a transaction that is already in the ledger. Choose how to proceed.", 409,
            {"duplicates": serializers.duplicates_out(db, ctx, dups),
             "duplicate_evidence": [{"evidence_id": d["evidence"].id, "kind": d["kind"], "original_name": d["evidence"].original_name, "linked_transaction_id": d["linked_transaction_id"]} for d in ev_dups]},
        )

    if decision is not None and decision.action == "link_evidence":
        allowed = {d["transaction"].id for d in dups} | {d["linked_transaction_id"] for d in ev_dups}
        if decision.transaction_id is None or decision.transaction_id not in allowed:
            raise BusinessRule("Choose one of the matching transactions to link this evidence to")
        txn = txn_svc.load_transaction(db, ctx, decision.transaction_id, lock=True)
        if txn_svc.link_evidence(db, txn, ev.id, job.page_number):
            audit.audit_ctx(db, ctx, "transaction", txn.id, "transaction.link_evidence", after={"evidence_id": ev.id, "page_number": job.page_number, "job_id": job.id})
    else:
        txn = txn_svc.post_transaction(
            db, ctx, account_id=acct.id, transaction_date=body.transaction_date, amount=body.amount, direction=body.direction,
            counterparty=body.counterparty, payment_mode=body.payment_mode, reference_id=body.reference_id,
            provider_transaction_id=body.provider_transaction_id, category_id=body.category_id,
            description=body.description, duplicate_acknowledged=decision is not None, source="EVIDENCE",
            audit_extra={"job_id": job.id, "edited_fields": sorted(changed)},
        )
        txn_svc.link_evidence(db, txn, ev.id, job.page_number)

    job.status, job.transaction_id, job.completed_at = "CONFIRMED", txn.id, utcnow()
    audit.audit_ctx(
        db, ctx, "job", job.id, "job.confirm",
        after={"transaction_id": txn.id, "edited_fields": sorted(changed), "reviewed_fields": sorted(reviewed - {"direction"}), "duplicate_decision": decision.action if decision else None,
               "review_level": job.review_level},
    )
    return job, txn


def retry_job(db: Session, ctx: Ctx, job_id: uuid.UUID) -> ProcessingJob:
    job = load_job(db, ctx, job_id, lock=True)
    if job.status != "FAILED":
        raise BusinessRule("Only failed items can be retried")
    job.status, job.attempts, job.error_code, job.error_message, job.next_attempt_at, job.completed_at = "QUEUED", 0, None, None, None, None
    audit.audit_ctx(db, ctx, "job", job.id, "job.retry")
    return job


def reject_job(db: Session, ctx: Ctx, job_id: uuid.UUID, reason: str | None) -> ProcessingJob:
    job = load_job(db, ctx, job_id, lock=True)
    if job.status == "CONFIRMED":
        raise BusinessRule("A confirmed item cannot be rejected; reverse the transaction instead", 409)
    if job.status == "REJECTED":
        return job
    job.status, job.completed_at = "REJECTED", utcnow()
    audit.audit_ctx(db, ctx, "job", job.id, "job.reject", reason=reason)
    return job
