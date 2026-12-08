"""Migrate data from an existing SQLite database to PostgreSQL (or another SQLAlchemy target).

Copies tables in foreign-key-safe order, converts SQLite types (Boolean, JSON, DateTime),
resets PostgreSQL sequences, and prints source vs target row counts.
"""

import argparse
import json
import os
import sys
from datetime import datetime
from typing import Any, Dict, List

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import Boolean, DateTime, JSON, MetaData, Table, create_engine, inspect, text

from app.config import settings

TABLE_ORDER = [
    "cam_status",
    "red_zone",
    "users",
    "system_settings",
    "video_sources",
    "incidents",
    "evidence_items",
    "tracking_logs",
    "audit_logs",
    "alembic_version",
]

SERIAL_TABLES = [
    "cam_status",
    "red_zone",
    "users",
    "video_sources",
    "incidents",
    "evidence_items",
    "tracking_logs",
    "audit_logs",
]


def _coerce_value(val: Any, col_type: Any) -> Any:
    if val is None:
        return None
    if isinstance(col_type, Boolean):
        if isinstance(val, bool):
            return val
        if isinstance(val, (int, float)):
            return bool(val)
        return str(val).strip().lower() in ("1", "true", "t", "yes")
    if isinstance(col_type, JSON):
        if isinstance(val, str):
            return json.loads(val)
        return val
    if isinstance(col_type, DateTime):
        if isinstance(val, datetime):
            return val
        if isinstance(val, str):
            return datetime.fromisoformat(val)
        return val
    return val


def migrate(source_sqlite: str, target_url: str, truncate: bool = False, batch_size: int = 500) -> None:
    if not os.path.exists(source_sqlite):
        raise FileNotFoundError(f"Source SQLite database not found: {source_sqlite}")

    src_engine = create_engine(f"sqlite:///{os.path.abspath(source_sqlite)}")
    dst_engine = create_engine(target_url)

    src_inspector = inspect(src_engine)
    dst_inspector = inspect(dst_engine)
    src_tables = set(src_inspector.get_table_names())
    dst_tables = set(dst_inspector.get_table_names())

    # Reflect target metadata so column types match target dialect
    dst_meta = MetaData()
    dst_meta.reflect(bind=dst_engine)

    # Check non-empty target tables before writing
    non_empty: List[str] = []
    with dst_engine.connect() as dst_conn:
        for tname in TABLE_ORDER:
            if tname in dst_tables:
                cnt = dst_conn.execute(text(f'SELECT COUNT(*) FROM "{tname}"')).scalar() or 0
                if cnt > 0:
                    non_empty.append(f"{tname} ({cnt} rows)")

    if non_empty and not truncate:
        raise RuntimeError(
            "Target database has non-empty tables: "
            + ", ".join(non_empty)
            + ". Pass --truncate to clear them first."
        )

    if truncate:
        with dst_engine.begin() as dst_conn:
            for tname in reversed(TABLE_ORDER):
                if tname in dst_tables:
                    dst_conn.execute(text(f'DELETE FROM "{tname}"'))

    counts: List[Dict[str, Any]] = []
    with src_engine.connect() as src_conn, dst_engine.begin() as dst_conn:
        for tname in TABLE_ORDER:
            if tname not in src_tables or tname not in dst_tables:
                continue

            table: Table = dst_meta.tables[tname]
            col_types = {col.name: col.type for col in table.columns}
            src_rows = src_conn.execute(text(f'SELECT * FROM "{tname}"')).mappings().all()

            batch = []
            for row in src_rows:
                converted = {
                    k: _coerce_value(v, col_types[k])
                    for k, v in row.items()
                    if k in col_types
                }
                batch.append(converted)
                if len(batch) >= batch_size:
                    dst_conn.execute(table.insert(), batch)
                    batch.clear()
            if batch:
                dst_conn.execute(table.insert(), batch)

            dst_cnt = dst_conn.execute(text(f'SELECT COUNT(*) FROM "{tname}"')).scalar() or 0
            counts.append({"table": tname, "source": len(src_rows), "target": dst_cnt})

        if not target_url.startswith("sqlite"):
            for tname in SERIAL_TABLES:
                if tname in dst_tables:
                    dst_conn.execute(
                        text(
                            f"SELECT setval(pg_get_serial_sequence('{tname}', 'id'), "
                            f"COALESCE((SELECT MAX(id) FROM \"{tname}\"), 1), "
                            f"EXISTS(SELECT 1 FROM \"{tname}\"))"
                        )
                    )

    print(f"\n{'Table':<20} {'Source':>10} {'Target':>10}")
    print("-" * 42)
    for c in counts:
        print(f"{c['table']:<20} {c['source']:>10} {c['target']:>10}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Migrate AWSP SQLite data to PostgreSQL.")
    parser.add_argument("--source", required=True, help="Path to source SQLite .db file")
    parser.add_argument(
        "--target",
        default=os.getenv("DATABASE_URL", settings.database_url),
        help="Target SQLAlchemy DATABASE_URL (defaults to DATABASE_URL env/settings)",
    )
    parser.add_argument(
        "--truncate",
        action="store_true",
        help="Clear existing rows in target tables before inserting",
    )
    args = parser.parse_args()
    migrate(args.source, args.target, truncate=args.truncate)


if __name__ == "__main__":
    main()
