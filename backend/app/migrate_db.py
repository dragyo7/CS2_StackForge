from __future__ import annotations

import argparse
from sqlalchemy import func, select, text

import app.models  # noqa: F401
from app.config import normalize_database_url
from app.database import Base, build_engine
from app.migrations import run_migrations


def migrate_sqlite_to_postgres(source_url: str, target_url: str, *, overwrite: bool = False) -> dict[str, int]:
    """
    Explicit, transactional export from local SQLite (`backend/stackforge.db`) into PostgreSQL.
    Never modifies the source database.
    """
    src_norm = normalize_database_url(source_url)
    dst_norm = normalize_database_url(target_url)
    if dst_norm.startswith("sqlite") and src_norm == dst_norm:
        raise ValueError("Source and target databases cannot be identical.")

    src_engine = build_engine(src_norm)
    dst_engine = build_engine(dst_norm)
    try:
        run_migrations(dst_engine)

        copied_counts: dict[str, int] = {}
        with src_engine.connect() as src_conn:
            with dst_engine.begin() as dst_conn:
                if not overwrite:
                    existing_users = dst_conn.execute(select(func.count()).select_from(Base.metadata.tables["communities"])).scalar() or 0
                    existing_players = dst_conn.execute(select(func.count()).select_from(Base.metadata.tables["players"])).scalar() or 0
                    if existing_users > 0 or existing_players > 0:
                        raise RuntimeError(
                            "Target database already contains communities/players. Pass --overwrite to replace target tables cleanly."
                        )
                else:
                    for table in reversed(Base.metadata.sorted_tables):
                        dst_conn.execute(table.delete())

                for table in Base.metadata.sorted_tables:
                    rows = src_conn.execute(select(table)).mappings().all()
                    if rows:
                        dst_conn.execute(table.insert(), [dict(r) for r in rows])
                    copied_counts[table.name] = len(rows)

        # Verify basic connectivity after commit
        with dst_engine.connect() as chk:
            chk.execute(text("SELECT 1"))
        return copied_counts
    finally:
        src_engine.dispose()
        dst_engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Export local StackForge SQLite database into target PostgreSQL.")
    parser.add_argument("--source", default="sqlite:///./stackforge.db", help="Source SQLite database URL")
    parser.add_argument("--target", required=True, help="Target PostgreSQL database URL (Neon/Postgres)")
    parser.add_argument("--overwrite", action="store_true", help="Clear existing target rows before importing")
    args = parser.parse_args()

    counts = migrate_sqlite_to_postgres(args.source, args.target, overwrite=args.overwrite)
    total = sum(counts.values())
    print(f"Migrated {total} total rows across {len(counts)} tables:")
    for tbl, cnt in counts.items():
        if cnt:
            print(f"  - {tbl}: {cnt}")


if __name__ == "__main__":
    main()
