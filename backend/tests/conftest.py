"""Test fixtures. Tests run against a REAL PostgreSQL database (set TEST_DATABASE_URL), migrated with Alembic,
so constraints, partial unique indexes, window functions and the audit trigger are exercised for real."""
from __future__ import annotations

import os
import tempfile
import uuid

import pytest

TEST_DB = os.environ.get("TEST_DATABASE_URL", "postgresql+psycopg://atms:atms_dev_password@localhost:5432/atms_test")
os.environ.update(
    APP_ENV="test", SECRET_KEY="test-secret-key-test-secret-key-0123456789", DATABASE_URL=TEST_DB, WORKER_INLINE="false",
    RATE_LIMIT_ENABLED="false", ALLOW_OPEN_REGISTRATION="true", AI_PROVIDER="rules", STORAGE_LOCAL_DIR=tempfile.mkdtemp(prefix="atms-test-evidence-"),
    EMAIL_BACKEND="console", MAX_UPLOAD_MB="2", MAX_PDF_PAGES="5",
)

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _migrated_db():
    eng = create_engine(TEST_DB, isolation_level="AUTOCOMMIT")
    with eng.connect() as c:
        c.execute(text("DROP SCHEMA public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
    eng.dispose()
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
    command.upgrade(cfg, "head")  # also proves the migration is repeatable on an empty database
    yield


@pytest.fixture(scope="session")
def client(_migrated_db):
    from app.main import app

    with TestClient(app) as c:
        yield c


class Actor:
    def __init__(self, client: TestClient, email: str, token: str, refresh: str, ws_id: str, user_id: str):
        self.client, self.email, self.token, self.refresh, self.ws_id, self.user_id = client, email, token, refresh, ws_id, user_id

    @property
    def h(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", "X-Workspace-Id": self.ws_id}

    def get(self, url, **kw):
        return self.client.get(url, headers={**self.h, **kw.pop("headers", {})}, **kw)

    def post(self, url, **kw):
        return self.client.post(url, headers={**self.h, **kw.pop("headers", {})}, **kw)

    def patch(self, url, **kw):
        return self.client.patch(url, headers={**self.h, **kw.pop("headers", {})}, **kw)


PASSWORD = "Str0ng-Passw0rd!"


def new_owner(client: TestClient, name: str = "ws") -> Actor:
    email = f"{name}-{uuid.uuid4().hex[:8]}@example.com"
    r = client.post("/api/v1/auth/register", json={"email": email, "password": PASSWORD, "full_name": "Test Owner", "workspace_name": f"{name} {uuid.uuid4().hex[:6]}"})
    assert r.status_code in (200, 201), r.text
    d = r.json()
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {d['access_token']}"}).json()
    return Actor(client, email, d["access_token"], d["refresh_token"], me["memberships"][0]["workspace_id"], d["user"]["id"])


def add_member(owner: Actor, role: str, can_export: bool | None = None) -> Actor:
    email = f"{role}-{uuid.uuid4().hex[:8]}@example.com"
    body = {"email": email, "full_name": f"Test {role}", "role": role}
    if can_export is not None:
        body["can_export"] = can_export
    r = owner.post("/api/v1/workspaces/current/members", json=body)
    assert r.status_code in (200, 201), r.text
    inv = owner.client.post("/api/v1/auth/accept-invite", json={"token": r.json()["invite_token"], "password": PASSWORD})
    assert inv.status_code in (200, 201), inv.text
    d = inv.json()
    return Actor(owner.client, email, d["access_token"], d["refresh_token"], owner.ws_id, d["user"]["id"])


@pytest.fixture
def owner(client) -> Actor:
    return new_owner(client)


@pytest.fixture
def account(owner) -> dict:
    r = owner.post("/api/v1/accounts", json={"name": "Main", "account_type": "bank", "currency": "INR", "opening_balance": "1000.00", "opening_balance_date": "2026-11-01"})
    assert r.status_code == 201, r.text
    return r.json()


def txn(actor: Actor, account_id: str, date: str, amount: str, direction: str, **extra):
    return actor.post("/api/v1/transactions", json={"account_id": account_id, "transaction_date": date, "amount": amount, "direction": direction, **extra})
