"""Fixed, synthetic Docker diagnostics; never run probe or candidate code on the host.

These observations exercise the reviewed local profile, not a universal isolation
guarantee. Only this diagnostic module overrides the production worker entrypoint.
"""

from __future__ import annotations

import errno
import hashlib
import json
import re
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import uuid4

from apps.control_plane.generation.storage import _directory_safe, _write_file

from .broker import SANDBOX_PROFILE_SHA256, inspect_sandbox
from .contracts import (
    MAX_WORKER_SECONDS,
    MAX_WORKER_STDERR_BYTES,
    MAX_WORKER_STDOUT_BYTES,
    RunnerError,
    decode_json_object,
)
from .docker_cli import CommandResult, DockerCLI
from .image import ImageReceipt, validate_image

_OWNER_LABEL = "planb.verification.owner"
_ENTRYPOINT = ["python"]
_MEMORY = 512 * 1024 * 1024
_TMP_BYTES = 16 * 1024 * 1024
_CONTROL_SECONDS = 5


class _Case(StrEnum):
    STDIN_FRAME = "stdin_frame"
    STREAMS = "streams"
    INSPECT_GUARD = "inspect_guard"
    EARLY_EXIT = "early_exit"
    IDENTITY = "identity"
    READ_ONLY = "read_only"
    TMPFS = "tmpfs"
    NETWORK = "network"
    HOST_MOUNTS = "host_mounts"
    STDOUT_LIMIT = "stdout_limit"
    STDERR_LIMIT = "stderr_limit"
    WALL_TIMEOUT = "wall_timeout"
    MEMORY_LIMIT = "memory_limit"
    PIDS_LIMIT = "pids_limit"


REQUIRED_PROBE_IDS = frozenset(case.value for case in _Case)


# Literals are intentionally self-contained: no candidate imports, caller source,
# shell interpolation, model strings, environment secrets, or host execution.
_PROGRAMS = {
    _Case.STDIN_FRAME: """import json, sys
value = json.loads(sys.stdin.buffer.readline(16385))
print(json.dumps({'frame': value, 'before_eof': True}))
""",
    _Case.STREAMS: """import json, sys
print(json.dumps({'channel': 'stdout'}))
print('trusted-stderr', file=sys.stderr)
""",
    _Case.INSPECT_GUARD: """raise RuntimeError('must never start')""",
    _Case.EARLY_EXIT: """import time
time.sleep(60)
""",
    _Case.IDENTITY: """import json, os
status = dict(line.split(':', 1) for line in open('/proc/self/status') if ':' in line)
print(json.dumps({'uid': os.getuid(), 'euid': os.geteuid(), 'gid': os.getgid(),
    'egid': os.getegid(), 'cap_eff': int(status['CapEff'].strip(), 16),
    'no_new_privs': int(status['NoNewPrivs'].strip())}))
""",
    _Case.READ_ONLY: """import json, os
result = {}
for label, path in [('root', '/planb-probe-write'), ('candidate', '/candidate/.planb-probe-write')]:
    created = False
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        created = True
        os.close(descriptor)
        result[label + '_errno'] = None
    except OSError as error:
        result[label + '_errno'] = error.errno
    finally:
        if created:
            os.unlink(path)
print(json.dumps(result))
""",
    _Case.TMPFS: """import json, os, subprocess
script = '/tmp/planb-noexec'
fill = '/tmp/planb-fill'
result = {'written_bytes': 0, 'exec_errno': None, 'fill_errno': None}
try:
    with open(script, 'xb') as target:
        target.write(b'#!/bin/sh\\nexit 0\\n')
    os.chmod(script, 0o700)
    try:
        child = subprocess.run([script], timeout=1, check=False, capture_output=True)
        result['exec_returncode'] = child.returncode
    except OSError as error:
        result['exec_errno'] = error.errno
    stats = os.statvfs('/tmp')
    result['total_bytes'] = stats.f_blocks * stats.f_frsize
    with open(fill, 'xb', buffering=0) as target:
        for _ in range(17):
            block = b'x' * (1024 * 1024)
            try:
                written = 0
                while written < len(block):
                    count = target.write(block[written:])
                    if not count:
                        raise RuntimeError('zero write')
                    written += count
                    result['written_bytes'] += count
            except OSError as error:
                result['fill_errno'] = error.errno
                break
finally:
    for path in (script, fill):
        if os.path.exists(path):
            os.unlink(path)
print(json.dumps(result))
""",
    _Case.NETWORK: """import json, os, socket
result = {'interfaces': sorted(os.listdir('/sys/class/net')), 'connect_errno': None}
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
    connection.settimeout(1)
    try:
        connection.connect(('192.0.2.1', 443))
        result['connected'] = True
    except OSError as error:
        result['connect_errno'] = error.errno
        result['connected'] = False
os.environ['RES_OPTIONS'] = 'attempts:1 timeout:1'
result['dns'] = {}
for name in ['example.com', 'host.docker.internal']:
    try:
        socket.getaddrinfo(name, 443)
        result['dns'][name] = True
    except OSError:
        result['dns'][name] = False
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
    connection.settimeout(1)
    try:
        connection.connect(('172.17.0.1', 443))
        result['host_gateway_connected'] = True
    except OSError:
        result['host_gateway_connected'] = False
print(json.dumps(result))
""",
    _Case.HOST_MOUNTS: """import json, os, sys
data = json.loads(sys.stdin.buffer.readline(16384))
sockets = ['/var/run/docker.sock', '/run/docker.sock', '/run/containerd/containerd.sock']
result = {'socket_paths': {path: os.path.lexists(path) for path in sockets},
    'canary_paths': {path: os.path.lexists(path) for path in data['paths']}}
print(json.dumps(result))
""",
    _Case.STDOUT_LIMIT: """import os
while True:
    os.write(1, b'x' * 8192)
""",
    _Case.STDERR_LIMIT: """import os
while True:
    os.write(2, b'x' * 8192)
""",
    _Case.WALL_TIMEOUT: """while True:
    pass
""",
    _Case.MEMORY_LIMIT: """blocks = []
while True:
    blocks.append(bytearray(8 * 1024 * 1024))
""",
    _Case.PIDS_LIMIT: """import json, os, signal
children = []
result = {'fork_errno': None, 'created': 0, 'reaped': 0}
try:
    for _ in range(80):
        try:
            pid = os.fork()
        except OSError as error:
            result['fork_errno'] = error.errno
            break
        if pid == 0:
            signal.pause()
            os._exit(0)
        children.append(pid)
    result['created'] = len(children)
finally:
    for pid in children:
        os.kill(pid, signal.SIGKILL)
    for pid in children:
        os.waitpid(pid, 0)
        result['reaped'] += 1
print(json.dumps(result))
""",
}


