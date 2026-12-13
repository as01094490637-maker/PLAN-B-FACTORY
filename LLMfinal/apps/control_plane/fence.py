"""Dedicated local controller capability, with bounded row-lock CAS transactions."""

from __future__ import annotations

from dataclasses import dataclass

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo


class FenceError(RuntimeError):
    code = "FENCE_UNAVAILABLE"


@dataclass(frozen=True)
class FenceSnapshot:
    mode: str
    epoch: int


class FenceController:
    def __init__(self, dsn: str) -> None:
        parsed = conninfo_to_dict(dsn)
        if (
            parsed.get("host") != "127.0.0.1"
            or parsed.get("hostaddr") not in {None, "127.0.0.1"}
            or parsed.get("port") != "5433"
            or parsed.get("dbname") != "plan_b_factory"
            or parsed.get("user") != "controller_fence"
        ):
            raise ValueError("An explicit local controller_fence role DSN is required")
        self._dsn = make_conninfo(dsn, hostaddr="127.0.0.1")

    def close(self, expected_epoch: int, next_epoch: int) -> FenceSnapshot:
        if (
            type(expected_epoch) is not int
            or type(next_epoch) is not int
            or next_epoch != expected_epoch + 1
            or expected_epoch < 0
        ):
            raise ValueError("Fence close must advance one epoch")
        try:
            with psycopg.connect(
                self._dsn,
                connect_timeout=2,
                options="-c statement_timeout=2500 -c lock_timeout=2000",
            ) as connection:
                row = connection.execute(
                    "SELECT mode,epoch FROM public.service_write_fence WHERE singleton=1 FOR UPDATE"
                ).fetchone()
                if row == ("NONE", next_epoch):
                    return FenceSnapshot("NONE", next_epoch)
                if row is None or row[0] not in {"PRIMARY", "NONE"} or row[1] != expected_epoch:
                    raise FenceError("Fence epoch differs; manual inspection is required")
                changed = connection.execute(
                    "UPDATE public.service_write_fence SET mode='NONE',epoch=%s,updated_at=CURRENT_TIMESTAMP WHERE singleton=1 AND mode=%s AND epoch=%s RETURNING mode,epoch",
                    (next_epoch, row[0], expected_epoch),
                ).fetchone()
                if changed != ("NONE", next_epoch):
                    raise FenceError("Fence CAS did not close the expected epoch")
            return FenceSnapshot("NONE", next_epoch)
        except psycopg.Error as exc:
            raise FenceError("Primary fence could not be confirmed") from exc
