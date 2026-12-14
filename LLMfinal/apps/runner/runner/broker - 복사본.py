"""Verified candidate execution under a fixed Docker policy; serving requires separate approval."""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from apps.control_plane.generation.storage import _directory_safe, _write_file
from packages.contracts.common import canonical_bytes
from packages.contracts.models import WorkerRequest, WorkerResponse

from .contracts import (
    MAX_INVOCATION_BYTES,
    MAX_VERIFICATION_CONTAINER_SECONDS,
    MAX_WORKER_SECONDS,
    MAX_WORKER_STDOUT_BYTES,
    RunnerError,
    ServeRequest,
    VerifyRequest,
    WorkerInvocation,
    decode_json_object,
)
from .docker_cli import CommandResult, DockerCLI
from .image import ENTRYPOINT, ImageReceipt, validate_image
from .registry import CandidateRegistry, RegisteredCandidate

_OWNER_LABEL = "planb.verification.owner"
_MEMORY = 512 * 1024 * 1024
_PROFILE = {
    "version": "phase5-local-sandbox-1",
    "network": "none",
    "user": "10001:10001",
    "read_only": True,
    "cap_drop": ["ALL"],
    "no_new_privileges": True,
    "memory": _MEMORY,
    "memory_swap": _MEMORY,
    "cpus": 1,
    "pids": 64,
    "tmpfs": "/tmp:rw,noexec,nosuid,size=16m",
    "mount": "/candidate:ro",
    "wall_seconds": MAX_WORKER_SECONDS,
}
SANDBOX_PROFILE_SHA256 = hashlib.sha256(
    json.dumps(_PROFILE, sort_keys=True, separators=(",", ":")).encode()
).hexdigest()


@dataclass(frozen=True)
class DeadlineBudget:
    utc_deadline: datetime
    monotonic_deadline: float

    @classmethod
    def bind(cls, deadline: datetime, *, started_at: datetime | None = None,
             started_monotonic: float | None = None) -> DeadlineBudget:
        instant = started_at or datetime.now(UTC)
        monotonic = time.monotonic() if started_monotonic is None else started_monotonic
        return cls(deadline, monotonic + max(0.0, (deadline - instant).total_seconds()))

    def remaining(self) -> float:
        return min((self.utc_deadline - datetime.now(UTC)).total_seconds(), self.monotonic_deadline - time.monotonic())


@dataclass(frozen=True)
class WorkerExecution:
    response: WorkerResponse | None
    error_code: str | None
    duration_ms: int
    container_id: str | None
    inspect_before: dict[str, Any] | None
    inspect_after: dict[str, Any] | None
    command: CommandResult | None
    cleanup_complete: bool
    create_command: CommandResult | None = None
    failure_stage: str | None = None
    container_name: str | None = None
    owner: str | None = None
    creation_state: str = "unknown"


def _mount_sources(path: Path) -> set[str]:
    native = str(path.resolve())
    result = {native, native.replace("\\", "/")}
    if re.match(r"^[A-Za-z]:[\\/]", native):
        drive, rest = native[0].lower(), native[3:].replace("\\", "/")
        result.update({f"/run/desktop/mnt/host/{drive}/{rest}", f"/host_mnt/{drive}/{rest}"})
    return result


