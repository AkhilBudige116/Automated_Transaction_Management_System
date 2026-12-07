"""FastAPI application factory."""
from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.errors import register_handlers
from app.middleware import RequestContextMiddleware

API_PREFIX = "/api/v1"


def _routers():  # type: ignore[no-untyped-def]
    from app.routers import accounts, auth, categories, evidence, imports_exports, jobs, reports, system, transactions, workspaces

    return [system.router, auth.router, workspaces.router, accounts.router, categories.router, evidence.router, jobs.router, transactions.router, reports.router, imports_exports.router]


@asynccontextmanager
async def lifespan(app: FastAPI):  # type: ignore[no-untyped-def]
    s = get_settings()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if s.run_migrations_on_start:
        from alembic import command
        from alembic.config import Config
        from pathlib import Path

        cfg = Config(str(Path(__file__).resolve().parent.parent / "alembic.ini"))
        command.upgrade(cfg, "head")
    stop = threading.Event()
    thread = None
    if s.worker_inline:
        from app.worker import run_loop

        thread = threading.Thread(target=run_loop, args=(stop,), daemon=True, name="inline-worker")
        thread.start()
    yield
    stop.set()
    if thread:
        thread.join(timeout=5)


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(
        title="Automated Transaction Management & Digital Ledger API", version="1.0.0", lifespan=lifespan,
        docs_url=None if s.is_production else "/docs", redoc_url=None, openapi_url=None if s.is_production else "/openapi.json",
    )
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origin_list, allow_methods=["GET", "POST", "PATCH", "DELETE"],
                       allow_headers=["Authorization", "Content-Type", "X-Workspace-Id", "Idempotency-Key", "X-Request-ID"],
                       expose_headers=["X-Request-ID", "Content-Disposition", "Idempotent-Replay", "Retry-After"], max_age=600)
    app.add_middleware(RequestContextMiddleware)
    register_handlers(app)
    for r in _routers():
        app.include_router(r, prefix=API_PREFIX)
    return app


app = create_app()
