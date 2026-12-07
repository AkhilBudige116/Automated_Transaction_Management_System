export type Role = "owner" | "editor" | "viewer";
export type Direction = "CREDIT" | "DEBIT";

export interface User { id: string; email: string; full_name: string }
export interface Membership { workspace_id: string; workspace_name: string; role: Role; can_export: boolean; base_currency: string; timezone: string }
export interface TokenResponse { access_token: string; refresh_token: string; token_type: string; expires_in: number; user: User }

export interface Account {
  id: string; name: string; account_type: string; currency: string; opening_balance: string; opening_balance_date: string;
  status: "active" | "archived"; current_balance: string; transaction_count: number; created_at: string;
}
export interface Category { id: string; name: string; type: string; parent_id: string | null; status: string }
export interface Evidence { id: string; original_name: string; mime_type: string; size_bytes: number; sha256: string; page_count: number | null; created_at: string }
export interface TxnEvidence { evidence_id: string; original_name: string; page_number: number | null }
export interface Transaction {
  id: string; account_id: string; account_name: string; transaction_date: string; transaction_date_local: string;
  transaction_time_local: string | null; time_known: boolean; amount: string; currency: string; direction: Direction;
  counterparty: string | null; payment_mode: string | null; reference_id: string | null; provider_transaction_id?: string | null; category_id: string | null;
  category_name: string | null; description: string | null; status: "POSTED" | "REVERSED"; reversal_of_id: string | null;
  reversed_by_id: string | null; source: "MANUAL" | "EVIDENCE" | "IMPORT"; import_batch_id: string | null; version: number;
  created_at: string; updated_at: string; running_balance: string | null; credit: string | null; debit: string | null;
  evidence: TxnEvidence[];
}
export interface AuditEvent {
  id: string; actor_user_id: string | null; actor_name: string | null; entity_type: string; entity_id: string | null;
  action: string; before: unknown; after: unknown; reason: string | null; created_at: string;
}
export interface DuplicateCandidate { transaction_id: string; level: "exact" | "high" | "probable" | "possible"; reasons: string[]; score: number; transaction: Transaction }
export interface Candidate {
  amount: string | null; currency: string | null; transaction_date: string | null; time_known: boolean;
  direction_candidate: "DEBIT" | "CREDIT" | "UNKNOWN"; counterparty: string | null; payment_mode: string | null;
  reference_id: string | null; provider_transaction_id?: string | null; payment_status: string | null; amount_candidates?: string[];
  evidence?: Record<string, string>; field_confidence?: Record<string, number>; warnings?: string[];
}
export interface Job {
  id: string; status: string; review_level: "ready" | "needs_review" | "manual_correction" | null; account_id: string;
  page_number: number | null; attempts: number; provider: string | null; model_version: string | null;
  error_code: string | null; error_message: string | null; created_at: string; completed_at: string | null;
  evidence: Evidence; candidate: Candidate | null; flagged_fields: string[]; validation_warnings: string[];
  duplicates: DuplicateCandidate[]; duplicate_evidence: { evidence_id: string; kind: string; original_name: string; linked_transaction_id: string | null; linked_reference_id?: string | null }[];
  suggested_category_id: string | null; transaction_id: string | null;
}
export interface Paged<T> { items: T[]; total: number; page: number; page_size: number }
export interface Notification { id: string; kind: string; title: string; message: string; job_id: string | null; read: boolean; created_at: string }
export interface MetaConfig { max_upload_mb: number; max_pdf_pages: number; allowed_extensions: string[]; allowed_mime_types: string[]; currencies: string[]; payment_modes: string[]; ocr_provider: string; ai_provider: string; auto_posting: boolean }
export interface Member { user_id: string; email: string; full_name: string; role: Role; status: string; can_export: boolean; last_login_at: string | null }
export interface WorkspaceDetail { id: string; name: string; base_currency: string; timezone: string; retention_days: number | null; evidence_retention_days: number | null; deletion_requested_at: string | null; role: Role; can_export: boolean }
