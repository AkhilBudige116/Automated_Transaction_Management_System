"""Deterministic OCR-text -> transaction-candidate extractor.

Principles (PRD 7, 16): never invent values (unknown stays None), keep the supporting OCR snippet and a
per-field confidence, expose competing amounts, and surface conflicts instead of guessing. The output is
only ever a *candidate*; nothing here posts to the ledger.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from statistics import median
from typing import Any

from app.ocr import OCRLine

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
MON = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"

NUM = r"\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?"
TOKEN_RE = re.compile(rf"(?<![A-Za-z0-9@.,/\-:])(?P<num>{NUM})(?![A-Za-z0-9@]|[:/]\d|[.\-]\d)")
SYM_BEFORE = re.compile(r"(₹|\bRs\.?|\bINR|\bRupees?)\s*$", re.I)
PROBABLE_SYM_BEFORE = re.compile(r"[%¥=~©¢]+\s*$")  # typical OCR misreads of currency glyphs
OTHER_SYM_BEFORE = re.compile(r"(\$|\bUSD|€|\bEUR|£|\bGBP)\s*$", re.I)
POS_KW = re.compile(r"\b(paid|pay|sent|send|received|receive|amount|debited|credited|transferred|transfer|payment|total|money)\b", re.I)
NEG_KW = re.compile(r"\b(balance|bal|limit|cashback|cash back|reward|rewards|offers?|available|fees?|charges?|earn(?:ed)?|scratch|discount|saved|savings|minimum|maximum|gst|tax|convenience|emi|due|worth|coupons?|points)\b", re.I)
# Text commonly present on payment-app chrome.  These labels are not transaction
# evidence even when OCR attaches a nearby digit to them.
UI_NOISE_KW = re.compile(r"\b(contact|customer\s*care|support|help|report|raise|download|share|invite|home|settings|offers?|recharge|cashback|reward|scan|see\s*all|learn\s*more|try\s*again|add\s*bank)\b", re.I)
ID_LINE = re.compile(r"\b(ref(?:erence)?|txn|transaction\s*id|utr|order\s*id|a/?c|account|mobile|phone|contact|upi\s*id|id|no\.?|number|vpa|bank)\b", re.I)

DATE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("dmy_text", re.compile(rf"(?<!\d)(?P<d>\d{{1,2}})(?:st|nd|rd|th)?[\s\-/.,]*(?P<m>{MON})\b[\s\-/.,']*(?P<y>\d{{4}}|\d{{2}})(?!\d)", re.I)),
    ("mdy_text", re.compile(rf"\b(?P<m>{MON})\b\.?[\s\-/.]*(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?[\s\-/.]*(?P<y>\d{{4}})(?!\d)", re.I)),
    ("iso", re.compile(r"(?<!\d)(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})(?!\d)")),
    ("numeric", re.compile(r"(?<!\d)(?P<a>\d{1,2})[/\-.](?P<b>\d{1,2})[/\-.](?P<y>\d{4}|\d{2})(?!\d)")),
]
TIME_RE = re.compile(r"(?<!\d)(?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<s>\d{2}))?\s*(?P<ap>[AaPp]\.?[Mm]\.?)?")
DATE_KW = re.compile(r"\b(paid on|date|completed|successful|initiated|on)\b", re.I)

DEBIT_STRONG = [r"\bpaid to\b", r"\bsent to\b", r"\bpayment to\b", r"\bmoney sent\b", r"\bdebited(?:\s+from)?\b", r"\byou paid\b", r"\btransferred to\b", r"\bpaid successfully to\b"]
CREDIT_STRONG = [r"\breceived from\b", r"\bmoney received\b", r"\bcredited(?:\s+to)?\b", r"\bpaid you\b", r"\bpayment from\b", r"\bpaid by\b", r"\byou received\b"]
DEBIT_WEAK = [r"^to\b", r"\bpaid\b", r"\bsent\b"]
CREDIT_WEAK = [r"^from\b", r"\breceived\b"]

STATUS_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("FAILED", re.compile(r"\b(payment failed|transaction failed|failed|declined|unsuccessful|rejected)\b", re.I)),
    ("PENDING", re.compile(r"\b(pending|processing|in progress|awaiting|initiated)\b", re.I)),
    ("REVERSED", re.compile(r"\b(refund(?:ed)?|reversed|reversal)\b", re.I)),
    ("SUCCESS", re.compile(r"\b(payment successful|successful|completed|paid successfully|success|transaction successful|money sent|money received)\b", re.I)),
]

PAYMENT_MODES: list[tuple[str, re.Pattern[str]]] = [
    ("Google Pay", re.compile(r"\b(google\s*pay|g\s?pay|gpay)\b", re.I)),
    ("PhonePe", re.compile(r"\bphone\s?pe\b", re.I)),
    ("Paytm", re.compile(r"\bpaytm\b", re.I)),
    ("BHIM", re.compile(r"\bbhim\b", re.I)),
    ("Amazon Pay", re.compile(r"\bamazon\s*pay\b", re.I)),
    ("IMPS", re.compile(r"\bimps\b", re.I)),
    ("NEFT", re.compile(r"\bneft\b", re.I)),
    ("RTGS", re.compile(r"\brtgs\b", re.I)),
    ("Card", re.compile(r"\b(debit|credit)\s*card\b|\bcard ending\b", re.I)),
    ("UPI", re.compile(r"\bupi\b|@(ok)?(sbi|axis|icici|hdfcbank|ybl|ibl|paytm|apl|axl)\b", re.I)),
    ("Cash", re.compile(r"\bcash\b", re.I)),
]
UTR_RES = re.compile(r"\b(?:utr(?:\s*(?:no\.?|number|id))?|rrn|upi\s*ref(?:erence)?(?:\s*(?:no\.?|number|id))?|ref(?:erence)?\s*(?:no\.?|number|id))\s*[:#\-]?\s*(?P<v>[A-Za-z0-9]{8,35})\b", re.I)
PAYMENT_TXID_RES = re.compile(r"\b(?:(?:[A-Za-z][A-Za-z0-9.-]*\s+)?(?:transaction|txn)\s*(?:id|no\.?|number)|payment\s*(?:transaction\s*)?id|order\s*id)\s*[:#\-]?\s*(?P<v>[A-Za-z0-9]{8,35})\b", re.I)
UTR_LABEL_ONLY = re.compile(r"\b(?:utr(?:\s*(?:no\.?|number|id))?|rrn|upi\s*ref(?:erence)?|ref(?:erence)?\s*(?:id|number|no\.?))\s*:?\s*$", re.I)
PAYMENT_TXID_LABEL_ONLY = re.compile(r"\b(?:(?:[A-Za-z][A-Za-z0-9.-]*\s+)?(?:transaction|txn)\s*(?:id|no\.?|number)|payment\s*(?:transaction\s*)?id|order\s*id)\s*:?\s*$", re.I)
CP_LABELS_DEBIT = re.compile(r"^(?:paid to|sent to|payment to|money sent to|transferred to|paid successfully to|to)\b\s*[:\-]?\s*(?P<v>.*)$", re.I)
CP_LABELS_CREDIT = re.compile(r"^(?:received from|money received from|payment from|paid by|credited by|from)\b\s*[:\-]?\s*(?P<v>.*)$", re.I)
VPA_RE = re.compile(r"\b[\w.\-]{2,}@[A-Za-z]{2,}\b")


@dataclass
class Candidate:
    amount: Decimal | None = None
    currency: str | None = None
    transaction_date: str | None = None
    time_known: bool = False
    direction_candidate: str = "UNKNOWN"
    counterparty: str | None = None
    payment_mode: str | None = None
    reference_id: str | None = None
    provider_transaction_id: str | None = None
    payment_status: str = "UNKNOWN"
    amount_candidates: list[str] = field(default_factory=list)
    evidence: dict[str, str] = field(default_factory=dict)
    field_confidence: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)  # fields with competing evidence
    all_dates: list[str] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "amount": f"{self.amount:.2f}" if self.amount is not None else None, "currency": self.currency, "transaction_date": self.transaction_date,
            "time_known": self.time_known, "direction_candidate": self.direction_candidate, "counterparty": self.counterparty,
            "payment_mode": self.payment_mode, "reference_id": self.reference_id, "provider_transaction_id": self.provider_transaction_id, "payment_status": self.payment_status,
            "amount_candidates": self.amount_candidates, "evidence": self.evidence, "field_confidence": self.field_confidence,
            "warnings": self.warnings, "conflicts": self.conflicts, "all_dates": self.all_dates,
        }

    @staticmethod
    def from_json(d: dict[str, Any]) -> "Candidate":
        c = Candidate()
        for k, v in d.items():
            if hasattr(c, k):
                setattr(c, k, v)
        c.amount = Decimal(d["amount"]) if d.get("amount") else None
        return c


# --------------------------------------------------------------------------------------
def _to_decimal(tok: str) -> Decimal | None:
    try:
        d = Decimal(tok.replace(",", ""))
    except InvalidOperation:
        return None
    return d.quantize(Decimal("0.01")) if d > 0 else None


def _year(y: str) -> int:
    n = int(y)
    return n + 2000 if n < 100 else n


def _mk_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def find_dates(line: str, date_order: str = "DMY") -> list[tuple[date, tuple[int, int], bool, str]]:
    """(date, span, ambiguous, matched_text) for each date found in a line."""
    out: list[tuple[date, tuple[int, int], bool, str]] = []
    taken: list[tuple[int, int]] = []
    for kind, rx in DATE_PATTERNS:
        for m in rx.finditer(line):
            if any(m.start() < e and m.end() > s for s, e in taken):
                continue
            ambiguous = False
            if kind in ("dmy_text", "mdy_text"):
                dt = _mk_date(_year(m["y"]), MONTHS[m["m"][:3].lower()], int(m["d"]))
            elif kind == "iso":
                dt = _mk_date(int(m["y"]), int(m["m"]), int(m["d"]))
            else:
                a, b = int(m["a"]), int(m["b"])
                day, mon = (a, b) if date_order == "DMY" else (b, a)
                if a <= 12 and b <= 12 and a != b:
                    ambiguous = True
                dt = _mk_date(_year(m["y"]), mon, day)
                if dt is None:  # try the other order when the first is impossible (e.g. 13/..)
                    dt, ambiguous = _mk_date(_year(m["y"]), a, b) if date_order == "DMY" else _mk_date(_year(m["y"]), b, a), False
            if dt:
                out.append((dt, (m.start(), m.end()), ambiguous, m.group(0)))
                taken.append((m.start(), m.end()))
    return out


def find_time(text: str) -> tuple[int, int] | None:
    for m in TIME_RE.finditer(text):
        h, mi, ap = int(m["h"]), int(m["mi"]), (m["ap"] or "").replace(".", "").lower()
        if mi > 59:
            continue
        if ap:
            if not 1 <= h <= 12:
                continue
            h = h % 12 + (12 if ap == "pm" else 0)
        elif h > 23:
            continue
        return h, mi
    return None


def _time_near_date(text: str, date_span: tuple[int, int]) -> tuple[int, int] | None:
    """Choose the time nearest the matched date when a line also has a status-bar clock."""
    matches = list(TIME_RE.finditer(text))
    if not matches:
        return None
    ds, de = date_span
    match = min(matches, key=lambda m: (max(ds - m.end(), m.start() - de, 0), 0 if m["ap"] else 1))
    h, minute = int(match["h"]), int(match["mi"])
    ap = (match["ap"] or "").replace(".", "").lower()
    if minute > 59 or (ap and not 1 <= h <= 12) or (not ap and h > 23):
        return None
    if ap:
        h = h % 12 + (12 if ap == "pm" else 0)
    return h, minute


def _time_spans(line: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in TIME_RE.finditer(line)]


# --------------------------------------------------------------------------------------
def _extract_amount(lines: list[OCRLine], c: Candidate, date_order: str) -> None:
    heights = [ln.height for ln in lines if ln.height]
    med_h = median(heights) if heights else None
    scored: list[dict[str, Any]] = []
    explicit_vals: set[Decimal] = set()
    symbol = None

    # Payment apps put the amount in the same visual block as the direction and
    # counterparty.  OCR line order is top-to-bottom, so retain a small window
    # around those labels as a layout signal without requiring a particular app.
    anchor_indices: set[int] = set()
    anchor_positions: list[OCRLine] = []
    direction_label = re.compile(r"\b(paid\s+to|received\s+from|sent\s+to|payment\s+(?:to|from)|money\s+(?:sent|received)|debited\s+from|credited\s+to)\b", re.I)
    for i, ln in enumerate(lines):
        if direction_label.search(ln.text):
            anchor_positions.append(ln)
            anchor_indices.update(range(max(0, i - 1), min(len(lines), i + 4)))

    # Digits on a recipient row often come from the nearby amount and must not
    # outrank a currency-marked payment value.
    party_indices: set[int] = set()
    for i, ln in enumerate(lines):
        debit = CP_LABELS_DEBIT.match(ln.text.strip())
        credit = CP_LABELS_CREDIT.match(ln.text.strip())
        if debit or credit:
            party_indices.add(i)
            if not (debit or credit)["v"].strip() and i + 1 < len(lines):
                party_indices.add(i + 1)

    for i, ln in enumerate(lines):
        text = ln.text
        skip = [sp for _, sp, _, _ in find_dates(text, date_order)] + _time_spans(text)
        neg = bool(NEG_KW.search(text))
        pos = bool(POS_KW.search(text))
        near_pos = any(POS_KW.search(lines[j].text) for j in (i - 1, i + 1) if 0 <= j < len(lines))
        ui_noise = bool(UI_NOISE_KW.search(text))
        if ui_noise and i not in anchor_indices and not direction_label.search(text):
            continue
        idline = bool(ID_LINE.search(text))
        digit_groups = re.findall(r"\d+", text)
        phone_like = "+" in text and len(digit_groups) >= 2 and sum(map(len, digit_groups)) >= 6
        tokens = list(TOKEN_RE.finditer(text))
        layout_supported = i in anchor_indices and (
            ln.top is None or not anchor_positions or any(
                anchor.top is None or abs(ln.top - anchor.top) <= max(ln.height or 24, anchor.height or 24, med_h or 24) * 5
                for anchor in anchor_positions
            )
        )
        for m in tokens:
            if any(m.start() < e and m.end() > s for s, e in skip):
                continue
            raw = m["num"]
            digits = raw.replace(",", "").split(".")[0]
            before = text[: m.start()]
            explicit = bool(SYM_BEFORE.search(before)) or bool(re.match(r"^\s*/-", text[m.end():]))
            probable = (not explicit) and bool(PROBABLE_SYM_BEFORE.search(before))
            if i in party_indices and not (explicit or probable):
                continue
            if phone_like and not (explicit or probable):
                continue
            other = OTHER_SYM_BEFORE.search(before)
            if "€" in before[-2:] and probable:  # "€" could be a real euro sign or a misread; keep as other currency
                probable = False
            if len(digits) >= 9 and not explicit:  # phone / account / reference-like
                continue
            if idline and len(digits) >= 5 and not explicit:
                continue
            val = _to_decimal(raw)
            if val is None or val > Decimal("9999999.99"):
                continue
            score = 0.25
            if explicit:
                score += 0.40
            elif probable:
                score += 0.30
            if "." in raw:
                score += 0.05
            if "," in raw:
                score += 0.05
            if pos:
                score += 0.20
            elif near_pos:
                score += 0.05
            if layout_supported:
                score += 0.45
            elif probable:
                # A symbol-like OCR glyph in a footer or status area is weak
                # amount evidence compared with digits in the payment block.
                score -= 0.25
            if ui_noise:
                score -= 0.85
            big = bool(med_h and ln.height and ln.height >= 1.35 * med_h and len(tokens) <= 2)
            if big:
                score += 0.20
            if neg:
                score -= 0.60
            if not explicit and "." not in raw and not pos and not big:
                score -= 0.15
            if other:
                symbol = symbol or other.group(1).upper()
            only_token = text.strip() in (raw, f"{raw}.00") or bool(re.fullmatch(rf"\W?\s*{re.escape(raw)}\s*", text.strip()))
            entry = {"val": val, "score": score, "line": text, "conf": ln.conf, "explicit": explicit or probable, "probable_symbol": probable, "alt": None, "token": raw,
                     "layout_supported": layout_supported}
            scored.append(entry)
            if explicit or probable:
                explicit_vals.add(val)
            # Currency glyphs can be read as a leading 2, even when OCR merges
            # the amount into a nearby text line.
            if not explicit and not probable and not other and "." not in raw and raw[0] == "2" and len(digits) >= 3 and (only_token or big or i in anchor_indices):
                alt = _to_decimal(raw[1:])
                if alt:
                    masked_account_nearby = bool(re.search(r"(?:X{2,}|\*{2,})\s*\d{2,}", text, re.I))
                    alt_score = score + 0.08 if masked_account_nearby and layout_supported else score - 0.12
                    scored.append({"val": alt, "score": alt_score, "line": text, "conf": ln.conf, "explicit": False, "probable_symbol": False,
                                   "layout_supported": layout_supported, "alt": val, "token": raw})
                    entry["misread_risk"] = True

    if not scored:
        c.warnings.append("No payment amount could be read from the evidence.")
        return
    by_val: dict[Decimal, dict[str, Any]] = {}
    for e in scored:
        cur = by_val.get(e["val"])
        if cur is None:
            by_val[e["val"]] = {**e, "count": 1}
        else:
            cur["count"] += 1
            cur["score"] = max(cur["score"], e["score"]) + 0.08
            cur["explicit"] = cur["explicit"] or e["explicit"]
            cur["probable_symbol"] = cur.get("probable_symbol", False) or e.get("probable_symbol", False)
            if e["score"] > cur.get("best", -9):
                cur["best"] = e["score"]
    ranked = sorted(by_val.values(), key=lambda e: -e["score"])
    best = ranked[0]
    c.amount = best["val"]
    c.evidence["amount"] = best["line"].strip()
    c.amount_candidates = [f"{e['val']:.2f}" for e in ranked if e["score"] >= 0.3][:5] or [f"{best['val']:.2f}"]
    conf = min(0.98, max(0.05, best["score"]))
    if best["conf"] is not None:
        conf *= 0.6 + 0.4 * min(1.0, best["conf"] / 90.0)
    # competing amounts of similar strength => conflict (a misread-symbol pair of the same token is not a conflict)
    for other in ranked[1:]:
        same_token = best.get("alt") == other["val"] or other.get("alt") == best["val"]
        if other["score"] >= 0.45 and best["score"] - other["score"] <= 0.15 and not same_token:
            c.conflicts.append("amount")
            conf = min(conf, 0.45)
            c.warnings.append("Several amounts look equally likely; choose the actual payment amount (not a balance, limit or cashback).")
            break
    probable_conflict = any(
        e.get("probable_symbol") and any(o["val"] != e["val"] and o.get("layout_supported") and o["score"] >= 0.3 for o in ranked)
        for e in ranked
    )
    if probable_conflict:
        if "amount" not in c.conflicts:
            c.conflicts.append("amount")
        conf = min(conf, 0.45)
        c.warnings.append("The currency-marked amount conflicts with another payment-block candidate; compare the values with the screenshot.")
    if best.get("alt") is not None or best.get("misread_risk") or any(e.get("misread_risk") and e["val"] == best["val"] for e in scored):
        conf = min(conf, 0.70)
        c.warnings.append("The currency symbol may have been read as a digit; verify the first digit of the amount.")
    if not best.get("layout_supported"):
        conf = min(conf, 0.70)
        c.warnings.append("The amount was not found in the main payment block; verify it against the screenshot.")
    if not best["explicit"] and best["score"] < 0.6:
        conf = min(conf, 0.65)
    c.field_confidence["amount"] = round(conf, 2)
    if symbol:
        c.currency = {"$": "USD", "USD": "USD", "€": "EUR", "EUR": "EUR", "£": "GBP", "GBP": "GBP"}.get(symbol)
    if c.currency is None:
        c.currency = "INR"
        c.field_confidence["currency"] = 0.95 if explicit_vals else 0.6
        if not explicit_vals:
            c.warnings.append("No currency symbol was detected; INR is assumed.")
    else:
        c.field_confidence["currency"] = 0.9


def _extract_date(lines: list[OCRLine], c: Candidate, date_order: str) -> None:
    found: list[dict[str, Any]] = []
    for i, ln in enumerate(lines):
        date_text = ln.text
        matches = find_dates(date_text, date_order)
        conf = ln.conf
        # OCR can split a natural date at a line boundary (for example,
        # "06 Dec" followed by "2026"). Join only when the current line did
        # not already produce a complete date.
        if not matches and i + 1 < len(lines):
            date_text = f"{ln.text} {lines[i + 1].text}"
            matches = find_dates(date_text, date_order)
            if matches and ln.conf is not None and lines[i + 1].conf is not None:
                conf = (ln.conf + lines[i + 1].conf) / 2
        for dt, span, amb, txt in matches:
            tm = _time_near_date(date_text, span) or next((find_time(lines[j].text) for j in (i - 1, i + 1) if 0 <= j < len(lines) and find_time(lines[j].text)), None)
            kw = bool(DATE_KW.search(date_text))
            found.append({"date": dt, "time": tm, "amb": amb, "line": date_text.strip(), "kw": kw, "conf": conf, "txt": txt})
    c.all_dates = sorted({f["date"].isoformat() for f in found})
    if not found:
        c.warnings.append("No transaction date could be read from the evidence.")
        return
    distinct = {f["date"] for f in found}
    pick = found[0]
    conf = 0.92
    if len(distinct) > 1:
        kw_dates = {f["date"] for f in found if f["kw"]}
        if len(kw_dates) == 1:
            pick = next(f for f in found if f["kw"])
            conf = 0.75
        else:
            c.conflicts.append("transaction_date")
            conf = 0.4
            c.warnings.append("Several different dates were found (" + ", ".join(sorted(d.isoformat() for d in distinct)) + "); confirm the transaction date.")
    if pick["amb"]:
        # Keep the configured DMY/MDY interpretation as a candidate, but do
        # not allow an ambiguous numeric date to pass as reliable. The review
        # flow will require the user to confirm the intended order.
        conf = min(conf, 0.45)
        if "transaction_date" not in c.conflicts:
            c.conflicts.append("transaction_date")
        c.warnings.append(f"The date '{pick['txt']}' is ambiguous; read as {'day/month' if date_order == 'DMY' else 'month/day'}/year.")
    if pick["conf"] is not None:
        conf *= 0.6 + 0.4 * min(1.0, pick["conf"] / 90.0)
    t = pick["time"]
    c.transaction_date = datetime(pick["date"].year, pick["date"].month, pick["date"].day, *(t or (0, 0))).isoformat() if t else pick["date"].isoformat()
    c.time_known = bool(t)
    c.evidence["transaction_date"] = pick["line"]
    c.field_confidence["transaction_date"] = round(conf, 2)


def _extract_direction_and_party(lines: list[OCRLine], c: Candidate) -> None:
    deb_strong = deb_weak = cr_strong = cr_weak = 0
    deb_ev = cr_ev = None
    for ln in lines:
        t = ln.text.strip()
        if NEG_KW.search(t) and not re.search(r"\b(paid to|sent to|received from)\b", t, re.I):
            continue
        for p in DEBIT_STRONG:
            if re.search(p, t, re.I):
                deb_strong += 1
                deb_ev = deb_ev or t
        for p in CREDIT_STRONG:
            if re.search(p, t, re.I):
                cr_strong += 1
                cr_ev = cr_ev or t
        for p in DEBIT_WEAK:
            if re.search(p, t, re.I):
                deb_weak += 1
                deb_ev = deb_ev or t
        for p in CREDIT_WEAK:
            if re.search(p, t, re.I):
                cr_weak += 1
                cr_ev = cr_ev or t
    d_score, c_score = deb_strong * 2 + deb_weak, cr_strong * 2 + cr_weak
    if deb_strong and cr_strong:
        c.direction_candidate = "UNKNOWN"
        c.conflicts.append("direction_candidate")
        c.field_confidence["direction_candidate"] = 0.3
        c.warnings.append("Both debit and credit wording was found; confirm the direction for the selected account.")
    elif d_score > c_score:
        c.direction_candidate, c.evidence["direction_candidate"] = "DEBIT", deb_ev or ""
        c.field_confidence["direction_candidate"] = 0.9 if deb_strong else 0.7
    elif c_score > d_score:
        c.direction_candidate, c.evidence["direction_candidate"] = "CREDIT", cr_ev or ""
        c.field_confidence["direction_candidate"] = 0.9 if cr_strong else 0.7
    else:
        c.warnings.append("The direction (credit/debit) is not clear from the evidence.")
    if c.direction_candidate != "UNKNOWN":
        c.warnings.append(f"Confirm {c.direction_candidate.lower()} direction against the selected account.")

    # counterparty: label on the same line, else the next non-empty line
    for pat, weight in ((CP_LABELS_DEBIT if c.direction_candidate != "CREDIT" else CP_LABELS_CREDIT, 0.85), (CP_LABELS_CREDIT if c.direction_candidate != "CREDIT" else CP_LABELS_DEBIT, 0.7)):
        for i, ln in enumerate(lines):
            m = pat.match(ln.text.strip())
            if not m:
                continue
            val = m["v"].strip()
            if not val and i + 1 < len(lines):
                val = lines[i + 1].text.strip()
            raw_val = val
            val = _clean_party(val, c.amount, c.amount_candidates)
            if val:
                c.counterparty, c.evidence["counterparty"] = val, ln.text.strip() + (f" / {lines[i+1].text.strip()}" if not m["v"].strip() and i + 1 < len(lines) else "")
                c.field_confidence["counterparty"] = min(weight, 0.7) if val != raw_val else (weight if len(val) >= 3 else 0.5)
                if val != raw_val:
                    c.warnings.append("OCR noise or adjacent digits were removed from the counterparty; verify the name.")
                return


def _clean_party(v: str, amount: Decimal | None = None, amount_candidates: list[str] | None = None) -> str | None:
    v = VPA_RE.sub("", v)
    v = re.sub(r"\+?\d[\d\s\-]{8,}", "", v)  # phone numbers
    v = re.sub(r"[|_\[\]{}<>]+", " ", v)
    v = re.sub(r"\s{2,}", " ", v).strip(" :-,.")
    # OCR sometimes adds a short leading token to a name, or attaches the
    # currency glyph (read as 2) and amount to the end of the name.
    v = re.sub(r"^we\s+(?=[A-Z])", "", v)
    trailing = re.search(r"\s+([A-Za-z]?\d+(?:\.\d{1,2})?)$", v)
    if amount is not None and trailing:
        tail = re.sub(r"^\D+", "", trailing.group(1))
        parsed = _to_decimal(tail)
        integer = f"{amount:.2f}".split(".")[0]
        candidates = {amount, *(_to_decimal(value) for value in (amount_candidates or []))}
        if parsed in candidates or tail == f"2{integer}":
            v = v[:trailing.start()].rstrip()
    if len(v) < 2 or len(v) > 120 or re.fullmatch(r"[\d\W]+", v):
        return None
    if re.match(r"(?i)^(upi|ref|transaction|utr|bank|account|a/c|amount|date|paid|received)\b", v):
        return None
    return v


def _extract_misc(lines: list[OCRLine], c: Candidate) -> None:
    full = "\n".join(ln.text for ln in lines)
    # payment status (explicit failure/pending wins over success wording)
    for status, rx in STATUS_PATTERNS:
        m = rx.search(full)
        if m:
            c.payment_status, c.evidence["payment_status"] = status, m.group(0)
            c.field_confidence["payment_status"] = 0.9
            break
    if c.payment_status in ("FAILED", "PENDING", "REVERSED"):
        c.conflicts.append("payment_status")
        c.warnings.append(f"The payment appears to be {c.payment_status.lower()}; do not record it as a completed transaction unless you have verified it.")
    # payment mode
    for name, rx in PAYMENT_MODES:
        m = rx.search(full)
        if m:
            c.payment_mode, c.evidence["payment_mode"] = name, m.group(0)
            c.field_confidence["payment_mode"] = 0.9 if name not in ("UPI", "Cash") else 0.75
            break
    # Keep settlement references (UTR/RRN) separate from payment-app IDs.
    refs: list[tuple[str, str, float]] = []
    provider_ids: list[tuple[str, str, float]] = []
    for ln in lines:
        text = ln.text.strip()
        confidence = 0.9 if (ln.conf or 0) >= 70 else 0.7
        for rx, target in ((UTR_RES, refs), (PAYMENT_TXID_RES, provider_ids)):
            m = rx.search(text)
            if m and re.search(r"\d", m["v"]):
                target.append((m["v"], text, confidence))

    # Handle OCR layouts where an identifier label and value occupy separate lines.
    for i, ln in enumerate(lines[:-1]):
        value = re.fullmatch(r"[A-Za-z0-9]{8,35}", lines[i + 1].text.strip())
        if not value or not re.search(r"\d", value.group(0)):
            continue
        pair = (value.group(0), f"{ln.text.strip()} / {lines[i+1].text.strip()}", 0.85)
        if UTR_LABEL_ONLY.search(ln.text.strip()):
            refs.append(pair)
        elif PAYMENT_TXID_LABEL_ONLY.search(ln.text.strip()):
            provider_ids.append(pair)

    def choose_identity(items: list[tuple[str, str, float]], field_name: str, dest: dict[str, Any]) -> None:
        if not items:
            return
        distinct = {value.upper() for value, _, _ in items}
        value, evidence, confidence = items[0]
        dest[field_name] = value
        c.evidence[field_name] = evidence
        c.field_confidence[field_name] = confidence if len(distinct) == 1 else min(confidence, 0.45)
        if len(distinct) > 1:
            c.conflicts.append(field_name)
            label = "UTR/RRN" if field_name == "reference_id" else "payment transaction IDs"
            c.warnings.append(f"Multiple {label} values were found; verify the identifier before confirming.")

    choose_identity(refs, "reference_id", c.__dict__)
    choose_identity(provider_ids, "provider_transaction_id", c.__dict__)


def extract_candidate(lines: list[OCRLine], *, date_order: str = "DMY") -> Candidate:
    c = Candidate()
    lines = [ln for ln in lines if ln.text and ln.text.strip()]
    if not lines:
        c.warnings.append("No text could be read from the evidence.")
        return c
    _extract_amount(lines, c, date_order)
    _extract_date(lines, c, date_order)
    _extract_direction_and_party(lines, c)
    _extract_misc(lines, c)
    return c


# Simple keyword-based category suggestion (reviewable; never auto-applied without user confirmation)
CATEGORY_HINTS: list[tuple[str, re.Pattern[str]]] = [
    ("Food & Drinks", re.compile(r"swiggy|zomato|restaurant|cafe|coffee|tea|hotel|bakery|bisleri|water|juice|dominos|pizza|kfc|mcdonald", re.I)),
    ("Groceries", re.compile(r"grocery|mart|supermarket|bigbasket|blinkit|zepto|dmart|kirana|vegetable|fruit", re.I)),
    ("Transport", re.compile(r"uber|ola\b|rapido|metro|fuel|petrol|diesel|irctc|redbus|taxi|parking|toll|telangana\s+state\s+road\s+transport\s+corporation|\b(?:t|tg)srtc\b", re.I)),
    ("Bills & Recharge", re.compile(r"electric|power|bescom|tsspdcl|water board|jio|airtel|vodafone|vi\b|recharge|broadband|gas|dth|bill", re.I)),
    ("Health", re.compile(r"pharma|medical|hospital|clinic|apollo|medplus|diagnostic|doctor", re.I)),
    ("Shopping", re.compile(r"amazon|flipkart|myntra|store|mall|retail|fashion", re.I)),
    ("Rent", re.compile(r"\brent\b|landlord", re.I)),
    ("Education", re.compile(r"school|college|tuition|course|udemy|fees", re.I)),
    ("Entertainment", re.compile(r"netflix|hotstar|spotify|bookmyshow|cinema|movie|pvr", re.I)),
]


def suggest_category_name(counterparty: str | None, direction: str) -> str | None:
    if not counterparty:
        return None
    for name, rx in CATEGORY_HINTS:
        if rx.search(counterparty):
            return name if direction != "CREDIT" else None
    return None