def inspect_sandbox(
    info: dict[str, Any],
    image_id: str,
    source: Path,
    owner: str,
    container_id: str,
    *,
    expected_entrypoint: list[str] | None = None,
    expected_command: list[str] | None = None,
) -> None:
    config, host = info.get("Config", {}), info.get("HostConfig", {})
    labels = config.get("Labels") or {}
    mounts = info.get("Mounts") or []
    binds = [mount for mount in mounts if mount.get("Type") == "bind"]
    if (
        info.get("Id") != container_id
        or info.get("Image") != image_id
        or labels.get(_OWNER_LABEL) != owner
        or config.get("Entrypoint")
        != (ENTRYPOINT if expected_entrypoint is None else expected_entrypoint)
        or (config.get("Cmd") or []) != (expected_command or [])
        or config.get("User") != "10001:10001"
        or config.get("Tty") is not False
        or host.get("ReadonlyRootfs") is not True
        or host.get("Privileged") is not False
        or host.get("NetworkMode") != "none"
        or host.get("CapDrop") != ["ALL"]
        or host.get("CapAdd")
        or host.get("Devices")
        or host.get("DeviceRequests")
        or host.get("PidMode") not in (None, "")
        or host.get("IpcMode") not in ("private", "")
        or host.get("PortBindings")
        or host.get("Memory") != _MEMORY
        or host.get("MemorySwap") != _MEMORY
        or host.get("PidsLimit") != 64
        or host.get("NanoCpus") != 1_000_000_000
        or not any(
            option in {"no-new-privileges", "no-new-privileges:true"}
            for option in host.get("SecurityOpt", [])
        )
        or len(binds) != 1
        or any(mount.get("Type") not in {"bind", "tmpfs"} for mount in mounts)
    ):
        raise RunnerError("SANDBOX_INSPECT_MISMATCH")
    mount = binds[0]
    if (
        mount.get("Destination") != "/candidate"
        or mount.get("RW") is not False
        or mount.get("Source") not in _mount_sources(source)
        or any(item.get("Destination") != "/tmp" for item in mounts if item.get("Type") == "tmpfs")
    ):
        raise RunnerError("SANDBOX_MOUNT_MISMATCH")
    tmpfs = host.get("Tmpfs") or {}
    if set(tmpfs) != {"/tmp"}:
        raise RunnerError("SANDBOX_TMPFS_MISMATCH")
    options = set(str(tmpfs["/tmp"]).split(","))
    if not {"rw", "noexec", "nosuid"}.issubset(options) or not (
        {"size=16m", "size=16777216"} & options
    ):
        raise RunnerError("SANDBOX_TMPFS_MISMATCH")
    for item in config.get("Env", []):
        key = item.partition("=")[0].upper()
        if key != "GPG_KEY" and any(
            part in key for part in ("KEY", "TOKEN", "PASSWORD", "PROXY", "SECRET", "CREDENTIAL")
        ):
            raise RunnerError("SANDBOX_ENVIRONMENT_UNSAFE")


def validate_worker_response(response: WorkerResponse, request: WorkerRequest) -> None:
    if response.request_id != request.request_id:
        raise RunnerError("WORKER_RESPONSE_ID_MISMATCH")
    if request.operation == "render_page":
        if (
            response.outcome != "ok"
            or response.html is None
            or response.accepted is not None
            or response.implemented_route != f"/fallback/{request.page_id}"
            or response.errors
        ):
            raise RunnerError("WORKER_RESPONSE_OPERATION_MISMATCH")
    elif (
        response.html is not None
        or response.implemented_route is not None
        or response.accepted is None
    ):
        raise RunnerError("WORKER_RESPONSE_OPERATION_MISMATCH")


