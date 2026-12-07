"""Idempotency-Key support.

The claim row is inserted in the *same* database transaction as the business operation, so a
concurrent duplicate blocks on the unique index and then replays the stored response; a failed
operation rolls the claim back. Handlers therefore must not commit - this helper commits.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from app.jsonutil import to_json as jsonable_encoder
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.errors import AppError
from app.models import IdempotencyKey
from app.security import sha256_hex


def run(
    db: Session,
    ctx: Any,
    *,
    key: str | None,
    endpoint: str,
    payload: Any,
    handler: Callable[[], tuple[int, Any]],
) -> tuple[int, Any, bool]:
    """Returns (status_code, json_body, replayed)."""
    if not key:
        status, body = handler()
        db.commit()
        return status, jsonable_encoder(body), False
    if len(key) > 128:
        raise AppError("validation_error", "Idempotency-Key must be at most 128 characters", 422)
    req_hash = sha256_hex(json.dumps(jsonable_encoder(payload), sort_keys=True, default=str))

    def existing() -> IdempotencyKey | None:
        return db.scalar(select(IdempotencyKey).where(IdempotencyKey.user_id == ctx.user.id, IdempotencyKey.key == key, IdempotencyKey.endpoint == endpoint))

    def replay(row: IdempotencyKey) -> tuple[int, Any, bool]:
        if row.request_hash != req_hash:
            raise AppError("idempotency_conflict", "This Idempotency-Key was already used with a different request", 409)
        if row.response_json is None:
            raise AppError("idempotency_conflict", "A request with this Idempotency-Key is still in progress", 409)
        return row.status_code or 200, row.response_json, True

    row = existing()
    if row:
        return replay(row)
    rec = IdempotencyKey(user_id=ctx.user.id, workspace_id=ctx.workspace.id, key=key, endpoint=endpoint, request_hash=req_hash)
    db.add(rec)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        row = existing()
        if row:
            return replay(row)
        raise
    status, body = handler()
    body = jsonable_encoder(body)
    rec.status_code, rec.response_json = status, body
    db.commit()
    return status, body, False
