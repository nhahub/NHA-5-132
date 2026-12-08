#!/usr/bin/env bash
# Idempotent EC2 (Ubuntu 24.04) bootstrap script for AWSP.
# Usage:
#   git clone <repo-url> awsp && cd awsp
#   sudo bash deploy/setup_ec2.sh

set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
    echo "Please run this script with sudo: sudo bash deploy/setup_ec2.sh" >&2
    exit 1
fi

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR="/opt/awsp"
APP_USER="ubuntu"

echo "[1/7] Installing system packages..."
apt-get update -y
apt-get install -y \
    python3-venv \
    python3-pip \
    python3-dev \
    build-essential \
    nginx \
    git \
    libgl1 \
    libglib2.0-0 \
    postgresql-client \
    sqlite3 \
    certbot \
    python3-certbot-nginx \
    unzip \
    curl

echo "[2/7] Preparing ${APP_DIR}..."
if [[ "${REPO_DIR}" != "${APP_DIR}" ]]; then
    if [[ ! -d "${APP_DIR}" ]]; then
        mkdir -p "${APP_DIR}"
        cp -a "${REPO_DIR}/." "${APP_DIR}/"
    else
        echo "Directory ${APP_DIR} already exists; keeping existing files."
    fi
fi
chown -R "${APP_USER}:${APP_USER}" "${APP_DIR}"
mkdir -p "${APP_DIR}/evidence_files" "${APP_DIR}/uploaded_videos" "${APP_DIR}/models"
chown -R "${APP_USER}:${APP_USER}" "${APP_DIR}/evidence_files" "${APP_DIR}/uploaded_videos" "${APP_DIR}/models"

echo "[3/7] Creating Python virtual environment and installing dependencies..."
if [[ ! -d "${APP_DIR}/venv" ]]; then
    sudo -u "${APP_USER}" python3 -m venv "${APP_DIR}/venv"
fi
sudo -u "${APP_USER}" "${APP_DIR}/venv/bin/pip" install --upgrade pip
sudo -u "${APP_USER}" "${APP_DIR}/venv/bin/pip" install torch torchvision --index-url https://download.pytorch.org/whl/cpu
sudo -u "${APP_USER}" "${APP_DIR}/venv/bin/pip" install -r "${APP_DIR}/requirements.txt"

echo "[4/7] Downloading and verifying YOLOv8n model..."
MODEL_DEST="${APP_DIR}/models/yolov8n.pt"
if [[ ! -f "${MODEL_DEST}" ]]; then
    sudo -u "${APP_USER}" curl -fsSL \
        "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolov8n.pt" \
        -o "${MODEL_DEST}"
fi
sudo -u "${APP_USER}" "${APP_DIR}/venv/bin/python" -c "from ultralytics import YOLO; YOLO('${MODEL_DEST}'); print('YOLOv8n loaded OK')"

echo "[5/7] Setting up /etc/awsp/awsp.env..."
mkdir -p /etc/awsp
chown root:"${APP_USER}" /etc/awsp
chmod 750 /etc/awsp
if [[ ! -f /etc/awsp/awsp.env ]]; then
    cp "${APP_DIR}/deploy/.env.aws.example" /etc/awsp/awsp.env
    chown root:"${APP_USER}" /etc/awsp/awsp.env
    chmod 640 /etc/awsp/awsp.env
fi

echo "[6/7] Installing systemd unit and Nginx site..."
cp "${APP_DIR}/deploy/awsp.service" /etc/systemd/system/awsp.service
systemctl daemon-reload
systemctl enable awsp

cp "${APP_DIR}/deploy/nginx-awsp.conf" /etc/nginx/sites-available/awsp
ln -sfn /etc/nginx/sites-available/awsp /etc/nginx/sites-enabled/awsp
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl enable nginx
systemctl reload nginx

echo "[7/7] Checking swap space..."
if ! swapon --show | grep -q '/swapfile'; then
    if [[ ! -f /swapfile ]]; then
        fallocate -l 2G /swapfile
        chmod 600 /swapfile
        mkswap /swapfile
    fi
    swapon /swapfile
    if ! grep -q '^/swapfile ' /etc/fstab; then
        echo '/swapfile none swap sw 0 0' >> /etc/fstab
    fi
fi

echo ""
echo "================================================================="
echo "AWSP EC2 setup complete!"
echo "Next steps:"
echo "  1. Generate admin password hash & JWT secret:"
echo "       cd ${APP_DIR} && ./venv/bin/python scripts/make_password_hash.py"
echo "       cd ${APP_DIR} && ./venv/bin/python scripts/make_password_hash.py --gen-jwt"
echo "  2. Edit /etc/awsp/awsp.env (DATABASE_URL, ADMIN_PASSWORD_HASH, JWT_SECRET, CORS_ORIGINS)."
echo "  3. Update server_name in /etc/nginx/sites-available/awsp and reload nginx."
echo "  4. Initialize PostgreSQL schema: sudo bash ${APP_DIR}/deploy/init_db.sh"
echo "  5. Start the service: sudo systemctl start awsp && curl -fsS http://127.0.0.1:8000/health"
echo "  6. Enable HTTPS: sudo certbot --nginx -d YOUR_DOMAIN"
echo "================================================================="
