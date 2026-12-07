# API Contract (v1)

Base path: `/api/v1`. JSON everywhere except file upload (multipart) and file download.
Interactive docs are served by FastAPI at `/docs` (Swagger) and `/openapi.json`.

## Conventions

| Topic | Rule |
|---|---|
| Auth | `Authorization: Bearer <access_token>`. Access token lifetime 30 min; refresh tokens rotate. |
| Workspace | `X-Workspace-Id: <uuid>` header on every workspace-scoped endpoint. If omitted and the user belongs to exactly one workspace, that one is used. Non-members get `403`. |
| IDs | UUID strings. |
| Money | Decimal **strings** with 2 dp, e.g. `"460.00"`. Never JSON numbers. Requests may send string or number; responses are always strings. |
| Datetimes | Responses: ISO-8601 UTC with `Z`. Requests for transaction dates accept a date (`"2026-11-02"` → time unknown) or a datetime with offset (`"2026-11-02T14:30:00+05:30"`). A naive datetime is interpreted in the workspace timezone. |
| Pagination | `?page=1&page_size=50` (max 200) → `{items, total, page, page_size}` |
| Idempotency | `Idempotency-Key: <string ≤ 128>` header is honoured on: `POST /transactions`, `POST /evidence/upload`, `POST /processing-jobs/{id}/confirm`, `POST /transactions/{id}/reverse`, `POST /imports/{id}/commit`. Replaying a key with the same body returns the stored response; with a different body → `409 idempotency_conflict`. |
| Correlation | Every response has `X-Request-ID`. Clients may send their own. |
| Errors | `{"error": {"code": str, "message": str, "details": any, "request_id": str}}` |

Error codes: `validation_error` (422, `details: [{field, message}]`), `unauthorized` (401), `forbidden` (403), `not_found` (404), `version_conflict` (409, record changed – refresh), `possible_duplicate` (409, `details.duplicates` – resend with `duplicate_acknowledged: true` to proceed), `idempotency_conflict` (409), `file_rejected` (400/413/415), `rate_limited` (429, `Retry-After`), `business_rule` (422/409, human-readable `message`), `server_error` (500).

Roles: `owner` (everything) · `editor` (upload/review/create/edit/reverse transactions, imports, exports, create/edit accounts & categories; **cannot** archive accounts, change opening balances, manage users/settings, read workspace audit log) · `viewer` (read-only; export only if member flag `can_export`).

## Enumerations

- `direction`: `CREDIT | DEBIT` (candidate may also be `UNKNOWN`)
- `account_type`: `bank | cash | wallet | upi | card | other`
- `category.type`: `income | expense | transfer | other`
- `account.status` / `category.status`: `active | archived`
- `transaction.status`: `POSTED | REVERSED` (a reversal is a new `POSTED` row with `reversal_of_id`; the original becomes `REVERSED`; both stay in the ledger and net to zero)
- `transaction.source`: `MANUAL | EVIDENCE | IMPORT`
- `job.status`: `QUEUED | PROCESSING | READY_FOR_REVIEW | NEEDS_REVIEW | FAILED | CONFIRMED | REJECTED`
- `job.review_level`: `ready | needs_review | manual_correction | null`
- `payment_status` (extracted): `SUCCESS | PENDING | FAILED | REVERSED | UNKNOWN`
- `member.role`: `owner | editor | viewer`; `member.status`: `active | inactive | invited`
- `duplicate.level`: `exact | high | probable | possible`

## Shared objects