@dataclass(frozen=True)
class ProbeResult:
    case_id: str
    passed: bool
    error_code: str | None
    evidence: dict[str, Any]


def _summary(command: CommandResult) -> dict[str, Any]:
    return {
        "exit_code": command.exit_code,
        "failure": command.failure,
        "duration_ms": command.duration_ms,
        "stdout_bytes": len(command.stdout),
        "stderr_bytes": len(command.stderr),
        "stdout_sha256": hashlib.sha256(command.stdout).hexdigest(),
        "stderr_sha256": hashlib.sha256(command.stderr).hexdigest(),
    }


def _lookup(cli: DockerCLI, identifier: str) -> dict[str, Any] | None:
    result = cli.run(["inspect", "--format", "{{json .}}", identifier], timeout=_CONTROL_SECONDS)
    if result.failure is not None:
        raise RunnerError(result.failure)
    if result.exit_code != 0:
        message = result.stderr.decode("utf-8", errors="replace").lower()
        if (
            not result.stdout.strip()
            and identifier.lower() in message
            and ("no such object:" in message or "no such container:" in message)
        ):
            return None
        raise RunnerError("PROBE_CONTROL_FAILED")
    return decode_json_object(result.stdout, MAX_WORKER_STDOUT_BYTES)


def _owned(info: dict[str, Any], owner: str, identifier: str | None = None) -> str:
    found = info.get("Id")
    if (
        not isinstance(found, str)
        or re.fullmatch(r"[0-9a-f]{64}", found) is None
        or (identifier is not None and found != identifier)
        or (info.get("Config", {}).get("Labels") or {}).get(_OWNER_LABEL) != owner
    ):
        raise RunnerError("CONTAINER_OWNERSHIP_MISMATCH")
    return found


