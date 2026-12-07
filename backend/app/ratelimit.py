"""Small in-process sliding-window rate limiter.

NOTE: state is per process. For multi-instance deployments enforce limits at the gateway
(nginx/ingress/WAF) or swap this for a Redis-backed implementation behind the same interface.
"""
import threading
import time
from collections import defaultdict, deque

from fastapi import Request

from app.config import get_settings
from app.errors import AppError

_lock = threading.Lock()
_hits: dict[str, deque[float]] = defaultdict(deque)


def reset() -> None:
    with _lock:
        _hits.clear()


def check(key: str, limit: int, window: int = 60) -> None:
    if not get_settings().rate_limit_enabled:
        return
    now = time.monotonic()
    with _lock:
        q = _hits[key]
        while q and q[0] <= now - window:
            q.popleft()
        if len(q) >= limit:
            retry = max(1, int(window - (now - q[0])))
            raise AppError("rate_limited", "Too many requests. Please slow down and try again shortly.", 429, headers={"Retry-After": str(retry)})
        q.append(now)


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
