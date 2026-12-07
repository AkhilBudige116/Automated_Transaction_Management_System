"""Multi-signal duplicate detection (PRD section 8).

Transaction-level signals: reference ID, account+amount+direction+date(+time), counterparty and
payment-mode similarity. Evidence-level signals: SHA-256 (exact) and perceptual hash (warning only).
Only POSTED, non-reversal rows are considered matches (a reversed payment may legitimately be re-entered).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import EvidenceFile, Transaction, TransactionEvidence


def _sim(a: str | None, b: str | None) -> float:
    if not a or not b:
        return 0.0
    a, b = a.lower().strip(), b.lower().strip()
    if a == b or a in b or b in a:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def find_transaction_duplicates(
    db: Session,
    *,
    workspace_id: uuid.UUID,
    account_id: uuid.UUID,
    amount: Decimal,
    direction: str,
    when: datetime,
    time_known: bool,
    tz: ZoneInfo,
    reference_norm: str | None,
    counterparty: str | None = None,
    payment_mode: str | None = None,
    exclude_id: uuid.UUID | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Returns [{transaction (model), level, score, reasons}] best first."""
    base = select(Transaction).where(
        Transaction.workspace_id == workspace_id, Transaction.status == "POSTED", Transaction.reversal_of_id.is_(None)
    )
    if exclude_id:
        base = base.where(Transaction.id != exclude_id)
    found: dict[uuid.UUID, dict[str, Any]] = {}

    def add(t: Transaction, score: float, reason: str) -> None:
        cur = found.setdefault(t.id, {"transaction": t, "score": 0.0, "reasons": [], "exact": False})
        cur["score"] = max(cur["score"], score)
        if reason not in cur["reasons"]:
            cur["reasons"].append(reason)

    if reference_norm:
        for t in db.scalars(base.where(Transaction.reference_norm == reference_norm).limit(limit)):
            if t.account_id == account_id:
                add(t, 1.0, "Same reference ID")
                found[t.id]["exact"] = True
            else:
                add(t, 0.6, "Same reference ID on another account")

    day = when.astimezone(tz).date()
    lo = datetime.combine(day - timedelta(days=1), datetime.min.time(), tzinfo=tz)
    hi = datetime.combine(day + timedelta(days=2), datetime.min.time(), tzinfo=tz)
    cands = db.scalars(
        base.where(
            Transaction.account_id == account_id,
            Transaction.amount == amount,
            Transaction.direction == direction,
            Transaction.transaction_date >= lo,
            Transaction.transaction_date < hi,
        ).limit(25)
    ).all()
    for t in cands:
        # A pair of valid, different settlement references proves these are
        # different payments. Other descriptive signals must not override it.
        if reference_norm and t.reference_norm and reference_norm != t.reference_norm:
            continue
        t_day = t.transaction_date.astimezone(tz).date()
        gap = abs((t_day - day).days)
        score = 0.9 if gap == 0 else 0.7
        reason = "Same amount, direction and date" if gap == 0 else "Same amount and direction on an adjacent date"
        if time_known and t.time_known and abs(t.transaction_date - when) <= timedelta(minutes=10):
            score, reason = 0.95, "Same amount, direction and time (within 10 minutes)"
        add(t, score, reason)
        if _sim(counterparty, t.counterparty) >= 0.8:
            found[t.id]["score"] = min(0.99, found[t.id]["score"] + 0.05)
            add(t, found[t.id]["score"], "Same counterparty")
        if payment_mode and t.payment_mode and payment_mode.lower() == t.payment_mode.lower():
            add(t, found[t.id]["score"], "Same payment mode")

    out = []
    for v in found.values():
        s = v["score"]
        # Only an exact same-account reference is a confirmed identity match.
        # Composite details are review candidates regardless of their score.
        level = "exact" if v["exact"] else "possible"
        out.append({"transaction": v["transaction"], "level": level, "score": round(s, 2), "reasons": v["reasons"]})
    out.sort(key=lambda d: -d["score"])
    return out[:limit]


def hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def find_evidence_duplicates(db: Session, *, workspace_id: uuid.UUID, evidence: EvidenceFile) -> list[dict[str, Any]]:
    """Existing evidence in the workspace that is byte-identical (sha256) or visually similar (phash)."""
    out: list[dict[str, Any]] = []
    seen: set[uuid.UUID] = set()
    same = db.scalars(
        select(EvidenceFile).where(EvidenceFile.workspace_id == workspace_id, EvidenceFile.sha256 == evidence.sha256, EvidenceFile.id != evidence.id).order_by(EvidenceFile.created_at).limit(5)
    ).all()
    for e in same:
        out.append({"evidence": e, "kind": "sha256"})
        seen.add(e.id)
    if evidence.perceptual_hash:
        others = db.scalars(
            select(EvidenceFile).where(
                EvidenceFile.workspace_id == workspace_id, EvidenceFile.id != evidence.id, EvidenceFile.perceptual_hash.is_not(None), EvidenceFile.sha256 != evidence.sha256
            ).order_by(EvidenceFile.created_at.desc()).limit(500)
        )
        for e in others:
            if e.id not in seen and e.perceptual_hash and hamming(e.perceptual_hash, evidence.perceptual_hash) <= 4:
                out.append({"evidence": e, "kind": "perceptual"})
                seen.add(e.id)
                if len(out) >= 8:
                    break
    # attach linked transaction id (first posted one)
    for item in out:
        tid = db.scalar(
            select(TransactionEvidence.transaction_id).where(TransactionEvidence.evidence_id == item["evidence"].id).limit(1)
        )
        item["linked_transaction_id"] = tid
    return out


def count_evidence_links(db: Session, evidence_id: uuid.UUID) -> int:
    return db.scalar(select(func.count()).select_from(TransactionEvidence).where(TransactionEvidence.evidence_id == evidence_id)) or 0
