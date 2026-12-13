"""Explicit Windows-only lifecycle for this project's pinned, local-only Ollama.

No runtime installation, inference, global environment edits, or broad cleanup.
The portable archive is installed separately by the operator. State is append-only
and stop checks the recorded process identity rather than matching a name alone.
Prelaunch archive/tree hashes do not defeat a malicious same-privilege process
that can replace runtime files after verification; this is not a host sandbox.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import stat
import subprocess
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.40.16"
ARCHIVE_SHA256 = "50fcf5ad54277f2fa5d173ebfc93bcb017adbc0c9ef2314daabc96ca9e6aa64e"
MODEL = "qwen3:4b-instruct-2507-q4_K_M"
Q4_CODER_MODEL = "qwen2.5-coder:7b-instruct-q4_K_M"
MODEL_DIGESTS = {
    MODEL: "0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0",
    "qwen3.5:4b-q4_K_M": "d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04",
    "qwen2.5-coder:7b-instruct-q3_K_M": "bb739a02927ef1dd238b0fa05813c8fe1d87cc793abdfaa30349cf7265135ecf",
    Q4_CODER_MODEL: "dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364",
}
# Exact official Q4 weights only; all other models retain their 4GiB layer cap.
Q4_WEIGHTS_DIGEST = "sha256:60e05f2100071479f596b964f89f510f057ce397ea22f2833a0cfe029bfc2463"
Q4_WEIGHTS_BYTES = 4_683_074_048
ORIGIN = "http://127.0.0.1:11434"
STATE_LIMIT = 1_048_576
START_TIMEOUT = 30.0


class LauncherError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _base() -> Path:
    return ROOT / ".local" / "ollama"


def _exe() -> Path:
    return _base() / f"v{VERSION}" / "ollama.exe"


def _state_file() -> Path:
    return _base() / "server-state.jsonl"


def _reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _directory(path: Path, *, create: bool = False) -> Path:
    if not path.is_absolute() or ".." in path.parts or str(path).startswith(("\\\\", "//")):
        raise LauncherError("UNSAFE_LOCAL_PATH")
    for parent in reversed((path, *path.parents)):
        try:
            info = parent.lstat()
        except FileNotFoundError:
            if create:
                continue
            raise LauncherError("LOCAL_DIRECTORY_MISSING") from None
        if stat.S_ISLNK(info.st_mode) or _reparse(info) or not stat.S_ISDIR(info.st_mode):
            raise LauncherError("UNSAFE_LOCAL_PATH")
    if create:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    for parent in (path, *path.parents):
        info = parent.lstat()
        if stat.S_ISLNK(info.st_mode) or _reparse(info) or not stat.S_ISDIR(info.st_mode):
            raise LauncherError("UNSAFE_LOCAL_PATH")
    if path.resolve() != path:
        raise LauncherError("UNSAFE_LOCAL_PATH")
    return path


def _file(path: Path) -> os.stat_result:
    _directory(path.parent)
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_ISLNK(info.st_mode)
        or _reparse(info)
        or info.st_nlink != 1
    ):
        raise LauncherError("UNSAFE_LOCAL_FILE")
    return info


def _identity(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise LauncherError("INVALID_LOCAL_METADATA")
        result[key] = value
    return result


def _constant(_value: str) -> None:
    raise LauncherError("INVALID_LOCAL_METADATA")


def _json(raw: str | bytes) -> Any:
    return json.loads(raw, object_pairs_hook=_json_object, parse_constant=_constant)


def _system_root() -> Path:
    # This is the only inherited setting read. Never copy the ambient environment.
    root = Path(os.environ.get("SystemRoot", "C:/Windows"))
    if not root.is_absolute():
        raise LauncherError("INVALID_WINDOWS_CONFIGURATION")
    return root


def child_environment(*, create: bool = True) -> dict[str, str]:
    base = _base()
    home, appdata, temporary = base / "home", base / "appdata", base / "temp"
    models = ROOT / ".local" / "models"
    if create:
        for directory in (home, appdata, temporary, models):
            _directory(directory, create=True)
    system = _system_root()
    return {
        "SystemRoot": str(system),
        "WINDIR": str(system),
        "COMSPEC": str(system / "System32" / "cmd.exe"),
        "PATH": os.pathsep.join((str(_exe().parent), str(system / "System32"))),
        "USERPROFILE": str(home),
        "HOME": str(home),
        "LOCALAPPDATA": str(appdata),
        "APPDATA": str(appdata),
        "TEMP": str(temporary),
        "TMP": str(temporary),
        "OLLAMA_HOST": "127.0.0.1:11434",
        "OLLAMA_NO_CLOUD": "1",
        "OLLAMA_MODELS": str(models),
        "OLLAMA_FLASH_ATTENTION": "1",
        "OLLAMA_KV_CACHE_TYPE": "q8_0",
        "OLLAMA_NUM_PARALLEL": "1",
        "OLLAMA_MAX_LOADED_MODELS": "1",
    }


def _powershell(script: str) -> Any:
    executable = _system_root() / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    result = subprocess.run(
        [
            str(executable),
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false); " + script,
        ],
        cwd=ROOT,
        env=child_environment(create=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=8,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=False,
    )
    if result.returncode != 0 or len(result.stdout.encode("utf-8")) > 16_384:
        raise LauncherError("WINDOWS_METADATA_UNAVAILABLE")
    return _json(result.stdout) if result.stdout.strip() else None


def _listeners() -> set[int]:
    data = _powershell(
        "$ErrorActionPreference='Stop'; @(Get-NetTCPConnection -State Listen "
        "-ErrorAction Stop | Where-Object {$_.LocalPort -eq 11434} | "
        "Select-Object -ExpandProperty OwningProcess -Unique) | ConvertTo-Json -Compress"
    )
    values = data if isinstance(data, list) else ([] if data is None else [data])
    if any(type(value) is not int or value <= 0 for value in values):
        raise LauncherError("INVALID_LISTENER_METADATA")
    return set(values)


def _process(pid: int) -> dict[str, Any] | None:
    if type(pid) is not int or pid <= 0:
        raise LauncherError("INVALID_LOCAL_PID")
    data = _powershell(
        "$ErrorActionPreference='Stop'; Get-CimInstance Win32_Process "
        f"-Filter 'ProcessId = {pid}' | Select-Object ProcessId,ExecutablePath,CommandLine,"
        "@{Name='CreationDate';Expression={$_.CreationDate.ToUniversalTime().ToString('o')}} "
        "| ConvertTo-Json -Compress"
    )
    if data is not None and not isinstance(data, dict):
        raise LauncherError("INVALID_PROCESS_METADATA")
    return data


def _owned(info: dict[str, Any] | None, state: dict[str, Any]) -> bool:
    if info is None:
        return False
    executable, command = info.get("ExecutablePath"), info.get("CommandLine")
    expected = str(_exe())
    return (
        info.get("ProcessId") == state.get("pid")
        and isinstance(executable, str)
        and executable.casefold() == expected.casefold()
        and isinstance(command, str)
        and command.strip().casefold()
        in {(expected + " serve").casefold(), ('"' + expected + '" serve').casefold()}
        and isinstance(info.get("CreationDate"), str)
        and bool(info["CreationDate"])
        and info["CreationDate"] == state.get("process_created_at")
        and state.get("executable") == expected
        and state.get("version") == VERSION
    )


def _load_state() -> dict[str, Any] | None:
    path = _state_file()
    if not path.exists():
        if path.is_symlink():
            raise LauncherError("UNSAFE_LOCAL_FILE")
        return None
    before = _file(path)
    if not 0 < before.st_size <= STATE_LIMIT:
        raise LauncherError("INVALID_LOCAL_STATE")
    raw = path.read_bytes()
    if _identity(_file(path)) != _identity(before) or len(raw) != before.st_size:
        raise LauncherError("LOCAL_STATE_CHANGED")
    entries = [_json(line) for line in raw.splitlines()]
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or entry.get("event") not in {"started", "stopped"}
            or type(entry.get("pid")) is not int
            or entry["pid"] <= 0
            or entry.get("executable") != str(_exe())
            or entry.get("version") != VERSION
            or not isinstance(entry.get("process_created_at"), str)
            or not entry["process_created_at"]
        ):
            raise LauncherError("INVALID_LOCAL_STATE")
    if not entries:
        raise LauncherError("INVALID_LOCAL_STATE")
    latest: dict[str, Any] = entries[-1]
    return latest


def _append_state(state: dict[str, Any], event: str) -> None:
    _directory(_base(), create=True)
    path = _state_file()
    try:
        before = _file(path)
    except FileNotFoundError:
        before = None
    entry = {**state, "event": event, "recorded_at": datetime.now(UTC).isoformat()}
    raw = json.dumps(entry, sort_keys=True, separators=(",", ":"), allow_nan=False).encode() + b"\n"
    flags = os.O_WRONLY | os.O_APPEND | getattr(os, "O_BINARY", 0)
    if before is None:
        flags |= os.O_CREAT | os.O_EXCL
    flags |= getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "ab") as output:
        opened = os.fstat(output.fileno())
        if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1 or _reparse(opened):
            raise LauncherError("UNSAFE_LOCAL_FILE")
        if before is not None and _identity(before) != _identity(opened):
            raise LauncherError("LOCAL_STATE_CHANGED")
        if opened.st_size + len(raw) > STATE_LIMIT:
            raise LauncherError("LOCAL_STATE_SIZE_LIMIT")
        output.write(raw)
        output.flush()
        os.fsync(output.fileno())
    _file(path)


def _verify_runtime() -> None:
    archive = _base() / f"v{VERSION}.zip"
    before = _file(archive)
    checksum = hashlib.sha256()
    with archive.open("rb") as source:
        if _identity(os.fstat(source.fileno())) != _identity(before):
            raise LauncherError("RUNTIME_ARCHIVE_CHANGED")
        for chunk in iter(lambda: source.read(1_048_576), b""):
            checksum.update(chunk)
        if (
            _identity(_file(archive)) != _identity(before)
            or _identity(os.fstat(source.fileno())) != _identity(before)
            or checksum.hexdigest() != ARCHIVE_SHA256
        ):
            raise LauncherError("RUNTIME_ARCHIVE_HASH_MISMATCH")
        source.seek(0)
        try:
            with zipfile.ZipFile(source) as zipped:
                entries, directories = _runtime_layout(zipped)
                _runtime_tree(directories, set(entries))
                snapshots = {}
                for name, entry in entries.items():
                    target = _exe().parent.joinpath(*name.split("/"))
                    expected, size = hashlib.sha256(), 0
                    with zipped.open(entry) as member:
                        for chunk in iter(lambda: member.read(1_048_576), b""):
                            size += len(chunk)
                            if size > entry.file_size:
                                raise LauncherError("RUNTIME_ZIP_SIZE_LIMIT")
                            expected.update(chunk)
                    if size != entry.file_size:
                        raise LauncherError("RUNTIME_ZIP_SIZE_LIMIT")
                    actual, identity = _runtime_file_hash(target, entry.file_size)
                    if actual != expected.hexdigest():
                        raise LauncherError("RUNTIME_FILE_HASH_MISMATCH")
                    snapshots[target] = identity
                _runtime_tree(directories, set(entries))
                for path, identity in snapshots.items():
                    _reject_runtime_streams(path)
                    if _identity(_file(path)) != identity:
                        raise LauncherError("RUNTIME_FILE_CHANGED")
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
            raise LauncherError("INVALID_RUNTIME_ARCHIVE") from None
        if _identity(_file(archive)) != _identity(before) or _identity(
            os.fstat(source.fileno())
        ) != _identity(before):
            raise LauncherError("RUNTIME_ARCHIVE_CHANGED")


def _runtime_member(entry: zipfile.ZipInfo) -> tuple[str, bool]:
    name = entry.orig_filename
    directory = entry.is_dir()
    clean = name[:-1] if directory else name
    parts = clean.split("/")
    kind = stat.S_IFMT(entry.external_attr >> 16)
    reserved = {"CON", "PRN", "AUX", "NUL"}
    reserved.update(f"{prefix}{number}" for prefix in ("COM", "LPT") for number in range(1, 10))
    if (
        not clean
        or "\\" in name
        or ":" in name
        or any(ord(char) < 32 or ord(char) == 127 for char in name)
        or any(part in {"", ".", ".."} or part.endswith((" ", ".")) for part in parts)
        or any(part.split(".")[0].upper() in reserved for part in parts)
        or kind not in {0, stat.S_IFREG, stat.S_IFDIR}
        or (kind == stat.S_IFREG and directory)
        or (kind == stat.S_IFDIR and not directory)
        or entry.external_attr & 0x400
        or entry.flag_bits & 1
        or entry.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
        or entry.file_size > 4 * 1024**3
    ):
        raise LauncherError("UNSAFE_RUNTIME_ZIP_ENTRY")
    extra = entry.extra
    while extra:
        if len(extra) < 4:
            raise LauncherError("UNSAFE_RUNTIME_ZIP_ENTRY")
        kind, length = int.from_bytes(extra[:2], "little"), int.from_bytes(extra[2:4], "little")
        if kind in {0x000D, 0x756E} or len(extra) < length + 4:
            raise LauncherError("UNSAFE_RUNTIME_ZIP_ENTRY")
        extra = extra[length + 4 :]
    return clean, directory


def _runtime_layout(
    zipped: zipfile.ZipFile,
) -> tuple[dict[str, zipfile.ZipInfo], set[str]]:
    infos = zipped.infolist()
    if not infos or len(infos) > 8192 or sum(info.file_size for info in infos) > 8 * 1024**3:
        raise LauncherError("RUNTIME_ZIP_SIZE_LIMIT")
    explicit: set[str] = set()
    paths: dict[str, tuple[str, bool]] = {}
    entries: dict[str, zipfile.ZipInfo] = {}
    directories = {""}
    for info in infos:
        name, directory = _runtime_member(info)
        folded = name.casefold()
        if folded in explicit:
            raise LauncherError("UNSAFE_RUNTIME_ZIP_ENTRY")
        explicit.add(folded)
        parts = name.split("/")
        for index in range(1, len(parts) + 1):
            prefix = "/".join(parts[:index])
            is_directory = index < len(parts) or directory
            existing = paths.get(prefix.casefold())
            if existing is not None and existing != (prefix, is_directory):
                raise LauncherError("UNSAFE_RUNTIME_ZIP_ENTRY")
            paths[prefix.casefold()] = prefix, is_directory
            if is_directory:
                directories.add(prefix)
        if not directory:
            entries[name] = info
    if "ollama.exe" not in entries:
        raise LauncherError("RUNTIME_EXECUTABLE_MISSING")
    return entries, directories


def _runtime_tree(directories: set[str], files: set[str]) -> None:
    root = _directory(_exe().parent)
    for name in sorted(directories, key=lambda value: len(value.split("/"))):
        target = _directory(root.joinpath(*name.split("/")) if name else root)
        _reject_runtime_streams(target)
        expected = {
            item.rsplit("/", 1)[-1]
            for item in files | (directories - {""})
            if item.rpartition("/")[0] == name
        }
        observed: set[str] = set()
        for child in target.iterdir():
            observed.add(child.name)
            if len(observed) > len(expected):
                raise LauncherError("RUNTIME_TREE_MISMATCH")
        if observed != expected:
            raise LauncherError("RUNTIME_TREE_MISMATCH")


def _reject_runtime_streams(path: Path) -> None:
    if os.name != "nt":
        # POSIX colon names are ordinary entries, covered by exact-tree checks.
        return
    import ctypes
    from ctypes import wintypes

    class StreamData(ctypes.Structure):
        _fields_ = [("size", ctypes.c_longlong), ("name", ctypes.c_wchar * 296)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    first = kernel.FindFirstStreamW
    first.argtypes = [wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(StreamData), wintypes.DWORD]
    first.restype = wintypes.HANDLE
    following = kernel.FindNextStreamW
    following.argtypes = [wintypes.HANDLE, ctypes.POINTER(StreamData)]
    following.restype = wintypes.BOOL
    close = kernel.FindClose
    close.argtypes, close.restype = [wintypes.HANDLE], wintypes.BOOL
    data = StreamData()
    handle = first(str(path), 0, ctypes.byref(data), 0)
    if handle == ctypes.c_void_p(-1).value:
        if ctypes.get_last_error() == 38:  # A directory/empty file with no streams.
            return
        raise LauncherError("RUNTIME_STREAM_METADATA_UNAVAILABLE")
    try:
        while True:
            if data.name != "::$DATA":
                raise LauncherError("RUNTIME_ALTERNATE_STREAM_FORBIDDEN")
            if not following(handle, ctypes.byref(data)):
                if ctypes.get_last_error() != 38:  # ERROR_HANDLE_EOF
                    raise LauncherError("RUNTIME_STREAM_METADATA_UNAVAILABLE")
                break
    finally:
        close(handle)


def _runtime_file_hash(path: Path, size: int) -> tuple[str, tuple[int, int, int, int]]:
    before = _file(path)
    if before.st_size != size:
        raise LauncherError("RUNTIME_FILE_HASH_MISMATCH")
    _reject_runtime_streams(path)
    checksum, read = hashlib.sha256(), 0
    with path.open("rb") as source:
        if _identity(os.fstat(source.fileno())) != _identity(before):
            raise LauncherError("RUNTIME_FILE_CHANGED")
        for chunk in iter(lambda: source.read(1_048_576), b""):
            read += len(chunk)
            if read > size:
                raise LauncherError("RUNTIME_FILE_CHANGED")
            checksum.update(chunk)
        if _identity(os.fstat(source.fileno())) != _identity(before):
            raise LauncherError("RUNTIME_FILE_CHANGED")
    if _identity(_file(path)) != _identity(before) or read != size:
        raise LauncherError("RUNTIME_FILE_CHANGED")
    return checksum.hexdigest(), _identity(before)


def _api_version() -> str:
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=1.0) as client:
        with client.stream("GET", ORIGIN + "/api/version") as response:
            if response.status_code != 200:
                raise LauncherError("LOCAL_VERSION_UNAVAILABLE")
            raw = bytearray()
            for chunk in response.iter_bytes():
                if len(raw) + len(chunk) > 4096:
                    raise LauncherError("LOCAL_VERSION_TOO_LARGE")
                raw.extend(chunk)
            value = _json(bytes(raw))
    if not isinstance(value, dict) or value.get("version") != VERSION:
        raise LauncherError("LOCAL_VERSION_MISMATCH")
    return VERSION


def _running(state: dict[str, Any] | None, listeners: set[int]) -> bool:
    return (
        state is not None
        and state["event"] == "started"
        and listeners == {state["pid"]}
        and _owned(_process(state["pid"]), state)
    )


def _metadata(status: str, pid: int | None = None) -> dict[str, Any]:
    return {"status": status, "version": VERSION, "model": MODEL, "pid": pid, "endpoint": ORIGIN}


def start() -> dict[str, Any]:
    _verify_runtime()
    state, listeners = _load_state(), _listeners()
    if listeners:
        if not _running(state, listeners):
            raise LauncherError("UNMANAGED_LOCAL_SERVER")
        _api_version()
        return _metadata("running", state["pid"] if state else None)
    if state is not None and _process(state["pid"]) is not None:
        raise LauncherError("LOCAL_PROCESS_STATE_CONFLICT")
    environment = child_environment()
    logs = _directory(_base() / "logs", create=True)
    name = uuid4().hex
    with (
        (logs / f"{name}.stdout.log").open("xb") as stdout,
        (logs / f"{name}.stderr.log").open("xb") as stderr,
    ):
        process = subprocess.Popen(
            [str(_exe()), "serve"],
            cwd=_exe().parent,
            env=environment,
            stdout=stdout,
            stderr=stderr,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    deadline = time.monotonic() + START_TIMEOUT
    info = _process(process.pid)
    state = {
        "pid": process.pid,
        "executable": str(_exe()),
        "version": VERSION,
        "process_created_at": info.get("CreationDate") if info else None,
    }
    if not _owned(info, state):
        raise LauncherError("STARTED_PROCESS_IDENTITY_UNCONFIRMED")
    _append_state(state, "started")
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise LauncherError("LOCAL_SERVER_EXITED")
        listeners = _listeners()
        if listeners and listeners != {process.pid}:
            raise LauncherError("LOCAL_LISTENER_OWNERSHIP_MISMATCH")
        if listeners == {process.pid}:
            try:
                _api_version()
                return _metadata("running", process.pid)
            except (httpx.HTTPError, LauncherError):
                pass
        time.sleep(0.25)
    raise LauncherError("LOCAL_START_TIMEOUT")


def status() -> dict[str, Any]:
    state, listeners = _load_state(), _listeners()
    if _running(state, listeners):
        return _metadata("running", state["pid"] if state else None)
    if listeners:
        return _metadata("unmanaged")
    if state is not None and _process(state["pid"]) is not None:
        return _metadata("identity_unconfirmed")
    return _metadata("stopped")


def _model_manifest_snapshot(path: Path) -> tuple[bytes, str, tuple[int, int, int, int]]:
    """Read bounded, stable bytes after checking ordinary-file and stream policy."""
    before = _file(path)
    size = before.st_size
    if not 0 < size <= 131072:
        raise LauncherError("MODEL_MANIFEST_INVALID")
    checksum, identity = _runtime_file_hash(path, size)
    if identity != _identity(before):
        raise LauncherError("MODEL_MANIFEST_CHANGED")
    with path.open("rb") as source:
        if _identity(os.fstat(source.fileno())) != identity:
            raise LauncherError("MODEL_MANIFEST_CHANGED")
        raw = source.read(131073)
        if _identity(os.fstat(source.fileno())) != identity:
            raise LauncherError("MODEL_MANIFEST_CHANGED")
    if _identity(_file(path)) != identity or len(raw) != size:
        raise LauncherError("MODEL_MANIFEST_CHANGED")
    if hashlib.sha256(raw).hexdigest() != checksum:
        raise LauncherError("MODEL_MANIFEST_CHANGED")
    return raw, checksum, identity


def _model_manifest(value: Any, *, max_layers: int) -> dict[str, Any]:
    if (
        not isinstance(value, dict)
        or type(value.get("schemaVersion")) is not int
        or value["schemaVersion"] != 2
        or value.get("mediaType")
        not in {
            "application/vnd.docker.distribution.manifest.v2+json",
            "application/vnd.oci.image.manifest.v1+json",
        }
        or not isinstance(value.get("config"), dict)
        or not isinstance(value.get("layers"), list)
        or not 1 <= len(value["layers"]) <= max_layers
    ):
        raise LauncherError("MODEL_MANIFEST_INVALID")
    return value


def _canonical_model_manifest(value: dict[str, Any]) -> bytes:
    # Dict equality equates True with 1 and 2.0 with 2; canonical JSON does not.
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
    except (ValueError, TypeError, UnicodeError):
        raise LauncherError("MODEL_MANIFEST_INVALID") from None


def _model_layer_size_allowed(model: str, digest: object, size: object) -> bool:
    if type(size) is not int or size <= 0:
        return False
    return size <= 4 * 1024**3 or (
        model == Q4_CODER_MODEL and digest == Q4_WEIGHTS_DIGEST and size == Q4_WEIGHTS_BYTES
    )


def _verify_model_cache(model: str) -> str:
    """Return the actual tag SHA after verifying approved distribution provenance.

    Ollama may append exactly one source-manifest layer to a distribution. This
    changes the runtime tag SHA without changing approved model bytes. Neither
    the tag nor any cache content is rewritten by this read-only verifier.
    """
    if model not in MODEL_DIGESTS:
        raise LauncherError("UNAPPROVED_LOCAL_MODEL")
    family, tag = model.split(":")
    cache = ROOT / ".local" / "models"
    manifest_path = cache / "manifests" / "registry.ollama.ai" / "library" / family / tag
    raw, actual_digest, manifest_identity = _model_manifest_snapshot(manifest_path)
    distribution_digest = MODEL_DIGESTS[model]
    try:
        manifest_data = _json(raw)
    except (ValueError, UnicodeError, RecursionError):
        raise LauncherError(
            "MODEL_MANIFEST_INVALID"
            if actual_digest == distribution_digest
            else "MODEL_MANIFEST_DIGEST_MISMATCH"
        ) from None
    snapshots: dict[Path, tuple[int, int, int, int]] = {}
    if actual_digest == distribution_digest:
        manifest = _model_manifest(manifest_data, max_layers=20)
    else:
        manifest = _model_manifest(manifest_data, max_layers=21)
        provenance_layer = manifest["layers"][-1]
        if (
            not isinstance(provenance_layer, dict)
            or set(provenance_layer) != {"mediaType", "digest", "size"}
            or provenance_layer["mediaType"]
            != "application/vnd.docker.distribution.manifest.v2+json"
            or provenance_layer["digest"] != "sha256:" + distribution_digest
            or type(provenance_layer["size"]) is not int
            or not 0 < provenance_layer["size"] <= 131072
        ):
            raise LauncherError("MODEL_MANIFEST_DIGEST_MISMATCH")
        source_path = cache / "blobs" / ("sha256-" + distribution_digest)
        source_raw, source_digest, source_identity = _model_manifest_snapshot(source_path)
        if source_digest != distribution_digest or len(source_raw) != provenance_layer["size"]:
            raise LauncherError("MODEL_MANIFEST_DIGEST_MISMATCH")
        original = _model_manifest(_json(source_raw), max_layers=20)
        stripped = {**manifest, "layers": manifest["layers"][:-1]}
        if _canonical_model_manifest(stripped) != _canonical_model_manifest(original):
            raise LauncherError("MODEL_MANIFEST_DIGEST_MISMATCH")
        snapshots[source_path] = source_identity
    total = 0
    for layer in [manifest["config"], *manifest["layers"]]:
        if (
            not isinstance(layer, dict)
            or not isinstance(layer.get("digest"), str)
            or re.fullmatch(r"sha256:[0-9a-f]{64}", layer["digest"]) is None
            or not _model_layer_size_allowed(model, layer.get("digest"), layer.get("size"))
        ):
            raise LauncherError("MODEL_MANIFEST_INVALID")
        total += layer["size"]
        if total > 8 * 1024**3:
            raise LauncherError("MODEL_MANIFEST_INVALID")
        blob = cache / "blobs" / layer["digest"].replace(":", "-", 1)
        checksum, blob_identity = _runtime_file_hash(blob, layer["size"])
        if checksum != layer["digest"][7:]:
            raise LauncherError("MODEL_BLOB_DIGEST_MISMATCH")
        if blob in snapshots and snapshots[blob] != blob_identity:
            raise LauncherError("MODEL_CACHE_CHANGED")
        snapshots[blob] = blob_identity
    for path, identity in snapshots.items():
        if _identity(_file(path)) != identity:
            raise LauncherError("MODEL_CACHE_CHANGED")
    checksum, final_identity = _runtime_file_hash(manifest_path, manifest_identity[2])
    if checksum != actual_digest or final_identity != manifest_identity:
        raise LauncherError("MODEL_MANIFEST_CHANGED")
    return actual_digest


def _prepare_model_destinations(model: str) -> None:
    family, _ = model.split(":")
    cache = ROOT / ".local" / "models"
    for directory in (
        cache / "blobs",
        cache / "manifests" / "registry.ollama.ai" / "library" / family,
    ):
        _directory(directory, create=True)
        for index, path in enumerate(directory.iterdir()):
            if index >= 4096:
                raise LauncherError("MODEL_CACHE_FILE_LIMIT")
            _file(path)
            _reject_runtime_streams(path)


def pull(model: str = MODEL) -> dict[str, Any]:
    if model not in MODEL_DIGESTS:
        raise LauncherError("UNAPPROVED_LOCAL_MODEL")
    _verify_runtime()
    state, listeners = _load_state(), _listeners()
    if not _running(state, listeners):
        raise LauncherError("OWNED_SERVER_REQUIRED")
    _api_version()
    _prepare_model_destinations(model)
    logs = _directory(_base() / "logs", create=True)
    with (logs / f"{uuid4().hex}.pull.log").open("xb") as output:
        result = subprocess.run(
            [str(_exe()), "pull", model],
            cwd=_exe().parent,
            env=child_environment(),
            stdout=output,
            stderr=subprocess.STDOUT,
            timeout=3600,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    if result.returncode != 0:
        raise LauncherError("LOCAL_MODEL_PULL_FAILED")
    digest = _verify_model_cache(model)
    return {
        **_metadata("model_downloaded", state["pid"] if state else None),
        "model": model,
        "manifest_sha256": digest,
        "distribution_manifest_sha256": MODEL_DIGESTS[model],
        "all_layers_verified": True,
    }


def stop() -> dict[str, Any]:
    state = _load_state()
    if state is None or state["event"] != "started":
        raise LauncherError("OWNED_SERVER_STATE_REQUIRED")
    info = _process(state["pid"])
    if info is None:
        _append_state(state, "stopped")
        return _metadata("stopped", state["pid"])
    if not _owned(info, state):
        raise LauncherError("PROCESS_OWNERSHIP_MISMATCH")
    _powershell(f"$ErrorActionPreference='Stop'; Stop-Process -Id {state['pid']} -ErrorAction Stop")
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        remaining = _process(state["pid"])
        if remaining is None or remaining.get("CreationDate") != state["process_created_at"]:
            _append_state(state, "stopped")
            return _metadata("stopped", state["pid"])
        time.sleep(0.1)
    raise LauncherError("LOCAL_STOP_TIMEOUT")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("command", choices=("start", "status", "pull", "stop"))
    parser.add_argument("--model", help="Approved pinned model; applies only to pull")
    args = parser.parse_args(argv)
    try:
        if platform.system() != "Windows":
            raise LauncherError("WINDOWS_REQUIRED")
        if args.model is not None and args.command != "pull":
            raise LauncherError("MODEL_OPTION_REQUIRES_PULL")
        result = (
            pull(args.model or MODEL)
            if args.command == "pull"
            else {"start": start, "status": status, "stop": stop}[args.command]()
        )
        print(json.dumps(result, ensure_ascii=True))
        return 0
    except LauncherError as error:
        print(json.dumps({"status": "error", "error_code": error.code}))
    except Exception:
        print(json.dumps({"status": "error", "error_code": "LOCAL_LAUNCHER_FAILED"}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
