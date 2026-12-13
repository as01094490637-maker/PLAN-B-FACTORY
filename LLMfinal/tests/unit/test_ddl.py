"""Execute trusted SQLite drafts with synthetic data; PostgreSQL checks are static."""

import re
import sqlite3
from collections.abc import Iterator

import pytest

from packages.contracts.ddl import postgres_ddl, sqlite_ddl

pytestmark = pytest.mark.phase1

RUN = "00000000-0000-4000-8000-000000000001"
INCIDENT = "00000000-0000-4000-8000-000000000002"
REF = "00000000-0000-4000-8000-000000000003"
KEY = "00000000-0000-4000-8000-000000000004"
EVENT = "00000000-0000-4000-8000-000000000005"
OTHER_REF = "00000000-0000-4000-8000-000000000006"
OTHER_KEY = "00000000-0000-4000-8000-000000000007"
NOW = "2026-11-16T00:00:00Z"
HASH = "a" * 64
OTHER_HASH = "b" * 64


@pytest.fixture
def db() -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(":memory:")
    connection.executescript(sqlite_ddl())
    yield connection
    connection.close()


def seed_run(db: sqlite3.Connection) -> None:
    db.execute(
        """INSERT INTO recovery_runs
        (run_id, incident_id, state, state_revision, epoch)
        VALUES (?, ?, 'INCIDENT_CONFIRMED', 0, 0)""",
        (RUN, INCIDENT),
    )


def add_order(
    db: sqlite3.Connection, *, ref: str = REF, key: str = KEY, digest: str = HASH
) -> int:
    cursor = db.execute(
        """INSERT INTO fallback_orders
        (order_ref, idempotency_key, request_digest, order_digest, payload_json,
         incident_id, run_id, accepted_epoch, created_at)
        VALUES (?, ?, ?, ?, '{}', ?, ?, 0, ?)""",
        (ref, key, digest, HASH, INCIDENT, RUN, NOW),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def add_outbox(
    db: sqlite3.Connection,
    seq: int,
    *,
    event: str = EVENT,
    ref: str = REF,
    key: str = KEY,
    request_digest: str = HASH,
    order_digest: str = HASH,
) -> None:
    db.execute(
        """INSERT INTO outbox
        (event_id, aggregate_ref, idempotency_key, request_digest,
         order_digest, payload_json, source_local_seq)
        VALUES (?, ?, ?, ?, ?, '{}', ?)""",
        (event, ref, key, request_digest, order_digest, seq),
    )


def add_audit(db: sqlite3.Connection) -> None:
    db.execute(
        """INSERT INTO audit_events
        (event_id, run_id, incident_id, seq, type, actor, timestamp, boot_id,
         monotonic_ns, payload_json, prev_hash, event_hash)
        VALUES (?, ?, ?, 1, 'order_committed', 'gateway', ?, ?, 1, '{}', ?, ?)""",
        (OTHER_REF, RUN, INCIDENT, NOW, OTHER_KEY, "0" * 64, HASH),
    )


def test_sqlite_starts_closed_with_all_gateway_tables(db: sqlite3.Connection) -> None:
    assert db.execute("PRAGMA foreign_keys").fetchone() == (1,)
    assert db.execute("PRAGMA busy_timeout").fetchone() == (5000,)
    assert db.execute(
        "SELECT singleton, writer_mode, epoch, active_run_id, revision FROM admission"
    ).fetchall() == [(1, "NONE", 0, None, 0)]
    tables = {
        row[0]
        for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    assert tables >= {
        "admission",
        "inflight_primary",
        "fallback_orders",
        "outbox",
        "recovery_runs",
        "approvals",
        "audit_events",
        "workflow_commands",
    }


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE admission SET singleton = 2",
        "UPDATE admission SET writer_mode = 'BOTH'",
        "UPDATE admission SET writer_mode = 'FALLBACK'",
        "UPDATE admission SET epoch = -1",
        "UPDATE admission SET revision = -1",
        "UPDATE admission SET active_run_id = 'missing'",
        "UPDATE admission SET updated_at = NULL",
        "UPDATE admission SET epoch = 'not-an-integer'",
    ],
)
def test_admission_rejects_invalid_values(db: sqlite3.Connection, statement: str) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(statement)


