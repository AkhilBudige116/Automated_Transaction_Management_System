"""Upload -> OCR -> review -> confirm -> ledger (PRD 4.1, AC-01..AC-06, AC-11). Uses real Tesseract and synthetic screenshots."""
import pytest

from app import worker
from app.ocr import OCRError
from tests import factories
from tests.conftest import add_member


def upload(o, account, *files, headers=None):
    r = o.post("/api/v1/evidence/upload", data={"account_id": account["id"]}, files=[("files", f) for f in files], headers=headers or {})
    assert r.status_code == 200, r.text
    return r.json()["items"]


def png(name="pay.png", **kw):
    return (name, factories.payment_screenshot(**kw), "image/png")


def run_worker():
    return worker.drain()


def job(o, jid):
    return o.get(f"/api/v1/processing-jobs/{jid}").json()


def confirm_body(account, **kw):
    b = {"account_id": account["id"], "transaction_date": "2026-11-02", "amount": "460.00", "direction": "DEBIT", "direction_confirmed": True,
         "counterparty": "Bisleri", "payment_mode": "Google Pay", "provider_transaction_id": "412345678901", "reviewed_fields": []}
    b.update(kw)
    return b


def confirm_ok(o, account, jid, **kw):
    """Confirm like a careful user: acknowledge every flagged field, assert success."""
    j = job(o, jid)
    r = o.post(f"/api/v1/processing-jobs/{jid}/confirm", json=confirm_body(account, reviewed_fields=j["flagged_fields"], **kw))
    assert r.status_code == 200, r.text
    return r.json()


def ledger_count(o, account):
    return o.get(f"/api/v1/accounts/{account['id']}/ledger").json()["total"]


def test_screenshot_end_to_end_requires_confirmation(owner, account):
    item = upload(owner, account, png())[0]
    assert item["error"] is None and item["job"]["status"] == "QUEUED"  # AC-01
    run_worker()
    j = job(owner, item["job"]["id"])
    assert j["status"] in ("READY_FOR_REVIEW", "NEEDS_REVIEW"), j
    c = j["candidate"]
    assert c["amount"] == "460.00" and c["transaction_date"].startswith("2026-11-02") and c["provider_transaction_id"] == "412345678901"  # AC-02
    assert c["direction_candidate"] == "DEBIT" and c["evidence"]["amount"] and c["field_confidence"]["amount"] > 0.5
    assert ledger_count(owner, account) == 0  # AC-03: OCR output never posts by itself
    assert owner.get("/api/v1/dashboard", params={"month": "2026-11"}).json()["pending_review_count"] == 1

    # direction must be explicitly confirmed (FR-011)
    r = owner.post(f"/api/v1/processing-jobs/{j['id']}/confirm", json=confirm_body(account, direction_confirmed=False))
    assert r.status_code == 422 and ledger_count(owner, account) == 0
    r = owner.post(f"/api/v1/processing-jobs/{j['id']}/confirm", json=confirm_body(account, reviewed_fields=j["flagged_fields"]))
    assert r.status_code == 200, r.text
    t = r.json()["transaction"]
    assert t["source"] == "EVIDENCE" and t["evidence"][0]["original_name"] == "pay.png"
    assert ledger_count(owner, account) == 1  # AC-04: exactly once
    assert owner.get(f"/api/v1/accounts/{account['id']}").json()["current_balance"] == "540.00"
    assert owner.post(f"/api/v1/processing-jobs/{j['id']}/confirm", json=confirm_body(account)).status_code == 409  # no double posting
    assert ledger_count(owner, account) == 1
    assert job(owner, j["id"])["status"] == "CONFIRMED"
    actions = [e["action"] for e in owner.get("/api/v1/audit-events", params={"entity_id": t["id"]}).json()["items"]]
    assert "transaction.create" in actions
    notes = owner.get("/api/v1/notifications").json()
    assert notes and notes[0]["job_id"] == j["id"]


def test_dark_mode_screenshot(owner, account):
    item = upload(owner, account, png(dark=True, amount="1,250", party="Swiggy", label="Paid to"))[0]
    run_worker()
    c = job(owner, item["job"]["id"])["candidate"]
    assert c["amount"] == "1250.00" and c["counterparty"] and "Swiggy" in c["counterparty"]


def test_credit_screenshot(owner, account):
    item = upload(owner, account, png(label="Received from", party="Ravi Kumar", amount="2,000"))[0]
    run_worker()
    c = job(owner, item["job"]["id"])["candidate"]
    assert c["direction_candidate"] == "CREDIT" and c["amount"] == "2000.00"


