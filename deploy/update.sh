#!/usr/bin/env bash
# Zero-fuss deployment update script for AWSP on EC2.
set -euo pipefail

APP_DIR="/opt/awsp"
ENV_FILE="/etc/awsp/awsp.env"

if [[ -f "${ENV_FILE}" ]]; then
    set -a
    # shellcheck disable=SC1090
    source "${ENV_FILE}"
    set +a
fi

cd "${APP_DIR}"

echo "[1/5] Pulling latest code..."
git pull --ff-only

echo "[2/5] Updating Python dependencies..."
"${APP_DIR}/venv/bin/pip" install -r "${APP_DIR}/requirements.txt"

echo "[3/5] Checking Alembic stamp before running migrations..."
IS_STAMPED="$("${APP_DIR}/venv/bin/python" -c "
from sqlalchemy import inspect, text
import db
insp = inspect(db.engine)
if insp.has_table('alembic_version'):
    with db.engine.connect() as c:
        row = c.execute(text('SELECT version_num FROM alembic_version LIMIT 1')).fetchone()
        print('yes' if row else 'no')
else:
    print('no')
")"

if [[ "${IS_STAMPED}" == "yes" ]]; then
    "${APP_DIR}/venv/bin/alembic" upgrade head
else
    echo "Database is not stamped with Alembic yet; skipping 'alembic upgrade head' (run deploy/init_db.sh first)."
fi

echo "[4/5] Restarting awsp service..."
sudo systemctl restart awsp
sleep 2

echo "[5/5] Verifying health endpoint..."
curl -fsS http://127.0.0.1:8000/health
echo ""