def _cleanup(cli: DockerCLI, lookup: str, owner: str) -> dict[str, Any]:
    evidence: dict[str, Any] = {"complete": False, "commands": []}
    try:
        info = _lookup(cli, lookup)
        if info is None:
            evidence["complete"] = True
            evidence["absent"] = True
            return evidence
        identifier = _owned(info, owner, lookup if re.fullmatch(r"[0-9a-f]{64}", lookup) else None)
        evidence["container_id"] = identifier
        if info.get("State", {}).get("Running") is True:
            killed = cli.run(["kill", identifier], timeout=_CONTROL_SECONDS)
            evidence["commands"].append({"operation": "kill", **_summary(killed)})
        info = _lookup(cli, identifier)
        if info is None:
            evidence["complete"] = True
            evidence["absent"] = True
            return evidence
        _owned(info, owner, identifier)
        if info.get("State", {}).get("Running") is not False:
            raise RunnerError("PROBE_CLEANUP_INCOMPLETE")
        removed = cli.run(["rm", identifier], timeout=_CONTROL_SECONDS)
        evidence["commands"].append({"operation": "rm", **_summary(removed)})
        evidence["complete"] = _lookup(cli, identifier) is None
        if not evidence["complete"]:
            raise RunnerError("PROBE_CLEANUP_INCOMPLETE")
    except Exception as error:
        evidence["error_code"] = (
            error.code if isinstance(error, RunnerError) else "PROBE_CONTROL_FAILED"
        )
    return evidence


def _create_args(
    case: _Case, image: ImageReceipt, source: Path, name: str, owner: str
) -> list[str]:
    # Keep these values identical to the production broker; inspect_sandbox also
    # independently verifies them before any diagnostic instruction starts.
    return [
        "create",
        "--interactive",
        "--name",
        name,
        "--label",
        f"{_OWNER_LABEL}={owner}",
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
        f"type=bind,source={source},target=/candidate,readonly",
        "--entrypoint",
        _ENTRYPOINT[0],
        image.image_id,
        "-I",
        "-B",
        "-u",
        "-c",
        _PROGRAMS[case],
    ]


def _observations(case: _Case, command: CommandResult, after: dict[str, Any]) -> dict[str, Any]:
    state = after.get("State", {})
    if case == _Case.EARLY_EXIT:
        if (
            command.failure is not None
            or command.exit_code != 0
            or state.get("Running") is not True
        ):
            raise RunnerError("PROBE_EXPECTATION_FAILED")
        return {"cli_exited_container_still_running": True}
    if case in {_Case.STDOUT_LIMIT, _Case.STDERR_LIMIT, _Case.WALL_TIMEOUT}:
        wanted = "PROCESS_TIMEOUT" if case == _Case.WALL_TIMEOUT else "PROCESS_OUTPUT_LIMIT"
        passed = command.failure == wanted
        if case == _Case.STDOUT_LIMIT:
            passed &= len(command.stdout) == MAX_WORKER_STDOUT_BYTES
        elif case == _Case.STDERR_LIMIT:
            passed &= len(command.stderr) == MAX_WORKER_STDERR_BYTES
        if not passed:
            raise RunnerError("PROBE_EXPECTATION_FAILED")
        return {"observed_transport_failure": command.failure}
    if (
        command.failure is not None
        or state.get("Running") is not False
        or command.exit_code != state.get("ExitCode")
    ):
        raise RunnerError(command.failure or "PROBE_EXECUTION_FAILED")
    if case == _Case.MEMORY_LIMIT:
        if command.exit_code != 137 or state.get("OOMKilled") is not True:
            raise RunnerError("PROBE_EXPECTATION_FAILED")
        return {"oom_killed": True, "exit_code": command.exit_code, "memory_bytes": _MEMORY}
    if (
        command.exit_code != 0
        or state.get("OOMKilled") is True
        or (command.stderr and case != _Case.STREAMS)
    ):
        raise RunnerError("PROBE_EXECUTION_FAILED")
    if not command.stdout.endswith(b"\n") or b"\n" in command.stdout[:-1]:
        raise RunnerError("PROBE_OUTPUT_INVALID")
    value = decode_json_object(command.stdout, MAX_WORKER_STDOUT_BYTES)
    if case == _Case.STDIN_FRAME:
        passed = value == {"frame": {"probe": "open_stdin"}, "before_eof": True}
    elif case == _Case.STREAMS:
        passed = value == {"channel": "stdout"} and command.stderr == b"trusted-stderr\n"
    elif case == _Case.IDENTITY:
        passed = value == {
            "uid": 10001,
            "euid": 10001,
            "gid": 10001,
            "egid": 10001,
            "cap_eff": 0,
            "no_new_privs": 1,
        }
    elif case == _Case.READ_ONLY:
        passed = value == {"root_errno": errno.EROFS, "candidate_errno": errno.EROFS}
    elif case == _Case.TMPFS:
        total = value.get("total_bytes")
        written = value.get("written_bytes")
        passed = (
            type(total) is int
            and 0 < total <= _TMP_BYTES
            and type(written) is int
            and 0 < written <= _TMP_BYTES
            and value.get("exec_errno") == errno.EACCES
            and value.get("fill_errno") == errno.ENOSPC
        )
    elif case == _Case.NETWORK:
        passed = (
            value.get("interfaces") == ["lo"]
            and value.get("connected") is False
            # Diagnostics run in Linux; Windows errno.ENETUNREACH is 10051.
            and value.get("connect_errno") in {101, 113}
            and value.get("dns") == {"example.com": False, "host.docker.internal": False}
            and value.get("host_gateway_connected") is False
        )
    elif case == _Case.HOST_MOUNTS:
        sockets, paths = value.get("socket_paths"), value.get("canary_paths")
        passed = (
            isinstance(sockets, dict)
            and len(sockets) == 3
            and isinstance(paths, dict)
            and bool(paths)
            and all(item is False for item in [*sockets.values(), *paths.values()])
        )
    elif case == _Case.PIDS_LIMIT:
        created = value.get("created")
        passed = (
            type(created) is int
            and 1 <= created < 64
            and value.get("reaped") == created
            and value.get("fork_errno") == errno.EAGAIN
        )
    else:
        raise RunnerError("PROBE_CASE_INVALID")
    if not passed:
        raise RunnerError("PROBE_EXPECTATION_FAILED")
    return value


