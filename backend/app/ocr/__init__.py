"""Pluggable OCR providers (PRD 10.2: keep OCR behind an interface so vendors can be swapped)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from app.config import get_settings


class OCRError(Exception):
    """Transient OCR failure: the job may be retried."""


class UnreadableFile(Exception):
    """Permanent failure: the file cannot be processed."""


@dataclass
class OCRLine:
    text: str
    conf: float | None = None  # 0-100
    top: int | None = None
    left: int | None = None
    height: int | None = None


@dataclass
class OCRPage:
    number: int
    lines: list[OCRLine]
    mean_conf: float | None
    source: str  # "ocr" | "text-layer"
    rotation: int = 0
    warnings: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)


@dataclass
class OCRDocument:
    pages: list[OCRPage]
    provider: str
    version: str


class OCRProvider(ABC):
    name: str

    @abstractmethod
    def extract(self, data: bytes, mime: str, max_pages: int) -> OCRDocument: ...


def get_ocr_provider() -> OCRProvider:
    name = get_settings().ocr_provider
    if name == "tesseract":
        from app.ocr.tesseract import TesseractOCR

        return TesseractOCR()
    raise RuntimeError(f"Unknown OCR_PROVIDER '{name}'. Add an adapter in app/ocr and register it in get_ocr_provider().")