def test_order_outbox_audit_share_commit(db: sqlite3.Connection) -> None:
    seed_run(db)
    db.commit()
    db.execute("BEGIN IMMEDIATE")
    seq = add_order(db)
    add_outbox(db, seq)
    add_audit(db)
    db.commit()
    assert db.execute(
        """SELECT o.order_ref, o.idempotency_key, o.request_digest,
                  b.aggregate_ref, b.idempotency_key, b.request_digest, b.source_local_seq
           FROM fallback_orders o JOIN outbox b ON o.local_seq = b.source_local_seq"""
    ).fetchall() == [(REF, KEY, HASH, REF, KEY, HASH, seq)]
    assert db.execute("SELECT run_id, event_hash FROM audit_events").fetchall() == [(RUN, HASH)]
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_failure_rolls_back_gate_order_outbox_and_audit(db: sqlite3.Connection) -> None:
    seed_run(db)
    db.commit()
    with pytest.raises(sqlite3.IntegrityError), db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE admission SET epoch = 1, revision = 1")
        seq = add_order(db)
        add_outbox(db, seq)
        add_audit(db)
        db.execute("UPDATE outbox SET attempt_count = -1")
    for table in ("fallback_orders", "outbox", "audit_events"):
        assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,)
    assert db.execute("SELECT epoch, revision FROM admission").fetchone() == (0, 0)


@pytest.mark.parametrize(
    ("ref", "key", "seq_index", "request_digest", "order_digest"),
    [
        (REF, OTHER_KEY, 0, HASH, HASH),
        (OTHER_REF, KEY, 0, HASH, HASH),
        (REF, KEY, 1, HASH, HASH),
        (REF, KEY, 0, OTHER_HASH, HASH),
        (REF, KEY, 0, HASH, OTHER_HASH),
    ],
)
def test_outbox_rejects_cross_order_binding(
    db: sqlite3.Connection,
    ref: str,
    key: str,
    seq_index: int,
    request_digest: str,
    order_digest: str,
) -> None:
    seed_run(db)
    sequences = [add_order(db), add_order(db, ref=OTHER_REF, key=OTHER_KEY)]
    with pytest.raises(sqlite3.IntegrityError):
        add_outbox(
            db,
            sequences[seq_index],
            ref=ref,
            key=key,
            request_digest=request_digest,
            order_digest=order_digest,
        )


def test_outbox_cannot_reference_absent_order(db: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        add_outbox(db, 123)


def test_order_key_is_global_and_conflicting_digest_cannot_overwrite(db: sqlite3.Connection) -> None:
    seed_run(db)
    add_order(db)
    for digest in (HASH, OTHER_HASH):
        with pytest.raises(sqlite3.IntegrityError):
            add_order(db, ref=OTHER_REF, key=KEY, digest=digest)
    assert db.execute("SELECT order_ref, request_digest FROM fallback_orders").fetchall() == [
        (REF, HASH)
    ]


@pytest.mark.parametrize("digest", ["a" * 63, "A" * 64, "g" * 64, "", "a" * 65])
def test_sqlite_rejects_non_sha256_digest(db: sqlite3.Connection, digest: str) -> None:
    seed_run(db)
    with pytest.raises(sqlite3.IntegrityError):
        add_order(db, digest=digest)


@pytest.mark.parametrize("payload", ["not-json", "[]", "null", '"text"'])
def test_sqlite_requires_object_payload(db: sqlite3.Connection, payload: str) -> None:
    seed_run(db)
    add_order(db)
    with pytest.raises((sqlite3.IntegrityError, sqlite3.OperationalError)):
        db.execute("UPDATE fallback_orders SET payload_json = ?", (payload,))


def test_order_incident_must_belong_to_run(db: sqlite3.Connection) -> None:
    seed_run(db)
    add_order(db)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE fallback_orders SET incident_id = ?", (OTHER_KEY,))


def test_synced_marker_requires_complete_receipt_mapping(db: sqlite3.Connection) -> None:
    seed_run(db)
    add_outbox(db, add_order(db))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE outbox SET synced_at = ?", (NOW,))
    db.execute(
        "UPDATE outbox SET synced_at = ?, receipt_id = ?, primary_order_ref = ?",
        (NOW, OTHER_REF, OTHER_KEY),
    )
    assert db.execute("SELECT synced_at, receipt_id, primary_order_ref FROM outbox").fetchone() == (
        NOW,
        OTHER_REF,
        OTHER_KEY,
    )


def test_outbox_reuse_and_source_deletion_are_rejected(db: sqlite3.Connection) -> None:
    seed_run(db)
    seq = add_order(db)
    add_outbox(db, seq)
    with pytest.raises(sqlite3.IntegrityError):
        add_outbox(db, seq, event=OTHER_REF)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM fallback_orders WHERE local_seq = ?", (seq,))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE outbox SET aggregate_ref = NULL")
    assert db.execute("SELECT COUNT(*) FROM fallback_orders").fetchone() == (1,)
    assert db.execute("SELECT COUNT(*) FROM outbox").fetchone() == (1,)


