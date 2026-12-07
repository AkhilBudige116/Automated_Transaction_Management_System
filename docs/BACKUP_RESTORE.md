# Backup & restore
`scripts/backup.sh [dir]` dumps PostgreSQL (custom format) and archives evidence files; `scripts/restore.sh <dir>` restores both (destructive, asks for confirmation). Schedule backup.sh via cron, encrypt and copy off-host, and test a restore periodically. Evidence and database must be restored from the same point in time.
