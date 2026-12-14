"""Trusted primary persistence through a fixed, fenced PostgreSQL function."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Protocol
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from packages.contracts.models import CanonicalOrderRequest, CatalogSnapshot, StoredOrder
from packages.contracts.ordering import (
    build_stored_order,
    request_digest,
    validate_primary_rules,
    verify_stored_order,
)


class PrimaryError(Exception):
    """Safe public failure, without SQL, DSNs or request contents."""

    def __init__(
        self, code: str, message: str, status_code: int = 503, retryable: bool = True
    ) -> None:
        super().__init__(message)
        self.code, self.message, self.status_code, self.retryable = (
            code,
            message,
            status_code,
            retryable,
        )


class OrderRepository(Protocol):
    def ready(self) -> bool: ...
    def submit(
        self, request: CanonicalOrderRequest, key: UUID, epoch: int
    ) -> tuple[StoredOrder, bool]: ...
    def get(self, order_ref: UUID) -> StoredOrder | None: ...


def _parse_stored(payload: object) -> StoredOrder:
    try:
        order = StoredOrder.model_validate_json(json.dumps(payload))
        verify_stored_order(order)
        return order
    except (ValueError, TypeError) as error:
        raise PrimaryError("DATA_INTEGRITY_ERROR", "Stored order validation failed") from error


def _verified_row(row: Mapping[str, object]) -> StoredOrder:
    order = _parse_stored(row["payload_json"])
    checks = {
        "order_ref": order.order_ref,
        "idempotency_key": order.idempotency_key,
        "request_digest": order.request_digest,
        "order_digest": order.order_digest,
        "total_amount_krw": order.total_amount_krw,
        "source": order.source,
    }
    if any(row[name] != value for name, value in checks.items()):
        raise PrimaryError("DATA_INTEGRITY_ERROR", "Stored order metadata mismatch")
    return order


_ORDER_COLUMNS = (
    "payload_json,order_ref,idempotency_key,request_digest,order_digest,total_amount_krw,source"
)


class PrimaryRepository:
    """Normal submissions hold the fence row lock until durable commit."""

    def __init__(self, dsn: str, catalog: CatalogSnapshot, profile: str = "dev_a") -> None:
        self._dsn, self.catalog, self.profile = dsn, catalog, profile

    def ready(self) -> bool:
        try:
            with psycopg.connect(
                self._dsn,
                connect_timeout=2,
                options="-c statement_timeout=2000 -c lock_timeout=1000",
            ) as connection:
                row = connection.execute(
                    "SELECT mode,epoch,to_regclass('public.orders') IS NOT NULL,"
                    "to_regclass('public.sync_receipts') IS NOT NULL,"
                    "has_function_privilege(current_user,'public.submit_primary_order(bigint,jsonb)','EXECUTE') "
                    "FROM public.service_write_fence WHERE singleton=1"
                ).fetchone()
                return bool(row and row[0] in {"PRIMARY", "NONE"} and row[1] >= 0 and all(row[2:]))
        except (psycopg.Error, TypeError, ValueError):
            return False

    def submit(
        self, request: CanonicalOrderRequest, key: UUID, epoch: int
    ) -> tuple[StoredOrder, bool]:
        if isinstance(epoch, bool) or not isinstance(epoch, int) or not 0 <= epoch <= 2**63 - 1:
            raise PrimaryError("INVALID_EPOCH", "Invalid write epoch", 422, False)
        digest = request_digest(request)
        try:
            with psycopg.connect(
                self._dsn,
                row_factory=dict_row,
                connect_timeout=2,
                options="-c statement_timeout=3000 -c lock_timeout=2000",
            ) as connection:
                # Replay an immutable saved catalog decision. The function still
                # checks the live fence, including on an identical retry.
                existing = connection.execute(
                    f"SELECT {_ORDER_COLUMNS} FROM public.orders WHERE idempotency_key=%s", (key,)
                ).fetchone()
                if existing:
                    proposed = _verified_row(existing)
                    if proposed.request_digest != digest:
                        raise PrimaryError(
                            "IDEMPOTENCY_CONFLICT",
                            "Key was used for a different request",
                            409,
                            False,
                        )
                    # The SQL writer accepts only a primary-shaped proposal, even
                    # for a replay. Imported fallback rows retain their original
                    # provenance; only this transient input is normalized.
                    if proposed.source == "fallback":
                        proposed = StoredOrder.model_validate_json(
                            proposed.model_copy(update={
                                "source": "primary", "incident_id": None,
                                "source_local_seq": None,
                            }).model_dump_json()
                        )
                        verify_stored_order(proposed)
                else:
                    proposed = build_stored_order(request, key, self.catalog)
                    validate_primary_rules(request, self.profile, proposed.total_amount_krw)
                row = connection.execute(
                    "SELECT payload_json,replayed FROM public.submit_primary_order(%s,%s)",
                    (epoch, Jsonb(proposed.model_dump(mode="json"))),
                ).fetchone()
                if row is None:
                    raise PrimaryError(
                        "DATA_INTEGRITY_ERROR", "Order persistence returned no result"
                    )
                result = _parse_stored(row["payload_json"])
                if result.idempotency_key != key or result.request_digest != digest:
                    raise PrimaryError("DATA_INTEGRITY_ERROR", "Order result binding mismatch")
                replayed = row["replayed"]
                if type(replayed) is not bool:
                    raise PrimaryError("DATA_INTEGRITY_ERROR", "Invalid persistence response")
            # Connection context has committed before any successful response.
            return result, replayed
        except psycopg.Error as error:
            if error.sqlstate == "PBF01":
                raise PrimaryError("FENCE_CLOSED", "Primary writes are closed") from error
            if error.sqlstate == "PBF02":
                raise PrimaryError(
                    "IDEMPOTENCY_CONFLICT", "Key was used for a different request", 409, False
                ) from error
            raise PrimaryError("PRIMARY_UNAVAILABLE", "Primary database is unavailable") from error

    def get(self, order_ref: UUID) -> StoredOrder | None:
        try:
            with psycopg.connect(
                self._dsn,
                row_factory=dict_row,
                connect_timeout=2,
                options="-c statement_timeout=2000 -c lock_timeout=1000",
            ) as connection:
                row = connection.execute(
                    f"SELECT {_ORDER_COLUMNS} FROM public.orders WHERE order_ref=%s", (order_ref,)
                ).fetchone()
                return _verified_row(row) if row else None
        except psycopg.Error as error:
            raise PrimaryError("PRIMARY_UNAVAILABLE", "Primary database is unavailable") from error
