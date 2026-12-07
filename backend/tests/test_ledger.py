"""Ledger accuracy: PRD 6.2/6.3 and acceptance criteria AC-04, AC-05, AC-07, AC-08."""
from decimal import Decimal

from tests.conftest import txn


def ledger(o, acc, **params):
    r = o.get(f"/api/v1/accounts/{acc['id']}/ledger", params={"page_size": 200, **params})
    assert r.status_code == 200, r.text
    return r.json()


def test_appendix_a_example_ledger(owner, account):
    assert txn(owner, account["id"], "2026-11-02", "460.00", "CREDIT", description="Payment received").status_code == 201
    assert txn(owner, account["id"], "2026-11-03", "120.00", "DEBIT", description="Drinking water purchase").status_code == 201
    assert txn(owner, account["id"], "2026-11-04", "2000.00", "CREDIT", description="Cash deposit").status_code == 201
    led = ledger(owner, account)
    assert [t["running_balance"] for t in led["items"]] == ["1460.00", "1340.00", "3340.00"]
    assert led["opening_balance"] == "1000.00" and led["closing_balance"] == "3340.00"
    assert led["total_credits"] == "2460.00" and led["total_debits"] == "120.00"
    assert owner.get(f"/api/v1/accounts/{account['id']}").json()["current_balance"] == "3340.00"


def test_running_balance_invariant_with_backdating(owner, account):
    """AC-05/AC-07: every row's balance == opening + credits - debits up to that row, even when entered out of order."""
    for d, amt, dirn in [("2026-11-10", "300.50", "CREDIT"), ("2026-11-05", "99.99", "DEBIT"), ("2026-11-20", "0.01", "DEBIT"), ("2026-11-07", "1234.56", "CREDIT"), ("2026-11-05", "10.00", "CREDIT")]:
        assert txn(owner, account["id"], d, amt, dirn).status_code == 201
    items = ledger(owner, account)["items"]
    assert [t["transaction_date_local"] for t in items] == sorted(t["transaction_date_local"] for t in items)
    run = Decimal("1000.00")
    for t in items:
        run += Decimal(t["amount"]) * (1 if t["direction"] == "CREDIT" else -1)
        assert Decimal(t["running_balance"]) == run


def test_filters_never_change_balances(owner, account):
    txn(owner, account["id"], "2026-11-02", "100.00", "CREDIT", counterparty="Alpha")
    txn(owner, account["id"], "2026-11-03", "40.00", "DEBIT", counterparty="Beta")
    full = ledger(owner, account)
    only_debit = ledger(owner, account, direction="DEBIT")
    assert len(only_debit["items"]) == 1 and only_debit["items"][0]["running_balance"] == full["items"][1]["running_balance"] == "1060.00"
    ranged = ledger(owner, account, date_from="2026-11-03", date_to="2026-11-30")
    assert ranged["opening_balance"] == "1100.00" and ranged["closing_balance"] == "1060.00"


def test_decimal_precision_never_floats(owner, account):
    for _ in range(10):
        assert txn(owner, account["id"], "2026-11-02", "0.10", "CREDIT", duplicate_acknowledged=True).status_code == 201
    assert owner.get(f"/api/v1/accounts/{account['id']}").json()["current_balance"] == "1001.00"  # float math would give 1000.9999999999999


def test_validation_rules(owner, account):
    assert txn(owner, account["id"], "2026-11-02", "0", "CREDIT").status_code == 422
    assert txn(owner, account["id"], "2026-11-02", "-5", "CREDIT").status_code == 422
    assert txn(owner, account["id"], "2026-11-02", "1.234", "CREDIT").status_code == 422
    assert txn(owner, account["id"], "2026-11-02", "abc", "CREDIT").status_code == 422
    assert txn(owner, account["id"], "2026-11-02", "5.00", "SIDEWAYS").status_code == 422
    assert txn(owner, account["id"], "not-a-date", "5.00", "CREDIT").status_code == 422
    assert txn(owner, account["id"], "2099-01-01", "5.00", "CREDIT").status_code == 422  # future
    assert txn(owner, account["id"], "2026-10-15", "5.00", "CREDIT").status_code == 422  # before opening balance date
    assert txn(owner, "00000000-0000-0000-0000-000000000000", "2026-11-02", "5.00", "CREDIT").status_code == 404


