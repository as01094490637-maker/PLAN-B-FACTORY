"""One-time installation into an explicitly authorized local synthetic DB only."""
from __future__ import annotations

import os
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo


def main() -> None:
    if os.environ.get("PBF_TEST_ALLOW_RESET") != "phase2-synthetic-disposable":
        raise RuntimeError("Explicit synthetic disposable fixture marker required")
    dsn = os.environ["PBF_TEST_ADMIN_DSN"]
    info = conninfo_to_dict(dsn)
    if (info.get("host"),info.get("port"),info.get("dbname")) != ("127.0.0.1","5433","plan_b_factory") or info.get("hostaddr") not in {None,"127.0.0.1"}:
        raise RuntimeError("Only the named loopback fixture database is allowed")
    password = os.environ["PBF_TEST_SYNC_PASSWORD"]
    if len(password)<32:
        raise ValueError("Use a distinct random synthetic password of 32+ characters")
    migration = Path(__file__).resolve().parents[1]/"apps/primary/recovery_sync.sql"
    with psycopg.connect(make_conninfo(dsn,hostaddr="127.0.0.1"),connect_timeout=3) as con:
        row=con.execute("SELECT mode FROM public.service_write_fence WHERE singleton=1 FOR UPDATE").fetchone()
        if row != ("NONE",):
            raise RuntimeError("Close the fixture writer before installing")
        if con.execute("SELECT 1 FROM pg_roles WHERE rolname='recovery_sync'").fetchone():
            raise RuntimeError("Refusing to modify an existing role")
        con.execute(sql.SQL("CREATE ROLE recovery_sync LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT").format(sql.Literal(password)))
        con.execute(migration.read_text(encoding="utf8"))
    print("Recovery sync role and functions installed; admission remains closed.")


if __name__ == "__main__":
    main()