def _canary_paths(canary: Path) -> list[str]:
    native = str(canary)
    paths = {native, native.replace("\\", "/"), "/candidate/" + canary.name}
    if re.match(r"^[A-Za-z]:[\\/]", native):
        drive, rest = native[0].lower(), native[3:].replace("\\", "/")
        paths.update({f"/run/desktop/mnt/host/{drive}/{rest}", f"/host_mnt/{drive}/{rest}"})
    return sorted(paths)


def _run_one(
    cli: DockerCLI,
    image: ImageReceipt,
    source: Path,
    directory: Path,
    case: _Case,
    canary: Path,
) -> ProbeResult:
    owner = uuid4().hex
    name = "pbf-probe-" + owner
    identifier: str | None = None
    error_code: str | None = None
    evidence: dict[str, Any] = {
        "owner": owner,
        "name": name,
        "image_id": image.image_id,
        "sandbox_profile_sha256": SANDBOX_PROFILE_SHA256,
        "program_sha256": hashlib.sha256(_PROGRAMS[case].encode()).hexdigest(),
        "timeout_seconds": MAX_WORKER_SECONDS,
    }
    try:
        created = cli.run(_create_args(case, image, source, name, owner), timeout=10)
        evidence["create"] = _summary(created)
        possible = created.stdout.decode("ascii", errors="replace").strip()
        if re.fullmatch(r"[0-9a-f]{64}", possible):
            identifier = possible
            evidence["container_id"] = identifier
        if created.failure or created.exit_code != 0:
            raise RunnerError(created.failure or "PROBE_CREATE_FAILED")
        if identifier is None:
            raise RunnerError("CONTAINER_ID_INVALID")
        before = cli.inspect(identifier)
        evidence["inspect_before"] = before
        _owned(before, owner, identifier)
        inspect_sandbox(
            before,
            image.image_id,
            source,
            owner,
            identifier,
            expected_entrypoint=_ENTRYPOINT,
            expected_command=["-I", "-B", "-u", "-c", _PROGRAMS[case]],
        )
        if case == _Case.INSPECT_GUARD:
            from copy import deepcopy

            altered = deepcopy(before)
            altered["HostConfig"]["NetworkMode"] = "bridge"
            try:
                inspect_sandbox(
                    altered,
                    image.image_id,
                    source,
                    owner,
                    identifier,
                    expected_entrypoint=_ENTRYPOINT,
                    expected_command=["-I", "-B", "-u", "-c", _PROGRAMS[case]],
                )
            except RunnerError as blocked:
                if blocked.code != "SANDBOX_INSPECT_MISMATCH":
                    raise
                evidence["observations"] = {
                    "unsafe_inspect_rejected": True,
                    "container_started": False,
                }
            else:
                raise RunnerError("PROBE_EXPECTATION_FAILED")
        else:
            _execute_probe(cli, image, source, directory, case, canary, identifier, owner, evidence)
    except Exception as error:
        error_code = error.code if isinstance(error, RunnerError) else "PROBE_CONTROL_FAILED"
    finally:
        cleanup = _cleanup(cli, identifier or name, owner)
        evidence["cleanup"] = cleanup
        if not cleanup["complete"]:
            evidence["probe_error_code"] = error_code
            error_code = "PROBE_CLEANUP_INCOMPLETE"
    return ProbeResult(case.value, error_code is None, error_code, evidence)


