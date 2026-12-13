"""Only owned children are stopped, and service environments exclude test secrets."""

import subprocess
from typing import cast

import pytest

from scripts.verify_phase2 import service_environment, stop_process

pytestmark = pytest.mark.phase3


def test_service_environment_excludes_model_and_admin_credentials() -> None:
    parent = {
        "SystemRoot": "C:/Windows",
        "PATH": "synthetic-path",
        "HOME": "/tmp",
        "OPENAI_API_KEY": "synthetic-model-secret",
        "PG_PASSWORD": "synthetic-admin-secret",
        "PBF_TEST_ADMIN_DSN": "synthetic-admin-dsn",
        "CONTROLLER_TOKEN": "synthetic-capability",
        "PYTHONPATH": "untrusted-path",
    }
    child = service_environment(parent)
    assert child["SystemRoot"] == "C:/Windows"
    assert child["PATH"] == "synthetic-path"
    assert child["PYTHONUTF8"] == "1"
    assert not set(child) & {
        "OPENAI_API_KEY",
        "PG_PASSWORD",
        "PBF_TEST_ADMIN_DSN",
        "CONTROLLER_TOKEN",
        "PYTHONPATH",
    }


class FakeProcess:
    def __init__(self, exited: bool = False, stalled: bool = False) -> None:
        self.exited, self.stalled = exited, stalled
        self.calls: list[str] = []

    def poll(self) -> int | None:
        return 0 if self.exited else None

    def terminate(self) -> None:
        self.calls.append("terminate")

    def wait(self, timeout: int) -> int:
        self.calls.append("wait:" + str(timeout))
        if self.stalled:
            self.stalled = False
            raise subprocess.TimeoutExpired("owned-test-process", timeout)
        self.exited = True
        return 0

    def kill(self) -> None:
        self.calls.append("kill")


@pytest.mark.parametrize(
    "stalled,expected",
    [(False, ["terminate", "wait:10"]), (True, ["terminate", "wait:10", "kill", "wait:5"])],
)
def test_owned_child_has_bounded_graceful_and_forced_stop(
    stalled: bool, expected: list[str]
) -> None:
    process = FakeProcess(stalled=stalled)
    stop_process(cast(subprocess.Popen[bytes], process))
    assert process.calls == expected and process.exited


def test_already_exited_child_is_not_signalled() -> None:
    process = FakeProcess(exited=True)
    stop_process(cast(subprocess.Popen[bytes], process))
    stop_process(None)
    assert process.calls == []
