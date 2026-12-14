"""Explicit synthetic HTTP test of an already-approved LIVE fallback service.

No activation, no state injection, no fake generated output. A failure stops the
script; previous successful orders are intentionally preserved.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import UUID, uuid4


def call(port: int, path: str, body: dict[str, object] | None = None,
         key: UUID | None = None) -> tuple[int, dict[str, object]]:
    headers = {"Content-Type": "application/json"} if body is not None else {}
    if key is not None:
        headers["Idempotency-Key"] = str(key)
    request = Request(f"http://127.0.0.1:{port}{path}", headers=headers,
                      data=json.dumps(body).encode() if body is not None else None)
    try:
        with urlopen(request, timeout=120) as response:
            return response.status, json.loads(response.read(262144))
    except HTTPError as error:
        return error.code, json.loads(error.read(262144))


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18000)
    parser.add_argument("--pack", choices=["dev_a", "dev_b"], required=True)
    parser.add_argument("--sqlite", type=Path, required=True,
                        help="Actual local gateway database path (read-only inspection)")
    parser.add_argument("--run-id", type=UUID, required=True)
    args = parser.parse_args()
    code, ready = call(args.port, "/health/ready")
    require(code == 200 and ready.get("mode") == "FALLBACK", "An approved FALLBACK must be active")
    code, catalog = call(args.port, "/api/catalog")
    require(code == 200 and catalog.get("catalog_version") == args.pack + "_v1", "Unexpected catalog")
    path = args.sqlite.resolve(strict=True)
    uri = path.as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as con:
        admission = con.execute("SELECT writer_mode,active_run_id FROM admission WHERE singleton=1").fetchone()
        require(admission == ("FALLBACK", str(args.run_id)), "SQLite active incident differs")
    results: list[dict[str, object]] = []
    for index in range(1, 6):
        key = uuid4()
        product = "rice" if args.pack == "dev_a" else "coffee"
        fields = {"pickup_time": "12:30" if args.pack == "dev_a" else None,
                  "table_number": index if args.pack == "dev_b" else None,
                  "allergy_memo": None}
        body = {"schema_version": "1.0", "catalog_version": catalog["catalog_version"],
                "items": [{"product_id": product, "quantity": 1}],
                "customer_alias": f"synthetic-{index}", "fields": fields}
        code, result = call(args.port, "/api/orders", body, key)
        require(code == 201 and result.get("status") == "accepted" and result.get("replayed") is False,
                f"Order {index} not accepted: HTTP {code}, {result}")
        require(result.get("idempotency_key") == str(key), "Wrong order key")
        order_ref = str(UUID(str(result["order_ref"])))
        code, read = call(args.port, f"/api/orders/{order_ref}", key=key)
        require(code == 200 and read.get("order_ref") == order_ref, "Saved order lookup failed")
        if index == 1:
            code, replay = call(args.port, "/api/orders", body, key)
            require(code == 200 and replay.get("replayed") is True and replay.get("order_ref") == order_ref,
                    "Identical retry did not return the original order")
            changed = {**body, "customer_alias": "synthetic-different"}
            code, conflict = call(args.port, "/api/orders", changed, key)
            require(code == 409 and conflict.get("code") == "IDEMPOTENCY_CONFLICT",
                    f"Changed-body retry was not rejected: HTTP {code}, {conflict}")
        results.append({"idempotency_key": str(key), "order_ref": order_ref})
        print(f"HTTP order {index}/5 accepted: {order_ref}", flush=True)
    with sqlite3.connect(uri, uri=True) as con:
        for result in results:
            rows = con.execute("SELECT f.order_ref,f.payload_json,o.payload_json FROM fallback_orders f "
                               "JOIN outbox o ON o.source_local_seq=f.local_seq "
                               "WHERE f.run_id=? AND f.idempotency_key=?",
                               (str(args.run_id), result["idempotency_key"])).fetchall()
            require(len(rows) == 1 and rows[0][0] == result["order_ref"] and rows[0][1] == rows[0][2],
                    "Order/outbox pair missing or inconsistent")
    print(json.dumps({"scope": "real_http_fallback_synthetic_orders", "orders": results,
                      "replay": "pass", "changed_body": "pass", "sqlite_outbox_pairs": 5}))


if __name__ == "__main__":
    main()
