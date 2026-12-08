#!/usr/bin/env bash
# Daily database backup script for AWSP.
# Reads credentials from /etc/awsp/awsp.env without printing them,
# writes compressed dumps to /var/backups/awsp/, retains 7 days,
# and optionally uploads to s3://$S3_BACKUP_BUCKET/db-backups/.

set -euo pipefail

ENV_FILE="/etc/awsp/awsp.env"
BACKUP_DIR="/var/backups/awsp"
RETENTION_DAYS=7
TIMESTAMP="$(date -u +%Y%m%d_%H%M%S)"

if [[ -f "${ENV_FILE}" ]]; then
    set -a
    # shellcheck disable=SC1090
    source "${ENV_FILE}"
    set +a
fi

: "${DATABASE_URL:?DATABASE_URL is not set}"

mkdir -p "${BACKUP_DIR}"
chmod 750 "${BACKUP_DIR}"

if [[ "${DATABASE_URL}" == sqlite* ]]; then
    # Extract path after sqlite:///
    DB_PATH="${DATABASE_URL#sqlite:///}"
    if [[ "${DB_PATH}" != /* ]]; then
        DB_PATH="/opt/awsp/${DB_PATH#./}"
    fi
    OUT_FILE="${BACKUP_DIR}/awsp_sqlite_${TIMESTAMP}.db"
    sqlite3 "${DB_PATH}" ".backup '${OUT_FILE}'"
    gzip -f "${OUT_FILE}"
    ARCHIVE_FILE="${OUT_FILE}.gz"
else
    # Convert SQLAlchemy URL (postgresql+psycopg2://...) to libpq URL (postgresql://...)
    PG_URL="${DATABASE_URL/postgresql+psycopg2:\/\//postgresql:\/\/}"
    PG_URL="${PG_URL/postgresql+psycopg:\/\//postgresql:\/\/}"
    ARCHIVE_FILE="${BACKUP_DIR}/awsp_pg_${TIMESTAMP}.sql.gz"
    pg_dump --no-owner --no-acl "${PG_URL}" | gzip -c > "${ARCHIVE_FILE}"
fi

chmod 640 "${ARCHIVE_FILE}"
echo "Backup created: ${ARCHIVE_FILE}"

# Prune backups older than RETENTION_DAYS
find "${BACKUP_DIR}" -type f -name "awsp_*.gz" -mtime +"${RETENTION_DAYS}" -delete

# Optional S3 upload if S3_BACKUP_BUCKET is configured
if [[ -n "${S3_BACKUP_BUCKET:-}" ]]; then
    if command -v aws >/dev/null 2>&1; then
        aws s3 cp "${ARCHIVE_FILE}" "s3://${S3_BACKUP_BUCKET}/db-backups/$(basename "${ARCHIVE_FILE}")" --sse AES256
        echo "Uploaded backup to s3://${S3_BACKUP_BUCKET}/db-backups/$(basename "${ARCHIVE_FILE}")"
    else
        echo "Warning: S3_BACKUP_BUCKET is set, but aws CLI is not installed." >&2
    fi
fi