def test_screenshot_with_natural_date_and_recipient_digits(owner, account):
    item = upload(owner, account, png(amount="120", party="Naveen Beta", date_line="03:11 pm on 06 Dec 2026", app="BHIM"))[0]
    run_worker()
    c = job(owner, item["job"]["id"])["candidate"]
    assert c["amount"] == "120.00"
    assert c["transaction_date"].startswith("2026-12-06T15:11:00")
    assert c["counterparty"] == "Naveen Beta"
    assert c["direction_candidate"] == "DEBIT"


def test_small_header_date_and_inline_amount_use_secondary_ocr(owner, account):
    receipt = factories.payment_screenshot(
        amount="600", party="Naveen Beta", date_line="", app="BHIM",
        header_date="03:11 pm on 06 Dec 2026", inline_amount=True,
    )
    item = upload(owner, account, ("compact-receipt.png", receipt, "image/png"))[0]
    run_worker()
    c = job(owner, item["job"]["id"])["candidate"]
    assert c["transaction_date"].startswith("2026-12-06T15:11:00")
    assert c["amount"] == "600.00" or "600.00" in c["amount_candidates"]
    assert "Naveen Beta" in (c["counterparty"] or "")


def test_failed_payment_requires_explicit_review(owner, account):
    item = upload(owner, account, png(status="Payment failed"))[0]
    run_worker()
    j = job(owner, item["job"]["id"])
    assert j["review_level"] == "manual_correction" and "payment_status" in j["flagged_fields"]
    r = owner.post(f"/api/v1/processing-jobs/{j['id']}/confirm", json=confirm_body(account))
    assert r.status_code == 422 and "payment status" in r.json()["error"]["message"]
    assert ledger_count(owner, account) == 0
    assert owner.post(f"/api/v1/processing-jobs/{j['id']}/confirm", json=confirm_body(account, reviewed_fields=["payment_status"])).status_code == 200


def test_unreadable_image_is_flagged_not_invented(owner, account):
    item = upload(owner, account, ("blank.png", factories.blank_image(), "image/png"))[0]
    run_worker()
    j = job(owner, item["job"]["id"])
    assert j["status"] == "NEEDS_REVIEW" and j["review_level"] == "manual_correction"
    assert j["candidate"]["amount"] is None and j["candidate"]["transaction_date"] is None and j["validation_warnings"]
    assert ledger_count(owner, account) == 0


def test_reject_job(owner, account):
    item = upload(owner, account, png())[0]
    run_worker()
    assert owner.post(f"/api/v1/processing-jobs/{item['job']['id']}/reject", json={"reason": "not mine"}).json()["status"] == "REJECTED"
    assert owner.post(f"/api/v1/processing-jobs/{item['job']['id']}/confirm", json=confirm_body(account)).status_code == 422


def test_duplicate_upload_is_linked_never_discarded(owner, account):
    data = factories.payment_screenshot()
    first = upload(owner, account, ("a.png", data, "image/png"))[0]
    run_worker()
    confirm_ok(owner, account, first["job"]["id"])
    second = upload(owner, account, ("again.png", data, "image/png"))[0]
    assert second["duplicate_of_evidence_id"] == first["evidence"]["id"] and second["job"]["id"] != first["job"]["id"]  # stored, flagged
    run_worker()
    j = job(owner, second["job"]["id"])
    assert j["duplicates"] and j["duplicate_evidence"][0]["kind"] == "sha256"
    r = owner.post(f"/api/v1/processing-jobs/{j['id']}/confirm", json=confirm_body(account, reviewed_fields=j["flagged_fields"]))
    assert r.status_code == 409 and r.json()["error"]["code"] == "possible_duplicate" and ledger_count(owner, account) == 1  # AC-06
    dup_txn = r.json()["error"]["details"]["duplicates"][0]["transaction_id"]
    # linking evidence to the existing record posts nothing new
    ok = owner.post(f"/api/v1/processing-jobs/{j['id']}/confirm", json=confirm_body(account, reviewed_fields=j["flagged_fields"], duplicate_decision={"action": "link_evidence", "transaction_id": dup_txn}))
    assert ok.status_code == 200 and ok.json()["transaction"]["id"] == dup_txn and ledger_count(owner, account) == 1
    assert len(owner.get(f"/api/v1/transactions/{dup_txn}").json()["evidence"]) == 2


