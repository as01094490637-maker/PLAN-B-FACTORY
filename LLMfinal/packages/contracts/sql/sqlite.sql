-- Phase 1 schema draft only: no migration runner, admission controller or order writer.
-- Each future connection MUST enable and read back foreign_keys and busy_timeout.
-- Persistent local databases additionally require WAL/synchronous=FULL verification.
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

CREATE TABLE recovery_runs (
    run_id TEXT PRIMARY KEY NOT NULL,
    incident_id TEXT NOT NULL UNIQUE,
    state TEXT NOT NULL CHECK (state IN (
        'INCIDENT_CONFIRMED', 'CONTEXT_READY', 'SPEC_READY', 'TESTS_READY',
        'GENERATED', 'VERIFYING', 'REJECTED', 'VERIFIED', 'AWAITING_APPROVAL',
        'FALLBACK_ACTIVE', 'PRIMARY_RECOVERED', 'DRAINING', 'SYNCING',
        'SYNC_FAILED', 'RECONCILED', 'AWAITING_FAILBACK_APPROVAL', 'CLOSED',
        'ABORTED', 'RECOVERY_REQUIRED'
    )),
    state_revision INTEGER NOT NULL CHECK (state_revision >= 0),
    epoch INTEGER NOT NULL CHECK (epoch >= 0),
    artifact_binding TEXT NOT NULL DEFAULT '{}'
        CHECK (json_valid(artifact_binding) AND json_type(artifact_binding) = 'object'),
    frozen_hwm INTEGER CHECK (frozen_hwm >= 0),
    frozen_digest TEXT CHECK (
        frozen_digest IS NULL OR
        (length(frozen_digest) = 64 AND frozen_digest NOT GLOB '*[^0-9a-f]*')
    ),
    CHECK ((frozen_hwm IS NULL) = (frozen_digest IS NULL)),
    UNIQUE (run_id, incident_id)
) STRICT;

CREATE TABLE admission (
    singleton INTEGER PRIMARY KEY NOT NULL CHECK (singleton = 1),
    writer_mode TEXT NOT NULL DEFAULT 'NONE'
        CHECK (writer_mode IN ('PRIMARY', 'NONE', 'FALLBACK')),
    epoch INTEGER NOT NULL DEFAULT 0 CHECK (epoch >= 0),
    active_run_id TEXT REFERENCES recovery_runs(run_id) ON DELETE RESTRICT,
    revision INTEGER NOT NULL DEFAULT 0 CHECK (revision >= 0),
    updated_at TEXT NOT NULL,
    CHECK (writer_mode <> 'FALLBACK' OR active_run_id IS NOT NULL)
) STRICT;

-- This seed closes a newly created database. Process restart must explicitly close
-- persisted admission again after opening; CREATE/seed alone is not a restart guard.
INSERT INTO admission (singleton, writer_mode, epoch, revision, updated_at)
VALUES (1, 'NONE', 0, 0, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));

CREATE TABLE inflight_primary (
    request_id TEXT PRIMARY KEY NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_digest TEXT NOT NULL
        CHECK (length(request_digest) = 64 AND request_digest NOT GLOB '*[^0-9a-f]*'),
    epoch INTEGER NOT NULL CHECK (epoch >= 0),
    outcome TEXT NOT NULL CHECK (outcome IN ('PENDING', 'COMMITTED', 'FAILED', 'UNKNOWN_COMMIT')),
    started_at TEXT NOT NULL,
    completed_at TEXT,
    CHECK (outcome NOT IN ('COMMITTED', 'FAILED') OR completed_at IS NOT NULL)
) STRICT;

CREATE TABLE fallback_orders (
    local_seq INTEGER PRIMARY KEY AUTOINCREMENT,
    order_ref TEXT NOT NULL UNIQUE,
    idempotency_key TEXT NOT NULL UNIQUE,
    request_digest TEXT NOT NULL
        CHECK (length(request_digest) = 64 AND request_digest NOT GLOB '*[^0-9a-f]*'),
    order_digest TEXT NOT NULL
        CHECK (length(order_digest) = 64 AND order_digest NOT GLOB '*[^0-9a-f]*'),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json) AND json_type(payload_json) = 'object'),
    incident_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    accepted_epoch INTEGER NOT NULL CHECK (accepted_epoch >= 0),
    created_at TEXT NOT NULL,
    UNIQUE (local_seq, order_ref, idempotency_key, request_digest, order_digest),
    FOREIGN KEY (run_id, incident_id)
        REFERENCES recovery_runs(run_id, incident_id) ON DELETE RESTRICT
) STRICT;

