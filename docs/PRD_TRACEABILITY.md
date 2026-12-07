# PRD traceability (summary)
| Area | Where implemented | Verified by |
|---|---|---|
| Auth, RBAC, isolation (FR auth, sec.) | routers/auth, deps, workspaces | test_auth, test_rbac_isolation |
| Accounts, ledger, running balance, reversal | services/ledger, transactions | test_ledger |
| Upload, validation, secure storage | services/uploads, routers/evidence | test_uploads |
| OCR + extraction + AI, review routing (7.3) | ocr/, ai/, services/pipeline | test_pipeline, test_ai |
| Mandatory verification before posting | services/jobs.confirm_job | test_pipeline, e2e |
| Duplicate detection | services/duplicates | test_duplicates, e2e |
| Dashboard, monthly reports | services/reports | test_ledger / e2e |
| Excel export/import (AC-09) | services/excel | test_excel |
| Audit log | audit.py, DB trigger | test_audit |
| UI | frontend/src | vitest (17), Playwright e2e |