def test_duplicate_decision_continue_distinct_and_link_target_validated(owner, account):
    first = upload(owner, account, png())[0]
    run_worker()
    confirm_ok(owner, account, first["job"]["id"])
    second = upload(owner, account, png(name="other.png", ref="999999999999"))[0]
    run_worker()
    body = confirm_body(account, provider_transaction_id="999999999999", reviewed_fields=job(owner, second["job"]["id"])["flagged_fields"])
    r = owner.post(f"/api/v1/processing-jobs/{second['job']['id']}/confirm", json=body)
    assert r.status_code == 409  # similar transaction details without a UTR need a human decision
    bad = owner.post(f"/api/v1/processing-jobs/{second['job']['id']}/confirm", json={**body, "duplicate_decision": {"action": "link_evidence", "transaction_id": "00000000-0000-0000-0000-000000000000"}})
    assert bad.status_code == 422
    ok = owner.post(f"/api/v1/processing-jobs/{second['job']['id']}/confirm", json={**body, "duplicate_decision": {"action": "continue_distinct"}})
    assert ok.status_code == 200 and ledger_count(owner, account) == 2


def test_different_utr_and_visually_similar_evidence_can_post(owner, account):
    first = upload(owner, account, png(ref="111122223333"))[0]
    run_worker()
    confirm_ok(owner, account, first["job"]["id"], reference_id="111122223333")
    second = upload(owner, account, png(name="near-match.png", ref="999988887777"))[0]
    run_worker()
    j = job(owner, second["job"]["id"])
    assert any(d["kind"] == "perceptual" for d in j["duplicate_evidence"])
    body = confirm_body(account, reference_id="999988887777", reviewed_fields=j["flagged_fields"])
    bad = owner.post(f"/api/v1/processing-jobs/{second['job']['id']}/confirm", json={**body, "duplicate_decision": {"action": "link_evidence", "transaction_id": "00000000-0000-0000-0000-000000000000"}})
    assert bad.status_code == 422
    r = owner.post(f"/api/v1/processing-jobs/{j['id']}/confirm", json=body)
    assert r.status_code == 200, r.text
    assert ledger_count(owner, account) == 2


def test_different_utr_allows_posting_even_for_identical_screenshot(owner, account):
    screenshot = png()[1]
    first = upload(owner, account, ("first.png", screenshot, "image/png"))[0]
    run_worker()
    confirm_ok(owner, account, first["job"]["id"], reference_id="681584173766")
    second = upload(owner, account, ("same-image.png", screenshot, "image/png"))[0]
    run_worker()
    j = job(owner, second["job"]["id"])
    assert any(d["kind"] == "sha256" for d in j["duplicate_evidence"])
    body = confirm_body(account, reference_id="781584173766", reviewed_fields=j["flagged_fields"])
    r = owner.post(f"/api/v1/processing-jobs/{j['id']}/confirm", json=body)
    assert r.status_code == 200, r.text
    assert ledger_count(owner, account) == 2


def test_ocr_failure_retry_no_partial_or_duplicate_posting(owner, account, monkeypatch):
    """AC-11: failed OCR keeps the file, creates no ledger entry, retries with backoff, and can be retried by the user."""
    from app.services import pipeline

    def boom():
        raise OCRError("OCR engine unavailable")

    real = pipeline.get_ocr_provider
    monkeypatch.setattr(pipeline, "get_ocr_provider", boom)
    item = upload(owner, account, png())[0]
    for _ in range(3):  # JOB_MAX_ATTEMPTS = 3; clear the backoff between attempts
        run_worker()
        from sqlalchemy import text
        from app.db import SessionLocal

        with SessionLocal() as db:
            db.execute(text("UPDATE processing_jobs SET next_attempt_at = NULL WHERE id = :i"), {"i": item["job"]["id"]})
            db.commit()
    j = job(owner, item["job"]["id"])
    assert j["status"] == "FAILED" and j["error_code"] == "ocr_error" and j["attempts"] == 3
    assert ledger_count(owner, account) == 0
    assert owner.post(f"/api/v1/processing-jobs/{j['id']}/confirm", json=confirm_body(account)).status_code == 422  # failed jobs cannot be posted
    assert any(n["kind"] == "job_failed" for n in owner.get("/api/v1/notifications").json())

    monkeypatch.setattr(pipeline, "get_ocr_provider", real)
    assert owner.post(f"/api/v1/processing-jobs/{j['id']}/retry").json()["status"] == "QUEUED"
    run_worker()
    assert job(owner, j["id"])["status"] in ("READY_FOR_REVIEW", "NEEDS_REVIEW")
    assert ledger_count(owner, account) == 0
    assert owner.post(f"/api/v1/processing-jobs/{j['id']}/retry").status_code == 422  # only failed jobs


