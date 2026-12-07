# Architecture
```
Browser (React SPA, nginx) ──/api──► FastAPI ──► PostgreSQL
                                      │  └─ DB-backed job queue (FOR UPDATE SKIP LOCKED)
                                      ▼
                              Worker (inline thread or `python -m app.worker`)
                              normalize image → Tesseract / PDF text layer
                              → rules extractor → optional LLM → grounding merge
                              → duplicate checks → review routing
                              Evidence storage (local dir or S3)
```
**Layers:** routers (HTTP, auth, validation) → services (ledger, transactions, pipeline, duplicates, excel, reports) → models. `post_transaction` is the single write path for ledger rows and never commits; callers own the transaction, so idempotency claim + posting + audit are atomic.

**Ledger:** rows are immutable facts except via audited edit (optimistic `version`) or reversal (compensating POSTED row linked by `reversal_of_id`; original marked REVERSED). Running balance = opening + signed running sum ordered by (date, created_at, id).

**Time:** stored UTC with `time_known`; workspace timezone (Asia/Kolkata default) used to bound local days.

**Pipeline:** upload → sniff/validate → store → job QUEUED → worker → READY_FOR_REVIEW | NEEDS_REVIEW | FAILED (with retry/backoff, stuck-job recovery). Multi-page PDFs create one job per candidate page. Review routing flags fields by OCR/extraction confidence and enforces review of flagged fields at confirm.

**AI:** pluggable providers; the LLM only sees redacted OCR text, output must match a strict schema, and values absent from the OCR text are discarded (grounding); disagreements surface as conflicts for the reviewer.
