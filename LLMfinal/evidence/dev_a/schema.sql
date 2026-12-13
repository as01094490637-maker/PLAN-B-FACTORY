-- Evidence text only. Do not execute this as a migration.
CREATE TABLE original_orders (idempotency_key TEXT UNIQUE NOT NULL, payload_json TEXT NOT NULL);
