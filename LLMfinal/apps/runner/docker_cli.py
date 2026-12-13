"""Fixed local Docker CLI transport with bounded pipes; no shell or model commands."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from apps.control_plane.generation.storage import _directory_safe, _read_file, _write_file

from .contracts import (
    MAX_WORKER_STDERR_BYTES,
    MAX_WORKER_STDOUT_BYTES,
    RunnerError,
    decode_json_object,
)


@dataclass(frozen=True)
class CommandResult:
    exit_code: int
    stdout: bytes
    stderr: bytes
    duration_ms: int
    failure: str | None


def bounded_process(
    command: list[str],
    env: dict[str, str],
    *,
    timeout: float,
    data: bytes | None = None,
    stdout_limit: int = MAX_WORKER_STDOUT_BYTES,
    stderr_limit: int = MAX_WORKER_STDERR_BYTES,
) -> CommandResult:
    """Drain both streams concurrently; even flood/blocked-stdin cannot grow host buffers."""
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not 0 < timeout <= 600
        or not command
        or type(stdout_limit) is not int
        or not 0 < stdout_limit <= MAX_WORKER_STDOUT_BYTES
        or type(stderr_limit) is not int
        or not 0 < stderr_limit <= MAX_WORKER_STDERR_BYTES
    ):
        raise RunnerError("PROCESS_LIMIT_INVALID")
    started = time.monotonic()
    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        shell=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    overflow, writer_failed = threading.Event(), threading.Event()
    output, errors = bytearray(), bytearray()

    def read(stream: Any, destination: bytearray, limit: int) -> None:
        try:
            while True:
                chunk = stream.read1(8192)
                if not chunk:
                    return
                remaining = limit - len(destination)
                destination.extend(chunk[: max(0, remaining)])
                if len(chunk) > remaining:
                    overflow.set()
                    return
        except (OSError, ValueError):
            writer_failed.set()

    def write() -> None:
        try:
            assert process.stdin is not None and data is not None
            process.stdin.write(data)
            process.stdin.flush()
            # Do not close/have the worker await EOF: named-pipe half-close is not portable.
        except (OSError, ValueError):
            writer_failed.set()

    readers = [
        threading.Thread(target=read, args=(process.stdout, output, stdout_limit), daemon=True),
        threading.Thread(target=read, args=(process.stderr, errors, stderr_limit), daemon=True),
    ]
    for thread in readers:
        thread.start()
    writer = threading.Thread(target=write, daemon=True) if data is not None else None
    if writer is not None:
        writer.start()
    failure = None
    try:
        while process.poll() is None:
            if overflow.is_set():
                failure = "PROCESS_OUTPUT_LIMIT"
                break
            if time.monotonic() - started >= timeout:
                failure = "PROCESS_TIMEOUT"
                break
            time.sleep(0.01)
        if failure is not None:
            process.kill()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
            failure = failure or "PROCESS_REAP_TIMEOUT"
        for thread in readers:
            thread.join(timeout=1)
        if any(thread.is_alive() for thread in readers):
            failure = failure or "PROCESS_PIPE_INCOMPLETE"
        if overflow.is_set():
            failure = failure or "PROCESS_OUTPUT_LIMIT"
        if writer_failed.is_set() and process.returncode == 0:
            failure = failure or "PROCESS_PIPE_ERROR"
    finally:
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass
        if writer is not None:
            writer.join(timeout=0.2)
    return CommandResult(
        process.returncode if process.returncode is not None else -1,
        bytes(output),
        bytes(errors),
        int((time.monotonic() - started) * 1000),
        failure,
    )


class DockerCLI:
    def __init__(self, config_root: Path) -> None:
        executable = shutil.which("docker")
        if executable is None:
            raise RunnerError("DOCKER_CLI_MISSING")
        self.executable = str(Path(executable).resolve(strict=True))
        self.config = _directory_safe(config_root.absolute(), create=True)
        path = self.config / "config.json"
        expected = b'{"auths":{},"proxies":{}}'
        if path.exists():
            if _read_file(path, 4096) != expected:
                raise RunnerError("DOCKER_CONFIG_NOT_STERILE")
        else:
            _write_file(path, expected)
        self.endpoint = (
            "npipe:////./pipe/dockerDesktopLinuxEngine"
            if os.name == "nt"
            else "unix:///var/run/docker.sock"
        )
        self.environment = {
            key: os.environ[key]
            for key in ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "COMSPEC")
            if key in os.environ
        }
        self.environment.update(DOCKER_CLI_HINTS="false", DOCKER_CLI_EXPERIMENTAL="disabled")

    def run(
        self, args: list[str], *, timeout: float = 10, data: bytes | None = None
    ) -> CommandResult:
        # All callers are trusted runner methods. There is no command/args field in VerifyRequest.
        return bounded_process(
            [self.executable, "--config", str(self.config), "--host", self.endpoint, *args],
            self.environment,
            timeout=timeout,
            data=data,
        )

    def object(self, args: list[str], *, timeout: float = 10) -> dict[str, Any]:
        result = self.run(args, timeout=timeout)
        if result.failure is not None or result.exit_code != 0:
            raise RunnerError(result.failure or "DOCKER_CONTROL_FAILED")
        return decode_json_object(result.stdout, MAX_WORKER_STDOUT_BYTES)

    def inspect(self, container_id: str) -> dict[str, Any]:
        if re.fullmatch(r"[0-9a-f]{64}", container_id) is None:
            raise RunnerError("CONTAINER_ID_INVALID")
        return self.object(["inspect", "--format", "{{json .}}", container_id])

    def inspect_image(self, image_id: str) -> dict[str, Any]:
        if re.fullmatch(r"sha256:[0-9a-f]{64}", image_id) is None:
            raise RunnerError("IMAGE_ID_INVALID")
        result = self.object(["image", "inspect", "--format", "{{json .}}", image_id])
        if result.get("Id") != image_id or result.get("Os") != "linux":
            raise RunnerError("IMAGE_IDENTITY_INVALID")
        return result

    def preflight(self) -> dict[str, Any]:
        result = self.object(["version", "--format", "{{json .Server}}"])
        if result.get("Os") != "linux":
            raise RunnerError("LINUX_DOCKER_REQUIRED")
        return result


def output_digest(result: CommandResult) -> str:
    return hashlib.sha256(result.stdout).hexdigest()
