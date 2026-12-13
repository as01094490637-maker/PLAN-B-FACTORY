"""Lifecycle policy tests use tiny fixture files and mocks, never a local server."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import zipfile
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from scripts import local_llm as launcher

pytestmark = pytest.mark.phase4
HTTPX_CLIENT = httpx.Client
PORTABLE_FILES = {
    "ollama.exe": b"hand-authored executable fixture; never executed",
    "lib/ollama/llama-server.exe": b"hand-authored runner fixture; never executed",
    "lib/ollama/ggml-cpu.dll": b"plumless",
    "lib/ollama/cuda_v12/ggml-cuda.dll": b"hand-authored CUDA DLL fixture; never loaded",
}


def _archive(monkeypatch: pytest.MonkeyPatch, additional: dict[str, bytes] | None = None) -> None:
    archive = launcher._base() / f"v{launcher.VERSION}.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
        output.writestr("lib/", b"")
        for name, content in {**PORTABLE_FILES, **(additional or {})}.items():
            entry = zipfile.ZipInfo(name)
            # ZipInfo normally normalizes Windows backslashes when constructed;
            # retain adversarial central-directory spellings for the reader test.
            entry.filename, entry.orig_filename = name, name
            entry.compress_type = zipfile.ZIP_DEFLATED
            output.writestr(entry, content)
    monkeypatch.setattr(
        launcher, "ARCHIVE_SHA256", hashlib.sha256(archive.read_bytes()).hexdigest()
    )


@pytest.fixture(autouse=True)
def no_real_processes_or_http(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("Launcher unit tests must not start processes or contact servers")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(httpx, "Client", forbidden)


@pytest.fixture
def runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(launcher, "ROOT", tmp_path)
    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(launcher, "_system_root", lambda: tmp_path / "Windows")
    executable = launcher._exe()
    executable.parent.mkdir(parents=True)
    for name, content in PORTABLE_FILES.items():
        target = executable.parent / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    _archive(monkeypatch)
    return tmp_path


def state(pid: int = 9123) -> dict[str, Any]:
    return {
        "pid": pid,
        "executable": str(launcher._exe()),
        "version": launcher.VERSION,
        "process_created_at": "2026-11-20T00:00:00.0000000Z",
    }


def process_info(saved: dict[str, Any]) -> dict[str, Any]:
    return {
        "ProcessId": saved["pid"],
        "ExecutablePath": saved["executable"],
        "CommandLine": '"' + saved["executable"] + '" serve',
        "CreationDate": saved["process_created_at"],
    }


def running(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    saved = state()
    launcher._append_state(saved, "started")
    monkeypatch.setattr(launcher, "_listeners", lambda: {saved["pid"]})
    monkeypatch.setattr(launcher, "_process", lambda pid: process_info(saved))
    monkeypatch.setattr(launcher, "_api_version", lambda: launcher.VERSION)
    return saved


def test_runtime_verification_reads_real_zip_and_exact_tree_without_mutation(runtime: Path) -> None:
    before = {name: (launcher._exe().parent / name).read_bytes() for name in PORTABLE_FILES}
    launcher._verify_runtime()
    assert {name: (launcher._exe().parent / name).read_bytes() for name in PORTABLE_FILES} == before


@pytest.mark.parametrize(
    "name", ["ollama.exe", "lib/ollama/llama-server.exe", "lib/ollama/cuda_v12/ggml-cuda.dll"]
)
def test_replaced_executable_or_dll_fails_before_popen_or_port_queries(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    target = launcher._exe().parent / name
    raw = bytearray(target.read_bytes())
    raw[0] ^= 1  # Same size; the content hash must detect this replacement.
    target.write_bytes(raw)
    monkeypatch.setattr(
        launcher, "_listeners", lambda: pytest.fail("Tampered runtime reached port query")
    )
    with pytest.raises(launcher.LauncherError, match="RUNTIME_FILE_HASH_MISMATCH"):
        launcher.start()


def test_crc32_collision_still_fails_cryptographic_runtime_check(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original, replaced = b"plumless", b"buckeroo"
    assert len(original) == len(replaced)
    assert zlib.crc32(original) == zlib.crc32(replaced)
    assert hashlib.sha256(original).digest() != hashlib.sha256(replaced).digest()
    (launcher._exe().parent / "lib/ollama/ggml-cpu.dll").write_bytes(replaced)
    monkeypatch.setattr(
        launcher, "_listeners", lambda: pytest.fail("CRC collision reached port query")
    )
    with pytest.raises(launcher.LauncherError, match="RUNTIME_FILE_HASH_MISMATCH"):
        launcher.start()


@pytest.mark.parametrize("change", ["missing", "extra_dll", "extra_directory"])
def test_missing_or_additional_runtime_entries_fail_before_popen(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    root = launcher._exe().parent
    if change == "missing":
        (root / "lib/ollama/ggml-cpu.dll").unlink()
    elif change == "extra_dll":
        (root / "lib/ollama/unapproved.dll").write_bytes(b"not an official member")
    else:
        (root / "unapproved-directory").mkdir()
    monkeypatch.setattr(
        launcher, "_listeners", lambda: pytest.fail("Invalid tree reached port query")
    )
    with pytest.raises(launcher.LauncherError, match="RUNTIME_TREE_MISMATCH"):
        launcher.start()


def test_runtime_hardlink_is_rejected_before_popen(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = launcher._exe().parent / "lib/ollama/ggml-cpu.dll"
    os.link(target, runtime / "outside-runtime-copy.dll")
    monkeypatch.setattr(launcher, "_listeners", lambda: pytest.fail("Hardlink reached port query"))
    with pytest.raises(launcher.LauncherError, match="UNSAFE_LOCAL_FILE"):
        launcher.start()


def test_runtime_symlink_is_not_followed_even_when_target_bytes_match(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = launcher._exe().parent / "lib/ollama/ggml-cpu.dll"
    outside = runtime / "outside-runtime-copy.dll"
    outside.write_bytes(target.read_bytes())
    target.unlink()
    os.symlink(outside, target)
    monkeypatch.setattr(launcher, "_listeners", lambda: pytest.fail("Symlink reached port query"))
    with pytest.raises(launcher.LauncherError, match="UNSAFE_LOCAL_FILE"):
        launcher.start()


@pytest.mark.skipif(os.name != "nt", reason="NTFS alternate data streams are Windows-specific")
@pytest.mark.parametrize("on_directory", [False, True])
def test_runtime_ntfs_alternate_stream_is_rejected(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
    on_directory: bool,
) -> None:
    target = launcher._exe().parent / ("lib/ollama" if on_directory else "lib/ollama/ggml-cpu.dll")
    Path(str(target) + ":launcher-test-stream").write_bytes(b"unapproved named stream")
    monkeypatch.setattr(launcher, "_listeners", lambda: pytest.fail("ADS reached port query"))
    with pytest.raises(launcher.LauncherError, match="RUNTIME_ALTERNATE_STREAM_FORBIDDEN"):
        launcher.start()


@pytest.mark.parametrize(
    "unsafe",
    [
        "../escape.dll",
        "/absolute.dll",
        "lib\\evil.dll",
        "lib/evil.dll:stream",
        "lib/NUL.dll",
        "lib/trailing.dll.",
        "lib/ollama/GGML-CPU.dll",
    ],
)
def test_archive_path_or_case_collision_is_rejected_even_with_matching_zip_hash(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
    unsafe: str,
) -> None:
    _archive(monkeypatch, {unsafe: b"unapproved archive entry"})
    monkeypatch.setattr(
        launcher, "_listeners", lambda: pytest.fail("Unsafe ZIP reached port query")
    )
    with pytest.raises(launcher.LauncherError, match="UNSAFE_RUNTIME_ZIP_ENTRY"):
        launcher.start()


def test_child_environment_contains_only_fixed_local_and_windows_settings(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Environment:
        def get(self, key: str, default: str | None = None) -> str:
            assert key == "SystemRoot", "Ambient credential/home/proxy access is forbidden"
            return str(runtime / "Windows")

    # Restore only this function to exercise its actual one-key allowlist read.
    monkeypatch.setattr(
        launcher, "_system_root", lambda: Path(os.environ.get("SystemRoot", "C:/Windows"))
    )
    monkeypatch.setattr(launcher, "os", SimpleNamespace(environ=Environment(), pathsep=os.pathsep))
    environment = launcher.child_environment()
    assert environment["OLLAMA_HOST"] == "127.0.0.1:11434"
    assert environment["OLLAMA_NO_CLOUD"] == "1"
    assert environment["OLLAMA_FLASH_ATTENTION"] == "1"
    assert environment["OLLAMA_KV_CACHE_TYPE"] == "q8_0"
    assert environment["OLLAMA_NUM_PARALLEL"] == "1"
    assert environment["OLLAMA_MAX_LOADED_MODELS"] == "1"
    assert Path(environment["OLLAMA_MODELS"]) == runtime / ".local/models"
    for key in ("USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
        assert Path(environment[key]).is_relative_to(runtime / ".local")
        assert Path(environment[key]).is_dir()
    assert not any("KEY" in key or "TOKEN" in key or "PROXY" in key for key in environment)
    assert set(environment) == {
        "SystemRoot",
        "WINDIR",
        "COMSPEC",
        "PATH",
        "USERPROFILE",
        "HOME",
        "LOCALAPPDATA",
        "APPDATA",
        "TEMP",
        "TMP",
        "OLLAMA_HOST",
        "OLLAMA_NO_CLOUD",
        "OLLAMA_MODELS",
        "OLLAMA_FLASH_ATTENTION",
        "OLLAMA_KV_CACHE_TYPE",
        "OLLAMA_NUM_PARALLEL",
        "OLLAMA_MAX_LOADED_MODELS",
    }


def test_start_checks_archive_checksum_before_process_or_port_actions(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(launcher, "ARCHIVE_SHA256", "0" * 64)
    monkeypatch.setattr(
        launcher, "_listeners", lambda: pytest.fail("Hash failure must stop preflight")
    )
    with pytest.raises(launcher.LauncherError, match="RUNTIME_ARCHIVE_HASH_MISMATCH"):
        launcher.start()


def test_start_refuses_an_unmanaged_listener_without_reuse_or_kill(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(launcher, "_listeners", lambda: {4444})
    with pytest.raises(launcher.LauncherError, match="UNMANAGED_LOCAL_SERVER"):
        launcher.start()
    assert not launcher._state_file().exists()


def test_existing_owned_server_reuse_requires_exact_pid_process_and_version(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved = running(monkeypatch)
    before = launcher._state_file().read_bytes()
    assert launcher.start()["pid"] == saved["pid"]
    assert launcher._state_file().read_bytes() == before


def test_start_uses_hidden_sterile_child_and_append_only_process_identity(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved = state()
    snapshots: list[tuple[list[str], dict[str, Any]]] = []
    listeners = iter((set(), {saved["pid"]}))
    monkeypatch.setattr(launcher, "_listeners", lambda: next(listeners))
    monkeypatch.setattr(launcher, "_process", lambda pid: process_info(saved))
    monkeypatch.setattr(launcher, "_api_version", lambda: launcher.VERSION)

    def launch(args: list[str], **kwargs: Any) -> SimpleNamespace:
        snapshots.append((args, kwargs))
        assert not kwargs["stdout"].closed and not kwargs["stderr"].closed
        return SimpleNamespace(pid=saved["pid"], poll=lambda: None)

    monkeypatch.setattr(subprocess, "Popen", launch)
    assert launcher.start()["status"] == "running"
    command, options = snapshots[0]
    assert command == [str(launcher._exe()), "serve"]
    assert options["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert options["env"]["OLLAMA_NO_CLOUD"] == "1"
    assert options["cwd"] == launcher._exe().parent
    assert "OPENAI_API_KEY" not in options["env"]
    stored = launcher._load_state()
    assert stored is not None and stored["event"] == "started"
    assert stored["process_created_at"] == saved["process_created_at"]
    assert len(list((launcher._base() / "logs").iterdir())) == 2


@pytest.mark.parametrize(
    "changes",
    [
        {"ExecutablePath": "C:/other/ollama.exe"},
        {"CommandLine": "ollama.exe serve --host external"},
        {"CreationDate": "different-process-created-time"},
        {"ProcessId": 8888},
    ],
)
def test_stop_never_terminates_mismatching_or_reused_process(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
    changes: dict[str, Any],
) -> None:
    saved = state()
    launcher._append_state(saved, "started")
    before = launcher._state_file().read_bytes()
    monkeypatch.setattr(launcher, "_process", lambda pid: {**process_info(saved), **changes})
    monkeypatch.setattr(launcher, "_powershell", lambda script: pytest.fail("Unowned process kill"))
    with pytest.raises(launcher.LauncherError, match="PROCESS_OWNERSHIP_MISMATCH"):
        launcher.stop()
    assert launcher._state_file().read_bytes() == before


def test_stop_targets_only_owned_pid_and_preserves_previous_state_and_logs(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved = state()
    launcher._append_state(saved, "started")
    before = launcher._state_file().read_bytes()
    observations = iter((process_info(saved), None))
    commands: list[str] = []
    monkeypatch.setattr(launcher, "_process", lambda pid: next(observations))
    monkeypatch.setattr(launcher, "_powershell", lambda script: commands.append(script))
    assert launcher.stop()["status"] == "stopped"
    assert commands == [
        f"$ErrorActionPreference='Stop'; Stop-Process -Id {saved['pid']} -ErrorAction Stop"
    ]
    assert launcher._state_file().read_bytes().startswith(before)
    latest = launcher._load_state()
    assert latest is not None and latest["event"] == "stopped"
    assert launcher._exe().is_file()


def test_pull_only_fixed_model_against_owned_server_with_sterile_environment(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    running(monkeypatch)
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def download(args: list[str], **kwargs: Any) -> SimpleNamespace:
        calls.append((args, kwargs))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", download)
    monkeypatch.setattr(
        launcher, "_verify_model_cache", lambda model: launcher.MODEL_DIGESTS[model]
    )
    assert launcher.pull()["status"] == "model_downloaded"
    command, options = calls[0]
    assert command == [str(launcher._exe()), "pull", "qwen3:4b-instruct-2507-q4_K_M"]
    assert "--host" not in command
    assert options["env"]["OLLAMA_HOST"] == "127.0.0.1:11434"
    assert options["stderr"] == subprocess.STDOUT
    assert options["timeout"] == 3600
    assert options["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)


def test_pull_rejects_unknown_or_unowned_server_before_downloading(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(launcher, "_listeners", lambda: {1234})
    with pytest.raises(launcher.LauncherError, match="OWNED_SERVER_REQUIRED"):
        launcher.pull()


def test_status_uses_metadata_without_version_http_or_model_operations(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    saved = running(monkeypatch)
    monkeypatch.setattr(
        launcher, "_api_version", lambda: pytest.fail("Status must be metadata only")
    )
    result = launcher.status()
    assert result["status"] == "running" and result["pid"] == saved["pid"]
    monkeypatch.setattr(launcher, "_listeners", lambda: {5555})
    assert launcher.status()["status"] == "unmanaged"


def test_api_version_uses_only_bounded_loopback_request_without_environment_proxy(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: list[httpx.Request] = []
    settings: list[dict[str, Any]] = []

    def response(request: httpx.Request) -> httpx.Response:
        observed.append(request)
        return httpx.Response(200, json={"version": launcher.VERSION})

    def client(**kwargs: Any) -> httpx.Client:
        settings.append(kwargs)
        return HTTPX_CLIENT(transport=httpx.MockTransport(response), **kwargs)

    monkeypatch.setattr(httpx, "Client", client)
    assert launcher._api_version() == launcher.VERSION
    assert settings == [{"trust_env": False, "follow_redirects": False, "timeout": 1.0}]
    assert str(observed[0].url) == "http://127.0.0.1:11434/api/version"
    assert "authorization" not in observed[0].headers


@pytest.mark.parametrize(
    "payload",
    [
        {"version": "other-version"},
        {"version": "0.40.16", "extra": "x" * 5000},
    ],
)
def test_api_version_rejects_wrong_or_oversized_metadata(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, str],
) -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
    monkeypatch.setattr(
        httpx, "Client", lambda **kwargs: HTTPX_CLIENT(transport=transport, **kwargs)
    )
    with pytest.raises(launcher.LauncherError):
        launcher._api_version()


def test_windows_metadata_query_is_hidden_bounded_and_does_not_copy_environment(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []

    def query(args: list[str], **kwargs: Any) -> SimpleNamespace:
        captured.append({"args": args, **kwargs})
        return SimpleNamespace(returncode=0, stdout="[9123]")

    monkeypatch.setattr(subprocess, "run", query)
    assert launcher._listeners() == {9123}
    options = captured[0]
    assert options["timeout"] == 8
    assert options["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert "-NoProfile" in options["args"] and "-NonInteractive" in options["args"]
    assert not any("PROXY" in key or "KEY" in key for key in options["env"])
    assert "SilentlyContinue" not in options["args"][-1]


def test_main_requires_windows_and_never_prints_raw_errors_or_credentials(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    assert launcher.main(["start"]) == 1
    assert json.loads(capsys.readouterr().out)["error_code"] == "WINDOWS_REQUIRED"
    monkeypatch.setattr(platform, "system", lambda: "Windows")

    def failure() -> None:
        raise OSError("credential-canary and sensitive log text")

    monkeypatch.setattr(launcher, "status", failure)
    assert launcher.main(["status"]) == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out)["error_code"] == "LOCAL_LAUNCHER_FAILED"
    assert "credential-canary" not in captured.out + captured.err


def test_linked_local_runtime_or_state_is_rejected_without_modifying_target(
    runtime: Path,
    tmp_path: Path,
) -> None:
    target = tmp_path / "preserved.json"
    target.write_text("preserved", encoding="utf-8")
    os.symlink(target, launcher._state_file())
    with pytest.raises(launcher.LauncherError, match="UNSAFE_LOCAL_FILE"):
        launcher._append_state(state(), "started")
    assert target.read_text("utf-8") == "preserved"


def model_cache(monkeypatch: pytest.MonkeyPatch, model: str = launcher.MODEL) -> tuple[Path, Path]:
    """Tiny public OCI-shaped fixture; bytes are never loaded as a model."""
    cache = launcher.ROOT / ".local" / "models"
    config, weights = b'{"family":"fixture"}', b"hand-authored fake weights, never loaded"

    def layer(raw: bytes) -> dict[str, Any]:
        checksum = hashlib.sha256(raw).hexdigest()
        path = cache / "blobs" / ("sha256-" + checksum)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return {"digest": "sha256:" + checksum, "size": len(raw)}

    manifest: dict[str, Any] = {
        "schemaVersion": 2,
        "mediaType": "application/vnd.docker.distribution.manifest.v2+json",
        "config": layer(config),
        "layers": [layer(weights)],
    }
    family, tag = model.split(":")
    path = cache / "manifests" / "registry.ollama.ai" / "library" / family / tag
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(manifest).encode()
    path.write_bytes(raw)
    monkeypatch.setitem(launcher.MODEL_DIGESTS, model, hashlib.sha256(raw).hexdigest())
    return path, cache / "blobs" / manifest["layers"][0]["digest"].replace(":", "-", 1)


@pytest.mark.parametrize("model", list(launcher.MODEL_DIGESTS))
def test_model_cache_verifies_manifest_and_every_blob_without_loading_or_changing_files(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
    model: str,
) -> None:
    manifest, blob = model_cache(monkeypatch, model)
    before = manifest.read_bytes(), blob.read_bytes()
    assert launcher._verify_model_cache(model) == launcher.MODEL_DIGESTS[model]
    assert before == (manifest.read_bytes(), blob.read_bytes())


@pytest.mark.parametrize("target", ["manifest", "weights", "config"])
def test_corrupt_model_bytes_cannot_be_reported_as_verified(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
    target: str,
) -> None:
    manifest, blob = model_cache(monkeypatch)
    data = json.loads(manifest.read_bytes())
    if target == "manifest":
        blob = manifest
    elif target == "config":
        blob = launcher.ROOT / ".local/models/blobs" / data["config"]["digest"].replace(":", "-", 1)
    raw = bytearray(blob.read_bytes())
    raw[0] ^= 1
    blob.write_bytes(raw)
    with pytest.raises(launcher.LauncherError, match="MODEL_(?:MANIFEST|BLOB)_DIGEST_MISMATCH"):
        launcher._verify_model_cache(launcher.MODEL)


@pytest.mark.parametrize(
    "change", ["traversal", "bool_size", "zero_size", "too_large", "media_type", "too_many"]
)
def test_model_manifest_structure_is_bounded_even_when_the_pin_matches(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    manifest, _ = model_cache(monkeypatch)
    data = json.loads(manifest.read_bytes())
    layer = data["layers"][0]
    if change == "traversal":
        layer["digest"] = "../../preserved"
    elif change == "bool_size":
        layer["size"] = True
    elif change == "zero_size":
        layer["size"] = 0
    elif change == "too_large":
        layer["size"] = 4 * 1024**3 + 1
    elif change == "media_type":
        data["mediaType"] = "application/unsupported"
    else:
        data["layers"] = [layer] * 21
    raw = json.dumps(data).encode()
    manifest.write_bytes(raw)
    monkeypatch.setitem(launcher.MODEL_DIGESTS, launcher.MODEL, hashlib.sha256(raw).hexdigest())
    with pytest.raises(launcher.LauncherError, match="^MODEL_MANIFEST_INVALID$"):
        launcher._verify_model_cache(launcher.MODEL)


@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_linked_model_blob_never_reads_or_modifies_external_target(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    _, blob = model_cache(monkeypatch)
    external = runtime / "preserved-model"
    before = blob.read_bytes()
    external.write_bytes(before)
    blob.unlink()
    if kind == "symlink":
        os.symlink(external, blob)
    else:
        os.link(external, blob)
    with pytest.raises(launcher.LauncherError, match="UNSAFE_LOCAL_FILE"):
        launcher._verify_model_cache(launcher.MODEL)
    assert external.read_bytes() == before


def test_selected_pinned_model_pull_preserves_sterile_cli_and_reports_verified_digest(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    running(monkeypatch)
    model = "qwen2.5-coder:7b-instruct-q3_K_M"
    model_cache(monkeypatch, model)
    observed: list[list[str]] = []

    def download(args: list[str], **kwargs: Any) -> SimpleNamespace:
        observed.append(args)
        assert "OPENAI_API_KEY" not in kwargs["env"]
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", download)
    result = launcher.pull(model)
    assert observed == [[str(launcher._exe()), "pull", model]]
    assert result["model"] == model and result["all_layers_verified"] is True
    assert result["manifest_sha256"] == launcher.MODEL_DIGESTS[model]
    assert result["distribution_manifest_sha256"] == launcher.MODEL_DIGESTS[model]


def test_unapproved_model_and_wrong_command_fail_without_process_or_secret_output(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(launcher, "_verify_runtime", lambda: pytest.fail("Unexpected runtime read"))
    with pytest.raises(launcher.LauncherError, match="UNAPPROVED_LOCAL_MODEL"):
        launcher.pull("credential-canary:cloud")
    assert launcher.main(["pull", "--model", "credential-canary:cloud"]) == 1
    assert launcher.main(["status", "--model", launcher.MODEL]) == 1
    output = capsys.readouterr()
    assert "credential-canary" not in output.out + output.err
    assert "MODEL_OPTION_REQUIRES_PULL" in output.out


@pytest.mark.parametrize("location", ["blobs", "manifest"])
def test_pull_checks_linked_destinations_before_starting_downloader(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
    location: str,
) -> None:
    running(monkeypatch)
    manifest, blob = model_cache(monkeypatch)
    destination = blob if location == "blobs" else manifest
    original = destination.read_bytes()
    target = runtime / "preserved-download-target"
    target.write_bytes(original)
    destination.unlink()
    os.symlink(target, destination)
    # The autouse process guard must remain intact: rejection precedes the CLI.
    with pytest.raises(launcher.LauncherError, match="UNSAFE_LOCAL_FILE"):
        launcher.pull()
    assert target.read_bytes() == original


def provenance_model_cache(
    monkeypatch: pytest.MonkeyPatch,
    model: str = launcher.MODEL,
) -> tuple[Path, Path, Path]:
    """Ollama-shaped provenance fixture; no weights or processes are executed."""
    manifest, weights = model_cache(monkeypatch, model)
    raw = manifest.read_bytes()
    distribution = launcher.MODEL_DIGESTS[model]
    source = launcher.ROOT / ".local/models/blobs" / ("sha256-" + distribution)
    source.write_bytes(raw)
    local = json.loads(raw)
    local["layers"].append(
        {
            "mediaType": "application/vnd.docker.distribution.manifest.v2+json",
            "digest": "sha256:" + distribution,
            "size": len(raw),
        }
    )
    # Different whitespace/key order is harmless only after source verification.
    manifest.write_text(json.dumps(local, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    return manifest, source, weights


def test_exact_source_manifest_variant_returns_actual_tag_hash_without_mutating_cache(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manifest, source, weights = provenance_model_cache(monkeypatch)
    before = {path: path.read_bytes() for path in (manifest, source, weights)}
    actual = hashlib.sha256(before[manifest]).hexdigest()
    assert actual != launcher.MODEL_DIGESTS[launcher.MODEL]
    assert launcher._verify_model_cache(launcher.MODEL) == actual
    assert {path: path.read_bytes() for path in before} == before


@pytest.mark.parametrize(
    "change",
    [
        "model_digest",
        "config",
        "media_type",
        "schema_float",
        "base_size_float",
        "unknown_top_level",
        "unknown_layer",
        "duplicate_source",
        "source_not_last",
        "source_digest",
        "source_media_type",
        "source_size",
        "source_bool_size",
        "source_extra_key",
    ],
)
def test_provenance_variant_cannot_approve_other_manifest_semantics(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    manifest, _, _ = provenance_model_cache(monkeypatch)
    data = json.loads(manifest.read_bytes())
    layer = data["layers"][-1]
    if change == "model_digest":
        data["layers"][0]["digest"] = "sha256:" + "b" * 64
    elif change == "config":
        data["config"]["size"] += 1
    elif change == "media_type":
        data["mediaType"] = "application/vnd.oci.image.manifest.v1+json"
    elif change == "schema_float":
        data["schemaVersion"] = 2.0
    elif change == "base_size_float":
        data["layers"][0]["size"] = float(data["layers"][0]["size"])
    elif change == "unknown_top_level":
        data["unknown_authority"] = True
    elif change == "unknown_layer":
        data["layers"].insert(0, dict(data["layers"][0]))
    elif change == "duplicate_source":
        data["layers"].append(dict(layer))
    elif change == "source_not_last":
        data["layers"].reverse()
    elif change == "source_digest":
        layer["digest"] = "sha256:" + "c" * 64
    elif change == "source_media_type":
        layer["mediaType"] = "application/vnd.oci.image.manifest.v1+json"
    elif change == "source_size":
        layer["size"] += 1
    elif change == "source_bool_size":
        layer["size"] = True
    else:
        layer["url"] = "https://example.invalid/not-approved"
    manifest.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(launcher.LauncherError, match="MODEL_MANIFEST_(?:INVALID|DIGEST_MISMATCH)"):
        launcher._verify_model_cache(launcher.MODEL)


def test_tampered_source_blob_cannot_prove_original_distribution_identity(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, source, _ = provenance_model_cache(monkeypatch)
    raw = bytearray(source.read_bytes())
    raw[0] ^= 1
    source.write_bytes(raw)
    with pytest.raises(launcher.LauncherError, match="MODEL_MANIFEST_DIGEST_MISMATCH"):
        launcher._verify_model_cache(launcher.MODEL)


@pytest.mark.parametrize("target", ["config", "weights"])
def test_valid_source_manifest_does_not_skip_full_checks_of_actual_model_blobs(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
    target: str,
) -> None:
    manifest, _, weights = provenance_model_cache(monkeypatch)
    if target == "config":
        descriptor = json.loads(manifest.read_bytes())["config"]
        weights = runtime / ".local/models/blobs" / descriptor["digest"].replace(":", "-", 1)
    raw = bytearray(weights.read_bytes())
    raw[0] ^= 1
    weights.write_bytes(raw)
    with pytest.raises(launcher.LauncherError, match="MODEL_BLOB_DIGEST_MISMATCH"):
        launcher._verify_model_cache(launcher.MODEL)


@pytest.mark.parametrize("location", ["source", "manifest"])
@pytest.mark.parametrize("kind", ["symlink", "hardlink"])
def test_source_provenance_and_local_tag_cannot_be_linked_to_external_files(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
    location: str,
    kind: str,
) -> None:
    manifest, source, _ = provenance_model_cache(monkeypatch)
    path = source if location == "source" else manifest
    raw = path.read_bytes()
    external = runtime / "external-manifest"
    external.write_bytes(raw)
    path.unlink()
    if kind == "symlink":
        os.symlink(external, path)
    else:
        os.link(external, path)
    with pytest.raises(launcher.LauncherError, match="UNSAFE_LOCAL_FILE"):
        launcher._verify_model_cache(launcher.MODEL)
    assert external.read_bytes() == raw


def test_byte_identical_local_tag_replacement_during_blob_verification_is_rejected(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manifest, _, weights = provenance_model_cache(monkeypatch)
    hash_file = launcher._runtime_file_hash
    replaced = False

    def changed(path: Path, size: int) -> tuple[str, tuple[int, int, int, int]]:
        nonlocal replaced
        result = hash_file(path, size)
        if path == weights and not replaced:
            replacement = runtime / "identical-replacement"
            replacement.write_bytes(manifest.read_bytes())
            os.replace(replacement, manifest)
            replaced = True
        return result

    monkeypatch.setattr(launcher, "_runtime_file_hash", changed)
    with pytest.raises(launcher.LauncherError, match="MODEL_MANIFEST_CHANGED"):
        launcher._verify_model_cache(launcher.MODEL)
    assert replaced


def test_public_pull_reports_both_original_distribution_and_actual_local_tag_hash(
    runtime: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    running(monkeypatch)
    model = "qwen2.5-coder:7b-instruct-q3_K_M"
    manifest, _, _ = provenance_model_cache(monkeypatch, model)
    actual = hashlib.sha256(manifest.read_bytes()).hexdigest()
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=0))
    result = launcher.pull(model)
    assert result["manifest_sha256"] == actual
    assert result["distribution_manifest_sha256"] == launcher.MODEL_DIGESTS[model]
    assert result["manifest_sha256"] != result["distribution_manifest_sha256"]
    assert result["all_layers_verified"] is True


@pytest.mark.parametrize(
    ("model", "digest", "size", "allowed"),
    [
        (launcher.Q4_CODER_MODEL, launcher.Q4_WEIGHTS_DIGEST, launcher.Q4_WEIGHTS_BYTES, True),
        (launcher.Q4_CODER_MODEL, "sha256:" + "0" * 64, launcher.Q4_WEIGHTS_BYTES, False),
        (launcher.Q4_CODER_MODEL, launcher.Q4_WEIGHTS_DIGEST, launcher.Q4_WEIGHTS_BYTES + 1, False),
        ("qwen2.5-coder:7b-instruct-q3_K_M", launcher.Q4_WEIGHTS_DIGEST, launcher.Q4_WEIGHTS_BYTES, False),
        (launcher.MODEL, launcher.Q4_WEIGHTS_DIGEST, 4 * 1024**3 + 1, False),
        (launcher.Q4_CODER_MODEL, launcher.Q4_WEIGHTS_DIGEST, True, False),
        (launcher.Q4_CODER_MODEL, launcher.Q4_WEIGHTS_DIGEST, -1, False),
    ],
)
def test_only_exact_pinned_q4_weights_can_exceed_original_layer_cap(
    model: str, digest: str, size: int, allowed: bool
) -> None:
    assert launcher._model_layer_size_allowed(model, digest, size) is allowed
