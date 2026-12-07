"""SQLAlchemy models. PostgreSQL is the system of record (PRD §11).

Kept in lock-step with alembic/versions/0001_initial_schema.py (`alembic check` must report no drift).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy import CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

Money = sa.Numeric(18, 2)
TZ = sa.DateTime(timezone=True)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(sa.Uuid, primary_key=True, default=uuid.uuid4)


def _created() -> Mapped[datetime]:
    return mapped_column(TZ, default=utcnow, server_default=sa.text("now()"))


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _id()
    email: Mapped[str] = mapped_column(sa.String(320), unique=True)  # stored lower-case
    full_name: Mapped[str] = mapped_column(sa.String(200))
    password_hash: Mapped[str | None] = mapped_column(sa.String(255))
    status: Mapped[str] = mapped_column(sa.String(20), default="active")
    failed_login_count: Mapped[int] = mapped_column(sa.Integer, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(TZ)
    last_login_at: Mapped[datetime | None] = mapped_column(TZ)
    created_at: Mapped[datetime] = _created()
    __table_args__ = (
        CheckConstraint("status in ('active','inactive','invited')", name="ck_users_status"),
        CheckConstraint("email = lower(email)", name="ck_users_email_lower"),
    )


class Workspace(Base):
    __tablename__ = "workspaces"
    id: Mapped[uuid.UUID] = _id()
    name: Mapped[str] = mapped_column(sa.String(200))
    base_currency: Mapped[str] = mapped_column(sa.String(3), default="INR")
    timezone: Mapped[str] = mapped_column(sa.String(64), default="Asia/Kolkata")
    retention_days: Mapped[int | None] = mapped_column(sa.Integer)
    evidence_retention_days: Mapped[int | None] = mapped_column(sa.Integer)
    deletion_requested_at: Mapped[datetime | None] = mapped_column(TZ)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    role: Mapped[str] = mapped_column(sa.String(20))
    status: Mapped[str] = mapped_column(sa.String(20), default="active")
    can_export: Mapped[bool] = mapped_column(sa.Boolean, default=True)
    created_at: Mapped[datetime] = _created()
    __table_args__ = (
        CheckConstraint("role in ('owner','editor','viewer')", name="ck_member_role"),
        CheckConstraint("status in ('active','inactive','invited')", name="ck_member_status"),
    )


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(sa.String(120))
    account_type: Mapped[str] = mapped_column(sa.String(20), default="bank")
    currency: Mapped[str] = mapped_column(sa.String(3), default="INR")
    opening_balance: Mapped[Decimal] = mapped_column(Money, default=Decimal("0.00"))
    opening_balance_date: Mapped[date] = mapped_column(sa.Date)
    status: Mapped[str] = mapped_column(sa.String(20), default="active")
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(TZ, default=utcnow, onupdate=utcnow, server_default=sa.text("now()"))
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_accounts_ws_id"),
        UniqueConstraint("workspace_id", "name", name="uq_accounts_ws_name"),
        CheckConstraint("account_type in ('bank','cash','wallet','upi','card','other')", name="ck_accounts_type"),
        CheckConstraint("status in ('active','archived')", name="ck_accounts_status"),
    )


class Category(Base):
    __tablename__ = "categories"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(sa.String(120))
    type: Mapped[str] = mapped_column(sa.String(20))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    status: Mapped[str] = mapped_column(sa.String(20), default="active")
    created_at: Mapped[datetime] = _created()
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_categories_ws_id"),
        UniqueConstraint("workspace_id", "name", name="uq_categories_ws_name"),
        ForeignKeyConstraint(["workspace_id", "parent_id"], ["categories.workspace_id", "categories.id"], name="fk_categories_parent_ws"),
        CheckConstraint("type in ('income','expense','transfer','other')", name="ck_categories_type"),
        CheckConstraint("status in ('active','archived')", name="ck_categories_status"),
    )


class EvidenceFile(Base):
    __tablename__ = "evidence_files"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    uploaded_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    storage_key: Mapped[str] = mapped_column(sa.String(500))
    original_name: Mapped[str] = mapped_column(sa.String(255))
    mime_type: Mapped[str] = mapped_column(sa.String(100))
    size_bytes: Mapped[int] = mapped_column(sa.BigInteger)
    sha256: Mapped[str] = mapped_column(sa.String(64))
    perceptual_hash: Mapped[str | None] = mapped_column(sa.String(16))
    page_count: Mapped[int] = mapped_column(sa.Integer, default=1)
    created_at: Mapped[datetime] = _created()
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_evidence_ws_id"),
        Index("ix_evidence_ws_sha", "workspace_id", "sha256"),
    )


class ProcessingJob(Base):
    __tablename__ = "processing_jobs"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    evidence_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    account_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    parent_job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("processing_jobs.id"))
    page_number: Mapped[int | None] = mapped_column(sa.Integer)
    status: Mapped[str] = mapped_column(sa.String(24), default="QUEUED", index=True)
    review_level: Mapped[str | None] = mapped_column(sa.String(24))
    provider: Mapped[str | None] = mapped_column(sa.String(64))
    model_version: Mapped[str | None] = mapped_column(sa.String(128))
    schema_version: Mapped[str | None] = mapped_column(sa.String(16))
    attempts: Mapped[int] = mapped_column(sa.Integer, default=0)
    ocr_text: Mapped[str | None] = mapped_column(sa.Text)
    extracted_json: Mapped[dict | None] = mapped_column(JSONB)
    flagged_fields: Mapped[list | None] = mapped_column(JSONB)
    validation_warnings: Mapped[list | None] = mapped_column(JSONB)
    suggested_category_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    error_code: Mapped[str | None] = mapped_column(sa.String(64))
    error_message: Mapped[str | None] = mapped_column(sa.String(500))
    next_attempt_at: Mapped[datetime | None] = mapped_column(TZ)
    locked_at: Mapped[datetime | None] = mapped_column(TZ)
    transaction_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()
    completed_at: Mapped[datetime | None] = mapped_column(TZ)
    __table_args__ = (
        ForeignKeyConstraint(["workspace_id", "account_id"], ["accounts.workspace_id", "accounts.id"], name="fk_jobs_account_ws"),
        ForeignKeyConstraint(["workspace_id", "evidence_id"], ["evidence_files.workspace_id", "evidence_files.id"], name="fk_jobs_evidence_ws"),
        CheckConstraint(
            "status in ('QUEUED','PROCESSING','READY_FOR_REVIEW','NEEDS_REVIEW','FAILED','CONFIRMED','REJECTED')", name="ck_jobs_status"
        ),
        # one job per evidence page: re-processing a PDF can never create duplicate page jobs
        Index("uq_jobs_evidence_page", "evidence_id", "page_number", unique=True, postgresql_where=sa.text("page_number IS NOT NULL")),
    )


class Transaction(Base):
    __tablename__ = "transactions"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    account_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    transaction_date: Mapped[datetime] = mapped_column(TZ)
    time_known: Mapped[bool] = mapped_column(sa.Boolean, default=False)
    amount: Mapped[Decimal] = mapped_column(Money)
    currency: Mapped[str] = mapped_column(sa.String(3))
    direction: Mapped[str] = mapped_column(sa.String(6))
    counterparty: Mapped[str | None] = mapped_column(sa.String(200))
    payment_mode: Mapped[str | None] = mapped_column(sa.String(60))
    reference_id: Mapped[str | None] = mapped_column(sa.String(64))
    reference_norm: Mapped[str | None] = mapped_column(sa.String(64))
    provider_transaction_id: Mapped[str | None] = mapped_column(sa.String(64))
    provider_transaction_id_norm: Mapped[str | None] = mapped_column(sa.String(64))
    category_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    description: Mapped[str | None] = mapped_column(sa.String(1000))
    status: Mapped[str] = mapped_column(sa.String(12), default="POSTED")
    reversal_of_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("transactions.id"))
    source: Mapped[str] = mapped_column(sa.String(12), default="MANUAL")
    import_batch_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    duplicate_override: Mapped[bool] = mapped_column(sa.Boolean, default=False, server_default=sa.text("false"))
    version: Mapped[int] = mapped_column(sa.Integer)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(TZ, default=utcnow, onupdate=utcnow, server_default=sa.text("now()"))

    # Optimistic locking: a concurrent writer that loses the race gets StaleDataError -> 409 version_conflict.
    __mapper_args__ = {"version_id_col": version}
    __table_args__ = (
        ForeignKeyConstraint(["workspace_id", "account_id"], ["accounts.workspace_id", "accounts.id"], name="fk_txn_account_ws"),
        ForeignKeyConstraint(["workspace_id", "category_id"], ["categories.workspace_id", "categories.id"], name="fk_txn_category_ws"),
        CheckConstraint("amount > 0", name="ck_txn_amount_positive"),
        CheckConstraint("direction in ('CREDIT','DEBIT')", name="ck_txn_direction"),
        CheckConstraint("status in ('POSTED','REVERSED')", name="ck_txn_status"),
        CheckConstraint("source in ('MANUAL','EVIDENCE','IMPORT')", name="ck_txn_source"),
        Index("ix_txn_account_order", "account_id", "transaction_date", "created_at", "id"),
        Index("ix_txn_ws_ref", "workspace_id", "reference_norm"),
        Index("ix_txn_ws_provider_id", "workspace_id", "provider_transaction_id_norm"),
        # a transaction can be reversed at most once
        Index("uq_txn_reversal_of", "reversal_of_id", unique=True, postgresql_where=sa.text("reversal_of_id IS NOT NULL")),
        # confirmed external reference IDs are unique per account unless the user explicitly chose "continue as distinct"
        Index(
            "uq_txn_account_reference",
            "account_id",
            "reference_norm",
            unique=True,
            postgresql_where=sa.text("reference_norm IS NOT NULL AND status = 'POSTED' AND reversal_of_id IS NULL AND NOT duplicate_override"),
        ),
    )


class TransactionEvidence(Base):
    __tablename__ = "transaction_evidence"
    id: Mapped[uuid.UUID] = _id()
    transaction_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("transactions.id", ondelete="CASCADE"), index=True)
    evidence_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("evidence_files.id"))
    page_number: Mapped[int | None] = mapped_column(sa.Integer)
    region_metadata: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created()
    __table_args__ = (Index("uq_txn_evidence", "transaction_id", "evidence_id", sa.text("COALESCE(page_number, 0)"), unique=True),)


class AuditEvent(Base):
    """Append-only: a database trigger (see migration 0001) rejects UPDATE/DELETE/TRUNCATE."""

    __tablename__ = "audit_events"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid, index=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    entity_type: Mapped[str] = mapped_column(sa.String(40))
    entity_id: Mapped[str | None] = mapped_column(sa.String(64))
    action: Mapped[str] = mapped_column(sa.String(60))
    before_json: Mapped[dict | None] = mapped_column(JSONB)
    after_json: Mapped[dict | None] = mapped_column(JSONB)
    reason: Mapped[str | None] = mapped_column(sa.String(1000))
    request_id: Mapped[str | None] = mapped_column(sa.String(64))
    ip_address: Mapped[str | None] = mapped_column(sa.String(64))
    created_at: Mapped[datetime] = _created()
    __table_args__ = (
        Index("ix_audit_entity", "entity_type", "entity_id"),
        Index("ix_audit_ws_created", "workspace_id", "created_at"),
    )


class ImportExport(Base):
    __tablename__ = "imports_exports"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    type: Mapped[str] = mapped_column(sa.String(24))  # import | export_ledger | export_monthly
    status: Mapped[str] = mapped_column(sa.String(24))  # UPLOADED | COMMITTED | COMPLETED | FAILED
    account_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    filename: Mapped[str | None] = mapped_column(sa.String(255))
    file_key: Mapped[str | None] = mapped_column(sa.String(500))
    row_count: Mapped[int | None] = mapped_column(sa.Integer)
    error_summary: Mapped[dict | None] = mapped_column(JSONB)
    meta: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created()


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"
    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    key: Mapped[str] = mapped_column(sa.String(128))
    endpoint: Mapped[str] = mapped_column(sa.String(200))
    request_hash: Mapped[str] = mapped_column(sa.String(64))
    status_code: Mapped[int | None] = mapped_column(sa.Integer)
    response_json: Mapped[Any | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created()
    __table_args__ = (UniqueConstraint("user_id", "key", "endpoint", name="uq_idem_user_key_endpoint"),)


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(sa.String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(TZ)
    revoked_at: Mapped[datetime | None] = mapped_column(TZ)
    created_at: Mapped[datetime] = _created()


class AuthToken(Base):
    """Single-use tokens for password reset and invitations (only the hash is stored)."""

    __tablename__ = "auth_tokens"
    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(sa.String(20))
    token_hash: Mapped[str] = mapped_column(sa.String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(TZ)
    used_at: Mapped[datetime | None] = mapped_column(TZ)
    created_at: Mapped[datetime] = _created()


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[uuid.UUID] = _id()
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(sa.String(24))
    title: Mapped[str] = mapped_column(sa.String(200))
    message: Mapped[str] = mapped_column(sa.String(500))
    job_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    read_at: Mapped[datetime | None] = mapped_column(TZ)
    created_at: Mapped[datetime] = _created()
