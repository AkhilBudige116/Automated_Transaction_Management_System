"""Pydantic request/response schemas (see docs/API_CONTRACT.md)."""
from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, PlainSerializer, field_validator, model_validator

Money = Annotated[Decimal, PlainSerializer(lambda v: f"{v:.2f}", return_type=str, when_used="json")]
Direction = Literal["CREDIT", "DEBIT"]
AccountType = Literal["bank", "cash", "wallet", "upi", "card", "other"]
CategoryType = Literal["income", "expense", "transfer", "other"]
MAX_AMOUNT = Decimal("9999999999.99")


def _clean(v: str | None) -> str | None:
    if v is None:
        return None
    v = "".join(ch for ch in v if ch.isprintable() or ch in "\n\t").strip()
    return v or None


def _amount(v: Any) -> Decimal:
    try:
        d = Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        raise ValueError("amount must be a valid decimal number") from None
    if not d.is_finite():
        raise ValueError("amount must be a finite number")
    if d != d.quantize(Decimal("0.01")):
        raise ValueError("amount must have at most 2 decimal places")
    if d <= 0:
        raise ValueError("amount must be greater than zero")
    if d > MAX_AMOUNT:
        raise ValueError("amount is too large")
    return d.quantize(Decimal("0.01"))


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---- auth ----------------------------------------------------------------
class RegisterIn(BaseModel):
    email: EmailStr
    password: str
    confirm_password: str | None = None
    full_name: str = Field(min_length=1, max_length=200)
    workspace_name: str = Field(default="My Workspace", min_length=1, max_length=200)

    @model_validator(mode="after")
    def passwords_match(self) -> "RegisterIn":
        if self.confirm_password is not None and self.password != self.confirm_password:
            raise ValueError("passwords do not match")
        return self


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=256)


class RefreshIn(BaseModel):
    refresh_token: str


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str


class ResetRequestIn(BaseModel):
    email: EmailStr


class ResetConfirmIn(BaseModel):
    token: str
    new_password: str


class AcceptInviteIn(BaseModel):
    token: str
    password: str
    full_name: str | None = Field(default=None, max_length=200)


# ---- workspace -----------------------------------------------------------
class WorkspaceUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    timezone: str | None = None
    base_currency: str | None = Field(default=None, min_length=3, max_length=3)
    retention_days: int | None = Field(default=None, ge=30, le=36500)
    evidence_retention_days: int | None = Field(default=None, ge=30, le=36500)


class MemberInviteIn(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=200)
    role: Literal["owner", "editor", "viewer"]
    can_export: bool | None = None


class MemberUpdateIn(BaseModel):
    role: Literal["owner", "editor", "viewer"] | None = None
    status: Literal["active", "inactive"] | None = None
    can_export: bool | None = None


class DeletionRequestIn(BaseModel):
    confirm_name: str


# ---- accounts / categories ----------------------------------------------
class AccountCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    account_type: AccountType = "bank"
    currency: str = Field(default="INR", min_length=3, max_length=3)
    opening_balance: Decimal = Decimal("0.00")
    opening_balance_date: date

    @field_validator("opening_balance")
    @classmethod
    def _ob(cls, v: Decimal) -> Decimal:
        if not v.is_finite() or v != v.quantize(Decimal("0.01")) or abs(v) > MAX_AMOUNT:
            raise ValueError("opening_balance must be a decimal with at most 2 decimal places")
        return v.quantize(Decimal("0.01"))

    @field_validator("name")
    @classmethod
    def _n(cls, v: str) -> str:
        return _clean(v) or ""


class AccountUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    account_type: AccountType | None = None
    status: Literal["active", "archived"] | None = None
    opening_balance: Decimal | None = None
    opening_balance_date: date | None = None
    reason: str | None = Field(default=None, max_length=1000)

    @field_validator("opening_balance")
    @classmethod
    def _ob(cls, v: Decimal | None) -> Decimal | None:
        if v is None:
            return v
        if not v.is_finite() or v != v.quantize(Decimal("0.01")) or abs(v) > MAX_AMOUNT:
            raise ValueError("opening_balance must be a decimal with at most 2 decimal places")
        return v.quantize(Decimal("0.01"))


