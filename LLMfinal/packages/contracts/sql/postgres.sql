-- PostgreSQL 17 Phase 1 schema draft only, not an executed migration.
-- Role grants and fixed write transactions require later runtime integration tests.
-- Both regular and sync writers MUST lock service_write_fence FOR UPDATE and
-- check expected mode/epoch in the same transaction through commit.

CREATE TABLE service_write_fence (
    singleton SMALLINT PRIMARY KEY NOT NULL CHECK (singleton = 1),
    mode TEXT NOT NULL DEFAULT 'NONE' CHECK (mode IN ('PRIMARY', 'NONE')),
    epoch BIGINT NOT NULL DEFAULT 0 CHECK (epoch >= 0),
    updated_at TIMESTAMPTZ NOT NULL
);

INSERT INTO service_write_fence (singleton, mode, epoch, updated_at)
VALUES (1, 'NONE', 0, CURRENT_TIMESTAMP);

CREATE TABLE orders (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_ref UUID NOT NULL UNIQUE,
    idempotency_key UUID NOT NULL UNIQUE,
    request_digest TEXT NOT NULL CHECK (request_digest ~ '^[0-9a-f]{64}$'),
    order_digest TEXT NOT NULL CHECK (order_digest ~ '^[0-9a-f]{64}$'),
    payload_json JSONB NOT NULL CHECK (jsonb_typeof(payload_json) = 'object'),
    total_amount_krw BIGINT NOT NULL CHECK (total_amount_krw >= 0),
    source TEXT NOT NULL CHECK (source IN ('primary', 'fallback')),
    incident_id UUID,
    created_at TIMESTAMPTZ NOT NULL,
    imported_at TIMESTAMPTZ,
    UNIQUE (id, idempotency_key, request_digest, order_digest)
);

CREATE TABLE sync_receipts (
    receipt_id UUID PRIMARY KEY NOT NULL,
    source_event_id UUID NOT NULL UNIQUE,
    idempotency_key UUID NOT NULL UNIQUE,
    primary_order_id BIGINT NOT NULL,
    request_digest TEXT NOT NULL CHECK (request_digest ~ '^[0-9a-f]{64}$'),
    order_digest TEXT NOT NULL CHECK (order_digest ~ '^[0-9a-f]{64}$'),
    run_id UUID NOT NULL,
    incident_id UUID NOT NULL,
    received_at TIMESTAMPTZ NOT NULL,
    FOREIGN KEY (primary_order_id, idempotency_key, request_digest, order_digest)
        REFERENCES orders (id, idempotency_key, request_digest, order_digest)
        ON DELETE RESTRICT
);

-- No ON CONFLICT overwrite: future code must compare actual canonical payloads,
-- create-or-return an order, and commit its durable receipt in one transaction.
