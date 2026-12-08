#!/usr/bin/env bash
# Wrapper to initialize the production database using /etc/awsp/awsp.env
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
exec "${APP_DIR}/venv/bin/python" "${APP_DIR}/scripts/init_db.py"
