from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import audit
from app.db import get_db
from app.deps import Ctx, get_ctx, require_editor
from app.errors import AppError, NotFound
from app.models import Category
from app.schemas import CategoryIn, CategoryOut, CategoryUpdateIn

router = APIRouter(prefix="/categories", tags=["categories"])


def _check_parent(db: Session, ctx: Ctx, parent_id: uuid.UUID | None, self_id: uuid.UUID | None = None) -> None:
    if parent_id is None:
        return
    if parent_id == self_id:
        raise AppError("validation_error", "A category cannot be its own parent", 422)
    p = db.scalar(select(Category).where(Category.id == parent_id, Category.workspace_id == ctx.workspace.id))
    if p is None:
        raise AppError("validation_error", "Parent category not found", 422, [{"field": "parent_id", "message": "unknown category"}])
    if p.parent_id is not None:
        raise AppError("validation_error", "Only one level of subcategories is supported", 422, [{"field": "parent_id", "message": "too deep"}])


@router.get("", response_model=list[CategoryOut])
def list_categories(include_archived: bool = False, ctx: Ctx = Depends(get_ctx), db: Session = Depends(get_db)) -> list[Category]:
    q = select(Category).where(Category.workspace_id == ctx.workspace.id).order_by(Category.type, Category.name)
    if not include_archived:
        q = q.where(Category.status == "active")
    return list(db.scalars(q))


@router.post("", response_model=CategoryOut, status_code=201)
def create_category(body: CategoryIn, ctx: Ctx = Depends(require_editor), db: Session = Depends(get_db)) -> Category:
    _check_parent(db, ctx, body.parent_id)
    c = Category(workspace_id=ctx.workspace.id, name=body.name.strip(), type=body.type, parent_id=body.parent_id)
    db.add(c)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise AppError("conflict", "A category with this name already exists", 409) from None
    audit.audit_ctx(db, ctx, "category", c.id, "category.create", after={"name": c.name, "type": c.type})
    db.commit()
    return c


@router.patch("/{category_id}", response_model=CategoryOut)
def update_category(category_id: uuid.UUID, body: CategoryUpdateIn, ctx: Ctx = Depends(require_editor), db: Session = Depends(get_db)) -> Category:
    c = db.scalar(select(Category).where(Category.id == category_id, Category.workspace_id == ctx.workspace.id))
    if c is None:
        raise NotFound("Category")
    data = body.model_dump(exclude_unset=True)
    if "parent_id" in data:
        _check_parent(db, ctx, data["parent_id"], c.id)
    before = {k: getattr(c, k) for k in ("name", "type", "parent_id", "status")}
    for k, v in data.items():
        if v is not None or k == "parent_id":
            setattr(c, k, v.strip() if isinstance(v, str) else v)
    after = {k: getattr(c, k) for k in before}
    if before != after:
        audit.audit_ctx(db, ctx, "category", c.id, "category.update", before=before, after=after)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise AppError("conflict", "A category with this name already exists", 409) from None
    return c