def test_inflight_journal_preserves_unknown_commit_and_rejects_false_completion(
    db: sqlite3.Connection,
) -> None:
    statement = """INSERT INTO inflight_primary
        (request_id, idempotency_key, request_digest, epoch, outcome, started_at)
        VALUES (?, ?, ?, 0, ?, ?)"""
    db.execute(statement, (REF, KEY, HASH, "UNKNOWN_COMMIT", NOW))
    assert db.execute("SELECT outcome, completed_at FROM inflight_primary").fetchone() == (
        "UNKNOWN_COMMIT",
        None,
    )
    for outcome in ("COMMITTED", "FAILED", "UNKNOWN"):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(statement, (OTHER_REF, KEY, HASH, outcome, NOW))
    db.execute(
        "UPDATE inflight_primary SET outcome = 'COMMITTED', completed_at = ? WHERE request_id = ?",
        (NOW, REF),
    )


def test_approval_action_binding_and_unique_revision(db: sqlite3.Connection) -> None:
    seed_run(db)
    statement = """INSERT INTO approvals
        (approval_id, run_id, action, binding, epoch, expected_revision, operator_id,
         verification_report_sha256, reconciliation_report_sha256, frozen_hwm, expires_at)
        VALUES (?, ?, ?, '{}', 0, 0, 'operator', ?, ?, ?, ?)"""
    db.execute(statement, (REF, RUN, "ACTIVATE", HASH, None, None, NOW))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(statement, (OTHER_REF, RUN, "ACTIVATE", HASH, None, None, NOW))
    for reconcile, hwm in ((None, None), (HASH, None), (None, 0)):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(statement, (OTHER_REF, RUN, "FALLBACK_RETURN", HASH, reconcile, hwm, NOW))
    db.execute(statement, (OTHER_REF, RUN, "FALLBACK_RETURN", HASH, HASH, 0, NOW))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE approvals SET frozen_hwm = 0 WHERE action = 'ACTIVATE'")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE approvals SET verification_report_sha256 = NULL")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE approvals SET run_id = 'missing'")


def test_workflow_and_audit_ids_cannot_be_reused(db: sqlite3.Connection) -> None:
    seed_run(db)
    add_audit(db)
    with pytest.raises(sqlite3.IntegrityError):
        add_audit(db)
    command_sql = """INSERT INTO workflow_commands
        (command_id, command_type, request_digest, result_json, completed_at)
        VALUES (?, 'transition', ?, '{}', ?)"""
    db.execute(command_sql, (KEY, HASH, NOW))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(command_sql, (KEY, OTHER_HASH, NOW))
    assert db.execute("SELECT request_digest FROM workflow_commands").fetchone() == (HASH,)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE workflow_commands SET command_type = 'arbitrary_sql'")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE audit_events SET monotonic_ns = -1")


def test_run_rejects_unknown_state_and_partial_freeze(db: sqlite3.Connection) -> None:
    seed_run(db)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE recovery_runs SET state = 'HEALTHY'")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE recovery_runs SET frozen_hwm = 0")
    db.execute("UPDATE recovery_runs SET frozen_hwm = 0, frozen_digest = ?", (HASH,))


def test_postgres_draft_statically_declares_fence_and_receipt_constraints() -> None:
    """Regression checks for declarations only; this is not a PostgreSQL execution test."""
    sql = re.sub(r"--[^\n]*", "", postgres_ddl())
    compact = " ".join(sql.split())
    assert "VALUES (1, 'NONE', 0, CURRENT_TIMESTAMP)" in compact
    assert "mode IN ('PRIMARY', 'NONE')" in compact
    assert "total_amount_krw BIGINT NOT NULL CHECK (total_amount_krw >= 0)" in compact
    assert "source_event_id UUID NOT NULL UNIQUE" in compact
    assert "idempotency_key UUID NOT NULL UNIQUE" in compact
    assert (
        "FOREIGN KEY (primary_order_id, idempotency_key, request_digest, order_digest) "
        "REFERENCES orders (id, idempotency_key, request_digest, order_digest)"
    ) in compact
    assert "payload_json JSONB NOT NULL CHECK (jsonb_typeof(payload_json) = 'object')" in compact
    assert not re.search(r"\bCREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\b", sql, re.IGNORECASE)
    assert "ON CONFLICT" not in sql.upper()
