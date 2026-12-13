"""Hand-authored FAKE inputs exercise real orchestration, never actual model inference."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest

from apps.control_plane.evidence import EvidenceValidationError
from apps.control_plane.generation.client import FakeAdapter, RecordedAdapter
from apps.control_plane.generation.pipeline import GenerationPipeline
from apps.control_plane.generation.storage import ArtifactStore, load_recorded_exchange
from apps.control_plane.generation.types import GenerationError, JobReport, RecordedExchange
from apps.control_plane.generation.validation import load_context
from packages.contracts.common import Mode
from packages.contracts.models import GENERATED_PATHS, RecoverySpec
from scripts import generate_local
from scripts.phase4_fixtures import FIXTURE_MODEL, TEST_CANARY, PreparedFixture, prepare_fixture

pytestmark = pytest.mark.phase4
ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 20, 6, tzinfo=UTC)
FILES = ("service.md", "catalog.json", "schema.sql", "manifest.json")


@pytest.fixture(autouse=True)
def no_network_or_processes(monkeypatch: pytest.MonkeyPatch) -> None:
    def blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("FAKE fixture tests must not invoke a model or network")

    monkeypatch.setattr(httpx, "Client", blocked)
    monkeypatch.setattr(httpx, "AsyncClient", blocked)
    monkeypatch.setattr(subprocess, "run", blocked)
    monkeypatch.setattr(subprocess, "Popen", blocked)


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    destination = tmp_path / "repository"
    for pack in ("dev_a", "dev_b"):
        folder = destination / "evidence" / pack
        folder.mkdir(parents=True)
        for name in FILES:
            (folder / name).write_bytes((ROOT / "evidence" / pack / name).read_bytes())
    monkeypatch.setattr(generate_local, "ROOT", destination)
    return destination


def run_fixture(
    fixture: PreparedFixture,
    tmp_path: Path,
) -> tuple[JobReport, ArtifactStore, list[RecordedExchange]]:
    context = load_context(
        fixture.registry_root,
        fixture.run_id,
        fixture.bundle_sha256,
        now=NOW,
        incident_id=fixture.incident_id,
    )
    source = [load_recorded_exchange(path) for path in fixture.exchange_paths]
    adapter = FakeAdapter([exchange.reply for exchange in source])
    store = ArtifactStore(tmp_path / "jobs", fixture.run_id, uuid4())
    report = GenerationPipeline(adapter, FIXTURE_MODEL, now=lambda: NOW).run(context, store)
    produced = [
        load_recorded_exchange(store.path / f"exchanges/{index:02d}.json")
        for index in range(1, len(report.calls) + 1)
    ]
    assert [exchange.request.request_sha256 for exchange in source] == [
        exchange.request.request_sha256 for exchange in produced
    ]
    return report, store, produced


@pytest.mark.parametrize("pack", ["dev_a", "dev_b"])
def test_both_hand_authored_profiles_drive_three_actual_fake_pipeline_roles(
    repository: Path,
    tmp_path: Path,
    pack: str,
) -> None:
    fixture = prepare_fixture(tmp_path / "fixture", pack, NOW)  # type: ignore[arg-type]
    report, store, exchanges = run_fixture(fixture, tmp_path)
    assert report.status == "GENERATED" and report.mode == Mode.FAKE
    assert [call.role for call in report.calls] == ["planner", "test_author", "generator"]
    assert len(exchanges) == 3 and report.candidate_id is not None
    assert report.cost_usd is None and report.replay_sources == []
    assert report.inference_provenance == []
    assert all(
        call.cost_usd is None and call.response_id is None and call.pricing_version is None
        for call in report.calls
    )
    draft = store.verify_candidate(report.candidate_id)
    assert draft.mode == Mode.FAKE and draft.verification_status == "NOT_VERIFIED"
    assert report.verification_status == "NOT_VERIFIED" and draft.attempt == 1
    assert {file.path for file in draft.files} == set(GENERATED_PATHS)
    spec = RecoverySpec.model_validate_json((store.path / "spec.json").read_bytes())
    assert spec.order_fields[0].name == ("pickup_time" if pack == "dev_a" else "table_number")
    assert spec.business_rules[1].kind == ("min_total" if pack == "dev_a" else "max_quantity")


def test_fixture_preserves_old_source_hashes_dates_and_explicit_synthetic_provenance(
    repository: Path,
    tmp_path: Path,
) -> None:
    source = repository / "evidence" / "dev_a"
    before = {name: (source / name).read_bytes() for name in FILES}
    fixture = prepare_fixture(tmp_path / "fixture", "dev_a", NOW)
    provenance = json.loads(fixture.provenance_path.read_bytes())
    assert provenance["origin"] == "hand_authored_synthetic"
    assert (
        provenance["model_generated"]
        is provenance["real_service_snapshot"]
        is provenance["research_result"]
        is False
    )
    assert provenance["generated_response_fixture_used"] is True
    assert provenance["mode"] == "FAKE" and provenance["source_unchanged"] is True
    assert provenance["fixture_created_at"] == NOW.isoformat()
    metadata = provenance["original_capture_metadata"]
    assert datetime.fromisoformat(metadata["catalog_captured_at"]) < NOW
    assert datetime.fromisoformat(metadata["manifest_collected_at"]) < NOW
    for name, raw in before.items():
        assert (source / name).read_bytes() == raw
        assert provenance["original_files"][name] == {
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw),
        }


def test_fake_envelopes_bind_current_prompts_and_keep_unmeasured_provider_fields_null(
    repository: Path,
    tmp_path: Path,
) -> None:
    fixture = prepare_fixture(tmp_path / "fixture", "dev_a", NOW)
    for index, path in enumerate(fixture.exchange_paths, 1):
        exchange = load_recorded_exchange(path)
        assert exchange.record.mode == Mode.FAKE
        assert exchange.record.run_id == exchange.request.run_id == fixture.run_id
        assert exchange.record.attempt == index
        assert exchange.record.prompt_sha256 == exchange.request.request_sha256
        assert exchange.record.input_artifact_hashes == exchange.request.input_artifact_hashes
        assert exchange.record.provider_model_requested == FIXTURE_MODEL
        assert (
            exchange.record.input_tokens
            is exchange.record.output_tokens
            is exchange.record.cached_tokens
            is None
        )
        assert (
            exchange.reply.input_tokens
            is exchange.reply.output_tokens
            is exchange.reply.cached_tokens
            is None
        )
        assert exchange.reply.response_id is exchange.reply.reported_model is None
        assert exchange.reply.inference_provenance is None
        assert exchange.record.cost_usd is None and exchange.record.pricing_version is None
        assert exchange.record.latency_ms == exchange.reply.latency_ms == 0


def test_bad_source_quote_stops_after_two_planner_calls_and_records_generic_feedback(
    repository: Path,
    tmp_path: Path,
) -> None:
    fixture = prepare_fixture(tmp_path / "fixture", "dev_a", NOW, scenario="invalid_quote")
    report, store, exchanges = run_fixture(fixture, tmp_path)
    assert report.status == "REJECTED" and report.failure_code == "EVIDENCE_QUOTE_MISMATCH"
    assert len(report.calls) == 2 and {call.role for call in report.calls} == {"planner"}
    assert all(call.error_code == "EVIDENCE_QUOTE_MISMATCH" for call in report.calls)
    assert json.loads(exchanges[1].request.input_json)["feedback_code"] == "EVIDENCE_QUOTE_MISMATCH"
    assert report.candidate_id is None and not (store.path / "spec.json").exists()


def test_bad_generator_path_is_recorded_and_retried_once_without_writing_escape_path(
    repository: Path,
    tmp_path: Path,
) -> None:
    fixture = prepare_fixture(tmp_path / "fixture", "dev_b", NOW, scenario="retry_generator")
    report, store, exchanges = run_fixture(fixture, tmp_path)
    assert report.status == "GENERATED" and len(report.calls) == 4
    assert [call.role for call in report.calls] == [
        "planner",
        "test_author",
        "generator",
        "generator",
    ]
    assert report.calls[2].error_code == "INVALID_OUTPUT_SCHEMA"
    assert json.loads(exchanges[3].request.input_json)["feedback_code"] == "INVALID_OUTPUT_SCHEMA"
    assert report.candidate_id is not None
    assert store.verify_candidate(report.candidate_id).attempt == 2
    assert not list(tmp_path.rglob("escape.py"))


def test_independent_test_canary_and_hash_never_enter_generator_and_tripwire_stays_inert(
    repository: Path,
    tmp_path: Path,
) -> None:
    fixture = prepare_fixture(tmp_path / "fixture", "dev_a", NOW)
    report, store, exchanges = run_fixture(fixture, tmp_path)
    assert report.status == "GENERATED" and report.test_plan_sha256 is not None
    assert TEST_CANARY in (store.path / "tests_generated/test_plan.json").read_text("utf-8")
    generator = exchanges[-1].request
    assert TEST_CANARY not in generator.model_dump_json()
    assert report.test_plan_sha256 not in generator.model_dump_json()
    assert report.candidate_id is not None
    candidate = store.path / "candidates" / str(report.candidate_id)
    for name in ("routes.py", "validation.py"):
        text = (candidate / "generated" / name).read_text("utf-8")
        assert text.startswith('raise RuntimeError("FAKE_SOURCE_MUST_NOT_EXECUTE")')
    validation = (candidate / "generated/validation.py").read_text("utf-8")
    assert "'accepted': False" in validation and "OFFLINE_FIXTURE" in validation
    assert "FAKE" in (candidate / "generated/templates/index.html").read_text("utf-8")


def test_fake_fixture_cannot_be_promoted_to_live_origin_recorded_source(
    repository: Path,
    tmp_path: Path,
) -> None:
    fixture = prepare_fixture(tmp_path / "fixture", "dev_a", NOW)
    exchanges = [load_recorded_exchange(path) for path in fixture.exchange_paths]
    with pytest.raises(GenerationError, match="RECORDED_BINDING_INVALID"):
        RecordedAdapter(exchanges)


def test_existing_fixture_root_is_never_reused_or_overwritten(
    repository: Path,
    tmp_path: Path,
) -> None:
    folder = tmp_path / "existing"
    folder.mkdir()
    sentinel = folder / "keep.txt"
    sentinel.write_bytes(b"keep my data")
    with pytest.raises(FileExistsError):
        prepare_fixture(folder, "dev_a", NOW)
    assert sentinel.read_bytes() == b"keep my data"
    assert {path.name for path in folder.iterdir()} == {"keep.txt"}


def test_invalid_profiles_or_clock_fail_before_any_fixture_output(
    repository: Path,
    tmp_path: Path,
) -> None:
    for index, (pack, scenario, clock) in enumerate(
        (
            ("../dev_a", "valid", NOW),
            ("dev_a", "unknown", NOW),
            ("dev_a", "valid", NOW.replace(tzinfo=None)),
        )
    ):
        output = tmp_path / f"invalid-{index}"
        with pytest.raises(ValueError):
            prepare_fixture(output, pack, clock, scenario=scenario)  # type: ignore[arg-type]
        assert not output.exists()


def test_historical_fixture_creation_does_not_bypass_current_freshness_policy(
    repository: Path,
    tmp_path: Path,
) -> None:
    fixture = prepare_fixture(tmp_path / "fixture", "dev_a", NOW - timedelta(days=2))
    with pytest.raises(GenerationError, match="INVALID_REGISTERED_EVIDENCE"):
        load_context(fixture.registry_root, fixture.run_id, fixture.bundle_sha256, now=NOW)


def test_helper_uses_safe_original_evidence_validation_and_rejects_hardlinks(
    repository: Path,
    tmp_path: Path,
) -> None:
    os.link(repository / "evidence/dev_a/service.md", tmp_path / "original-link")
    with pytest.raises(EvidenceValidationError) as error:
        prepare_fixture(tmp_path / "fixture", "dev_a", NOW)
    assert error.value.code == "HARDLINK_FORBIDDEN"
