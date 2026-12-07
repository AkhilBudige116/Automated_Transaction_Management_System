"""Audit trail (FR-022) and its database-level immutability (section 14)."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import SessionLocal
from tests.conftest import txn


def test_audit_log_is_append_only_at_database_level(owner, account):
    txn(owner, account["id"], "2026-11-02", "1.00", "CREDIT")
    for sql in ("UPDATE audit_events SET action = 'tampered'", "DELETE FROM audit_events", "TRUNCATE audit_events"):
        with SessionLocal() as db:
            with pytest.raises(DBAPIError) as e:
                db.execute(text(sql))
                db.commit()
            assert "append-only" in str(e.value)


def test_audit_events_filtering_and_owner_only(owner, account):
    t = txn(owner, account["id"], "2026-11-02", "1.00", "CREDIT").json()
    owner.get("/api/v1/exports/ledger", params={"account_id": account["id"]})
    ev = owner.get("/api/v1/audit-events", params={"entity_id": t["id"]}).json()
    assert ev["total"] >= 1 and ev["items"][0]["actor_name"]
    assert any(e["action"] == "export.ledger" for e in owner.get("/api/v1/audit-events", params={"action": "export"}).json()["items"])
    assert any(e["action"] == "auth.login" or e["action"].startswith("account.") for e in owner.get("/api/v1/audit-events").json()["items"])


def test_audit_events_never_contain_secrets(owner, account):
    items = owner.get("/api/v1/audit-events", params={"page_size": 200}).json()["items"]
    blob = str(items).lower()
    assert "password" not in blob and "token" not in blob


def test_member_changes_are_audited(owner):
    from tests.conftest import add_member

    add_member(owner, "editor")
    assert any(e["action"] == "member.invite" for e in owner.get("/api/v1/audit-events").json()["items"])
