"""Small synthetic ZIPs and ranged HTTP mocks; no installer/network/model runs."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import ssl
import stat
import threading
import urllib.request
import zipfile
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from scripts import install_local_llm as installer

pytestmark = pytest.mark.phase4


@pytest.fixture
def base(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(installer, "ROOT", tmp_path)
    return installer._directory(tmp_path / ".local" / "ollama", create=True)


def archive(
    base: Path, entries: Sequence[tuple[str | zipfile.ZipInfo, bytes]], name: str = "tiny.zip"
) -> tuple[Path, int, str]:
    path = base / name
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
        for entry, content in entries:
            if isinstance(entry, str):
                original = entry
                entry = zipfile.ZipInfo(original)
                # On Windows ZipInfo normalizes backslashes before writing;
                # preserve actual malicious header bytes for this reader test.
                entry.filename = original
            zipped.writestr(entry, content)
    raw = path.read_bytes()
    return path, len(raw), hashlib.sha256(raw).hexdigest()


def test_size_and_sha256_are_required_before_any_extraction(base: Path) -> None:
    path, size, sha = archive(base, [("ollama.exe", b"synthetic inert binary")])
    destination = base / "v-test"
    for expected_size, expected_sha, code in (
        (size + 1, sha, "ARCHIVE_SIZE_MISMATCH"),
        (size, "0" * 64, "ARCHIVE_HASH_MISMATCH"),
    ):
        with pytest.raises(installer.InstallError, match="^" + code + "$"):
            installer._extract_archive(path, destination, expected_size, expected_sha)
        assert not destination.exists()


def test_existing_zip_is_verified_and_never_overwritten_or_redownloaded(
    base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = base / "existing.zip"
    path.write_bytes(b"preserve-existing-bytes")
    before = path.read_bytes()

    def forbid() -> None:
        raise AssertionError("Existing archive mismatch must not attempt HTTP")

    monkeypatch.setattr(installer, "_opener", forbid)
    with pytest.raises(installer.InstallError, match="^ARCHIVE_HASH_MISMATCH$"):
        installer._download_archive(path, base / "cache", installer.URL, len(before), "0" * 64)
    assert path.read_bytes() == before and not (base / "cache").exists()


def test_extraction_is_idempotent_without_prior_metadata_and_never_executes_source(
    base: Path,
) -> None:
    path, size, sha = archive(
        base,
        [
            ("ollama.exe", b"inert synthetic executable"),
            ("lib/cuda.dll", b"inert library"),
            ("source.py", b"raise RuntimeError('must never execute')\n"),
        ],
    )
    destination = installer._directory(base / "v-test", create=True)
    existing = destination / "ollama.exe"
    existing.write_bytes(b"inert synthetic executable")
    identity = installer._identity(existing.stat())
    first = installer._extract_archive(path, destination, size, sha)
    second = installer._extract_archive(path, destination, size, sha)
    assert first == second == (3, 80)
    assert installer._identity(existing.stat()) == identity
    assert not (base / "runtime.json").exists()
    assert not list(destination.rglob("__pycache__"))


def test_all_windows_unsafe_zip_names_and_case_collisions_fail_before_destination(
    base: Path,
) -> None:
    names = [
        "../outside.exe",
        "/absolute.exe",
        "C:/outside.exe",
        "x:stream",
        "dir\\evil.dll",
        "a//b",
        "a/./b",
        "a/../b",
        "trailing. ",
        "NUL.exe",
        "dir/COM1",
        "line\nname",
    ]
    for index, name in enumerate(names):
        path, size, sha = archive(base, [(name, b"unsafe")], f"bad-{index}.zip")
        destination = base / f"bad-{index}"
        with pytest.raises(installer.InstallError, match="^UNSAFE_ZIP_ENTRY$"):
            installer._extract_archive(path, destination, size, sha)
        assert not destination.exists()
    for index, entries in enumerate(
        [
            [("file.dll", b"a"), ("FILE.dll", b"b")],
            [("directory", b"a"), ("directory/file.dll", b"b")],
        ]
    ):
        path, size, sha = archive(base, entries, f"collision-{index}.zip")
        with pytest.raises(installer.InstallError, match="^UNSAFE_ZIP_ENTRY$"):
            installer._extract_archive(path, base / f"collision-{index}", size, sha)


def test_zip_symlinks_reparse_flags_and_unix_link_extras_are_forbidden(base: Path) -> None:
    for index, kind in enumerate(("symlink", "fifo", "reparse", "unixlink")):
        info = zipfile.ZipInfo("linked-file")
        info.create_system = 3
        info.external_attr = (stat.S_IFREG | 0o600) << 16
        if kind == "symlink":
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
        elif kind == "fifo":
            info.external_attr = (stat.S_IFIFO | 0o600) << 16
        elif kind == "reparse":
            info.external_attr |= 0x400
        else:
            info.extra = b"\x6e\x75\x00\x00"
        path, size, sha = archive(base, [(info, b"link-target")], f"link-{index}.zip")
        with pytest.raises(installer.InstallError, match="^UNSAFE_ZIP_ENTRY$"):
            installer._extract_archive(path, base / f"link-{index}", size, sha)


def test_existing_target_links_and_mismatched_bytes_are_preserved(base: Path) -> None:
    path, size, sha = archive(base, [("ollama.exe", b"expected")])
    outside = base / "preserved.bin"
    outside.write_bytes(b"expected")
    for kind in ("symlink", "hardlink", "mismatch", "directory-link"):
        destination = installer._directory(base / kind, create=True)
        target = destination / "ollama.exe"
        if kind == "symlink":
            os.symlink(outside, target)
        elif kind == "hardlink":
            os.link(outside, target)
        elif kind == "directory-link":
            actual = installer._directory(base / "actual-directory", create=True)
            (actual / "ollama.exe").write_bytes(b"expected")
            linked = destination / "linked"
            os.symlink(actual, linked, target_is_directory=True)
            linked_zip, linked_size, linked_sha = archive(
                base, [("linked/ollama.exe", b"expected")], "directory-link.zip"
            )
            with pytest.raises(installer.InstallError, match="^UNSAFE_INSTALL_PATH$"):
                installer._extract_archive(linked_zip, destination, linked_size, linked_sha)
            continue
        else:
            target.write_bytes(b"modified")
        with pytest.raises(installer.InstallError):
            installer._extract_archive(path, destination, size, sha)
        assert outside.read_bytes() == b"expected"
        if kind == "mismatch":
            assert target.read_bytes() == b"modified"


class Response(io.BytesIO):
    def __init__(self, content: bytes, begin: int, end: int, total: int) -> None:
        super().__init__(content)
        self.status = 206
        self.headers = {
            "Content-Range": f"bytes {begin}-{end}/{total}",
            "Content-Length": str(end - begin + 1),
        }
        self.partial_failure = False
        self._read_once = False

    def read(self, size: int | None = -1) -> bytes:
        if self.partial_failure:
            if self._read_once:
                raise OSError("synthetic interrupted transfer")
            self._read_once = True
            size = 3 if size is None or size < 0 else min(size, 3)
        return super().read(size)


class RangeAPI:
    def __init__(self, source: bytes) -> None:
        self.source = source
        self.requests: list[urllib.request.Request] = []
        self.fail_once = False
        self.status = 206
        self.bad_range = False
        self.extra = False
        self._lock = threading.Lock()

    def open(self, request: urllib.request.Request, timeout: float) -> Response:
        assert 0 < timeout <= 30
        with self._lock:
            self.requests.append(request)
            first_failure = self.fail_once
            self.fail_once = False
        range_header = request.get_header("Range")
        assert isinstance(range_header, str)
        match = re.fullmatch(r"bytes=([0-9]+)-([0-9]+)", range_header)
        assert match is not None
        begin, end = int(match[1]), int(match[2])
        assert request.get_header("Accept-encoding") == "identity"
        assert "pbf_nonce=" in request.full_url
        response = Response(
            self.source[begin : end + 1] + (b"X" if self.extra else b""),
            begin,
            end,
            len(self.source),
        )
        response.status, response.partial_failure = self.status, first_failure
        if self.bad_range:
            response.headers["Content-Range"] = "bytes 0-0/1"
        return response


def test_download_uses_eight_bounded_workers_and_verifies_entire_assembled_file(
    base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = b"range-download-synthetic-data" * 8
    api = RangeAPI(source)
    monkeypatch.setattr(installer, "_opener", lambda: api)
    monkeypatch.setattr(installer, "CHUNK_BYTES", 8)
    workers: list[int] = []

    def executor(*, max_workers: int) -> ThreadPoolExecutor:
        workers.append(max_workers)
        return ThreadPoolExecutor(max_workers=max_workers)

    monkeypatch.setattr(installer, "ThreadPoolExecutor", executor)
    path, cache = base / "download.zip", base / "own-cache"
    installer._download_archive(
        path, cache, installer.URL, len(source), hashlib.sha256(source).hexdigest()
    )
    assert workers == [8] and path.read_bytes() == source
    assert len(api.requests) == (len(source) + 7) // 8
    assert path.stat().st_nlink == 1 and not (cache / "assembled.zip").exists()
    manifest = json.loads((cache / "manifest.json").read_bytes())
    assert manifest["sha256"] == hashlib.sha256(source).hexdigest()


def test_partial_chunks_resume_only_from_owned_manifest_cache(
    base: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = b"123456789012"
    api = RangeAPI(source)
    api.fail_once = True
    monkeypatch.setattr(installer, "_opener", lambda: api)
    monkeypatch.setattr(installer, "CHUNK_BYTES", 8)
    monkeypatch.setattr(installer, "WORKERS", 1)
    monkeypatch.setattr(installer, "ATTEMPTS", 1)
    path, cache = base / "resume.zip", base / "resume-cache"
    arguments = (path, cache, installer.URL, len(source), hashlib.sha256(source).hexdigest())
    with pytest.raises(installer.InstallError, match="^DOWNLOAD_FAILED$"):
        installer._download_archive(*arguments)
    assert (cache / "0000.part").read_bytes() == b"123" and not path.exists()
    monkeypatch.setattr(installer, "ATTEMPTS", 3)
    installer._download_archive(*arguments)
    assert path.read_bytes() == source
    assert any(request.get_header("Range") == "bytes=3-7" for request in api.requests)
    unowned = installer._directory(base / "unowned-cache", create=True)
    (unowned / "0000.part").write_bytes(b"123")
    with pytest.raises(installer.InstallError, match="^UNOWNED_DOWNLOAD_CACHE$"):
        installer._download_archive(
            base / "new.zip",
            unowned,
            installer.URL,
            len(source),
            hashlib.sha256(source).hexdigest(),
        )


def test_download_hash_failure_never_publishes_archive_or_extracts(
    base: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = b"untrusted-same-size-data"
    api = RangeAPI(source)
    monkeypatch.setattr(installer, "_opener", lambda: api)
    path = base / "wrong-hash.zip"
    with pytest.raises(installer.InstallError, match="^ARCHIVE_HASH_MISMATCH$"):
        installer._download_archive(
            path, base / "bad-hash-cache", installer.URL, len(source), "0" * 64
        )
    assert not path.exists()
    assert not (base / ("v" + installer.VERSION)).exists()


def test_range_status_headers_and_response_size_cannot_bypass_download_bounds(
    base: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = b"01234567"
    for index, kind in enumerate(("status", "range", "extra")):
        api = RangeAPI(source)
        if kind == "status":
            api.status = 200
        elif kind == "range":
            api.bad_range = True
        else:
            api.extra = True
        monkeypatch.setattr(installer, "_opener", lambda api=api: api)
        path = base / f"bounded-{index}.zip"
        with pytest.raises(installer.InstallError, match="^DOWNLOAD_RANGE_MISMATCH$"):
            installer._download_archive(
                path,
                base / f"bounded-{index}-cache",
                installer.URL,
                len(source),
                hashlib.sha256(source).hexdigest(),
            )
        assert not path.exists() and len(api.requests) == 1


def test_https_verified_official_opener_has_no_proxy_or_unsafe_redirects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[Any] = []

    def capture(*handlers: Any) -> object:
        captured.extend(handlers)
        return object()

    def no_proxy_environment() -> None:
        raise AssertionError("Installer must not inspect inherited proxy settings")

    monkeypatch.setattr(urllib.request, "getproxies", no_proxy_environment)
    monkeypatch.setattr(urllib.request, "build_opener", capture)
    installer._opener()
    proxy = next(
        handler for handler in captured if isinstance(handler, urllib.request.ProxyHandler)
    )
    https = next(
        handler for handler in captured if isinstance(handler, urllib.request.HTTPSHandler)
    )
    assert proxy.__dict__["proxies"] == {}
    context = https.__dict__["_context"]
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    redirect = installer._OfficialRedirect()
    request = urllib.request.Request(installer.URL)
    for target in (
        "http://release-assets.githubusercontent.com/file",
        "https://outside.invalid/file",
        "https://user:password@github.com/file",
    ):
        with pytest.raises(installer.InstallError, match="^UNSAFE_DOWNLOAD_REDIRECT$"):
            redirect.redirect_request(request, None, 302, "Found", {}, target)


def test_runtime_evidence_is_pinned_write_once_and_does_not_claim_execution(base: Path) -> None:
    installer._record_runtime(base, 2, 100)
    path = base / "runtime.json"
    before = path.read_bytes()
    evidence = json.loads(before)
    assert evidence["version"] == "0.40.16"
    assert evidence["archive_size"] == 1618244995
    assert (
        evidence["archive_sha256"]
        == "50fcf5ad54277f2fa5d173ebfc93bcb017adbc0c9ef2314daabc96ca9e6aa64e"
    )
    assert evidence["source_url"] == installer.URL and evidence["runtime_executed"] is False
    installer._record_runtime(base, 2, 100)
    assert path.read_bytes() == before
    with pytest.raises(installer.InstallError, match="^EXISTING_METADATA_MISMATCH$"):
        installer._record_runtime(base, 3, 101)
    assert path.read_bytes() == before
