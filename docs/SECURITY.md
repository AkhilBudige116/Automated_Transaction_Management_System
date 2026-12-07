# Security
- Passwords: Argon2. Access JWT 30 min; refresh tokens rotated, stored hashed, reuse detection revokes the family. Lockout after 5 failures. Single-use reset/invite tokens.
- RBAC owner/editor/viewer + `can_export`; all queries workspace-scoped; cross-workspace access returns 404.
- Uploads: magic-byte sniffing, extension/content match, size/page/pixel limits, executable/script/PDF-JS rejection, EICAR signature, optional ClamAV, sanitized filenames, files never served from a public path; evidence is fetched through short-lived HMAC-signed links.
- API hardening: security headers, CORS allow-list, rate limits (in-process), request IDs, no stack traces to clients, secrets only from environment (`SecretStr`, never logged), PII redacted before LLM calls.
- Audit: append-only table (DB trigger blocks UPDATE/DELETE/TRUNCATE); no passwords/tokens recorded.
- Excel: formula-injection escaping, macro/zip-bomb rejection.
- Frontend: access token in memory; refresh token in localStorage (XSS would expose it, so the nginx CSP is strict; consider httpOnly cookies if your threat model requires it).
- Operator duties: HTTPS termination, strong `SECRET_KEY`, encrypted off-host backups, keep dependencies patched.
