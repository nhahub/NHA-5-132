"""Idempotent database initialization script for AWSP.

Creates all tables via SQLAlchemy metadata and stamps Alembic to 'head'
if the alembic_version table is missing or empty.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from app.config import BASE_DIR
import db


def main() -> None:
    db.Base.metadata.create_all(bind=db.engine)

    inspector = inspect(db.engine)
    has_alembic = inspector.has_table("alembic_version")
    stamped = False
    if has_alembic:
        with db.engine.connect() as conn:
            row = conn.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).fetchone()
            stamped = row is not None

    if not stamped:
        alembic_cfg = Config(os.path.join(BASE_DIR, "alembic.ini"))
        command.stamp(alembic_cfg, "head")
        print("Alembic stamped to head.")
    else:
        print("Alembic already stamped; skipping stamp.")

    inspector = inspect(db.engine)
    tables = sorted(inspector.get_table_names())
    print("\nDatabase tables and row counts:")
    with db.engine.connect() as conn:
        for table in tables:
            count = conn.execute(text(f'SELECT COUNT(*) FROM "{table}"')).scalar()
            print(f"  {table}: {count}")


if __name__ == "__main__":
    main()