class AccountOut(Out):
    id: uuid.UUID
    name: str
    account_type: str
    currency: str
    opening_balance: Money
    opening_balance_date: date
    status: str
    current_balance: Money
    transaction_count: int
    created_at: datetime


class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    type: CategoryType
    parent_id: uuid.UUID | None = None


class CategoryUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    type: CategoryType | None = None
    parent_id: uuid.UUID | None = None
    status: Literal["active", "archived"] | None = None


class CategoryOut(Out):
    id: uuid.UUID
    name: str
    type: str
    parent_id: uuid.UUID | None
    status: str


# ---- transactions --------------------------------------------------------
class TransactionCreateIn(BaseModel):
    account_id: uuid.UUID
    transaction_date: str
    amount: Decimal
    direction: Direction
    counterparty: str | None = Field(default=None, max_length=200)
    payment_mode: str | None = Field(default=None, max_length=60)
    reference_id: str | None = Field(default=None, max_length=64)
    provider_transaction_id: str | None = Field(default=None, max_length=64)
    category_id: uuid.UUID | None = None
    description: str | None = Field(default=None, max_length=1000)
    duplicate_acknowledged: bool = False

    @field_validator("amount", mode="before")
    @classmethod
    def _a(cls, v: Any) -> Decimal:
        return _amount(v)

    @field_validator("counterparty", "payment_mode", "reference_id", "provider_transaction_id", "description")
    @classmethod
    def _c(cls, v: str | None) -> str | None:
        return _clean(v)


class TransactionUpdateIn(BaseModel):
    version: int
    reason: str = Field(min_length=3, max_length=1000)
    account_id: uuid.UUID | None = None
    transaction_date: str | None = None
    amount: Decimal | None = None
    direction: Direction | None = None
    counterparty: str | None = Field(default=None, max_length=200)
    payment_mode: str | None = Field(default=None, max_length=60)
    reference_id: str | None = Field(default=None, max_length=64)
    provider_transaction_id: str | None = Field(default=None, max_length=64)
    category_id: uuid.UUID | None = None
    description: str | None = Field(default=None, max_length=1000)
    duplicate_acknowledged: bool = False

    @field_validator("amount", mode="before")
    @classmethod
    def _a(cls, v: Any) -> Decimal | None:
        return None if v is None else _amount(v)

    @field_validator("counterparty", "payment_mode", "reference_id", "provider_transaction_id", "description")
    @classmethod
    def _c(cls, v: str | None) -> str | None:
        return _clean(v)


class ReverseIn(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


class LinkEvidenceIn(BaseModel):
    evidence_id: uuid.UUID
    page_number: int | None = Field(default=None, ge=1)


# ---- jobs ----------------------------------------------------------------
class DuplicateDecision(BaseModel):
    action: Literal["continue_distinct", "link_evidence"]
    transaction_id: uuid.UUID | None = None


class ConfirmJobIn(BaseModel):
    account_id: uuid.UUID
    transaction_date: str
    amount: Decimal
    direction: Direction
    direction_confirmed: bool = False
    counterparty: str | None = Field(default=None, max_length=200)
    payment_mode: str | None = Field(default=None, max_length=60)
    reference_id: str | None = Field(default=None, max_length=64)
    provider_transaction_id: str | None = Field(default=None, max_length=64)
    category_id: uuid.UUID | None = None
    description: str | None = Field(default=None, max_length=1000)
    reviewed_fields: list[str] = []
    duplicate_decision: DuplicateDecision | None = None

    @field_validator("amount", mode="before")
    @classmethod
    def _a(cls, v: Any) -> Decimal:
        return _amount(v)

    @field_validator("counterparty", "payment_mode", "reference_id", "provider_transaction_id", "description")
    @classmethod
    def _c(cls, v: str | None) -> str | None:
        return _clean(v)


class RejectJobIn(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


# ---- imports -------------------------------------------------------------
class ImportMappingIn(BaseModel):
    mapping: dict[str, str | None]


class ImportCommitIn(BaseModel):
    mapping: dict[str, str | None]
    include_duplicate_rows: list[int] = []
