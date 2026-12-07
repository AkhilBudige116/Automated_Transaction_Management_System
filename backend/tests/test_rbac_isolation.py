import pytest
from tests.conftest import add_member, new_owner, txn


def test_viewer_is_read_only(client, owner, account):
    viewer = add_member(owner, "viewer")
    assert viewer.get("/api/v1/accounts").status_code == 200
    assert txn(viewer, account["id"], "2026-11-02", "10.00", "DEBIT").status_code == 403
    assert viewer.post("/api/v1/accounts", json={"name": "X", "opening_balance_date": "2026-11-01"}).status_code == 403
    assert viewer.get("/api/v1/audit-events").status_code == 403


def test_viewer_export_requires_flag(client, owner, account):
    v_no = add_member(owner, "viewer")
    v_yes = add_member(owner, "viewer", can_export=True)
    assert v_no.get(f"/api/v1/exports/ledger?account_id={account['id']}").status_code == 403
    assert v_yes.get(f"/api/v1/exports/ledger?account_id={account['id']}").status_code == 200


def test_editor_limits(client, owner, account):
    editor = add_member(owner, "editor")
    assert txn(editor, account["id"], "2026-11-02", "10.00", "DEBIT").status_code == 201
    assert editor.patch(f"/api/v1/accounts/{account['id']}", json={"status": "archived"}).status_code == 403
    assert editor.patch(f"/api/v1/accounts/{account['id']}", json={"opening_balance": "5.00", "reason": "x y z"}).status_code == 403
    assert editor.get("/api/v1/workspaces/current/members").status_code == 403
    assert editor.patch("/api/v1/workspaces/current", json={"name": "hijack"}).status_code == 403


def test_cross_workspace_isolation(client):
    a, b = new_owner(client, "a"), new_owner(client, "b")
    acc = a.post("/api/v1/accounts", json={"name": "A-acct", "opening_balance": "5.00", "opening_balance_date": "2026-11-01"}).json()
    t = txn(a, acc["id"], "2026-11-02", "1.00", "CREDIT").json()
    # b cannot touch a's data with its own workspace header ...
    for url in (f"/api/v1/accounts/{acc['id']}", f"/api/v1/transactions/{t['id']}", f"/api/v1/accounts/{acc['id']}/ledger", f"/api/v1/transactions/{t['id']}/audit"):
        assert b.get(url).status_code == 404, url
    assert b.post("/api/v1/transactions", json={"account_id": acc["id"], "transaction_date": "2026-11-02", "amount": "1.00", "direction": "CREDIT"}).status_code == 404
    assert b.patch(f"/api/v1/transactions/{t['id']}", json={"version": 1, "reason": "attack", "amount": "9.00"}).status_code == 404
    assert b.post(f"/api/v1/transactions/{t['id']}/reverse", json={"reason": "attack"}).status_code == 404
    assert b.get("/api/v1/accounts").json() == []
    # ... nor by claiming membership of a's workspace
    r = client.get("/api/v1/accounts", headers={"Authorization": f"Bearer {b.token}", "X-Workspace-Id": a.ws_id})
    assert r.status_code == 403


def test_cannot_use_foreign_category_or_account(client):
    a, b = new_owner(client, "a"), new_owner(client, "b")
    acc_b = b.post("/api/v1/accounts", json={"name": "B", "opening_balance": "0", "opening_balance_date": "2026-11-01"}).json()
    cat_a = a.get("/api/v1/categories").json()[0]
    r = txn(b, acc_b["id"], "2026-11-02", "1.00", "CREDIT", category_id=cat_a["id"])
    assert r.status_code == 422


def test_last_owner_cannot_be_removed(client, owner):
    r = owner.patch(f"/api/v1/workspaces/current/members/{owner.user_id}", json={"role": "viewer"})
    assert r.status_code in (409, 422)
    r = owner.patch(f"/api/v1/workspaces/current/members/{owner.user_id}", json={"status": "inactive"})
    assert r.status_code in (409, 422)


def test_deactivated_member_loses_access(client, owner, account):
    editor = add_member(owner, "editor")
    assert owner.patch(f"/api/v1/workspaces/current/members/{editor.user_id}", json={"status": "inactive"}).status_code == 200
    assert editor.get("/api/v1/accounts").status_code in (401, 403)
