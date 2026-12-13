"""Read inert Phase 1 DDL drafts; importing this module never opens a database."""

from importlib.resources import files


def sqlite_ddl() -> str:
    """Return the gateway's single-database SQLite schema draft."""
    return files("packages.contracts").joinpath("sql/sqlite.sql").read_text(encoding="utf-8")


def postgres_ddl() -> str:
    """Return the PostgreSQL 17 primary schema draft, without executing SQL."""
    return files("packages.contracts").joinpath("sql/postgres.sql").read_text(encoding="utf-8")


def primary_runtime_ddl() -> str:
    """Fixed normal writer function; only an explicit trusted installer executes it."""
    return (
        files("packages.contracts").joinpath("sql/primary_runtime.sql").read_text(encoding="utf-8")
    )