class DockerBroker:
    def __init__(self, cli: DockerCLI, registry: CandidateRegistry, image: ImageReceipt,
                 *, deadline_budget: DeadlineBudget | None = None) -> None:
        self.cli, self.registry, self.image = cli, registry, image
        self._deadline_budget = deadline_budget
        self._serving_budget: DeadlineBudget | None = None
        self._container_deadline: float | None = None
        validate_image(cli, image)

    def _remaining(self, candidate: RegisteredCandidate) -> float:
        remaining = float(MAX_WORKER_SECONDS)
        if self._serving_budget is not None:
            if candidate.record.diagnostic_only:
                raise RunnerError("SERVING_DIAGNOSTIC_FORBIDDEN")
            remaining = min(remaining, self._serving_budget.remaining())
        elif not candidate.record.diagnostic_only:
            if self._deadline_budget is None:
                self._deadline_budget = DeadlineBudget.bind(candidate.record.deadline_at)
            if self._deadline_budget.utc_deadline != candidate.record.deadline_at:
                raise RunnerError("DEADLINE_BUDGET_BINDING_INVALID")
            remaining = min(remaining, self._deadline_budget.remaining())
        if remaining <= 0:
            raise RunnerError("GENERATION_DEADLINE_EXPIRED")
        if self._container_deadline is not None:
            # Reserve the last five seconds for bounded stop/inspect/removal.
            container_remaining = self._container_deadline - 5 - time.monotonic()
            if container_remaining <= 0:
                raise RunnerError("CONTAINER_WALL_TIMEOUT")
            remaining = min(remaining, container_remaining)
        return min(float(MAX_WORKER_SECONDS), remaining)

    def _owned(self, identifier: str, owner: str, *, timeout: float = 5) -> dict[str, Any]:
        result = self.cli.run(["inspect", "--format", "{{json .}}", identifier], timeout=timeout)
        if result.failure is not None or result.exit_code != 0:
            raise RunnerError(result.failure or "DOCKER_CONTROL_FAILED")
        info = decode_json_object(result.stdout, MAX_WORKER_STDOUT_BYTES)
        if (
            info.get("Id") != identifier
            or (info.get("Config", {}).get("Labels") or {}).get(_OWNER_LABEL) != owner
        ):
            raise RunnerError("CONTAINER_OWNERSHIP_MISMATCH")
        return info

    def _cleanup(self, identifier: str, owner: str) -> bool:
        try:
            def remaining() -> float:
                budget = 5.0 if self._container_deadline is None else min(5.0, self._container_deadline - time.monotonic())
                if budget <= 0:
                    raise RunnerError("CONTAINER_CLEANUP_DEADLINE_EXPIRED")
                return budget

            info = self._owned(identifier, owner, timeout=remaining())
            if info.get("State", {}).get("Running"):
                result = self.cli.run(["kill", identifier], timeout=remaining())
                if result.failure or result.exit_code != 0:
                    return False
            self._owned(identifier, owner, timeout=remaining())
            result = self.cli.run(["rm", identifier], timeout=remaining())
            if result.failure is not None or result.exit_code != 0:
                return False
            observed = self.cli.run(["inspect", "--format", "{{json .}}", identifier], timeout=remaining())
            return self._absent(observed, identifier)
        except Exception:
            return False

    @staticmethod
    def _absent(result: CommandResult, identifier: str) -> bool:
        message = result.stderr.decode("utf-8", errors="replace").lower()
        return (result.failure is None and result.exit_code != 0 and not result.stdout.strip()
            and identifier.lower() in message and ("no such object:" in message or "no such container:" in message))

    def _recover_create(self, name: str, owner: str) -> tuple[str | None, bool]:
        """A killed create client does not cancel a daemon RPC.

        Observe a late result for a bounded interval. Absence never proves that
        an uncertain create cannot finish later; it remains incomplete.
        """
        for delay in (0.0, 0.2, 0.5, 1.0):
            left = 2.0 if self._container_deadline is None else self._container_deadline - time.monotonic()
            if left <= 0:
                break
            if delay:
                time.sleep(min(delay, left))
            try:
                left = 2.0 if self._container_deadline is None else min(2.0, self._container_deadline - time.monotonic())
                if left <= 0:
                    break
                probe = self.cli.run(["inspect", "--format", "{{json .}}", name], timeout=left)
            except Exception:
                continue
            if probe.failure is not None or probe.exit_code != 0:
                continue
            try:
                info = decode_json_object(probe.stdout, MAX_WORKER_STDOUT_BYTES)
                identifier = info.get("Id")
                if (not isinstance(identifier, str) or re.fullmatch(r"[0-9a-f]{64}", identifier) is None
                    or info.get("Name") != "/" + name
                    or (info.get("Config", {}).get("Labels") or {}).get(_OWNER_LABEL) != owner):
                    return None, False
                return identifier, self._cleanup(identifier, owner)
            except Exception:
                return None, False
        return None, False

    def execute(self, selection: VerifyRequest, request: WorkerRequest) -> WorkerExecution:
        return self._execute(selection, request, lambda: self.registry.lookup(selection))

    def execute_serving(self, selection: ServeRequest, request: WorkerRequest,
                        load_approved: Callable[[], RegisteredCandidate]) -> WorkerExecution:
        # The trusted gateway supplies a durable approval/lease revalidation callback.
        # Never call this with a client-selected candidate or a diagnostic fixture.
        if self._serving_budget is not None or selection.expires_at <= datetime.now(UTC):
            raise RunnerError("SERVING_LEASE_EXPIRED")
        self._serving_budget = DeadlineBudget.bind(selection.expires_at)
        try:
            return self._execute(selection, request, load_approved)
        finally:
            self._serving_budget = None

    def _execute(self, selection: VerifyRequest | ServeRequest, request: WorkerRequest,
                 load_candidate: Callable[[], RegisteredCandidate]) -> WorkerExecution:
        started = time.monotonic()
        self._container_deadline = started + MAX_VERIFICATION_CONTAINER_SECONDS
        candidate = load_candidate()
        if (candidate.record.run_id, candidate.record.job_id, candidate.record.candidate_id,
            candidate.record.candidate_sha256) != (selection.run_id, selection.job_id,
            selection.candidate_id, selection.candidate_sha256):
            raise RunnerError("WORKER_SELECTION_MISMATCH")
        self._remaining(candidate)
        if candidate.security.fatal_count:
            raise RunnerError("SECURITY_GATE_FAILED")
        if (
            candidate.record.runtime_image_digest != self.image.image_id
            or request.candidate_id != candidate.record.candidate_id
            or request.spec_sha256 != candidate.record.spec_sha256
            or request.catalog != candidate.catalog
            or request.operation == "render_page"
            and request.page_id not in {"index", "checkout", "confirmation"}
        ):
            raise RunnerError("WORKER_REQUEST_BINDING_INVALID")
        files = candidate.files()
        invocation = WorkerInvocation(
            request=request,
            expected_file_sha256={
                item.path: hashlib.sha256(files[item.path]).hexdigest()
                for item in candidate.manifest.files
            },
            candidate_sha256=selection.candidate_sha256,
        )
        frame = canonical_bytes(invocation) + b"\n"
        if len(frame) > MAX_INVOCATION_BYTES:
            raise RunnerError("FRAME_SIZE_INVALID")
        source = str(candidate.source.resolve())
        if any(value in source for value in (",", "\n", "\r", "\x00")):
            raise RunnerError("CANDIDATE_MOUNT_PATH_INVALID")
        owner = uuid4().hex
        name = ("pbf-serve-" if isinstance(selection, ServeRequest) else "pbf-verify-") + owner
        identifier: str | None = None
        before = after = None
        command = None
        create_command = None
        stage = "create"
        response = None
        error = None
        cleaned = False
        create_submitted = False
        journal = _directory_safe(candidate.root / "worker-executions" / owner, create=True)
        try:
            _write_file(journal / "intent.json", json.dumps({
                "schema_version": "phase5-create-intent-1", "selection": selection.model_dump(mode="json"),
                "owner": owner, "container_name": name, "image_id": self.image.image_id,
                "candidate_source": str(candidate.source), "request_sha256": hashlib.sha256(frame).hexdigest(),
                "created_at": datetime.now(UTC).isoformat(), "original_deadline_at": candidate.record.deadline_at.isoformat(),
            }, sort_keys=True).encode())
            create_submitted = True
            result = self.cli.run(
                [
                    "create",
                    "--interactive",
                    "--name",
                    name,
                    "--label",
                    _OWNER_LABEL + "=" + owner,
                    "--network",
                    "none",
                    "--read-only",
                    "--user",
                    "10001:10001",
                    "--cap-drop",
                    "ALL",
                    "--security-opt",
                    "no-new-privileges:true",
                    "--cpus",
                    "1",
                    "--memory",
                    str(_MEMORY),
                    "--memory-swap",
                    str(_MEMORY),
                    "--pids-limit",
                    "64",
                    "--tmpfs",
                    "/tmp:rw,noexec,nosuid,size=16m",
                    "--mount",
                    "type=bind,source=" + source + ",target=/candidate,readonly",
                    self.image.image_id,
                ],
                timeout=self._remaining(candidate),
            )
            create_command = result
            if result.failure or result.exit_code != 0:
                raise RunnerError(result.failure or "WORKER_CREATE_FAILED")
            possible_id = result.stdout.decode("ascii").strip()
            if re.fullmatch(r"[0-9a-f]{64}", possible_id) is None:
                raise RunnerError("CONTAINER_ID_INVALID")
            identifier = possible_id
            stage = "preinspect"
            before = self._owned(identifier, owner, timeout=self._remaining(candidate))
            inspect_sandbox(before, self.image.image_id, candidate.source, owner, identifier)
            # Re-read source bindings immediately before starting the immutable image.
            load_candidate().files()
            stage = "execute"
            command = self.cli.run(
                ["start", "--attach", "--interactive", identifier],
                timeout=self._remaining(candidate),
                data=frame,
            )
            stage = "postinspect"
            after = self._owned(identifier, owner, timeout=self._remaining(candidate))
            if command.failure:
                raise RunnerError(command.failure)
            if (
                command.exit_code != 0
                or after.get("State", {}).get("OOMKilled")
                or after.get("State", {}).get("Running") is not False
                or after.get("State", {}).get("ExitCode") != 0
            ):
                raise RunnerError("WORKER_EXECUTION_FAILED")
            stage = "response"
            raw = command.stdout
            if not raw.endswith(b"\n") or raw.count(b"\n") != 1:
                raise RunnerError("WORKER_OUTPUT_FRAME_INVALID")
            payload = decode_json_object(raw[:-1], MAX_WORKER_STDOUT_BYTES - 1)
            response = WorkerResponse.model_validate_json(json.dumps(payload, allow_nan=False))
            validate_worker_response(response, request)
            load_candidate().files()
            self._remaining(candidate)
        except RunnerError as exc:
            error = exc.code
        except Exception:
            error = "WORKER_BROKER_FAILED"
        finally:
            if identifier is not None and re.fullmatch(r"[0-9a-f]{64}", identifier):
                cleaned = self._cleanup(identifier, owner)
            elif create_submitted:
                identifier, cleaned = self._recover_create(name, owner)
            else:
                cleaned = True
        if not cleaned:
            error = error or "WORKER_CLEANUP_INCOMPLETE"
        creation_state = "never_submitted" if not create_submitted else "observed_and_removed" if identifier is not None and cleaned else "unknown_pending" if identifier is None else "known_unremoved"
        try:
            _write_file(journal / "outcome.json", json.dumps({
                "schema_version": "phase5-create-outcome-1", "owner": owner, "container_name": name,
                "container_id": identifier, "creation_state": creation_state, "cleanup_complete": cleaned,
                "error_code": error, "failure_stage": stage if error else None,
                "observed_at": datetime.now(UTC).isoformat(),
            }, sort_keys=True).encode())
        except Exception:
            error = error or "WORKER_CLEANUP_EVIDENCE_WRITE_FAILED"
        return WorkerExecution(
            response if error is None else None,
            error,
            int((time.monotonic() - started) * 1000),
            identifier,
            before,
            after,
            command,
            cleaned,
            create_command,
            stage if error is not None else None,
            name,
            owner,
            creation_state,
        )
