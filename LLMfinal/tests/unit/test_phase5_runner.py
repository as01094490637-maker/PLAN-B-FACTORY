"""Runner contracts and trusted pipe probes; no Docker or generated code execution."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from apps.control_plane.evidence import EvidenceCollector
from apps.control_plane.generation.client import FakeAdapter
from apps.control_plane.generation.pipeline import GenerationPipeline
from apps.control_plane.generation.storage import ArtifactStore
from apps.control_plane.generation.types import JobReport, RoleReply
from apps.control_plane.generation.validation import FrozenContext, load_context
from apps.runner import docker_cli, image
from apps.runner.contracts import (
    MAX_INVOCATION_BYTES,
    RunnerError,
    VerifyRequest,
    WorkerInvocation,
    candidate_matrix_digest,
    decode_json_object,
)
from apps.runner.docker_cli import CommandResult, DockerCLI, bounded_process
from apps.runner.registry import CandidateRegistry, RegisteredCandidate
from packages.contracts.common import Mode, canonical_bytes
from scripts.phase4_fixtures import _plan, _spec
from tests.fixtures.phase5 import build_generated_output

pytestmark = pytest.mark.phase5
ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 16, 12, tzinfo=UTC)
IMAGE = "sha256:" + "a" * 64


@dataclass
class Source:
    context: FrozenContext
    store: ArtifactStore
    report: JobReport


@pytest.fixture
def source(tmp_path: Path, request: pytest.FixtureRequest) -> Source:
    run_id, incident_id = uuid4(), uuid4()
    root = tmp_path / "evidence"
    bundle = EvidenceCollector().collect(ROOT / "evidence/dev_a", incident_id, run_id, root, NOW)
    context = load_context(root, run_id, bundle.bundle_sha256, now=NOW, incident_id=incident_id)
    spec = _spec(context, "dev_a")
    generated = build_generated_output(spec)
    values = [spec, _plan(spec, "dev_a"), generated]
    if getattr(request, "param", False):
        missing = spec.features[0].feature_id
        rejected = generated.model_copy(update={
            "implemented_requirement_ids": [name for name in generated.implemented_requirement_ids if name != missing],
            "unresolved_requirement_ids": [missing],
        })
        values.insert(2, rejected)
    replies = [RoleReply(
        status="completed", content_utf8=value.model_dump_json(), response_id=None,
        reported_model="HAND_AUTHORED_FAKE", input_tokens=None, output_tokens=None,
        cached_tokens=None, latency_ms=0, error_code=None,
    ) for value in values]
    store = ArtifactStore(tmp_path / "source-jobs", run_id, uuid4())
    report = GenerationPipeline(FakeAdapter(replies), "HAND_AUTHORED_FAKE", now=lambda: NOW).run(context, store)
    assert report.status == "GENERATED" and report.mode == Mode.FAKE
    return Source(context, store, report)


def select(candidate: RegisteredCandidate) -> VerifyRequest:
    return VerifyRequest(
        run_id=candidate.record.run_id, job_id=candidate.record.job_id,
        candidate_id=candidate.record.candidate_id, candidate_sha256=candidate.record.candidate_sha256,
        purpose="VERIFY",
    )


def registered(source: Source, tmp_path: Path, **kwargs: Any) -> tuple[CandidateRegistry, RegisteredCandidate]:
    registry = CandidateRegistry(tmp_path / "registry")
    candidate = registry.register(source.store, source.context, IMAGE, now=kwargs.pop("now", NOW), **kwargs)
    return registry, candidate


def invocation(candidate: RegisteredCandidate) -> WorkerInvocation:
    return WorkerInvocation.model_validate_json(json.dumps({
        "request": {
            "schema_version": "1.0", "request_id": str(uuid4()),
            "candidate_id": str(candidate.record.candidate_id), "operation": "render_page",
            "method": "GET", "page_id": "index", "order": None,
            "catalog": candidate.catalog.model_dump(mode="json"), "spec_sha256": candidate.record.spec_sha256,
        },
        "expected_file_sha256": {name: hashlib.sha256(raw).hexdigest() for name, raw in candidate.files().items()},
        "candidate_sha256": candidate.record.candidate_sha256,
    }))


@pytest.mark.parametrize("raw,code", [
    (b'{"x":1,"x":2}', "DUPLICATE_JSON_KEY"),
    (b'{"x":{"n":1,"n":2}}', "DUPLICATE_JSON_KEY"),
    (b'{"x":NaN}', "NONFINITE_JSON"), (b'{"x":Infinity}', "NONFINITE_JSON"),
    (b'{"x":1e999}', "INVALID_FRAME_JSON"),
    (b'{}{}', "INVALID_FRAME_JSON"), (b'{}\n{}\n', "INVALID_FRAME_JSON"),
    (b'[]', "FRAME_OBJECT_REQUIRED"), (b'null', "FRAME_OBJECT_REQUIRED"),
    (b'\xff', "INVALID_FRAME_JSON"), (b'', "FRAME_SIZE_INVALID"),
])
def test_private_json_ambiguity_and_nonfinite_values_reject(raw: bytes, code: str) -> None:
    with pytest.raises(RunnerError, match=f"^{code}$"):
        decode_json_object(raw, MAX_INVOCATION_BYTES)


def test_private_frame_exact_limit_includes_whitespace_and_lf() -> None:
    raw = b'{}' + b' ' * (MAX_INVOCATION_BYTES - 3) + b'\n'
    assert len(raw) == MAX_INVOCATION_BYTES
    assert decode_json_object(raw, MAX_INVOCATION_BYTES) == {}
    with pytest.raises(RunnerError, match="^FRAME_SIZE_INVALID$"):
        decode_json_object(raw + b' ', MAX_INVOCATION_BYTES)


@pytest.mark.parametrize("mutation", ["extra", "missing_path", "foreign_path", "serve", "command"])
def test_private_models_cannot_expand_execution_capability(
    source: Source, tmp_path: Path, mutation: str,
) -> None:
    _, candidate = registered(source, tmp_path)
    raw = invocation(candidate).model_dump(mode="json")
    if mutation == "extra":
        raw["request"]["fields"] = {"invented": True}
    elif mutation == "missing_path":
        raw["expected_file_sha256"].pop("generated/routes.py")
    elif mutation == "foreign_path":
        raw["expected_file_sha256"]["../escape.py"] = raw["expected_file_sha256"].pop("generated/routes.py")
    elif mutation == "command":
        raw["command"] = ["not permitted"]
    else:
        selected = select(candidate).model_dump(mode="json")
        selected["purpose"] = "SERVE"
        with pytest.raises(ValidationError):
            VerifyRequest.model_validate_json(json.dumps(selected))
        return
    with pytest.raises(ValidationError):
        WorkerInvocation.model_validate_json(json.dumps(raw))


def test_registry_preserves_source_and_phase4_candidate_digest(
    source: Source, tmp_path: Path,
) -> None:
    registry, candidate = registered(source, tmp_path)
    assert candidate.manifest.mode == candidate.source_job.mode == Mode.FAKE
    assert candidate.record.deadline_at == source.report.deadline_at
    assert candidate.record.runtime_image_digest == IMAGE
    assert candidate.security.fatal_count == 0
    assert candidate_matrix_digest(candidate.files()) == source.report.candidate_sha256
    assert source.report.candidate_id is not None
    original = source.store.verify_candidate(source.report.candidate_id)
    assert candidate.record.candidate_sha256 == original.candidate_sha256
    assert {p.name for p in (source.store.path / "candidates" / str(original.candidate_id)).iterdir()} == {
        "generated", "draft.json", "output.json",
    }
    assert registry.lookup(select(candidate), now=NOW).record == candidate.record
    private = invocation(candidate)
    assert private.request.model_dump(mode="json") == json.loads(canonical_bytes(private))["request"]
    assert len(canonical_bytes(private)) + 1 <= MAX_INVOCATION_BYTES


@pytest.mark.parametrize("seconds", [600, 601, 86400])
def test_original_deadline_cannot_be_restarted_at_registration(
    source: Source, tmp_path: Path, seconds: int,
) -> None:
    registry = CandidateRegistry(tmp_path / "expired")
    with pytest.raises(RunnerError, match="^GENERATION_DEADLINE_EXPIRED$"):
        registry.register(source.store, source.context, IMAGE, now=NOW + timedelta(seconds=seconds))


def test_diagnostic_registration_keeps_expired_deadline_and_diagnostic_marker(
    source: Source, tmp_path: Path,
) -> None:
    registry, candidate = registered(
        source, tmp_path, now=NOW + timedelta(seconds=601), diagnostic_only=True,
    )
    assert candidate.record.diagnostic_only is True
    assert candidate.record.deadline_at == candidate.source_job.deadline_at == source.report.deadline_at
    assert registry.lookup(select(candidate), now=NOW + timedelta(days=1)).record.diagnostic_only


def test_registered_candidate_expires_at_original_deadline(source: Source, tmp_path: Path) -> None:
    registry, candidate = registered(source, tmp_path)
    assert registry.lookup(select(candidate), now=NOW + timedelta(seconds=599)).record == candidate.record
    with pytest.raises(RunnerError, match="^GENERATION_DEADLINE_EXPIRED$"):
        registry.lookup(select(candidate), now=source.report.deadline_at)


@pytest.mark.parametrize("source", [True], indirect=True)
def test_generator_attempt_is_role_ordinal_not_global_call_number(source: Source, tmp_path: Path) -> None:
    registry, candidate = registered(source, tmp_path)
    calls = [call for call in source.report.calls if call.role == "generator"]
    assert [call.attempt for call in calls] == [3, 4]
    assert candidate.manifest.attempt == 2
    assert candidate.manifest.model_call_id == calls[-1].call_id
    assert registry.lookup(select(candidate), now=NOW).manifest.attempt == 2


@pytest.mark.parametrize("field", ["run_id", "job_id", "candidate_sha256"])
def test_registry_lookup_rejects_foreign_selection(source: Source, tmp_path: Path, field: str) -> None:
    registry, candidate = registered(source, tmp_path)
    request = select(candidate)
    request = request.model_copy(update={field: "f" * 64 if field == "candidate_sha256" else uuid4()})
    with pytest.raises(RunnerError, match="^REGISTRY_REQUEST_BINDING_INVALID$"):
        registry.lookup(request, now=NOW)


@pytest.mark.parametrize("kind", ["source", "spec", "empty_directory"])
def test_registered_file_and_tree_tampering_is_not_accepted(
    source: Source, tmp_path: Path, kind: str,
) -> None:
    registry, candidate = registered(source, tmp_path)
    if kind == "source":
        (candidate.source / "generated/routes.py").write_bytes(b"# synthetic replacement\n")
    elif kind == "spec":
        path = candidate.root / "spec.json"
        raw = json.loads(path.read_bytes())
        raw["business_rules"][0]["statement"] = "synthetic changed statement"
        path.write_text(json.dumps(raw), encoding="utf-8")
    else:
        (candidate.source / "unapproved_empty_directory").mkdir()
    with pytest.raises(RunnerError):
        registry.lookup(select(candidate), now=NOW)


@pytest.mark.parametrize("kind", ["manifest_run", "manifest_mode", "job_candidate"])
def test_registry_rebound_hashes_do_not_override_cross_artifact_identity(
    source: Source, tmp_path: Path, kind: str,
) -> None:
    registry, candidate = registered(source, tmp_path)
    name = "source_job.json" if kind == "job_candidate" else "manifest.json"
    path = candidate.root / name
    raw = json.loads(path.read_bytes())
    if kind == "manifest_run":
        raw["run_id"] = str(uuid4())
    elif kind == "manifest_mode":
        raw["mode"] = "LIVE"
    else:
        raw["candidate_id"] = str(uuid4())
    changed = json.dumps(raw, sort_keys=True, separators=(",", ":")).encode()
    path.write_bytes(changed)
    record_path = candidate.root / "registration.json"
    record = json.loads(record_path.read_bytes())
    record["source_job_sha256" if kind == "job_candidate" else "manifest_sha256"] = hashlib.sha256(changed).hexdigest()
    record_path.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(RunnerError, match="^REGISTERED_ARTIFACT_CHANGED$"):
        registry.lookup(select(candidate), now=NOW)


def process_env() -> dict[str, str]:
    return {name: os.environ[name] for name in ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP") if name in os.environ}


def probe(source: str, **kwargs: Any) -> CommandResult:
    """Execute ONLY this small hand-authored trusted test program, never candidate bytes."""
    return bounded_process([sys.executable, "-I", "-S", "-c", source], process_env(), **kwargs)


def test_trusted_pipe_probe_processes_line_without_stdin_eof_and_separates_streams() -> None:
    result = probe(
        "import sys; line=sys.stdin.buffer.readline(100); sys.stdout.buffer.write(line); "
        "sys.stdout.buffer.flush(); sys.stderr.buffer.write(b'trusted-stderr'); sys.stderr.buffer.flush()",
        timeout=3, data=b'{"trusted":true}\n',
    )
    assert result.exit_code == 0 and result.failure is None
    assert result.stdout == b'{"trusted":true}\n' and result.stderr == b'trusted-stderr'


@pytest.mark.parametrize("stream", [1, 2])
def test_trusted_pipe_flood_is_bounded_and_does_not_deadlock(stream: int) -> None:
    result = probe(
        f"import os; block=b'x'*8192; [os.write({stream}, block) for _ in range(128)]",
        timeout=3, stdout_limit=4096, stderr_limit=4096,
    )
    assert result.failure == "PROCESS_OUTPUT_LIMIT"
    assert len(result.stdout) <= 4096 and len(result.stderr) <= 4096


def test_concurrent_both_streams_are_drained_without_combining_or_truncation() -> None:
    result = probe(
        "import os,threading; "
        "a=threading.Thread(target=lambda:os.write(1,b'o'*65536)); "
        "b=threading.Thread(target=lambda:os.write(2,b'e'*65536)); a.start();b.start();a.join();b.join()",
        timeout=3, stdout_limit=65536, stderr_limit=65536,
    )
    assert result.failure is None and result.exit_code == 0
    assert result.stdout == b'o' * 65536 and result.stderr == b'e' * 65536


def test_small_over_limit_write_followed_by_silence_is_output_failure_not_timeout() -> None:
    result = probe(
        "import os,time; os.write(1,b'x'*1025); time.sleep(10)",
        timeout=2, stdout_limit=1024, stderr_limit=1024,
    )
    assert result.failure == "PROCESS_OUTPUT_LIMIT"
    assert len(result.stdout) == 1024


def test_silent_probe_and_blocked_stdin_have_finite_timeout() -> None:
    started = time.monotonic()
    result = probe("import time; time.sleep(10)", timeout=0.15, data=b'x' * 262144)
    assert result.failure == "PROCESS_TIMEOUT"
    assert time.monotonic() - started < 5


@pytest.mark.parametrize("limits", [{"stdout_limit": -1}, {"stderr_limit": -1}])
def test_negative_stream_limits_are_rejected_before_process_start(limits: dict[str, int]) -> None:
    with pytest.raises(RunnerError, match="^PROCESS_LIMIT_INVALID$"):
        probe("pass", timeout=1, **limits)


def test_docker_cli_has_sterile_config_explicit_local_endpoint_and_no_secret_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: sys.executable)
    for name in ("OPENAI_API_KEY", "HTTP_PROXY", "HTTPS_PROXY", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG"):
        monkeypatch.setenv(name, "synthetic-must-not-inherit")
    observed: list[tuple[list[str], dict[str, str]]] = []

    def fake(command: list[str], env: dict[str, str], **kwargs: Any) -> CommandResult:
        observed.append((command, env))
        return CommandResult(0, b'{}', b'', 0, None)

    monkeypatch.setattr(docker_cli, "bounded_process", fake)
    cli = DockerCLI(tmp_path / "sterile")
    cli.run(["version", "--format", "{{json .Server}}"])
    assert (cli.config / "config.json").read_bytes() == b'{"auths":{},"proxies":{}}'
    command, env = observed[0]
    assert command[:5] == [str(Path(sys.executable).resolve()), "--config", str(cli.config), "--host", cli.endpoint]
    assert cli.endpoint == ("npipe:////./pipe/dockerDesktopLinuxEngine" if os.name == "nt" else "unix:///var/run/docker.sock")
    assert "synthetic-must-not-inherit" not in env.values()


def test_docker_cli_refuses_existing_nonsterile_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: sys.executable)
    root = tmp_path / "bad-config"
    root.mkdir()
    original = b'{"auths":{"synthetic":"credential"}}'
    (root / "config.json").write_bytes(original)
    with pytest.raises(RunnerError, match="^DOCKER_CONFIG_NOT_STERILE$"):
        DockerCLI(root)
    assert (root / "config.json").read_bytes() == original


def test_docker_identity_arguments_reject_before_transport(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: sys.executable)
    cli = DockerCLI(tmp_path / "config")
    with pytest.raises(RunnerError, match="^CONTAINER_ID_INVALID$"):
        cli.inspect("name; malicious")
    with pytest.raises(RunnerError, match="^IMAGE_ID_INVALID$"):
        cli.inspect_image("latest")


def test_image_source_or_lock_changes_reject_before_inspecting_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    receipt = image.ImageReceipt(
        image_id=IMAGE, source_sha256="b" * 64, requirements_sha256="c" * 64, built_at=NOW,
    )
    monkeypatch.setattr(image, "trusted_source_digest", lambda: "d" * 64)
    with pytest.raises(RunnerError, match="^TRUSTED_IMAGE_SOURCE_CHANGED$"):
        image.validate_image(None, receipt)  # type: ignore[arg-type]