def test_edit_updates_balances_and_audits(owner, account):
    t = txn(owner, account["id"], "2026-11-02", "100.00", "CREDIT").json()
    r = owner.patch(f"/api/v1/transactions/{t['id']}", json={"version": t["version"], "reason": "typo in amount", "amount": "150.00"})
    assert r.status_code == 200 and r.json()["version"] == t["version"] + 1
    assert owner.get(f"/api/v1/accounts/{account['id']}").json()["current_balance"] == "1150.00"
    events = owner.get(f"/api/v1/transactions/{t['id']}/audit").json()
    upd = [e for e in events if e["action"] == "transaction.update"][0]
    assert upd["before"]["amount"] == "100.00" and upd["after"]["amount"] == "150.00" and upd["reason"] == "typo in amount"
    assert upd["actor_name"]


def test_edit_requires_reason_and_current_version(owner, account):
    t = txn(owner, account["id"], "2026-11-02", "100.00", "CREDIT").json()
    assert owner.patch(f"/api/v1/transactions/{t['id']}", json={"version": 1, "amount": "1.00"}).status_code == 422
    assert owner.patch(f"/api/v1/transactions/{t['id']}", json={"version": 1, "reason": "first edit", "amount": "101.00"}).status_code == 200
    stale = owner.patch(f"/api/v1/transactions/{t['id']}", json={"version": 1, "reason": "stale edit", "amount": "102.00"})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "version_conflict"


def test_reversal_neutralises_and_preserves_history(owner, account):
    t = txn(owner, account["id"], "2026-11-02", "100.00", "DEBIT").json()
    r = owner.post(f"/api/v1/transactions/{t['id']}/reverse", json={"reason": "paid twice"})
    assert r.status_code == 200
    orig, rev = r.json()["original"], r.json()["reversal"]
    assert orig["status"] == "REVERSED" and rev["reversal_of_id"] == t["id"] and rev["direction"] == "CREDIT"
    assert owner.get(f"/api/v1/accounts/{account['id']}").json()["current_balance"] == "1000.00"
    assert len(ledger(owner, account)["items"]) == 2  # nothing is deleted
    assert owner.post(f"/api/v1/transactions/{t['id']}/reverse", json={"reason": "again"}).status_code == 422
    assert owner.post(f"/api/v1/transactions/{rev['id']}/reverse", json={"reason": "reverse the reversal"}).status_code == 422
    assert owner.patch(f"/api/v1/transactions/{t['id']}", json={"version": orig["version"], "reason": "edit reversed", "amount": "1.00"}).status_code == 422
    assert any(e["action"] == "transaction.reverse" for e in owner.get(f"/api/v1/transactions/{t['id']}/audit").json())


def test_no_hard_delete_endpoint(owner, account):
    t = txn(owner, account["id"], "2026-11-02", "100.00", "DEBIT").json()
    assert owner.client.delete(f"/api/v1/transactions/{t['id']}", headers=owner.h).status_code in (404, 405)


def test_opening_balance_change_needs_reason_and_is_audited(owner, account):
    txn(owner, account["id"], "2026-11-05", "100.00", "CREDIT")
    assert owner.patch(f"/api/v1/accounts/{account['id']}", json={"opening_balance": "2000.00"}).status_code == 422  # reason required
    r = owner.patch(f"/api/v1/accounts/{account['id']}", json={"opening_balance": "2000.00", "reason": "bank statement correction"})
    assert r.status_code == 200 and r.json()["current_balance"] == "2100.00"
    # opening date cannot jump past existing transactions
    assert owner.patch(f"/api/v1/accounts/{account['id']}", json={"opening_balance_date": "2026-11-20", "reason": "oops wrong"}).status_code == 422
    ev = owner.get("/api/v1/audit-events", params={"entity_type": "account", "entity_id": account["id"]}).json()["items"]
    assert any("opening" in e["action"] for e in ev)


