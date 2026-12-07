"""Private object storage behind a tiny interface (local disk or S3-compatible)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from functools import lru_cache

from app.config import get_settings


class Storage(ABC):
    @abstractmethod
    def put(self, key: str, data: bytes) -> None: ...

    @abstractmethod
    def get(self, key: str) -> bytes: ...

    @abstractmethod
    def delete(self, key: str) -> None: ...

    @abstractmethod
    def healthy(self) -> bool: ...


@lru_cache
def get_storage() -> Storage:
    s = get_settings()
    if s.storage_backend == "s3":
        from app.storage.s3 import S3Storage

        return S3Storage()
    from app.storage.local import LocalStorage

    return LocalStorage(s.storage_path)