def test_multi_page_pdf_creates_independent_review_jobs(owner, account):
    pdf = factories.text_pdf([
        ["Paid to Bisleri", "Rs 460", "Payment successful", "2 Nov 2026, 2:30 pm", "UPI transaction ID 412345678901"],
        ["Received from Ravi", "Rs 2,000", "Payment successful", "3 Nov 2026, 5:10 pm", "UPI transaction ID 555566667777"],
    ])
    item = upload(owner, account, ("two.pdf", pdf, "application/pdf"))[0]
    assert item["evidence"]["page_count"] == 2
    run_worker()
    jobs = owner.get("/api/v1/processing-jobs", params={"active": "true"}).json()["items"]
    assert sorted(j["page_number"] for j in jobs) == [1, 2]
    amounts = sorted(j["candidate"]["amount"] for j in jobs)
    assert amounts == ["2000.00", "460.00"]
    run_worker()  # re-running must not create more jobs
    assert owner.get("/api/v1/processing-jobs").json()["total"] == 2
    link = owner.get(f"/api/v1/evidence/{item['evidence']['id']}/access-link").json()
    prev = owner.client.get(link["preview_url"] + "&page=2")
    assert prev.status_code == 200 and prev.headers["content-type"] == "image/png"


def test_scanned_pdf_uses_ocr(owner, account):
    pdf = factories.image_pdf([factories.payment_screenshot()])
    item = upload(owner, account, ("scan.pdf", pdf, "application/pdf"))[0]
    run_worker()
    assert job(owner, item["job"]["id"])["candidate"]["amount"] == "460.00"


def test_signed_evidence_links(owner, account, client):
    item = upload(owner, account, png())[0]
    link = owner.get(f"/api/v1/evidence/{item['evidence']['id']}/access-link").json()
    r = client.get(link["url"])  # no bearer header needed
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and "no-store" in r.headers["cache-control"]
    assert client.get(link["url"][:-3] + "abc").status_code == 401  # tampered signature
    other = client.get(f"/api/v1/evidence/00000000-0000-0000-0000-000000000000/file?token={link['url'].split('token=')[1]}")
    assert other.status_code == 401  # token bound to its evidence id
    assert client.get(f"/api/v1/evidence/{item['evidence']['id']}/file").status_code == 422  # no token
    assert any(e["action"] == "evidence.access" for e in owner.get("/api/v1/audit-events").json()["items"])


def test_upload_requires_editor_and_workspace_scope(owner, account, client):
    viewer = add_member(owner, "viewer")
    r = viewer.post("/api/v1/evidence/upload", data={"account_id": account["id"]}, files=[("files", png())])
    assert r.status_code == 403
    from tests.conftest import new_owner

    stranger = new_owner(client, "stranger")
    item = upload(owner, account, png())[0]
    assert stranger.get(f"/api/v1/evidence/{item['evidence']['id']}/access-link").status_code == 404
    assert stranger.get(f"/api/v1/processing-jobs/{item['job']['id']}").status_code == 404


def test_idempotent_upload_creates_one_evidence(owner, account):
    f = png()
    a = upload(owner, account, f, headers={"Idempotency-Key": "up-1"})
    b = upload(owner, account, f, headers={"Idempotency-Key": "up-1"})
    assert a[0]["evidence"]["id"] == b[0]["evidence"]["id"]
    assert owner.get("/api/v1/processing-jobs").json()["total"] == 1


def test_inline_worker_thread_processes_jobs(owner, account):
    """The in-process worker used for local development drains the queue on its own."""
    import threading
    import time

    stop = threading.Event()
    t = threading.Thread(target=worker.run_loop, args=(stop,), daemon=True)
    t.start()
    try:
        item = upload(owner, account, png())[0]
        for _ in range(60):
            if job(owner, item["job"]["id"])["status"] not in ("QUEUED", "PROCESSING"):
                break
            time.sleep(0.5)
        assert job(owner, item["job"]["id"])["status"] in ("READY_FOR_REVIEW", "NEEDS_REVIEW")
    finally:
        stop.set()
        t.join(timeout=5)
