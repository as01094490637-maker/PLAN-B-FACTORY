"""Phase 3 workflow authority: deduplication, observed guards and server audit provenance."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest

from apps.gateway.app import create_app
from apps.gateway.settings import GatewaySettings
from apps.gateway.store import GatewayError, GatewayStore
from packages.contracts.models import WorkflowCommand

pytestmark = pytest.mark.phase3
HASH = "a" * 64


def incident(incident_id: UUID | None = None) -> dict[str, object]:
    return {
        "incident_id": str(incident_id or uuid4()),
        "service": "primary",
        "checks": [
            {"probe": "readiness", "ok": False, "status": 503, "latency_ms": 1},
            {"probe": "catalog", "ok": True, "status": 200, "latency_ms": 1},
        ],
        "consecutive_failures": 3,
        "confirmed": True,
        "detected_at": datetime.now(UTC).isoformat(),
    }


def command(
    kind: str,
    payload: dict[str, object],
    run_id: str | None = None,
    revision: int = 0,
    command_id: UUID | None = None,
) -> WorkflowCommand:
    return WorkflowCommand.model_validate_json(
        json.dumps(
            {
                "command_id": str(command_id or uuid4()),
                "expected_revision": revision,
                "run_id": run_id,
                "kind": kind,
                "payload": payload,
            }
        )
    )


def create_command(incident_id: UUID | None = None, epoch: int = 0) -> WorkflowCommand:
    return command("create_run", {"incident": incident(incident_id), "epoch": epoch})


def transition(
    run: dict[str, object],
    target: str = "CONTEXT_READY",
    sha256: str = HASH,
    revision: int | None = None,
) -> WorkflowCommand:
    return command(
        "transition",
        {
            "current": run["state"],
            "target": target,
            "reason": "test verified transition",
            "observed_effect_sha256": sha256,
        },
        str(run["run_id"]),
        int(str(run["state_revision"])) if revision is None else revision,
    )


def event_command(
    run: dict[str, object], stage: str = "incident_confirmed", incident_id: UUID | None = None
) -> WorkflowCommand:
    return command(
        "append_event",
        {
            "event": {
                "schema_version": "1.0",
                "event_id": str(uuid4()),
                "run_id": run["run_id"],
                "incident_id": str(incident_id) if incident_id else run["incident_id"],
                "event_type": "stage",
                "actor": "human",
                "timestamp": "1999-01-01T00:00:00Z",
                "boot_id": str(uuid4()),
                "monotonic_ns": 0,
                "sequence": 999,
                "payload": {
                    "kind": "stage",
                    "stage": stage,
                    "job_id": None,
                    "candidate_id": None,
                    "model_call_id": None,
                    "duration_ms": None,
                },
                "prev_hash": "b" * 64,
                "event_hash": "c" * 64,
            }
        },
        str(run["run_id"]),
        int(str(run["state_revision"])),
    )


@pytest.fixture
def store(tmp_path: Path):
    value = GatewayStore(tmp_path / "gateway.sqlite")
    value.start()
    yield value
    value.close()


def apply(store: GatewayStore, value: WorkflowCommand) -> dict[str, object]:
    return store.apply_command(value, lambda: ("NONE", 0), lambda _run, _sha: True)


def test_create_dedup_and_same_command_changed_payload_conflict(store: GatewayStore) -> None:
    original = create_command()
    run = apply(store, original)
    assert run["state"] == "INCIDENT_CONFIRMED" and run["state_revision"] == 0
    assert UUID(str(run["run_id"]))
    assert store.active_run() == run
    assert store.get_run(UUID(str(run["run_id"]))) == run
    assert apply(store, original) == run
    duplicate_incident = create_command(UUID(str(run["incident_id"])))
    assert apply(store, duplicate_incident) == run
    changed = command(
        "create_run", {"incident": incident(), "epoch": 0}, command_id=original.command_id
    )
    with pytest.raises(GatewayError) as exc:
        apply(store, changed)
    assert exc.value.code == "COMMAND_ID_CONFLICT"
    assert len(store.events(UUID(str(run["run_id"])))) == 1


def test_one_unfinished_run_and_epoch_guard(store: GatewayStore) -> None:
    with pytest.raises(GatewayError) as exc:
        apply(store, create_command(epoch=1))
    assert exc.value.code == "STATE_CONFLICT"
    run = apply(store, create_command())
    with pytest.raises(GatewayError) as exc:
        apply(store, create_command())
    assert exc.value.code == "RECOVERY_RUN_ACTIVE"
    assert store.active_run() == run


def test_create_requires_closed_and_drained_admission(store: GatewayStore) -> None:
    store.set_admission(store.snapshot().revision, 0, "PRIMARY", lambda: ("PRIMARY", 0))
    with pytest.raises(GatewayError) as exc:
        apply(store, create_command())
    assert exc.value.code == "ADMISSION_NOT_CLOSED"
    request_id, _ = store.begin_request(uuid4(), HASH)
    with pytest.raises(GatewayError):
        store.set_admission(store.snapshot().revision, 0, "NONE", lambda: ("NONE", 0), timeout=0.01)
    try:
        with pytest.raises(GatewayError) as exc:
            apply(store, create_command())
        assert exc.value.code == "DRAIN_INCOMPLETE"
    finally:
        store.finish_request(request_id, "UNKNOWN_COMMIT")


@pytest.mark.parametrize(
    "fence,verified", [(("PRIMARY", 0), True), (("NONE", 1), True), (("NONE", 0), False)]
)
def test_context_requires_actual_fence_and_evidence(
    store: GatewayStore, fence: tuple[str, int], verified: bool
) -> None:
    run = apply(store, create_command())
    attempt = transition(run)
    with pytest.raises(GatewayError) as exc:
        store.apply_command(attempt, lambda: fence, lambda _run, _sha: verified)
    assert exc.value.code == "TRANSITION_GUARD_FAILED"
    assert store.get_run(UUID(str(run["run_id"]))) == run
    with store._connect() as con:
        assert con.execute("SELECT count(*) FROM workflow_commands").fetchone()[0] == 1


def test_context_persists_binding_cas_and_original_command_response(store: GatewayStore) -> None:
    original = create_command()
    run = apply(store, original)
    with pytest.raises(GatewayError) as exc:
        apply(store, transition(run, revision=1))
    assert exc.value.code == "STATE_CONFLICT"
    valid = transition(run)
    advanced = apply(store, valid)
    assert advanced["state"] == "CONTEXT_READY" and advanced["state_revision"] == 1
    assert advanced["artifact_binding"] == {"evidence_bundle_sha256": HASH}
    assert apply(store, valid) == advanced
    assert apply(store, original) == run
    assert store.active_run() == advanced


@pytest.mark.parametrize("target", ["SPEC_READY", "FALLBACK_ACTIVE", "CLOSED", "ABORTED"])
def test_future_transitions_cannot_enable_writes(store: GatewayStore, target: str) -> None:
    run = apply(store, create_command())
    with pytest.raises(GatewayError) as exc:
        apply(store, transition(run, target))
    assert exc.value.status == 501
    assert store.snapshot().mode == "NONE"


def test_unimplemented_approval_sync_commands_fail_closed(store: GatewayStore) -> None:
    run = apply(store, create_command())
    unsupported = command("freeze_for_sync", {"epoch": 0}, str(run["run_id"]))
    with pytest.raises(GatewayError) as exc:
        apply(store, unsupported)
    assert exc.value.code == "COMMAND_NOT_IMPLEMENTED" and exc.value.status == 501
    with store._connect() as con:
        assert con.execute("SELECT count(*) FROM approvals").fetchone()[0] == 0
        assert con.execute("SELECT count(*) FROM fallback_orders").fetchone()[0] == 0


def test_event_provenance_and_run_hash_are_server_assigned(store: GatewayStore) -> None:
    run = apply(store, create_command())
    append = event_command(run)
    supplied = append.payload.model_dump(mode="json")["event"]
    result = apply(store, append)
    stored = result["event"]
    assert isinstance(stored, dict)
    assert stored["event_id"] != supplied["event_id"]
    assert stored["actor"] == "control_plane" and stored["seq"] != 999
    assert stored["timestamp"] != supplied["timestamp"] and stored["boot_id"] != supplied["boot_id"]
    assert stored["event_hash"] != supplied["event_hash"]
    assert apply(store, append) == result
    events = store.events(UUID(str(run["run_id"])))
    assert len(events) == 2
    assert events[0]["actor"] == "detector"
    assert events[1]["prev_hash"] == events[0]["event_hash"]
    for event in events:
        envelope = {
            name: event[name]
            for name in (
                "event_id",
                "seq",
                "type",
                "actor",
                "timestamp",
                "boot_id",
                "monotonic_ns",
                "payload",
                "prev_hash",
                "run_id",
                "incident_id",
            )
        }
        digest = hashlib.sha256(
            json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        ).hexdigest()
        assert event["event_hash"] == digest


def test_event_incident_and_stage_whitelist_guards(store: GatewayStore) -> None:
    run = apply(store, create_command())
    with pytest.raises(GatewayError) as exc:
        apply(store, event_command(run, incident_id=uuid4()))
    assert exc.value.code == "INCIDENT_CONFLICT"
    with pytest.raises(GatewayError) as exc:
        apply(store, event_command(run, stage="generator_completed"))
    assert exc.value.code == "EVENT_NOT_IMPLEMENTED"


def test_recovery_required_needs_no_unavailable_pg_and_blocks_reopen(store: GatewayStore) -> None:
    run = apply(store, create_command())

    def unavailable() -> tuple[str, int]:
        raise ConnectionError("simulated unavailable PG")

    required = store.apply_command(
        transition(run, "RECOVERY_REQUIRED"), unavailable, lambda _run, _sha: False
    )
    assert required["state"] == "RECOVERY_REQUIRED"
    with pytest.raises(GatewayError) as exc:
        store.set_admission(store.snapshot().revision, 0, "PRIMARY", lambda: ("PRIMARY", 0))
    assert exc.value.code == "RECOVERY_RUN_ACTIVE"


def test_restart_marks_unfinished_run_required_preserving_binding(tmp_path: Path) -> None:
    first = GatewayStore(tmp_path / "gateway.sqlite")
    first.start()
    run = apply(first, create_command())
    advanced = apply(first, transition(run))
    first.close()
    second = GatewayStore(first.path)
    second.start()
    try:
        recovered = second.active_run()
        assert recovered is not None
        assert recovered["state"] == "RECOVERY_REQUIRED" and recovered["state_revision"] == 2
        assert recovered["artifact_binding"] == advanced["artifact_binding"]
        assert second.snapshot().mode == "NONE"
        assert second.events(UUID(str(run["run_id"])))[-1]["actor"] == "gateway"
    finally:
        second.close()


def test_transition_state_audit_command_are_one_transaction(
    store: GatewayStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = apply(store, create_command())

    def unavailable_audit(*args: object, **kwargs: object) -> None:
        raise sqlite3.OperationalError("simulated full disk")

    monkeypatch.setattr(store, "_audit", unavailable_audit)
    with pytest.raises(sqlite3.OperationalError):
        apply(store, transition(run))
    assert store.get_run(UUID(str(run["run_id"]))) == run
    assert len(store.events(UUID(str(run["run_id"])))) == 1
    with store._connect() as con:
        assert con.execute("SELECT count(*) FROM workflow_commands").fetchone()[0] == 1


def test_second_restart_preserves_recovery_required_revision_without_self_transition(
    tmp_path: Path,
) -> None:
    path = tmp_path / "gateway.sqlite"
    initial = GatewayStore(path)
    initial.start()
    run = apply(initial, create_command())
    apply(initial, transition(run))
    initial.close()

    first_restart = GatewayStore(path)
    first_restart.start()
    try:
        required = first_restart.active_run()
        assert required is not None and required["state"] == "RECOVERY_REQUIRED"
        assert first_restart.snapshot().mode == "NONE"
        first_history = first_restart.events(UUID(str(run["run_id"])))
    finally:
        first_restart.close()

    second_restart = GatewayStore(path)
    second_restart.start()
    try:
        assert second_restart.active_run() == required
        assert second_restart.snapshot().mode == "NONE"
        history = second_restart.events(UUID(str(run["run_id"])))
        assert history == first_history
        transitions = [event["payload"] for event in history if event["type"] == "state_transition"]
        assert len(transitions) == 2
        assert all(
            not (
                payload["previous"] == "RECOVERY_REQUIRED"
                and payload["next"] == "RECOVERY_REQUIRED"
            )
            for payload in transitions
        )
    finally:
        second_restart.close()


def test_run_events_are_bounded_to_100(store: GatewayStore) -> None:
    run = apply(store, create_command())
    with store._connect() as con:
        con.execute("BEGIN IMMEDIATE")
        for number in range(110):
            store._audit(
                con,
                "stage",
                {"kind": "stage", "number": number},
                run_id=str(run["run_id"]),
                incident_id=str(run["incident_id"]),
            )
        con.commit()
    events = store.events(UUID(str(run["run_id"])))
    assert len(events) == 100
    assert [event["seq"] for event in events] == sorted(event["seq"] for event in events)


def config(tmp_path: Path, registry: Path | None = None) -> GatewaySettings:
    return GatewaySettings(
        tmp_path / "gateway.sqlite",
        "http://127.0.0.1:18001",
        "g" * 40,
        "c" * 40,
        evidence_registry_path=registry,
    )


def test_workflow_http_requires_controller_and_returns_persisted_run(tmp_path: Path) -> None:
    async def scenario() -> None:
        settings = config(tmp_path)
        app = create_app(
            settings, fence_observer=lambda: ("NONE", 0), evidence_verifier=lambda _run, _sha: True
        )
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
            ) as client:
                headers = {"Authorization": "Bearer " + settings.controller_token}
                assert (await client.get("/internal/admission")).status_code == 401
                assert (await client.get("/internal/workflow/active")).status_code == 401
                assert (
                    await client.get("/internal/workflow/active", headers=headers)
                ).json() is None
                initial = create_command()
                assert (
                    await client.post(
                        "/internal/workflow/commands",
                        content=initial.model_dump_json(),
                        headers={"Content-Type": "application/json"},
                    )
                ).status_code == 401
                created = await client.post(
                    "/internal/workflow/commands",
                    content=initial.model_dump_json(),
                    headers=headers | {"Content-Type": "application/json"},
                )
                assert created.status_code == 200
                run = created.json()
                path = "/internal/runs/" + run["run_id"]
                assert (await client.get(path)).status_code == 401
                assert (await client.get(path + "/events")).status_code == 401
                assert (await client.get(path, headers=headers)).json() == run
                assert len((await client.get(path + "/events", headers=headers)).json()) == 1
                assert (await client.get("/internal/admission", headers=headers)).json()[
                    "mode"
                ] == "NONE"

    asyncio.run(scenario())


def test_default_evidence_verifier_fails_closed(tmp_path: Path) -> None:
    async def scenario() -> None:
        settings = config(tmp_path)
        app = create_app(settings, fence_observer=lambda: ("NONE", 0))
        async with app.router.lifespan_context(app):
            run = apply(app.state.store, create_command())
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
            ) as client:
                result = await client.post(
                    "/internal/workflow/commands",
                    content=transition(run).model_dump_json(),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": "Bearer " + settings.controller_token,
                    },
                )
                assert result.status_code == 409
                assert app.state.store.active_run() == run

    asyncio.run(scenario())


def test_configured_registry_verifier_binds_stored_incident(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: list[UUID] = []
    wrong_manifest_incident = uuid4()

    def manifest_verifier(
        registry: Path, run_id: UUID, sha256: str, incident_id: UUID | None = None
    ) -> bool:
        assert incident_id is not None
        captured.append(incident_id)
        return incident_id == wrong_manifest_incident

    monkeypatch.setattr("apps.control_plane.evidence.verify_registered_bundle", manifest_verifier)

    async def scenario() -> None:
        settings = config(tmp_path, tmp_path / "registry")
        app = create_app(settings, fence_observer=lambda: ("NONE", 0))
        async with app.router.lifespan_context(app):
            run = apply(app.state.store, create_command())
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
            ) as client:
                result = await client.post(
                    "/internal/workflow/commands",
                    content=transition(run).model_dump_json(),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": "Bearer " + settings.controller_token,
                    },
                )
                assert result.status_code == 409
                assert captured == [UUID(run["incident_id"])]

    asyncio.run(scenario())