```jsonc
// User
{"id","email","full_name"}
// Membership (in /auth/me)
{"workspace_id","workspace_name","role","can_export","base_currency","timezone"}
// Account
{"id","name","account_type","currency","opening_balance":"1000.00","opening_balance_date":"2026-11-01",
 "status","current_balance":"3340.00","transaction_count":3,"created_at"}
// Category
{"id","name","type","parent_id","status"}
// Evidence
{"id","original_name","mime_type","size_bytes","sha256","page_count","created_at","uploaded_by"}
// Transaction
{"id","account_id","account_name","transaction_date":"2026-11-02T00:00:00Z",
 "transaction_date_local":"2026-11-02","transaction_time_local":"14:30"|null,"time_known":true,
 "amount":"460.00","currency":"INR","direction":"CREDIT","counterparty":null,"payment_mode":null,
 "reference_id":null,"category_id":null,"category_name":null,"description":null,
 "status":"POSTED","reversal_of_id":null,"reversed_by_id":null,"source":"MANUAL","import_batch_id":null,
 "version":1,"created_by","created_at","updated_at",
 "running_balance":"1460.00"|null,          // only in ledger / account-scoped transaction listings
 "credit":"460.00"|null,"debit":null,        // convenience columns
 "evidence":[{"evidence_id","original_name","page_number"}]}
// AuditEvent
{"id","actor_user_id","actor_name","entity_type","entity_id","action","before","after","reason","created_at"}
// Duplicate candidate
{"transaction_id","level","reasons":["Same reference ID","Same amount, direction and date"],"score":0.95,
 "transaction":{...Transaction summary...}}
// Job
{"id","status","review_level","account_id","page_number","attempts","provider","model_version",
 "error_code","error_message","created_at","completed_at","evidence":{Evidence},
 "candidate":{"amount":"460.00"|null,"currency":"INR"|null,"transaction_date":"2026-11-02"|"2026-11-02T14:30:00"|null,  // date only, or a NAIVE workspace-local datetime when time_known is true
     "time_known":false,
   "direction_candidate":"DEBIT|CREDIT|UNKNOWN","counterparty":null,"payment_mode":null,"reference_id":null,
   "payment_status":"SUCCESS","amount_candidates":["460.00","1200.00"],
   "evidence":{"amount":"₹460","transaction_date":"2 Nov 2026"},      // OCR snippet per field
   "field_confidence":{"amount":0.98,"transaction_date":0.91},
   "warnings":["Confirm debit direction against the selected account"]},
 "flagged_fields":["amount"],          // fields that MUST be explicitly reviewed before confirm
 "validation_warnings":["..."],
 "duplicates":[Duplicate candidate],
 "duplicate_evidence":[{"evidence_id","kind":"sha256|perceptual","original_name","linked_transaction_id"}],
 "suggested_category_id":null,
 "transaction_id":null}                // set once CONFIRMED
```

## Endpoints

### Meta / health
- `GET /health` → `{status:"ok"}` · `GET /health/ready` → `{status, database, storage}`
- `GET /meta/config` → `{max_upload_mb, max_pdf_pages, allowed_extensions:[...], allowed_mime_types:[...], currencies:[...], payment_modes:[...], ocr_provider, ai_provider, auto_posting:false}`

### Auth (no workspace header)
- `GET /auth/registration-status` → `{registration_open: bool}` (true when no user exists yet or `ALLOW_OPEN_REGISTRATION=true`)
- `POST /auth/register` `{email,password,full_name,workspace_name}` → TokenResponse (creates user, workspace, owner membership, default categories)
- `POST /auth/login` `{email,password}` → `{access_token,refresh_token,token_type:"bearer",expires_in,user}`
- `POST /auth/refresh` `{refresh_token}` → TokenResponse (rotates)
- `POST /auth/logout` `{refresh_token}` → 204
- `GET /auth/me` → `{user, memberships:[Membership]}`
- `POST /auth/change-password` `{current_password,new_password}` → 204
- `POST /auth/password-reset/request` `{email}` → 202 `{status:"accepted"}` (always)
- `POST /auth/password-reset/confirm` `{token,new_password}` → 204
- `POST /auth/accept-invite` `{token,password,full_name?}` → TokenResponse

Password policy: ≥ 10 chars, must contain a letter and a digit. Login is rate-limited and accounts lock for 15 min after 5 consecutive failures (`429 rate_limited`).

### Workspace & members
- `GET /workspaces` → `[{id,name,base_currency,timezone,role,can_export}]`
- `GET /workspaces/current` → `{id,name,base_currency,timezone,retention_days,evidence_retention_days,deletion_requested_at,role,can_export}`
- `PATCH /workspaces/current` (owner) `{name?,timezone?,base_currency?,retention_days?,evidence_retention_days?}`
- `GET /workspaces/current/members` (owner) → `[{user_id,email,full_name,role,status,can_export,last_login_at}]`
- `POST /workspaces/current/members` (owner) `{email,full_name,role,can_export?}` → `{member, invite_token, invite_url}` (token shown once; email is also sent if SMTP is configured). `invite_url` is built from the server's `FRONTEND_URL` setting; the bundled UI ignores it and builds `/accept-invite?token=…` from the browser origin.
- `PATCH /workspaces/current/members/{user_id}` (owner) `{role?,status?:"active"|"inactive",can_export?}` (cannot demote/deactivate the last owner)
- `GET /workspaces/current/data-export` (owner) → JSON file download of all workspace records (no evidence binaries)
- `POST /workspaces/current/deletion-request` (owner) `{confirm_name}` → `{deletion_requested_at}`

