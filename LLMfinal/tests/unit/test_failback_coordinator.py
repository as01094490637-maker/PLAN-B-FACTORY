"""Local SQLite transaction integration with simulated external DB effects.

These tests do NOT launch Docker, PostgreSQL, or Ollama.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID, uuid4

import pytest

from apps.gateway.failback import FailbackBlocked, FailbackCoordinator, _digest


class FixtureStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._transition_lock = threading.Lock()
        self._condition = threading.RLock()
        self._active: set[str] = set()
        with self._connect() as con:
            con.executescript("""
            CREATE TABLE recovery_runs(run_id TEXT PRIMARY KEY, incident_id TEXT, state TEXT,
                state_revision INTEGER, epoch INTEGER, artifact_binding TEXT, frozen_hwm INTEGER, frozen_digest TEXT);
            CREATE TABLE admission(singleton INTEGER PRIMARY KEY,writer_mode TEXT,epoch INTEGER,active_run_id TEXT,revision INTEGER,updated_at TEXT);
            CREATE TABLE inflight_primary(outcome TEXT);
            CREATE TABLE fallback_orders(local_seq INTEGER PRIMARY KEY,run_id TEXT);
            CREATE TABLE outbox(event_id TEXT,receipt_id TEXT,primary_order_ref TEXT,synced_at TEXT,source_local_seq INTEGER);
            CREATE TABLE approvals(approval_id TEXT PRIMARY KEY,run_id TEXT,action TEXT,binding TEXT,epoch INTEGER,expected_revision INTEGER,
                operator_id TEXT,verification_report_sha256 TEXT,reconciliation_report_sha256 TEXT,frozen_hwm INTEGER,expires_at TEXT,consumed_at TEXT,
                UNIQUE(run_id,action,expected_revision));
            CREATE TABLE audit_events(kind TEXT,payload TEXT);
            """)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.path, isolation_level=None)
        con.row_factory = sqlite3.Row
        try:
            yield con
        finally:
            if con.in_transaction:
                con.rollback()
            con.close()

    def _require_started(self) -> None:
        pass

    def _require_closed_drained(self, con: sqlite3.Connection, active: set[str]) -> sqlite3.Row:
        row = con.execute("SELECT * FROM admission").fetchone()
        if row["writer_mode"] != "NONE" or active:
            raise FailbackBlocked("Admission is not closed and drained")
        return cast(sqlite3.Row, row)

    def _audit(self, con: sqlite3.Connection, kind: str, payload: dict[str, object], **_: object) -> None:
        con.execute("INSERT INTO audit_events VALUES (?,?)", (kind, json.dumps(payload)))


class FixtureRuntime:
    def __init__(self, path: Path) -> None:
        self.store = FixtureStore(path)
        self.operation_lock = threading.RLock()
        self.importer = self
        self.run, self.incident, self.event = uuid4(), uuid4(), uuid4()
        self.receipts = {self.event: (uuid4(), uuid4())}
        self.mode, self.epoch = "NONE", 2
        self.ready = True
        self.fail_after_open = False
        self.fail_completion = False
        self.events = [SimpleNamespace(event_id=self.event, source_local_seq=1)]
        self.reopen_calls = 0
        with self.store._connect() as con:
            con.execute("INSERT INTO recovery_runs VALUES (?,?,'AWAITING_FAILBACK_APPROVAL',8,2,?,1,?)",
                (str(self.run), str(self.incident), json.dumps({"verification_report_sha256":"a"*64}), self.digest(self.events)))
            con.execute("INSERT INTO admission VALUES(1,'NONE',2,?,1,'')", (str(self.run),))
            con.execute("INSERT INTO fallback_orders VALUES(1,?)", (str(self.run),))
            con.execute("INSERT INTO outbox VALUES(?,?,?,'synced',1)", (str(self.event), *(str(x) for x in self.receipts[self.event])))

    def _run(self, con: sqlite3.Connection, run_id: UUID, revision: int | None = None) -> sqlite3.Row:
        row = con.execute("SELECT * FROM recovery_runs WHERE run_id=?", (str(run_id),)).fetchone()
        if row is None or (revision is not None and row["state_revision"] != revision):
            raise FailbackBlocked("Stale revision")
        return cast(sqlite3.Row, row)

    def _admission(self, con: sqlite3.Connection) -> sqlite3.Row:
        return cast(sqlite3.Row, con.execute("SELECT * FROM admission").fetchone())

    def _fenced(self, epoch: int) -> None:
        if self.fence() != ("NONE", epoch):
            raise FailbackBlocked("Fence is not closed")

    def fence(self) -> tuple[str, int]:
        return self.mode, self.epoch

    def verify_exact(self, *_: object) -> dict[UUID, tuple[UUID, UUID]]:
        return self.receipts.copy()

    def _step(self, con: sqlite3.Connection, row: sqlite3.Row, target: str, **guards: bool) -> None:
        assert target == "CLOSED" and set(guards) == {"failback_approved", "bindings_match", "sync_exact", "unknown_intents_resolved", "primary_open_observed"} and all(guards.values())
        con.execute("UPDATE recovery_runs SET state='CLOSED',state_revision=state_revision+1 WHERE run_id=?", (row["run_id"],))
        if self.fail_completion:
            raise RuntimeError("SQLite commit failure simulation")

    def reopen(self, epoch: int) -> None:
        # The actual SQLite intent must have committed before the remote effect.
        with self.store._connect() as con:
            assert con.execute("SELECT count(*) FROM audit_events WHERE kind='failback_intent'").fetchone()[0] == 1
            assert con.execute("SELECT consumed_at FROM approvals").fetchone()[0]
            assert self._admission(con)["writer_mode"] == "NONE"
        assert self.fence() == ("NONE", epoch)
        self.mode, self.epoch = "PRIMARY", epoch+1
        self.reopen_calls += 1
        if self.fail_after_open:
            raise RuntimeError("Lost PostgreSQL acknowledgement")

    @staticmethod
    def digest(events: list[Any]) -> str:
        return _digest([(str(e.event_id), e.source_local_seq) for e in events])

    def coordinator(self) -> FailbackCoordinator:
        return FailbackCoordinator(cast(Any,self), self.reopen, lambda:self.ready,
            events_reader=lambda con, run:self.events, snapshot_digest=self.digest)

    def state(self) -> tuple[str,str,int]:
        with self.store._connect() as con:
            r,a=self._run(con,self.run),self._admission(con)
            return r["state"],a["writer_mode"],a["epoch"]


@pytest.fixture
def fx(tmp_path: Path) -> FixtureRuntime:
    return FixtureRuntime(tmp_path / "fixture.sqlite")


def approval(fx: FixtureRuntime) -> UUID:
    return UUID(str(fx.coordinator().prepare(fx.run,8)["approval_id"]))


def test_exact_return_commits_both_states(fx: FixtureRuntime) -> None:
    a=approval(fx)
    result=fx.coordinator().complete(fx.run,a,8)
    assert result["writer_mode"] == "PRIMARY"
    assert fx.state() == ("CLOSED","PRIMARY",3) and fx.fence()==("PRIMARY",3)
    assert fx.reopen_calls==1


def test_no_approval_no_open(fx: FixtureRuntime) -> None:
    with pytest.raises(FailbackBlocked, match="approval"):
        fx.coordinator().complete(fx.run,uuid4(),8)
    assert fx.state()==("AWAITING_FAILBACK_APPROVAL","NONE",2) and fx.reopen_calls==0


def test_mismatched_receipt_blocks_return(fx: FixtureRuntime) -> None:
    a=approval(fx)
    fx.receipts[fx.event]=(uuid4(),uuid4())
    with pytest.raises(FailbackBlocked,match="receipt or business"):
        fx.coordinator().complete(fx.run,a,8)
    assert fx.reopen_calls==0


def test_unresolved_intents_block_return(fx: FixtureRuntime) -> None:
    with fx.store._connect() as con:
        con.execute("INSERT INTO inflight_primary VALUES('UNKNOWN_COMMIT')")
    with pytest.raises(FailbackBlocked,match="unresolved"):
        approval(fx)
    assert fx.reopen_calls==0


def test_expired_approval_blocks_and_renews(fx: FixtureRuntime) -> None:
    a=approval(fx)
    with fx.store._connect() as con:
        con.execute("UPDATE approvals SET expires_at='2000-01-01T00:00:00+00:00'")
    with pytest.raises(FailbackBlocked,match="expired"):
        fx.coordinator().complete(fx.run,a,8)
    renewed=fx.coordinator().prepare(fx.run,8)
    assert renewed["expected_revision"]==9 and renewed["approval_id"]!=str(a)
    assert fx.reopen_calls==0


def test_duplicate_approval_cannot_reopen_twice(fx: FixtureRuntime) -> None:
    a=approval(fx)
    fx.coordinator().complete(fx.run,a,8)
    with pytest.raises(FailbackBlocked):
        fx.coordinator().complete(fx.run,a,8)
    assert fx.reopen_calls==1


def test_lost_postgres_ack_keeps_gateway_closed(fx: FixtureRuntime) -> None:
    a=approval(fx)
    fx.fail_after_open=True
    with pytest.raises(RuntimeError,match="Lost PostgreSQL"):
        fx.coordinator().complete(fx.run,a,8)
    assert fx.state()==("AWAITING_FAILBACK_APPROVAL","NONE",2)
    with pytest.raises(FailbackBlocked):
        fx.coordinator().complete(fx.run,a,8)
    assert fx.reopen_calls==1


def test_failed_sqlite_completion_rolls_back(fx: FixtureRuntime) -> None:
    a=approval(fx)
    fx.fail_completion=True
    with pytest.raises(RuntimeError,match="SQLite commit"):
        fx.coordinator().complete(fx.run,a,8)
    assert fx.state()==("AWAITING_FAILBACK_APPROVAL","NONE",2)


def test_missing_receipt_blocks_return(fx: FixtureRuntime) -> None:
    with fx.store._connect() as con:
        con.execute("UPDATE outbox SET receipt_id=NULL")
    with pytest.raises(FailbackBlocked, match="Missing durable"):
        approval(fx)
    assert fx.reopen_calls==0


def test_unready_primary_blocks_approval(fx: FixtureRuntime) -> None:
    fx.ready = False
    with pytest.raises(FailbackBlocked, match="unavailable"):
        approval(fx)
    assert fx.reopen_calls == 0


def test_stale_revision_blocks_approval(fx: FixtureRuntime) -> None:
    with pytest.raises(FailbackBlocked, match="Stale revision"):
        fx.coordinator().prepare(fx.run, 7)
    assert fx.reopen_calls == 0


def test_changed_frozen_source_blocks_return(fx: FixtureRuntime) -> None:
    a = approval(fx)
    fx.events[0].source_local_seq = 2
    with pytest.raises(FailbackBlocked, match="Frozen source changed"):
        fx.coordinator().complete(fx.run, a, 8)
    assert fx.reopen_calls == 0


def test_repeated_prepare_returns_same_unconsumed_target(fx: FixtureRuntime) -> None:
    first = fx.coordinator().prepare(fx.run, 8)
    second = fx.coordinator().prepare(fx.run, 8)
    assert first == second
    assert fx.reopen_calls == 0
