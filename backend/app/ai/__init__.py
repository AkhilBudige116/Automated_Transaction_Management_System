"""Provider-agnostic AI field mapping (PRD FR-007, section 10.2).

The OCR text is mapped to a strict JSON schema by an LLM *or* by the deterministic rules extractor
(app/services/extraction.py). LLM output is never trusted: it is schema-validated (`LLMExtraction`)
and every value must be grounded in the OCR text (`grounding.merge`) before it can reach a review screen.
"""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

SCHEMA_VERSION = "1.0"


class LLMError(Exception):
    """Provider failure. transient=True -> retry with backoff; False -> configuration problem, fail the job."""

    def __init__(self, message: str, transient: bool = True):
        super().__init__(message)
        self.transient = transient


class LLMOutputError(Exception):
    """The provider answered, but not with valid schema JSON. The job falls back to rule-based results."""


class LLMExtraction(BaseModel):
    """Strict extraction schema (PRD 7.2). Unknown values must be null - never guessed."""

    model_config = ConfigDict(extra="ignore")
    amount: str | None = None
    currency: str | None = None
    transaction_date: str | None = None
    direction_candidate: Literal["CREDIT", "DEBIT", "UNKNOWN"] = "UNKNOWN"
    counterparty: str | None = Field(default=None, max_length=200)
    payment_mode: str | None = Field(default=None, max_length=60)
    reference_id: str | None = Field(default=None, max_length=64)
    payment_status: Literal["SUCCESS", "PENDING", "FAILED", "REVERSED", "UNKNOWN"] = "UNKNOWN"
    evidence: dict[str, str] = {}
    field_confidence: dict[str, float] = {}
    warnings: list[str] = []

    @field_validator("amount", mode="before")
    @classmethod
    def _amount(cls, v: object) -> str | None:
        if v is None or v == "":
            return None
        s = str(v).replace(",", "").strip()
        if not re.fullmatch(r"\d{1,10}(\.\d{1,2})?", s):
            raise ValueError("amount must be a plain decimal string such as '460.00'")
        return s

    @field_validator("currency")
    @classmethod
    def _cur(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.upper()
        if not re.fullmatch(r"[A-Z]{3}", v):
            raise ValueError("currency must be an ISO code")
        return v

    @field_validator("transaction_date")
    @classmethod
    def _date(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v[:10]):
            raise ValueError("transaction_date must start with an ISO date (YYYY-MM-DD)")
        return v[:10]

    @field_validator("field_confidence")
    @classmethod
    def _conf(cls, v: dict[str, float]) -> dict[str, float]:
        return {k: min(1.0, max(0.0, float(x))) for k, x in v.items()}


class Extractor(ABC):
    name: str
    model: str

    @abstractmethod
    def extract(self, ocr_text: str) -> LLMExtraction: ...


def get_extractor() -> Extractor | None:
    """None -> rules-only. Raises RuntimeError on unknown provider names."""
    from app.config import get_settings

    name = get_settings().ai_provider
    if name == "rules":
        return None
    from app.ai.providers import AnthropicExtractor, OpenAICompatibleExtractor

    if name == "anthropic":
        return AnthropicExtractor()
    if name == "openai":
        return OpenAICompatibleExtractor()
    raise RuntimeError(f"Unknown AI_PROVIDER '{name}' (use rules, anthropic or openai)")
