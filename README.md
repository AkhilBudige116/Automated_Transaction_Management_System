# Automated Transaction Management & Digital Ledger System

AI-assisted ledger: upload payment screenshots/PDFs → OCR + extraction → **mandatory human review** → posted to account-wise ledgers with accurate running balances. Dashboards, monthly reports, search/filters, Excel import/export, RBAC and an immutable audit log.

**Stack:** React + TypeScript (Vite) · FastAPI · SQLAlchemy 2 / Alembic · PostgreSQL 16 · Tesseract OCR · optional LLM extraction (Anthropic or OpenAI-compatible).

## Quick start (Docker)
```bash
cp .env.example .env
# edit .env: set POSTGRES_PASSWORD and SECRET_KEY (python -c "import secrets;print(secrets.token_urlsafe(48))")
docker compose up --build
```
Open http://localhost:8080 → "Create the first account" (the first user becomes workspace owner; after that registration is invite-only unless `ALLOW_OPEN_REGISTRATION=true`).
Invitation / password-reset links are printed in the backend log (`docker compose logs backend`) unless you configure SMTP.

## Local development (VS Code)
Prerequisites: Python 3.12, Node 22, PostgreSQL 16, Tesseract (`sudo apt install tesseract-ocr` / `brew install tesseract`; Windows: UB-Mannheim installer, then set `TESSERACT_CMD`).
```bash
# database
createdb atms            # or via psql; create a user and set DATABASE_URL accordingly

# backend
cd backend
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env     # set SECRET_KEY and DATABASE_URL
export $(grep -v '^#' .env | xargs)    # or let your shell/IDE load it
alembic upgrade head
uvicorn app.main:app --reload          # http://localhost:8000/docs ; inline worker processes OCR jobs

# frontend (new terminal)
cd frontend && npm ci && npm run dev   # http://localhost:5173 (proxies /api to :8000)
```
Run the worker separately instead of inline: set `WORKER_INLINE=false` and run `python -m app.worker`.

## Tests
```bash
# backend: needs a throwaway Postgres database; tests drop & recreate its schema
createdb atms_test
export TEST_DATABASE_URL=postgresql+psycopg://USER:PASS@localhost:5432/atms_test   # see tests/conftest.py
cd backend && python -m pytest tests -q        # 100 tests: auth, RBAC/isolation, ledger, duplicates, AI, OCR, uploads, Excel, audit
cd frontend && npm test && npm run build        # 18 unit tests, typecheck, and production build
```
Backend test fixtures drop and recreate the selected test database's `public` schema. Use a disposable database; never point `TEST_DATABASE_URL` at application data.
Browser end-to-end scripts (Playwright for Python) are in `e2e/`; they expect the app running locally and are documented at the top of each script.

## Configuration needing your credentials
| Feature | What to set |
|---|---|
| LLM extraction (optional; default is OCR + rules, no key needed) | `AI_PROVIDER=anthropic` + `ANTHROPIC_API_KEY` (from console.anthropic.com), or `AI_PROVIDER=openai` + `OPENAI_API_KEY`, `OPENAI_MODEL`, optionally `OPENAI_BASE_URL` for any OpenAI-compatible server. Only OCR text is sent, with phone/account numbers redacted; every LLM value is checked against the OCR text and anything not found there is discarded. |
| Email (invites, password reset) | `EMAIL_BACKEND=smtp`, `SMTP_HOST/PORT/USER/PASSWORD/FROM` |
| Malware scanning | `docker compose --profile scan up`, `CLAMAV_ENABLED=true`. Without it, built-in checks still run (magic bytes, type/extension match, size/page/pixel limits, script/executable/active-PDF rejection). |
| S3 storage | `pip install -r backend/requirements-s3.txt`, `STORAGE_BACKEND=s3` plus the S3 settings in `app/config.py`. **Untested against real S3.** |

Secrets are only read from the environment. `.env` is git-ignored; no keys are in the repo.

## How the key rules are enforced
- **OCR never posts.** Jobs end in READY_FOR_REVIEW / NEEDS_REVIEW; only an explicit confirm by an owner/editor creates a ledger entry. Direction must be confirmed; low-confidence fields (`flagged_fields`) must be reviewed; duplicates need an explicit decision.
- **Balances are computed, never stored** (SQL window function over date, created_at, id), so they cannot drift. Money is `NUMERIC(18,2)`/`Decimal`, serialised as strings.
- **No hard deletes.** Corrections are edits (with reason, optimistic locking) or reversal entries.
- **Audit log** is append-only, enforced by a database trigger.
- **Isolation:** every query is scoped by workspace (`X-Workspace-Id`) with composite foreign keys; roles owner/editor/viewer; export is a separate permission for viewers.
- **Duplicates:** normalized UTR/RRN is the strongest transaction identity. The same UTR/RRN on the same account is an exact duplicate; two different valid UTR/RRN values are treated as different transactions, even when their amount, date, recipient, or screenshots match. PhonePe and other provider transaction IDs are stored separately from UTR/RRN and are never substituted for them.
- **Identifier storage:** Alembic migration `0002` adds nullable provider transaction ID columns and an index. Existing transactions are preserved, and database startup upgrades the schema to the latest migration.
- **Possible duplicates:** when UTR/RRN is absent, matching amount, direction, date/time, counterparty, and payment mode can raise a possible-duplicate review prompt. These details do not prove transaction identity; the user can choose to post a distinct transaction or link its evidence to an existing transaction.
- **Evidence matches:** an identical-file hash or perceptual image match is a warning/candidate only. Image similarity alone never establishes a duplicate transaction. An identical file with a different valid UTR/RRN can still be posted as a separate transaction.
- **Excel:** formula-injection escaping on export, import with column mapping, preview, duplicate flagging and error report; macros and zip bombs rejected.

## Docs
`docs/ARCHITECTURE.md`, `docs/SECURITY.md`, `docs/BACKUP_RESTORE.md`, `docs/PRD_TRACEABILITY.md`, `docs/API_CONTRACT.md`; interactive API docs at `/docs` when the backend runs (disabled when `APP_ENV=production`, if configured so).

## Known limitations
- Rate limiting is in-process (per backend process); put a gateway limiter in front for multi-replica deployments.
- LLM adapters are tested with mocked responses, not live APIs. OCR accuracy on real-world screenshots depends on image quality and layout; that is why review is mandatory.
- Handwritten receipts and non-English scripts need extra Tesseract language packs (`OCR_LANGUAGES`).