### Accounts
- `GET /accounts?include_archived=false` → `[Account]`
- `POST /accounts` (owner/editor) `{name,account_type,currency="INR",opening_balance="0.00",opening_balance_date}` → Account
- `GET /accounts/{id}` → Account
- `PATCH /accounts/{id}` `{name?,account_type?,status?,opening_balance?,opening_balance_date?,reason?}` — `status` and opening-balance changes are owner-only; changing opening balance/date **requires `reason`**, is audited, and is rejected if it would place existing transactions before the opening date. Currency cannot change once transactions exist.
- `GET /accounts/{id}/ledger` → see below

### Categories
- `GET /categories?include_archived=false` → `[Category]`
- `POST /categories` (owner/editor) `{name,type,parent_id?}` → Category
- `PATCH /categories/{id}` `{name?,type?,parent_id?,status?}` → Category

### Evidence & processing jobs
- `GET /meta/config` lists limits.
- `POST /evidence/upload` multipart: `account_id` (form field), `files` (one or more). → 200
  `{"items":[{"filename","evidence":Evidence|null,"job":Job|null,"duplicate_of_evidence_id":null|uuid,"error":null|{"code","message"}}]}`
  Per-file failures do not fail the whole request. Never silently discards: byte-identical re-uploads are stored, flagged and routed to review with `duplicate_evidence`.
- `GET /evidence/{id}/access-link` → `{url, preview_url, expires_at, mime_type, page_count}` — `url`/`preview_url` are relative, signed, ~5 minute links; fetch them directly (no bearer header needed, e.g. `<img src>`), `preview_url` accepts `&page=N` and always returns a PNG.
- `GET /processing-jobs?status=&account_id=&page=&page_size=` → paginated `Job` (newest first). `status` may be comma-separated. Add `?active=true` to get everything not CONFIRMED/REJECTED.
- `GET /processing-jobs/{id}` → Job
- `POST /processing-jobs/{id}/retry` (editor) — only `FAILED` jobs → Job (re-queued; never creates a transaction)
- `POST /processing-jobs/{id}/reject` `{reason?}` → Job (REJECTED)
- `POST /processing-jobs/{id}/confirm` (editor) — posts the reviewed transaction atomically:
  ```jsonc
  {"account_id","transaction_date","amount","direction","direction_confirmed":true,
   "counterparty","payment_mode","reference_id","category_id","description",
   "reviewed_fields":["amount","transaction_date"],     // must include every job.flagged_fields entry (incl. "payment_status" when the OCR read a non-success status) (e.g. "payment_status" when the OCR read a non-success status, even though it has no input)
   "duplicate_decision": null | {"action":"continue_distinct"} | {"action":"link_evidence","transaction_id":"…"}}
  ```
  → `{job, transaction}` (for `link_evidence` the evidence is linked to the existing transaction, nothing new is posted and `transaction` is that existing one). `409 possible_duplicate` if duplicates exist and no `duplicate_decision` was given. `422 business_rule` if `direction_confirmed` is not true, a flagged field was not reviewed, or the job is not in a confirmable state.
- `GET /notifications?unread_only=false` → `[{id,kind:"job_ready|job_review|job_failed|import_done",title,message,job_id,read,created_at}]` · `POST /notifications/read-all` → 204

### Transactions
Filters (shared with ledger): `account_id, date_from (YYYY-MM-DD, local), date_to, amount_min, amount_max, q (free text over counterparty/description/reference/payment mode/amount), counterparty, reference_id, category_id, payment_mode, direction, status, source, sort=date|amount|created, order=asc|desc, page, page_size`.
- `GET /transactions` → `{items:[Transaction], total, page, page_size, totals:{credits,debits,net}}` — `running_balance` is populated only when `account_id` is given, and is always the true account balance (not affected by filters).
- `POST /transactions` (owner/editor) `{account_id,transaction_date,amount,direction,counterparty?,payment_mode?,reference_id?,category_id?,description?,duplicate_acknowledged?:false}` → 201 Transaction, or `409 possible_duplicate`.
- `GET /transactions/{id}` → Transaction (with `evidence`)
- `PATCH /transactions/{id}` (owner/editor) `{version, reason, ...changed fields}` → Transaction. `409 version_conflict` if `version` is stale. Cannot edit a `REVERSED` row or a reversal row.
- `POST /transactions/{id}/reverse` `{reason}` → `{original, reversal}`
- `POST /transactions/{id}/evidence` `{evidence_id, page_number?}` → Transaction
- `GET /transactions/{id}/audit` → `[AuditEvent]` (oldest first)

