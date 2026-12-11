#!/usr/bin/env bash
# Automated PostgreSQL backup for CareerPilot production container (cron-friendly).
#
# Example crontab (daily at 03:30):
#   30 3 * * * /opt/CareerPilot/scripts/backup_pg.sh >> /var/log/careerpilot-backup.log 2>&1
set -euo pipefail

CONTAINER="${PG_CONTAINER:-careerpilot-prod-pg}"
PG_USER="${POSTGRES_USER:-careerpilot}"
PG_DB="${POSTGRES_DB:-careerpilot}"
BACKUP_DIR="${BACKUP_DIR:-$(cd "$(dirname "$0")/.." && pwd)/backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"

mkdir -p "$BACKUP_DIR"
STAMP="$(date -u +%Y%m%d-%H%M%SZ)"
OUT_FILE="${BACKUP_DIR}/careerpilot-${STAMP}.sql.gz"

echo "[$(date -Is)] Starting backup from container=${CONTAINER} db=${PG_DB}..."
docker exec "$CONTAINER" pg_dump -U "$PG_USER" -d "$PG_DB" --no-owner --no-acl \
  | gzip -9 > "$OUT_FILE"

# Verify archive integrity
gzip -t "$OUT_FILE"
SIZE="$(du -h "$OUT_FILE" | cut -f1)"
echo "[$(date -Is)] Backup verified: ${OUT_FILE} (${SIZE})"

# Prune old backups beyond retention window
find "$BACKUP_DIR" -type f -name "careerpilot-*.sql.gz" -mtime +"$RETENTION_DAYS" -delete
echo "[$(date -Is)] Retention cleanup complete (keep ${RETENTION_DAYS} days)."