def test_archived_account_rejects_postings(owner, account):
    assert owner.patch(f"/api/v1/accounts/{account['id']}", json={"status": "archived"}).status_code == 200
    assert txn(owner, account["id"], "2026-11-02", "1.00", "CREDIT").status_code in (409, 422)


def test_monthly_report_reconciles_with_ledger(owner, account):
    """AC-08 + carry-forward: month N opening == month N-1 closing; totals equal the ledger."""
    txn(owner, account["id"], "2026-11-10", "500.00", "CREDIT", category_id=None)
    txn(owner, account["id"], "2026-11-28", "200.00", "DEBIT")
    txn(owner, account["id"], "2026-12-01", "50.00", "DEBIT")
    rep = owner.get("/api/v1/reports/monthly", params={"date_from": "2026-11-01", "date_to": "2026-12-31", "account_id": account["id"]}).json()
    a = rep["accounts"][0]
    nov, dec = a["months"]
    assert nov["opening_balance"] == "1000.00" and nov["closing_balance"] == "1300.00" == dec["opening_balance"]
    assert dec["closing_balance"] == "1250.00" == a["closing_balance"]
    led = ledger(owner, account, date_from="2026-11-01", date_to="2026-12-31")
    assert (a["total_credits"], a["total_debits"]) == (led["total_credits"], led["total_debits"])
    assert a["closing_balance"] == led["closing_balance"]
    cats = rep["categories"]
    assert sum(Decimal(c["credits"]) for c in cats) == Decimal(a["total_credits"])


def test_dashboard(owner, account):
    txn(owner, account["id"], "2026-11-10", "500.00", "CREDIT")
    d = owner.get("/api/v1/dashboard", params={"month": "2026-11"}).json()
    assert d["accounts"][0]["closing_balance"] == "1500.00"
    assert d["totals_by_currency"][0]["credits"] == "500.00" and len(d["trend"]) == 6 and d["recent_transactions"]
    assert owner.get("/api/v1/dashboard", params={"month": "bad"}).status_code == 422


def test_search_and_filters(owner, account):
    txn(owner, account["id"], "2026-11-02", "460.00", "DEBIT", counterparty="Bisleri", reference_id="UPI412345678901", payment_mode="Google Pay")
    txn(owner, account["id"], "2026-11-03", "75.00", "CREDIT", counterparty="Ravi", description="refund")
    g = lambda **p: owner.get("/api/v1/transactions", params={"account_id": account["id"], **p}).json()  # noqa: E731
    assert g(q="bisleri")["total"] == 1
    assert g(reference_id="412345")["total"] == 1
    assert g(direction="CREDIT")["total"] == 1
    assert g(amount_min="100")["total"] == 1
    assert g(date_from="2026-11-03", date_to="2026-11-03")["total"] == 1
    assert g(payment_mode="google")["total"] == 1
    assert g(q="%")["total"] == 0  # LIKE wildcards are escaped, not interpreted
    assert g()["totals"] == {"credits": "75.00", "debits": "460.00", "net": "-385.00"}


def test_idempotency_key(owner, account):
    body = {"account_id": account["id"], "transaction_date": "2026-11-02", "amount": "25.00", "direction": "DEBIT"}
    r1 = owner.post("/api/v1/transactions", json=body, headers={"Idempotency-Key": "k-1"})
    r2 = owner.post("/api/v1/transactions", json=body, headers={"Idempotency-Key": "k-1"})
    assert r1.status_code == r2.status_code == 201 and r1.json()["id"] == r2.json()["id"] and r2.headers.get("idempotent-replay") == "true"
    assert len(ledger(owner, account)["items"]) == 1
    assert r1.json()["amount"] == r2.json()["amount"] == "25.00"  # money is always a string, also on the create/replay path
    r3 = owner.post("/api/v1/transactions", json={**body, "amount": "26.00"}, headers={"Idempotency-Key": "k-1"})
    assert r3.status_code == 409 and r3.json()["error"]["code"] == "idempotency_conflict"
