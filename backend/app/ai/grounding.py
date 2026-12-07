"""Evidence grounding: merge LLM output into the rules candidate, accepting only values found in the OCR text.

This is the control against hallucination (PRD 19): a model-proposed value that does not appear in the
evidence is discarded with a warning; a value that *disagrees* with the deterministic extraction raises a
conflict that forces manual correction.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from app.ai import LLMExtraction
from app.services.extraction import Candidate, find_dates

_NUM = re.compile(r"\d[\d,]*(?:\.\d{1,2})?")


def _numbers(text: str) -> set[Decimal]:
    out: set[Decimal] = set()
    for m in _NUM.finditer(text):
        try:
            out.add(Decimal(m.group(0).replace(",", "")).quantize(Decimal("0.01")))
        except InvalidOperation:
            continue
    return out


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s).lower()


def _snippet(text: str, needle: str) -> str | None:
    n = needle.lower()
    for ln in text.splitlines():
        if n in ln.lower():
            return ln.strip()[:200]
    return None


def merge(rules: Candidate, llm: LLMExtraction, text: str, date_order: str = "DMY") -> Candidate:
    c = rules
    nums = _numbers(text)
    dates = {d.isoformat() for ln in text.splitlines() for d, *_ in find_dates(ln, date_order)}
    squashed = _squash(text)
    lowered = re.sub(r"\s+", " ", text).lower()

    def conf(field: str, default: float = 0.7) -> float:
        return min(0.9, llm.field_confidence.get(field, default))  # a model never gets more trust than 0.9

    def ungrounded(field: str, value: str) -> None:
        c.warnings.append(f"The AI suggested {field.replace('_', ' ')} '{value}' but it does not appear in the evidence, so it was ignored.")

    def conflict(field: str, msg: str) -> None:
        if field not in c.conflicts:
            c.conflicts.append(field)
        c.warnings.append(msg)
        c.field_confidence[field] = min(c.field_confidence.get(field, 0.45), 0.45)

    # --- amount
    if llm.amount:
        val = Decimal(llm.amount).quantize(Decimal("0.01"))
        if val not in nums:
            ungrounded("amount", llm.amount)
        elif c.amount is None:
            c.amount = val
            c.field_confidence["amount"] = conf("amount")
            c.evidence["amount"] = llm.evidence.get("amount") or _snippet(text, llm.amount.split(".")[0]) or ""
        elif c.amount == val:
            c.field_confidence["amount"] = min(0.99, c.field_confidence.get("amount", 0.7) + 0.03)
        else:
            for v in (f"{val:.2f}", f"{c.amount:.2f}"):
                if v not in c.amount_candidates:
                    c.amount_candidates.append(v)
            conflict("amount", f"The AI read the amount as {val:.2f} but text analysis found {c.amount:.2f}; confirm the correct amount.")
    # --- date
    if llm.transaction_date:
        if llm.transaction_date not in dates:
            ungrounded("transaction_date", llm.transaction_date)
        elif not c.transaction_date:
            c.transaction_date = llm.transaction_date
            c.time_known = False
            c.field_confidence["transaction_date"] = conf("transaction_date")
        elif c.transaction_date[:10] != llm.transaction_date:
            conflict("transaction_date", f"The AI read the date as {llm.transaction_date} but text analysis found {c.transaction_date[:10]}; confirm the date.")
        else:
            c.field_confidence["transaction_date"] = min(0.99, c.field_confidence.get("transaction_date", 0.7) + 0.03)
    # --- direction (an inference, not a quote: cannot be grounded; capped confidence, never overrides rules)
    if llm.direction_candidate != "UNKNOWN":
        if c.direction_candidate == "UNKNOWN":
            c.direction_candidate = llm.direction_candidate
            c.field_confidence["direction_candidate"] = min(0.75, conf("direction_candidate"))
            c.warnings = [w for w in c.warnings if "direction" not in w.lower() or "confirm" in w.lower()]
            c.warnings.append(f"Confirm {llm.direction_candidate.lower()} direction against the selected account.")
        elif c.direction_candidate != llm.direction_candidate:
            conflict("direction_candidate", "The AI and text analysis disagree on credit/debit; confirm the direction for the selected account.")
    # --- free-text fields: only if literally present in the evidence
    if llm.counterparty and not c.counterparty:
        if re.sub(r"\s+", " ", llm.counterparty).lower() in lowered:
            c.counterparty, c.field_confidence["counterparty"] = llm.counterparty, min(0.7, conf("counterparty"))
            c.evidence["counterparty"] = _snippet(text, llm.counterparty) or ""
        else:
            ungrounded("counterparty", llm.counterparty)
    if llm.payment_mode and not c.payment_mode:
        if llm.payment_mode.lower() in lowered:
            c.payment_mode, c.field_confidence["payment_mode"] = llm.payment_mode, min(0.8, conf("payment_mode"))
        else:
            ungrounded("payment_mode", llm.payment_mode)
    if llm.reference_id and not c.reference_id:
        if _squash(llm.reference_id) in squashed:
            c.reference_id, c.field_confidence["reference_id"] = llm.reference_id, min(0.8, conf("reference_id"))
            c.evidence["reference_id"] = _snippet(text, llm.reference_id) or ""
        else:
            ungrounded("reference_id", llm.reference_id)
    # --- payment status: a failed/pending reading from either source must be reviewed
    if llm.payment_status != "UNKNOWN":
        if c.payment_status == "UNKNOWN":
            c.payment_status = llm.payment_status
            if llm.payment_status != "SUCCESS":
                c.conflicts.append("payment_status") if "payment_status" not in c.conflicts else None
                c.warnings.append(f"The payment appears to be {llm.payment_status.lower()}; do not record it as completed unless verified.")
        elif c.payment_status != llm.payment_status and "SUCCESS" not in (llm.payment_status,):
            conflict("payment_status", f"The AI reads the payment as {llm.payment_status.lower()} while text analysis says {c.payment_status.lower()}; verify.")
    for w in llm.warnings[:5]:
        if w and w not in c.warnings:
            c.warnings.append(w[:300])
    return c
