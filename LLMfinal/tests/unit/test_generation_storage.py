"""The Phase 4 registry freezes inert bytes and rejects unsafe filesystem input."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from apps.control_plane.generation import storage
from apps.control_plane.generation.storage import ArtifactStore, load_recorded_exchange
from apps.control_plane.generation.types import (
    GenerationError,
    RecordedExchange,
    RoleReply,
    RoleRequest,
    json_bytes,
)
from packages.contracts.common import Mode, canonical_bytes
from packages.contracts.models import GENERATED_PATHS, GenerationOutput, ModelCallRecord, TestPlan

pytestmark = pytest.mark.phase4
NOW = datetime(2026, 11, 19, 12, tzinfo=UTC)
SPEC = "a" * 64
CATALOG = "b" * 64


@pytest.fixture
def store(tmp_path: Path) -> ArtifactStore:
    return ArtifactStore(tmp_path / "artifacts", uuid4(), uuid4())


def output(store: ArtifactStore, contents: dict[str, str] | None = None) -> GenerationOutput:
    content = {
        "generated/routes.py": "raise RuntimeError('source must never execute')\n",
        "generated/validation.py": "def validate_order(order, catalog):\n    return {}\n",
        "generated/mapping.json": '{}',
        "generated/templates/index.html": "<p>한글 메뉴</p>",
        "generated/templates/checkout.html": "<p>checkout</p>",
        "generated/templates/confirmation.html": "<p>confirmation</p>",
        "generated/static/generated.css": "p { color: black; }",
    }
    content.update(contents or {})
    return GenerationOutput.model_validate_json(json.dumps({
        "schema_version": "1.0",
        "run_id": str(store.run_id),
        "recovery_spec_sha256": SPEC,
        "files": [{"path": path, "content_utf8": content[path]} for path in GENERATED_PATHS],
        "implemented_requirement_ids": ["order_submit"],
        "unresolved_requirement_ids": [],
    }))


def freeze(store: ArtifactStore, value: GenerationOutput | None = None):  # type: ignore[no-untyped-def]
    return store.freeze_candidate(value or output(store), 1, SPEC, CATALOG, uuid4(), Mode.FAKE, NOW)


def plan(store: ArtifactStore) -> TestPlan:
    return TestPlan.model_validate_json(json.dumps({
        "schema_version": "1.0",
        "run_id": str(store.run_id),
        "recovery_spec_sha256": SPEC,
        "cases": [{
            "case_id": "catalog_case",
            "requirement_ids": ["catalog_view"],
            "action": "catalog_get",
            "page_id": None,
            "request": None,
            "expected": {
                "status": 200, "error_code": None,
                "contains_field_names": ["product_id"], "order_count_delta": None,
            },
        }],
    }))


def exchange() -> RecordedExchange:
    run_id = uuid4()
    request = RoleRequest(
        run_id=run_id, role="planner", model="reviewed-model", prompt_version="test-v1",
        system_prompt="Return the public response schema.", input_json='{}',
        response_schema={"type": "object"}, input_artifact_hashes=[SPEC], max_output_tokens=4000,
    )
    reply = RoleReply(
        status="completed", content_utf8='{}', response_id="response-synthetic",
        reported_model="reviewed-model", input_tokens=11, output_tokens=4, cached_tokens=0,
        latency_ms=5, error_code=None,
    )
    record = ModelCallRecord(
        call_id=uuid4(), run_id=run_id, role="planner", mode=Mode.LIVE,
        provider_model_requested=request.model, provider_model_reported=reply.reported_model,
        prompt_version=request.prompt_version, prompt_sha256=SPEC,
        input_artifact_hashes=[SPEC], response_id=reply.response_id, status=reply.status,
        attempt=1, input_tokens=11, output_tokens=4, cached_tokens=0, latency_ms=5,
        cost_usd=None, pricing_version=None, error_code=None,
    )
    return RecordedExchange(request=request, reply=reply, record=record, recorded_at=NOW)


def test_new_job_is_exclusive_but_other_jobs_preserve_same_run(store: ArtifactStore) -> None:
    store.write_json("spec.json", {"message": "existing source"})
    before = (store.path / "spec.json").read_bytes()
    with pytest.raises(GenerationError, match="JOB_ALREADY_EXISTS"):
        ArtifactStore(store.root, store.run_id, store.job_id)
    another = ArtifactStore(store.root, store.run_id, uuid4())
    assert another.path != store.path
    assert (store.path / "spec.json").read_bytes() == before


def test_json_write_is_canonical_write_once_and_fsynced(
    store: ArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_fsync = os.fsync
    synced: list[int] = []

    def sync(descriptor: int) -> None:
        synced.append(descriptor)
        real_fsync(descriptor)

    monkeypatch.setattr(storage.os, "fsync", sync)
    value = {"z": "한글", "a": 1}
    expected = json_bytes(value)
    assert store.write_json("spec.json", value) == hashlib.sha256(expected).hexdigest()
    assert (store.path / "spec.json").read_bytes() == expected
    assert synced
    with pytest.raises(GenerationError):
        store.write_json("spec.json", {"replacement": True})
    assert (store.path / "spec.json").read_bytes() == expected


@pytest.mark.parametrize("name", [
    "../outside.json", "/outside.json", "C:/outside.json", "spec.json:stream",
    "..\\outside.json", "\\\\server\\share\\spec.json", "./spec.json", "Spec.json",
    "exchanges/00.json", "exchanges/07.json", "exchanges/1.json", "exchanges//01.json",
    "tests_generated/test.py", "generated/routes.py", "candidates/not-a-uuid/output.json",
    f"candidates/{str(UUID(int=10)).upper()}/output.json", "unknown.json",
])
def test_unapproved_names_cannot_create_any_files(store: ArtifactStore, name: str) -> None:
    with pytest.raises(GenerationError, match="ARTIFACT_NAME_NOT_ALLOWED"):
        store.write_json(name, {})
    assert list(store.path.iterdir()) == []


def test_test_plan_is_canonical_separate_and_bound_to_run(store: ArtifactStore) -> None:
    value = plan(store)
    raw = canonical_bytes(value)
    assert store.freeze_test_plan(value) == hashlib.sha256(raw).hexdigest()
    assert (store.path / "tests_generated/test_plan.json").read_bytes() == raw
    assert not (store.path / "candidates").exists()
    with pytest.raises(GenerationError):
        store.freeze_test_plan(value)
    with pytest.raises(GenerationError, match="TEST_PLAN_BINDING_MISMATCH"):
        store.freeze_test_plan(value.model_copy(update={"run_id": uuid4()}))


def test_candidate_freezes_exact_bytes_without_import_or_verification(store: ArtifactStore) -> None:
    value = output(store)
    draft = freeze(store, value)
    assert draft.verification_status == "NOT_VERIFIED"
    assert "runtime_image_digest" not in draft.model_dump()
    assert draft.job_id == store.job_id
    assert draft.run_id == store.run_id
    candidate = store.path / "candidates" / str(draft.candidate_id)
    for source in value.files:
        assert (candidate / source.path).read_bytes() == source.content_utf8.encode("utf-8")
    expected_matrix = json_bytes([
        {"path": source.path, "sha256": hashlib.sha256(source.content_utf8.encode()).hexdigest(),
         "bytes": len(source.content_utf8.encode())}
        for source in sorted(value.files, key=lambda item: item.path)
    ])
    assert draft.candidate_sha256 == hashlib.sha256(expected_matrix).hexdigest()
    assert store.verify_candidate(draft.candidate_id) == draft
    assert not list(candidate.rglob("__pycache__"))


def test_candidate_source_utf8_byte_limit_and_total_boundary(store: ArtifactStore) -> None:
    # Four 64KiB files make exactly the 256KiB total, with remaining files empty.
    content = {path: "" for path in GENERATED_PATHS}
    content.update({path: "#" + "a" * 65_534 + "\n" for path in GENERATED_PATHS[:4]})
    content["generated/templates/index.html"] = "가" * 21_845 + "a"
    draft = freeze(store, output(store, content))
    assert sum(file.bytes for file in draft.files) == 262_144
    assert all(file.bytes <= 65_536 for file in draft.files)


@pytest.mark.parametrize("change", ["run", "spec", "syntax", "size", "path"])
def test_invalid_candidates_fail_before_publishing(store: ArtifactStore, change: str) -> None:
    value = output(store)
    if change == "run":
        value = value.model_copy(update={"run_id": uuid4()})
    elif change == "spec":
        value = value.model_copy(update={"recovery_spec_sha256": "c" * 64})
    elif change == "syntax":
        value = output(store, {"generated/routes.py": "def broken(:\n"})
    else:
        data = value.model_dump(mode="json")
        if change == "size":
            data["files"][0]["content_utf8"] = "가" * 21_846
        else:
            data["files"][0]["path"] = "../outside.py"
        # A model constructed by trusted caller code must not bypass revalidation.
        value = GenerationOutput.model_construct(**data)
    with pytest.raises(GenerationError):
        freeze(store, value)
    assert not (store.path / "candidates").exists()


@pytest.mark.parametrize("attempt", [0, 3, True])
def test_attempt_limit_is_strict(store: ArtifactStore, attempt: Any) -> None:
    with pytest.raises(GenerationError):
        store.freeze_candidate(output(store), attempt, SPEC, CATALOG, uuid4(), Mode.FAKE, NOW)
    assert not (store.path / "candidates").exists()


@pytest.mark.parametrize("tamper", ["source", "output", "hash", "run", "job", "spec", "extra", "missing"])
def test_verify_rejects_changed_bytes_bindings_and_tree(store: ArtifactStore, tamper: str) -> None:
    draft = freeze(store)
    candidate = store.path / "candidates" / str(draft.candidate_id)
    if tamper == "source":
        (candidate / "generated/routes.py").write_text("# replaced\n", encoding="utf-8")
    elif tamper == "output":
        (candidate / "output.json").write_bytes(b" " + (candidate / "output.json").read_bytes())
    elif tamper in {"hash", "run", "job", "spec"}:
        data = json.loads((candidate / "draft.json").read_bytes())
        field = {"hash": "candidate_sha256", "run": "run_id", "job": "job_id", "spec": "spec_sha256"}[tamper]
        data[field] = "c" * 64 if tamper in {"hash", "spec"} else str(uuid4())
        (candidate / "draft.json").write_bytes(json_bytes(data))
    elif tamper == "extra":
        (candidate / "generated/extra.py").write_text("# unapproved", encoding="utf-8")
    else:
        (candidate / "generated/static/generated.css").unlink()
    with pytest.raises(GenerationError):
        store.verify_candidate(draft.candidate_id)


def test_partial_write_is_preserved_and_never_publishes_draft(
    store: ArtifactStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_write = storage._write_file

    def fail_write(path: Path, data: bytes) -> None:
        if path.name == "validation.py":
            raise OSError("synthetic disk failure; do not expose this text")
        real_write(path, data)

    monkeypatch.setattr(storage, "_write_file", fail_write)
    with pytest.raises(GenerationError) as error:
        freeze(store)
    assert "synthetic disk failure" not in str(error.value)
    partial = next((store.path / "candidates").iterdir())
    assert (partial / "output.json").is_file()
    assert (partial / "generated/routes.py").is_file()
    assert not (partial / "draft.json").exists()
    with pytest.raises(GenerationError):
        store.verify_candidate(UUID(partial.name))


def test_recorded_exchange_is_strict_inert_and_size_bounded(tmp_path: Path) -> None:
    path = tmp_path / "exchange.json"
    value = exchange()
    path.write_bytes(canonical_bytes(value))
    assert load_recorded_exchange(path) == value
    # A larger nested response is permitted only inside the 2MiB envelope bound.
    large = value.model_copy(update={"reply": value.reply.model_copy(update={
        "content_utf8": "x" * 600_000,
    })})
    raw = canonical_bytes(large)
    path.write_bytes(raw + b" " * (storage.MAX_EXCHANGE_BYTES - len(raw)))
    assert load_recorded_exchange(path) == large
    with path.open("ab") as file:
        file.write(b" ")
    with pytest.raises(GenerationError, match="ARTIFACT_SIZE_LIMIT"):
        load_recorded_exchange(path)


@pytest.mark.parametrize("bad", [b'{"duplicate":1,"duplicate":2}', b'{"a":NaN}', b'{"a":Infinity}', b'\xff', b'[]', b'{}'])
def test_invalid_recorded_json_is_rejected(tmp_path: Path, bad: bytes) -> None:
    path = tmp_path / "exchange.json"
    path.write_bytes(bad)
    with pytest.raises(GenerationError):
        load_recorded_exchange(path)


def test_recorded_duplicate_nested_properties_are_not_last_value_wins(tmp_path: Path) -> None:
    path = tmp_path / "exchange.json"
    raw = canonical_bytes(exchange())
    path.write_bytes(raw.replace(b'"status":"completed"', b'"status":"refused","status":"completed"', 1))
    with pytest.raises(GenerationError, match="DUPLICATE_JSON_KEY"):
        load_recorded_exchange(path)


@pytest.mark.parametrize("link", ["symlink", "hardlink"])
def test_recorded_linked_files_cannot_be_read(tmp_path: Path, link: str) -> None:
    original, linked = tmp_path / "original.json", tmp_path / "linked.json"
    original.write_bytes(canonical_bytes(exchange()))
    if link == "symlink":
        os.symlink(original, linked)
    else:
        os.link(original, linked)
    with pytest.raises(GenerationError, match="UNSAFE_ARTIFACT_FILE"):
        load_recorded_exchange(linked)


def test_symlink_parent_cannot_be_followed_for_read_or_store(tmp_path: Path) -> None:
    actual, linked = tmp_path / "actual", tmp_path / "linked"
    actual.mkdir()
    (actual / "exchange.json").write_bytes(canonical_bytes(exchange()))
    os.symlink(actual, linked, target_is_directory=True)
    with pytest.raises(GenerationError, match="UNSAFE_ARTIFACT_PATH"):
        load_recorded_exchange(linked / "exchange.json")
    with pytest.raises(GenerationError, match="UNSAFE_ARTIFACT_PATH"):
        ArtifactStore(linked, uuid4(), uuid4())
    assert {entry.name for entry in actual.iterdir()} == {"exchange.json"}


def test_replaced_candidate_with_hardlinked_source_is_rejected(store: ArtifactStore, tmp_path: Path) -> None:
    draft = freeze(store)
    source = store.path / "candidates" / str(draft.candidate_id) / "generated/routes.py"
    os.link(source, tmp_path / "linked-source.py")
    with pytest.raises(GenerationError, match="UNSAFE_ARTIFACT_FILE"):
        store.verify_candidate(draft.candidate_id)


def test_existing_symlink_output_is_never_overwritten(store: ArtifactStore, tmp_path: Path) -> None:
    outside = tmp_path / "outside.json"
    outside.write_text("preserved", encoding="utf-8")
    os.symlink(outside, store.path / "spec.json")
    with pytest.raises(GenerationError):
        store.write_json("spec.json", {"replacement": True})
    assert outside.read_text("utf-8") == "preserved"