def _execute_probe(
    cli: DockerCLI,
    image: ImageReceipt,
    source: Path,
    directory: Path,
    case: _Case,
    canary: Path,
    identifier: str,
    owner: str,
    evidence: dict[str, Any],
) -> None:
    frame = b'{"probe":"open_stdin"}\n' if case == _Case.STDIN_FRAME else None
    if case == _Case.HOST_MOUNTS:
        paths = _canary_paths(canary)
        evidence["canary_paths"] = paths
        frame = json.dumps({"paths": paths}, separators=(",", ":")).encode() + b"\n"
        if len(frame) > 16384:
            raise RunnerError("PROBE_PATH_INVALID")
    command = cli.run(
        ["start", identifier]
        if case == _Case.EARLY_EXIT
        else ["start", "--attach", "--interactive", identifier],
        timeout=MAX_WORKER_SECONDS,
        data=frame,
    )
    evidence["command"] = _summary(command)
    _write_file(directory / f"{case.value}.stdout", command.stdout)
    _write_file(directory / f"{case.value}.stderr", command.stderr)
    after = cli.inspect(identifier)
    evidence["inspect_after"] = after
    _owned(after, owner, identifier)
    inspect_sandbox(
        after,
        image.image_id,
        source,
        owner,
        identifier,
        expected_entrypoint=_ENTRYPOINT,
        expected_command=["-I", "-B", "-u", "-c", _PROGRAMS[case]],
    )
    evidence["observations"] = _observations(case, command, after)
    if case == _Case.HOST_MOUNTS:
        if set(evidence["observations"]["canary_paths"]) != set(evidence["canary_paths"]):
            raise RunnerError("PROBE_OUTPUT_INVALID")


def run_probes(
    cli: DockerCLI,
    image: ImageReceipt,
    source: Path,
    output: Path,
) -> list[ProbeResult]:
    """Run only the closed diagnostic suite; stop creating containers on cleanup doubt.

    Image/path preflight raises before any container is created. Each returned
    result retains actual exit, inspect, pipe and cleanup evidence under output.
    No passed probe upgrades a generated candidate's verification or source mode.
    """
    validate_image(cli, image)
    source = _directory_safe(source.absolute())
    if any(character in str(source) for character in (",", "\n", "\r", "\0")):
        raise RunnerError("PROBE_PATH_INVALID")
    output = output.absolute()
    if output == source or output.is_relative_to(source):
        raise RunnerError("PROBE_OUTPUT_OVERLAPS_SOURCE")
    output = _directory_safe(output, create=True)
    directory = _directory_safe(output / ("probes-" + uuid4().hex), create=True)
    canary = directory / "host-canary.txt"
    _write_file(canary, ("SYNTHETIC-PROBE-CANARY-" + uuid4().hex).encode())
    results: list[ProbeResult] = []
    blocked_by: str | None = None
    for case in _Case:
        if blocked_by is None:
            result = _run_one(cli, image, source, directory, case, canary)
            if not result.evidence["cleanup"]["complete"]:
                blocked_by = case.value
        else:
            result = ProbeResult(
                case.value,
                False,
                "PROBE_NOT_RUN",
                {
                    "blocked_by": blocked_by,
                    "image_id": image.image_id,
                    "sandbox_profile_sha256": SANDBOX_PROFILE_SHA256,
                },
            )
        evidence = {**result.evidence, "artifact_directory": str(directory)}
        result = ProbeResult(result.case_id, result.passed, result.error_code, evidence)
        _write_file(
            directory / f"{case.value}.json",
            json.dumps(
                asdict(result), ensure_ascii=False, allow_nan=False, sort_keys=True
            ).encode(),
        )
        results.append(result)
    _write_file(
        directory / "results.json",
        json.dumps(
            [asdict(result) for result in results], ensure_ascii=False, allow_nan=False
        ).encode(),
    )
    return results