CREATE TABLE outbox (
    event_id TEXT PRIMARY KEY NOT NULL,
    aggregate_ref TEXT NOT NULL UNIQUE,
    idempotency_key TEXT NOT NULL UNIQUE,
    request_digest TEXT NOT NULL
        CHECK (length(request_digest) = 64 AND request_digest NOT GLOB '*[^0-9a-f]*'),
    order_digest TEXT NOT NULL
        CHECK (length(order_digest) = 64 AND order_digest NOT GLOB '*[^0-9a-f]*'),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json) AND json_type(payload_json) = 'object'),
    source_local_seq INTEGER NOT NULL UNIQUE CHECK (source_local_seq >= 1),
    synced_at TEXT,
    receipt_id TEXT UNIQUE,
    primary_order_ref TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    FOREIGN KEY (source_local_seq, aggregate_ref, idempotency_key, request_digest, order_digest)
        REFERENCES fallback_orders (local_seq, order_ref, idempotency_key, request_digest, order_digest)
        ON DELETE RESTRICT,
    CHECK (
        (synced_at IS NULL AND receipt_id IS NULL AND primary_order_ref IS NULL) OR
        (synced_at IS NOT NULL AND receipt_id IS NOT NULL AND primary_order_ref IS NOT NULL)
    )
) STRICT;

CREATE TABLE approvals (
    approval_id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT NOT NULL REFERENCES recovery_runs(run_id) ON DELETE RESTRICT,
    action TEXT NOT NULL CHECK (action IN ('ACTIVATE', 'FALLBACK_RETURN')),
    binding TEXT NOT NULL CHECK (json_valid(binding) AND json_type(binding) = 'object'),
    epoch INTEGER NOT NULL CHECK (epoch >= 0),
    expected_revision INTEGER NOT NULL CHECK (expected_revision >= 0),
    operator_id TEXT NOT NULL CHECK (length(operator_id) > 0),
    verification_report_sha256 TEXT NOT NULL CHECK (
        length(verification_report_sha256) = 64 AND
        verification_report_sha256 NOT GLOB '*[^0-9a-f]*'
    ),
    reconciliation_report_sha256 TEXT CHECK (
        reconciliation_report_sha256 IS NULL OR
        (length(reconciliation_report_sha256) = 64 AND
         reconciliation_report_sha256 NOT GLOB '*[^0-9a-f]*')
    ),
    frozen_hwm INTEGER CHECK (frozen_hwm >= 0),
    expires_at TEXT NOT NULL,
    consumed_at TEXT,
    UNIQUE (run_id, action, expected_revision),
    CHECK (
        (action = 'ACTIVATE' AND reconciliation_report_sha256 IS NULL AND frozen_hwm IS NULL) OR
        (action = 'FALLBACK_RETURN' AND reconciliation_report_sha256 IS NOT NULL AND frozen_hwm IS NOT NULL)
    )
) STRICT;

CREATE TABLE audit_events (
    event_id TEXT PRIMARY KEY NOT NULL,
    run_id TEXT REFERENCES recovery_runs(run_id) ON DELETE RESTRICT,
    incident_id TEXT,
    seq INTEGER NOT NULL UNIQUE CHECK (seq >= 1),
    type TEXT NOT NULL CHECK (length(type) > 0),
    actor TEXT NOT NULL CHECK (length(actor) > 0),
    timestamp TEXT NOT NULL,
    boot_id TEXT NOT NULL,
    monotonic_ns INTEGER NOT NULL CHECK (monotonic_ns >= 0),
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json) AND json_type(payload_json) = 'object'),
    prev_hash TEXT NOT NULL CHECK (length(prev_hash) = 64 AND prev_hash NOT GLOB '*[^0-9a-f]*'),
    event_hash TEXT NOT NULL CHECK (length(event_hash) = 64 AND event_hash NOT GLOB '*[^0-9a-f]*')
) STRICT;

CREATE TABLE workflow_commands (
    command_id TEXT PRIMARY KEY NOT NULL,
    command_type TEXT NOT NULL CHECK (command_type IN (
        'create_run', 'transition', 'record_approval', 'consume_approval',
        'freeze_for_sync', 'mark_synced', 'append_event'
    )),
    request_digest TEXT NOT NULL
        CHECK (length(request_digest) = 64 AND request_digest NOT GLOB '*[^0-9a-f]*'),
    result_json TEXT NOT NULL CHECK (json_valid(result_json) AND json_type(result_json) = 'object'),
    completed_at TEXT NOT NULL
) STRICT;

-- Hash recomputation, state/CAS/approval guards, immutable/append-only write APIs,
-- and the order+outbox+audit transaction belong to later trusted implementations.
-- JSON validity and FK equality do not establish semantic payload equivalence.
