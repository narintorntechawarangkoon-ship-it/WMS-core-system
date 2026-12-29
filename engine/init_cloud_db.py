from __future__ import annotations

import argparse
from typing import Dict, Optional

from sqlmodel import Session

from engine.database import create_db_engine, get_database_url, init_db
from engine.seed import seed_data


def initialize_cloud_database(database_url: Optional[str] = None) -> Dict[str, int]:
    resolved_url = get_database_url(database_url)
    db_engine = create_db_engine(resolved_url)
    try:
        init_db(db_engine)
        with Session(db_engine) as session:
            return seed_data(session)
    finally:
        db_engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Idempotently initialize tables and seed data for WMS Cloud PostgreSQL/SQLite DB."
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="Optional database URL override (defaults to DATABASE_URL env var or .streamlit/secrets.toml)",
    )
    args = parser.parse_args()
    result = initialize_cloud_database(args.database_url)
    print(f"[Cloud DB Init OK] {result}")


if __name__ == "__main__":
    main()
