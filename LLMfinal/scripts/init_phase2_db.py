"""Initialize ONLY an explicitly authorized, empty local disposable Phase 2 DB."""

from __future__ import annotations

import os

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from packages.contracts.ddl import postgres_ddl, primary_runtime_ddl


def local_fixture_dsn(dsn: str) -> str:
    info = conninfo_to_dict(dsn)
    if (info.get("host"), info.get("port"), info.get("dbname")) != (
        "127.0.0.1",
        "5433",
        "plan_b_factory",
    ) or info.get("hostaddr") not in {None, "127.0.0.1"}:
        raise RuntimeError("Only the named loopback disposable test database is allowed")
    return make_conninfo(dsn, hostaddr="127.0.0.1")


def initialize() -> None:
    if os.environ.get("PBF_TEST_ALLOW_RESET") != "phase2-synthetic-disposable":
        raise RuntimeError("Explicit disposable fixture marker required")
    dsn = local_fixture_dsn(os.environ["PBF_TEST_ADMIN_DSN"])
    credentials = {
        "primary_regular": os.environ["PBF_TEST_PRIMARY_PASSWORD"],
        "controller_fence": os.environ["PBF_TEST_FENCE_PASSWORD"],
        "gateway_fence_read": os.environ["PBF_TEST_OBSERVER_PASSWORD"],
    }
    if len(set(credentials.values())) != 3 or any(len(v) < 24 for v in credentials.values()):
        raise RuntimeError("Three distinct synthetic role passwords of at least 24 chars required")
    with psycopg.connect(dsn, connect_timeout=3) as connection:
        objects = connection.execute(
            "SELECT (SELECT count(*) FROM pg_class WHERE relnamespace='public'::regnamespace)"
            "+(SELECT count(*) FROM pg_proc WHERE pronamespace='public'::regnamespace)"
            "+(SELECT count(*) FROM pg_type WHERE typnamespace='public'::regnamespace)"
        ).fetchone()
        if objects is None or objects[0] != 0:
            raise RuntimeError("Refusing to initialize a nonempty schema")
        for role, password in credentials.items():
            if connection.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone():
                raise RuntimeError("Refusing to modify an existing role")
            connection.execute(
                sql.SQL(
                    "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT"
                ).format(sql.Identifier(role), sql.Literal(password))
            )
        connection.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        connection.execute(postgres_ddl())
        connection.execute(primary_runtime_ddl())
        connection.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC")
        connection.execute(
            "GRANT USAGE ON SCHEMA public TO primary_regular,controller_fence,gateway_fence_read"
        )
        connection.execute("GRANT SELECT ON orders,service_write_fence TO primary_regular")
        connection.execute(
            "GRANT EXECUTE ON FUNCTION public.submit_primary_order(BIGINT,JSONB) TO primary_regular"
        )
        connection.execute(
            "GRANT SELECT, UPDATE(mode,epoch,updated_at) ON service_write_fence TO controller_fence"
        )
        connection.execute("GRANT SELECT ON service_write_fence TO gateway_fence_read")
    print("phase2_disposable_schema_and_roles=INITIALIZED; fence=NONE; no runtime admission opened")


if __name__ == "__main__":
    initialize()
