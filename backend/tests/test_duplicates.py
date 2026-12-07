from tests.conftest import txn


def body(acc, **kw):
    return {"account_id": acc["id"], "transaction_date": "2026-11-02", "amount": "460.00", "direction": "DEBIT", **kw}


def test_composite_duplicate_warns_and_requires_ack(owner, account):
    assert owner.post("/api/v1/transactions", json=body(account, counterparty="Bisleri")).status_code == 201
    r = owner.post("/api/v1/transactions", json=body(account, counterparty="Bisleri"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "possible_duplicate"
    d = r.json()["error"]["details"]["duplicates"][0]
    assert d["level"] == "possible" and d["transaction"]["amount"] == "460.00" and d["reasons"]
    assert owner.post("/api/v1/transactions", json=body(account, duplicate_acknowledged=True)).status_code == 201


def test_reference_id_exact_match_and_db_constraint(owner, account):
    assert owner.post("/api/v1/transactions", json=body(account, reference_id="UTR-123 456")).status_code == 201
    r = owner.post("/api/v1/transactions", json=body(account, amount="99.00", transaction_date="2026-11-05", reference_id="utr123456"))
    assert r.status_code == 409
    assert r.json()["error"]["details"]["duplicates"][0]["level"] == "exact"
    # explicit "continue as distinct" is allowed (and must not trip the partial unique index)
    assert owner.post("/api/v1/transactions", json=body(account, amount="99.00", transaction_date="2026-11-05", reference_id="utr123456", duplicate_acknowledged=True)).status_code == 201


def test_reference_on_other_account_is_flagged_not_blocked(owner, account):
    other = owner.post("/api/v1/accounts", json={"name": "Second", "opening_balance": "0", "opening_balance_date": "2026-11-01"}).json()
    assert owner.post("/api/v1/transactions", json=body(account, reference_id="REF999888")).status_code == 201
    r = owner.post("/api/v1/transactions", json={**body(other), "amount": "5.00", "reference_id": "REF999888"})
    assert r.status_code == 409 and r.json()["error"]["details"]["duplicates"][0]["level"] == "possible"
    assert owner.post("/api/v1/transactions", json={**body(other), "amount": "5.00", "reference_id": "REF999888", "duplicate_acknowledged": True}).status_code == 201


def test_reversed_transaction_can_be_reentered(owner, account):
    t = owner.post("/api/v1/transactions", json=body(account, reference_id="REFAAA111")).json()
    owner.post(f"/api/v1/transactions/{t['id']}/reverse", json={"reason": "entered wrongly"})
    assert owner.post("/api/v1/transactions", json=body(account, reference_id="REFAAA111")).status_code == 201


def test_different_amount_or_direction_is_not_duplicate(owner, account):
    owner.post("/api/v1/transactions", json=body(account))
    assert owner.post("/api/v1/transactions", json=body(account, amount="461.00")).status_code == 201
    assert owner.post("/api/v1/transactions", json=body(account, direction="CREDIT")).status_code == 201


def test_different_utr_same_amount_date_and_counterparty_is_distinct(owner, account):
    a = body(account, reference_id="681584173766", counterparty="Naveen Beta")
    b = body(account, reference_id="781584173766", counterparty="Naveen Beta")
    assert owner.post("/api/v1/transactions", json=a).status_code == 201
    r = owner.post("/api/v1/transactions", json=b)
    assert r.status_code == 201, r.text


def test_different_utr_same_amount_different_recipient_is_distinct(owner, account):
    assert owner.post("/api/v1/transactions", json=body(account, reference_id="681584173766", counterparty="Naveen Beta")).status_code == 201
    r = owner.post("/api/v1/transactions", json=body(account, reference_id="781584173766", counterparty="Other Recipient"))
    assert r.status_code == 201, r.text


def test_missing_utr_similar_details_require_manual_review(owner, account):
    assert owner.post("/api/v1/transactions", json=body(account, counterparty="Naveen Beta")).status_code == 201
    r = owner.post("/api/v1/transactions", json=body(account, counterparty="Naveen Beta"))
    assert r.status_code == 409
    assert r.json()["error"]["details"]["duplicates"][0]["level"] == "possible"


def test_provider_transaction_id_is_stored_separately(owner, account):
    r = owner.post("/api/v1/transactions", json=body(account, reference_id="681584173766", provider_transaction_id="T261206151159745780075"))
    assert r.status_code == 201, r.text
    txn = r.json()["transaction"] if "transaction" in r.json() else r.json()
    assert txn["reference_id"] == "681584173766"
    assert txn["provider_transaction_id"] == "T261206151159745780075"
