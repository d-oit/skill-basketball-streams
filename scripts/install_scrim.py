#!/usr/bin/env python3
"""install_scrim.py — build the pinned Scrim renderer from a digested source archive.

The daily runtime uses Scrim only for discovery/verification of already-known
listing pages. It is not a media player and never proves a stream. This script
owns the acquisition half:

    SCRIM_REVISION       a 40-hex commit, never a branch or a release tag
    SCRIM_ARCHIVE_SHA256 the digest of codeload's tarball at that commit
    SCRIM_VERSION        what the built binary must report

The archive is downloaded and compared before extraction, extraction refuses
absolute paths and `..` components, and the built binary's own `--version` is
checked. A failed pin stops the workflow with no Scrim process started.

Usage:
    python3 scripts/install_scrim.py --dest .tmp/scrim
    python3 scripts/install_scrim.py --dest .tmp/scrim --print-bin
    python3 scripts/install_scrim.py --check

Exit codes:
    0  PASS — the pinned binary exists (or --check printed the pins)
    1  FAIL — download, digest, extraction, build or version mismatch
    2  USAGE — bad arguments
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

SCRIM_REPO = "d-oit/scrim"
SCRIM_REVISION = "2c61e8d87769eb45c9a08dfb6d8b7786539debb9"
SCRIM_ARCHIVE_SHA256 = "96f5e0c0dea95a4cbe6903fe01ff43c6621ed03fde7daa6f046cb12b57dd299c"
SCRIM_VERSION = "0.3.0"
SCRIM_ARCHIVE_URL = (
    f"https://codeload.github.com/{SCRIM_REPO}/tar.gz/{SCRIM_REVISION}"
)
DOWNLOAD_TIMEOUT_SECONDS = 120
BUILD_TIMEOUT_SECONDS = 900
VERSION_RE = re.compile(r"\bscrim\s+(\d+\.\d+\.\d+)\b")


class InstallError(Exception):
    """A pin, an archive, a build or a version check failed."""


def archive_url() -> str:
    return SCRIM_ARCHIVE_URL


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_archive(path: Path, expected: str | None = None) -> None:
    expected = SCRIM_ARCHIVE_SHA256 if expected is None else expected
    actual = sha256_of(path)
    if actual != expected:
        raise InstallError(
            f"Scrim archive digest mismatch: expected {expected}, got {actual} "
            f"for {path} — refusing to extract or build it"
        )


def _safe_members(archive: tarfile.TarFile) -> list[tarfile.TarInfo]:
    """Archive members with absolute paths and traversal components removed.

    Vendor tarballs are not a trusted local source merely because their digest
    matched: a future pin could still contain a path that escapes the build
    directory. Refusing those members is cheap and keeps the pin's promise.
    """
    safe: list[tarfile.TarInfo] = []
    for member in archive.getmembers():
        name = member.name.replace("\\", "/")
        parts = [part for part in name.split("/") if part not in ("", ".")]
        if name.startswith("/") or ".." in parts:
            raise InstallError(f"unsafe archive member: {member.name!r}")
        if member.issym() or member.islnk():
            target = member.linkname.replace("\\", "/")
            if target.startswith("/") or ".." in [p for p in target.split("/") if p]:
                raise InstallError(
                    f"unsafe archive link {member.name!r} -> {member.linkname!r}"
                )
        safe.append(member)
    return safe


def extract_archive(path: Path, dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "r:gz") as archive:
        members = _safe_members(archive)
        # Python 3.12's data filter is a second, independent check on the same
        # members. Fall back on older interpreters, where the explicit
        # `_safe_members` validation above is the only guard.
        if hasattr(tarfile, "data_filter"):
            archive.extractall(dest, members=members, filter="data")
        else:  # pragma: no cover - exercised only on Python < 3.11.4
            archive.extractall(dest, members=members)
    roots = [p for p in dest.iterdir() if p.is_dir()]
    if len(roots) != 1:
        raise InstallError(
            f"expected one source directory in {dest}, found "
            f"{[p.name for p in roots]}"
        )
    source = roots[0]
    if not (source / "scrim" / "Cargo.toml").is_file():
        raise InstallError(f"{source} does not contain scrim/Cargo.toml")
    return source


def download(url: str, dest: Path) -> Path:
    try:
        with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
            dest.write_bytes(response.read())
    except (urllib.error.URLError, OSError) as exc:
        raise InstallError(f"could not download {url}: {exc}") from exc
    return dest


def binary_at(dest: Path) -> Path:
    return dest / "target" / "release" / ("scrim.exe" if os.name == "nt" else "scrim")


def reported_version(binary: Path) -> str:
    try:
        result = subprocess.run(
            [str(binary), "--version"], capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InstallError(f"could not run {binary} --version: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip() or "no output"
        raise InstallError(f"{binary} --version exited {result.returncode}: {detail}")
    match = VERSION_RE.search(result.stdout or "")
    if not match:
        raise InstallError(
            f"{binary} --version printed no version: {(result.stdout or '').strip()!r}"
        )
    return match.group(1)


def build(source: Path, dest: Path, binary: Path) -> None:
    cargo = shutil.which("cargo")
    if not cargo:
        raise InstallError(
            "cargo is not on PATH; the pinned Scrim source cannot be built"
        )
    command = [
        cargo,
        "build",
        "--release",
        "--locked",
        "--manifest-path",
        str(source / "scrim" / "Cargo.toml"),
        "--target-dir",
        str(dest / "target"),
    ]
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=BUILD_TIMEOUT_SECONDS
        )
    except subprocess.TimeoutExpired as exc:
        raise InstallError(
            f"cargo build exceeded {BUILD_TIMEOUT_SECONDS}s and was killed"
        ) from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[-4000:]
        raise InstallError(f"cargo build exited {result.returncode}: {detail}")
    if not binary.is_file():
        raise InstallError(f"cargo build succeeded without producing {binary}")


def install(
    dest: Path,
    *,
    archive: Path | None = None,
    rebuild: bool = False,
) -> Path:
    dest = dest.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    binary = binary_at(dest)
    if binary.is_file() and not rebuild:
        version = reported_version(binary)
        if version == SCRIM_VERSION:
            return binary
        raise InstallError(
            f"existing {binary} reports {version}, but this repository pins "
            f"{SCRIM_VERSION}; remove {dest} or pass --rebuild"
        )

    with tempfile.TemporaryDirectory(prefix="scrim-src-") as temporary:
        temporary_path = Path(temporary)
        archive_path = archive or temporary_path / "scrim.tar.gz"
        if archive is None:
            download(archive_url(), archive_path)
        else:
            archive_path = Path(archive)
        verify_archive(archive_path)
        source = extract_archive(archive_path, temporary_path / "src")
        build(source, dest, binary)

    version = reported_version(binary)
    if version != SCRIM_VERSION:
        raise InstallError(
            f"{binary} reports {version}, but this repository pins {SCRIM_VERSION}"
        )
    return binary


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build the pinned Scrim renderer from its digested archive."
    )
    parser.add_argument("--dest", default=".tmp/scrim")
    parser.add_argument("--archive", default=None, help="local archive for an offline build")
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--print-bin", action="store_true")
    parser.add_argument(
        "--check",
        action="store_true",
        help="print the pin and exit without downloading or building",
    )
    args = parser.parse_args()

    if args.check:
        print(
            f"OK: install_scrim: {SCRIM_REPO}@{SCRIM_REVISION} "
            f"v{SCRIM_VERSION} sha256={SCRIM_ARCHIVE_SHA256}"
        )
        return 0

    try:
        binary = install(
            Path(args.dest), archive=Path(args.archive) if args.archive else None,
            rebuild=args.rebuild,
        )
    except InstallError as exc:
        print(f"FAIL: install_scrim: {exc}", file=sys.stderr)
        return 1
    if args.print_bin:
        print(binary)
    else:
        print(f"OK: install_scrim: {binary} reports {SCRIM_VERSION}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
