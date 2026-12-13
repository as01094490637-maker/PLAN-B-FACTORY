"""Install only this project's checksum-pinned portable Ollama; never start it.

No system installer, model pull, credentials, proxy inheritance, or administrator
privileges. Filesystem checks do not defeat a malicious same-privilege host process.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import ssl
import stat
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic
from typing import Any, BinaryIO
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.40.16"
URL = "https://github.com/ollama/ollama/releases/download/v0.40.16/ollama-windows-amd64.zip"
SIZE = 1_618_244_995
SHA256 = "50fcf5ad54277f2fa5d173ebfc93bcb017adbc0c9ef2314daabc96ca9e6aa64e"
WORKERS = 8
CHUNK_BYTES = 8 * 1024 * 1024
ATTEMPTS = 3
DOWNLOAD_SECONDS = 1800
OFFICIAL_HOSTS = frozenset(
    {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
)


class InstallError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _directory(path: Path, *, create: bool = False) -> Path:
    if (
        not path.is_absolute()
        or ".." in path.parts
        or str(path).startswith(("\\\\", "//"))
        or not path.is_relative_to(ROOT / ".local")
    ):
        raise InstallError("UNSAFE_INSTALL_PATH")
    for parent in reversed((path, *path.parents)):
        try:
            info = parent.lstat()
        except FileNotFoundError:
            if create:
                continue
            raise InstallError("INSTALL_DIRECTORY_MISSING") from None
        if (
            not stat.S_ISDIR(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & 0x400
        ):
            raise InstallError("UNSAFE_INSTALL_PATH")
    if create:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    for parent in (path, *path.parents):
        info = parent.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & 0x400
        ):
            raise InstallError("UNSAFE_INSTALL_PATH")
    if path.resolve() != path:
        raise InstallError("UNSAFE_INSTALL_PATH")
    return path


def _file(path: Path) -> os.stat_result:
    _directory(path.parent)
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_ISLNK(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & 0x400
        or info.st_nlink != 1
    ):
        raise InstallError("UNSAFE_INSTALL_FILE")
    return info


def _identity(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _open(path: Path, *, append: bool = False) -> BinaryIO:
    _directory(path.parent)
    before = _file(path) if path.exists() or path.is_symlink() else None
    flags = (
        os.O_WRONLY | os.O_APPEND
        if append and before is not None
        else os.O_WRONLY | os.O_CREAT | os.O_EXCL
    )
    flags |= getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    opened = os.fstat(descriptor)
    if (
        opened.st_nlink != 1
        or not stat.S_ISREG(opened.st_mode)
        or (before is not None and _identity(opened) != _identity(before))
    ):
        os.close(descriptor)
        raise InstallError("INSTALL_FILE_CHANGED")
    return os.fdopen(descriptor, "ab" if append else "wb")


def _verify_open(path: Path, handle: BinaryIO, size: int, sha256: str) -> None:
    before = _file(path)
    if _identity(before) != _identity(os.fstat(handle.fileno())):
        raise InstallError("INSTALL_FILE_CHANGED")
    if before.st_size != size:
        raise InstallError("ARCHIVE_SIZE_MISMATCH")
    actual = hashlib.sha256()
    left = size
    while left:
        block = handle.read(min(1024 * 1024, left))
        if not block:
            raise InstallError("ARCHIVE_SIZE_MISMATCH")
        actual.update(block)
        left -= len(block)
    if handle.read(1):
        raise InstallError("ARCHIVE_SIZE_MISMATCH")
    if _identity(_file(path)) != _identity(before) or _identity(
        os.fstat(handle.fileno())
    ) != _identity(before):
        raise InstallError("INSTALL_FILE_CHANGED")
    if actual.hexdigest() != sha256:
        raise InstallError("ARCHIVE_HASH_MISMATCH")
    handle.seek(0)


def _verify(path: Path, size: int, sha256: str) -> None:
    _file(path)
    with path.open("rb") as handle:
        _verify_open(path, handle, size, sha256)


class _OfficialRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> Any:
        parsed = urllib.parse.urlsplit(newurl)
        if (
            parsed.scheme != "https"
            or parsed.hostname not in OFFICIAL_HOSTS
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
        ):
            raise InstallError("UNSAFE_DOWNLOAD_REDIRECT")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
        _OfficialRedirect(),
    )


def _remaining(deadline: float) -> float:
    left = deadline - monotonic()
    if left <= 0:
        raise InstallError("DOWNLOAD_DEADLINE")
    return min(30.0, left)


def _part(path: Path, start: int, end: int, total: int, url: str, deadline: float) -> None:
    for attempt in range(ATTEMPTS):
        offset = _file(path).st_size if path.exists() or path.is_symlink() else 0
        if offset > end - start + 1:
            raise InstallError("INVALID_DOWNLOAD_CACHE")
        if offset == end - start + 1:
            return
        begin = start + offset
        request = urllib.request.Request(
            url + "?pbf_range=" + str(begin) + "-" + str(end) + "&pbf_nonce=" + uuid4().hex,
            headers={
                "Range": f"bytes={begin}-{end}",
                "Accept-Encoding": "identity",
                "User-Agent": "PLAN-B-FACTORY-local-installer",
            },
        )
        try:
            with _opener().open(request, timeout=_remaining(deadline)) as response:
                if (
                    response.status != 206
                    or response.headers.get("Content-Range") != f"bytes {begin}-{end}/{total}"
                ):
                    raise InstallError("DOWNLOAD_RANGE_MISMATCH")
                if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                    raise InstallError("ENCODED_DOWNLOAD_FORBIDDEN")
                length = response.headers.get("Content-Length")
                if length is not None and length != str(end - begin + 1):
                    raise InstallError("DOWNLOAD_RANGE_MISMATCH")
                with _open(path, append=True) as output:
                    left = end - begin + 1
                    while left:
                        _remaining(deadline)
                        raw = response.read(min(65_536, left + 1))
                        if not raw:
                            raise InstallError("DOWNLOAD_INTERRUPTED")
                        if len(raw) > left:
                            raise InstallError("DOWNLOAD_RANGE_MISMATCH")
                        output.write(raw)
                        left -= len(raw)
                    if response.read(1):
                        raise InstallError("DOWNLOAD_RANGE_MISMATCH")
                    output.flush()
                    os.fsync(output.fileno())
                    opened = os.fstat(output.fileno())
                if _identity(_file(path)) != _identity(opened):
                    raise InstallError("INSTALL_FILE_CHANGED")
                return
        except InstallError as error:
            if error.code != "DOWNLOAD_INTERRUPTED" or attempt == ATTEMPTS - 1:
                raise
        except (OSError, urllib.error.URLError, TimeoutError):
            if attempt == ATTEMPTS - 1:
                raise InstallError("DOWNLOAD_FAILED") from None
    raise InstallError("DOWNLOAD_FAILED")


def _write_once(path: Path, content: bytes) -> None:
    if path.exists() or path.is_symlink():
        info = _file(path)
        if info.st_size != len(content) or path.read_bytes() != content:
            raise InstallError("EXISTING_METADATA_MISMATCH")
        return
    with _open(path) as output:
        output.write(content)
        output.flush()
        os.fsync(output.fileno())


def _download_archive(archive: Path, cache: Path, url: str, size: int, sha256: str) -> None:
    _directory(archive.parent, create=True)
    if archive.exists() or archive.is_symlink():
        _verify(archive, size, sha256)
        return
    _directory(cache, create=True)
    parts = [
        (index, begin, min(size - 1, begin + CHUNK_BYTES - 1))
        for index, begin in enumerate(range(0, size, CHUNK_BYTES))
    ]
    manifest = json.dumps(
        {"url": url, "size": size, "sha256": sha256, "chunk_bytes": CHUNK_BYTES}, sort_keys=True
    ).encode()
    allowed = {"manifest.json", "assembled.zip", *(f"{index:04d}.part" for index, _, _ in parts)}
    if any(child.name not in allowed for child in cache.iterdir()):
        raise InstallError("INVALID_DOWNLOAD_CACHE")
    if not (cache / "manifest.json").exists() and any(cache.iterdir()):
        raise InstallError("UNOWNED_DOWNLOAD_CACHE")
    _write_once(cache / "manifest.json", manifest)
    deadline = monotonic() + DOWNLOAD_SECONDS
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [
            pool.submit(_part, cache / f"{index:04d}.part", begin, end, size, url, deadline)
            for index, begin, end in parts
        ]
        for future in futures:
            future.result()
    pending = cache / "assembled.zip"
    existing = _file(pending).st_size if pending.exists() or pending.is_symlink() else 0
    if existing > size:
        raise InstallError("ARCHIVE_SIZE_MISMATCH")
    with _open(pending, append=True) as output:
        position = 0
        for index, begin, end in parts:
            source = cache / f"{index:04d}.part"
            if _file(source).st_size != end - begin + 1:
                raise InstallError("INVALID_DOWNLOAD_CACHE")
            with source.open("rb") as part:
                skip = max(0, min(end - begin + 1, existing - position))
                part.seek(skip)
                for block in iter(lambda: part.read(65_536), b""):
                    output.write(block)
            position += end - begin + 1
        output.flush()
        os.fsync(output.fileno())
    _verify(pending, size, sha256)
    # link+unlink publishes without replacing an existing destination on any OS.
    # The transient second link is created only from our just-verified own cache.
    os.link(pending, archive, follow_symlinks=False)
    pending.unlink()
    _verify(archive, size, sha256)


def _member(info: zipfile.ZipInfo) -> tuple[str, bool]:
    name = info.orig_filename
    directory = info.is_dir()
    clean = name[:-1] if directory else name
    parts = clean.split("/")
    mode = stat.S_IFMT(info.external_attr >> 16)
    if (
        not clean
        or "\\" in name
        or ":" in name
        or any(ord(char) < 32 or ord(char) == 127 for char in name)
        or any(part in {"", ".", ".."} or part.endswith((" ", ".")) for part in parts)
        or any(
            part.split(".")[0].upper()
            in {
                "CON",
                "PRN",
                "AUX",
                "NUL",
                *(f"COM{i}" for i in range(1, 10)),
                *(f"LPT{i}" for i in range(1, 10)),
            }
            for part in parts
        )
        or mode not in {0, stat.S_IFREG, stat.S_IFDIR}
        or (mode == stat.S_IFDIR and not directory)
        or (mode == stat.S_IFREG and directory)
        or info.external_attr & 0x400
        or info.flag_bits & 1
        or info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
        or info.file_size > 4 * 1024**3
    ):
        raise InstallError("UNSAFE_ZIP_ENTRY")
    extra = info.extra
    while extra:
        if len(extra) < 4:
            raise InstallError("UNSAFE_ZIP_ENTRY")
        kind, length = int.from_bytes(extra[:2], "little"), int.from_bytes(extra[2:4], "little")
        if kind in {0x000D, 0x756E} or len(extra) < length + 4:
            raise InstallError("UNSAFE_ZIP_ENTRY")
        extra = extra[length + 4 :]
    return clean, directory


def _crc(path: Path) -> tuple[int, int]:
    before = _file(path)
    size, crc = 0, 0
    with path.open("rb") as handle:
        if _identity(os.fstat(handle.fileno())) != _identity(before):
            raise InstallError("INSTALL_FILE_CHANGED")
        for block in iter(lambda: handle.read(65_536), b""):
            size += len(block)
            if size > before.st_size:
                raise InstallError("INSTALL_FILE_CHANGED")
            crc = zlib.crc32(block, crc)
        if _identity(os.fstat(handle.fileno())) != _identity(before):
            raise InstallError("INSTALL_FILE_CHANGED")
    if _identity(_file(path)) != _identity(before) or size != before.st_size:
        raise InstallError("INSTALL_FILE_CHANGED")
    return size, crc


def _extract_archive(archive: Path, destination: Path, size: int, sha256: str) -> tuple[int, int]:
    archive_identity = _identity(_file(archive))
    with archive.open("rb") as handle:
        _verify_open(archive, handle, size, sha256)
        with zipfile.ZipFile(handle) as zipped:
            entries = zipped.infolist()
            if (
                not entries
                or len(entries) > 8192
                or sum(info.file_size for info in entries) > 8 * 1024**3
            ):
                raise InstallError("ZIP_SIZE_LIMIT")
            descriptors = [(info, *_member(info)) for info in entries]
            names: dict[str, bool] = {}
            for _info, name, directory in descriptors:
                folded = name.casefold()
                if folded in names or any(
                    names.get("/".join(name.split("/")[:i]).casefold()) is False
                    for i in range(1, len(name.split("/")))
                ):
                    raise InstallError("UNSAFE_ZIP_ENTRY")
                names[folded] = directory
            if any(
                not directory and any(other.startswith(name + "/") for other in names)
                for name, directory in names.items()
            ):
                raise InstallError("UNSAFE_ZIP_ENTRY")
            _directory(destination, create=True)
            for info, name, directory in descriptors:
                target = destination.joinpath(*name.split("/"))
                if not target.is_relative_to(destination):
                    raise InstallError("UNSAFE_ZIP_ENTRY")
                if directory:
                    _directory(target, create=True)
                    continue
                _directory(target.parent, create=True)
                if target.exists() or target.is_symlink():
                    if _file(target).st_size != info.file_size or _crc(target) != (
                        info.file_size,
                        info.CRC,
                    ):
                        raise InstallError("EXISTING_FILE_MISMATCH")
                    continue
                with zipped.open(info) as source, _open(target) as output:
                    written = 0
                    for block in iter(lambda: source.read(65_536), b""):
                        written += len(block)
                        if written > info.file_size:
                            raise InstallError("ZIP_SIZE_LIMIT")
                        output.write(block)
                    output.flush()
                    os.fsync(output.fileno())
                if written != info.file_size or _crc(target) != (info.file_size, info.CRC):
                    raise InstallError("EXTRACTED_FILE_MISMATCH")
        if any(
            _identity(info) != archive_identity
            for info in (_file(archive), os.fstat(handle.fileno()))
        ):
            raise InstallError("INSTALL_FILE_CHANGED")
    return sum(not directory for _, _, directory in descriptors), sum(
        info.file_size for info in entries
    )


def _record_runtime(base: Path, files: int, unpacked: int) -> None:
    _write_once(
        base / "runtime.json",
        json.dumps(
            {
                "version": VERSION,
                "source_url": URL,
                "archive_sha256": SHA256,
                "archive_size": SIZE,
                "directory": "v" + VERSION,
                "files": files,
                "uncompressed_bytes": unpacked,
                "verification": "archive_sha256_size_and_entry_crc_size",
                "runtime_executed": False,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode(),
    )


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    try:
        if platform.system() != "Windows" or platform.machine().lower() not in {"amd64", "x86_64"}:
            raise InstallError("WINDOWS_AMD64_REQUIRED")
        base = _directory(ROOT / ".local" / "ollama", create=True)
        archive = base / ("v" + VERSION + ".zip")
        cache = base / (".download-v" + VERSION + "-" + SHA256[:16])
        _download_archive(archive, cache, URL, SIZE, SHA256)
        files, unpacked = _extract_archive(archive, base / ("v" + VERSION), SIZE, SHA256)
        _record_runtime(base, files, unpacked)
        print(
            json.dumps(
                {
                    "status": "INSTALLED",
                    "version": VERSION,
                    "archive_sha256": SHA256,
                    "files": files,
                    "runtime_started": False,
                }
            )
        )
        return 0
    except InstallError as error:
        print(json.dumps({"status": "REJECTED", "error_code": error.code}))
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError):
        print(json.dumps({"status": "REJECTED", "error_code": "LOCAL_INSTALL_FAILED"}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
