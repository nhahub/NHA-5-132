#!/usr/bin/env bash
# Configure systemd drop-in so awsp.service also writes logs to /var/log/awsp/app.log
# for Amazon CloudWatch Agent file collection.

set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
    echo "Please run with sudo: sudo bash deploy/enable_cloudwatch_logs.sh" >&2
    exit 1
fi

mkdir -p /var/log/awsp
chown ubuntu:ubuntu /var/log/awsp
chmod 755 /var/log/awsp

mkdir -p /etc/systemd/system/awsp.service.d
cat <<'EOF' > /etc/systemd/system/awsp.service.d/cloudwatch-log.conf
[Service]
StandardOutput=append:/var/log/awsp/app.log
StandardError=append:/var/log/awsp/app.log
ReadWritePaths=/opt/awsp /var/log/awsp
EOF

systemctl daemon-reload
systemctl restart awsp
echo "Configured /var/log/awsp/app.log and restarted awsp."