### Ledger
`GET /accounts/{id}/ledger?date_from&date_to&q&direction&category_id&payment_mode&reference_id&counterparty&amount_min&amount_max&status&order=asc|desc&page&page_size`
→ `{account:Account, date_from, date_to, opening_balance, closing_balance, total_credits, total_debits, items:[Transaction + running_balance], total, page, page_size}`
`opening_balance` = account balance immediately before `date_from` (account opening balance if none); `closing_balance` = balance at the end of `date_to` (current balance if no `date_to`). Filters affect which rows are listed but never the balances.

### Dashboard & reports
- `GET /dashboard?month=YYYY-MM&account_id=` →
  ```jsonc
  {"month":"2026-11","timezone":"Asia/Kolkata",
   "accounts":[{"id","name","currency","opening_balance","credits","debits","net","closing_balance","current_balance"}],
   "totals_by_currency":[{"currency","opening_balance","credits","debits","net","closing_balance"}],
   "trend":[{"month":"2026-06","credits":"0.00","debits":"0.00"}],   // last 6 months ending at `month` (selected account, or all accounts in the workspace base currency)
   "recent_transactions":[Transaction],                              // last 10 (selected account or all)
   "pending_review_count":0,"failed_jobs_count":0}
  ```
- `GET /reports/monthly?date_from=YYYY-MM-DD&date_to=YYYY-MM-DD&account_id=` →
  ```jsonc
  {"date_from","date_to","timezone",
   "accounts":[{"account_id","account_name","currency","opening_balance","total_credits","total_debits","net","closing_balance",
      "months":[{"month":"2026-11","opening_balance","credits","debits","net","closing_balance","transaction_count"}]}],
   "categories":[{"category_id":null|uuid,"category_name":"Uncategorised","category_type","currency","credits","debits","net","transaction_count"}]}
  ```
  Report totals reconcile with `/accounts/{id}/ledger` for the same period by construction.

### Excel import/export
- `GET /exports/ledger?account_id=&date_from&date_to&category_id&direction&q` (requires export permission) → XLSX download (`Content-Disposition` filename)
- `GET /exports/monthly-summary?date_from&date_to&account_id` → XLSX download
- `GET /imports/template` → XLSX template download
- `POST /imports` multipart `account_id`, `file` → `{id,status:"UPLOADED",filename,row_count,columns:[str],sample_rows:[[...]],suggested_mapping:{"transaction_date":"Date",...}}`
- `POST /imports/{id}/preview` `{mapping:{field:column_name|null}}` fields: `transaction_date, description, counterparty, payment_mode, reference_id, category, credit, debit, amount, direction` (either `credit`+`debit` columns, or `amount`+`direction`) →
  `{valid_count,error_count,duplicate_count,truncated,rows:[{row_number,status:"valid|error|duplicate",errors:[str],data:{...},duplicates:[Duplicate candidate]}]}`
- `POST /imports/{id}/commit` `{mapping,include_duplicate_rows:[row_number]}` → `{imported,skipped_duplicates,skipped_errors,batch_id}` (valid rows only; atomic)
- `GET /imports/{id}/errors` → XLSX row-level error report
- `GET /imports-exports?type=` → paginated history `{id,type,status,filename,row_count,error_summary,created_at,user_id}`

### Audit
- `GET /audit-events?entity_type&entity_id&action&actor_user_id&date_from&date_to&page&page_size` (owner) → paginated AuditEvent.
Actions recorded: `auth.login`, `account.create|update|archive|opening_balance_change`, `category.*`, `transaction.create|update|reverse|link_evidence`, `evidence.upload|access`, `job.confirm|reject|retry`, `import.preview|commit`, `export.ledger|monthly|data`, `member.invite|update`, `workspace.update|deletion_request`.

## Client notes (bundled React app)

- Access token is kept in memory only; the rotating refresh token is stored in `localStorage` and exchanged on page load and on any `401`. The selected workspace id is stored under `atms.workspace` and sent as `X-Workspace-Id`.
- Every create/confirm/reverse/commit call sends a fresh `Idempotency-Key` generated once per dialog, so a double-click or network retry cannot post twice.
- Evidence is shown through the short-lived signed `preview_url`; the bearer token is never placed in an image URL.
- Money is only ever handled as decimal strings (`parseAmount`/`money` in `src/lib/format.ts`); the only `Number()` use is the pixel height of dashboard chart bars.
- Excel downloads are fetched with the bearer header and saved from a Blob (the endpoints are not reachable by plain links).
