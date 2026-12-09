# AWSP – Worker Tracking & Behavioral Analytics

FastAPI + YOLOv8 backend and web dashboard for factory worker tracking, restricted-zone intrusion detection, inactivity/loitering alerts, and incident evidence management.

## Local Development

```bash
python -m venv venv
# Windows: venv\Scripts\activate  |  Linux/macOS: source venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-dev.txt
uvicorn main:app --reload
```

Open `http://127.0.0.1:8000/dashboard`. With no extra environment variables, the app runs in `APP_ENV=local` using SQLite (`awsp_factory.db`) and local disk storage (`evidence_files/`, `uploaded_videos/`).

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `APP_ENV` | `local` | `local` or `production` (enables strict startup validation & secure cookies) |
| `LOG_LEVEL` | `INFO` | Python logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `DATABASE_URL` | `sqlite:///./awsp_factory.db` | SQLAlchemy URL (use `postgresql+psycopg2://...` in production) |
| `STORAGE_BACKEND` | `local` | `local` (EBS/disk) or `s3` (evidence images/clips only; videos stay local) |
| `EVIDENCE_DIR` | `evidence_files` | Relative directory for local evidence storage |
| `UPLOADED_VIDEOS_DIR` | `uploaded_videos` | Relative directory for uploaded video files |
| `S3_BUCKET` | `""` | S3 bucket name when `STORAGE_BACKEND=s3` |
| `S3_PREFIX` | `evidence/` | Key prefix inside `S3_BUCKET` |
| `AWS_REGION` | `""` | Optional AWS region for `boto3` |
| `CORS_ORIGINS` | `""` | Comma-separated allowed origins in non-local mode (e.g. `https://example.com`) |
| `COOKIE_SECURE` | `true` (non-local) | Override `Secure` flag on auth cookies |
| `ADMIN_USERNAME` | `admin` | Default Owner account username |
| `ADMIN_PASSWORD_HASH` | `""` | PBKDF2-SHA256 hash (`scripts/make_password_hash.py`) |
| `JWT_SECRET` | `""` | Secret key for JWT signing (min 32 chars in production) |
| `JWT_EXPIRE_MINUTES` | `480` | Session/JWT expiration in minutes |
| `YOLO_MODEL_PATH` | `models/yolov8n.pt` or `yolov8n.pt` | Path to YOLOv8 weights |

## Single-Worker Constraint

Uvicorn **must** run with `--workers 1`. Both the YOLOv8/ByteTrack video stream state (`ai_service.py`) and the per-IP login rate limiter (`app/auth.py`) are held in process memory.

## Deploy on AWS (EC2 Ubuntu 24.04 + RDS PostgreSQL + Nginx)

Run the deployment scripts in this exact order on the EC2 instance:

1. **Clone & bootstrap EC2** (installs Python 3.12, CPU PyTorch, requirements, YOLOv8n, Nginx, systemd unit, 2 GB swap):
   ```bash
   git clone <repo-url> awsp && cd awsp
   sudo bash deploy/setup_ec2.sh
   ```
2. **Generate production secrets**:
   ```bash
   cd /opt/awsp
   ./venv/bin/python scripts/make_password_hash.py
   ./venv/bin/python scripts/make_password_hash.py --gen-jwt
   ```
3. **Configure environment & domain**:
   - Edit `/etc/awsp/awsp.env` (set `DATABASE_URL`, `ADMIN_PASSWORD_HASH='...'` in **single quotes** because of `$` in the hash, `JWT_SECRET`, `CORS_ORIGINS`, optional `S3_BUCKET`).
   - Replace `YOUR_DOMAIN` in `/etc/nginx/sites-available/awsp` and run `sudo nginx -t && sudo systemctl reload nginx`.
4. **Initialize PostgreSQL schema** (runs `create_all` and `alembic stamp head`):
   ```bash
   sudo bash /opt/awsp/deploy/init_db.sh
   ```
   *(Optional)* Migrate existing SQLite data (`--truncate` is required because `init_db.sh` stamps `alembic_version`), then rotate the migrated admin password:
   ```bash
   /opt/awsp/venv/bin/python /opt/awsp/scripts/migrate_sqlite_to_postgres.py --source /path/to/awsp_factory.db --truncate
   /opt/awsp/venv/bin/python /opt/awsp/scripts/set_owner_password.py
   ```
5. **Start service & enable HTTPS**:
   ```bash
   sudo systemctl start awsp
   curl -fsS http://127.0.0.1:8000/health
   sudo certbot --nginx -d YOUR_DOMAIN
   ```
6. **Optional backups & CloudWatch**:
   - Daily DB backup: `deploy/backup.sh` + `deploy/awsp-backup.cron`
   - CloudWatch Agent: `deploy/cloudwatch-agent.json` + `sudo bash deploy/enable_cloudwatch_logs.sh`
   - Future updates: `bash /opt/awsp/deploy/update.sh`
