#!/usr/bin/env python3
"""install_harness.py — the one installation path for the pinned do-harness binary.

Why this exists. `.github/workflows/verify.yml` and `AGENTS.md` both installed
the harness with

    curl -fsSL https://raw.githubusercontent.com/d-o-hub/do-harness/main/scripts/install.sh \\
      | sh -s -- --version v0.4.7

The `v0.4.7` pin names the *binary*, never the installer that runs first. `main`
is a branch: whoever can push to it decides what executes on this repository's
runner and on a maintainer's laptop, and the `--version` pin cannot tell that
installer changed. Two documents and one workflow each carried their own copy of
the command, so a fix in one place left the others wide.

So the acquisition is a committed script with a three-part pin, checked in this
order:

    INSTALLER_REVISION   the 40-hex do-harness commit the installer is read from
                         — a commit, not a branch and not a tag, because both
                         move
    INSTALLER_SHA256     the digest of `scripts/install.sh` at that revision
    PINNED_VERSION       the release the installer is asked for

The digest is compared before anything is executed, so a changed installer
stops the run with no installer process started. Only then is the binary
installed and its own `version` output compared to `PINNED_VERSION`, because an
installer that resolves a different artifact is exactly the drift the version
pin is supposed to prevent. CI and the documentation run this same command.

Note what the digest does and does not buy. It binds *this repository's* input
to a reviewed byte-for-byte installer; it does not make the upstream release
trustworthy. The installer still verifies the artifact against `checksums.txt`
from the release origin, which detects corruption and truncated downloads, not
a compromised origin. Moving to a release binary pinned and digested here
outright is the stronger form and is the natural next step if upstream's
release origin is ever treated as adversarial.

Usage:
    python3 scripts/install_harness.py [--bin-dir DIR] [--installer PATH]

Exit codes:
    0  PASS   — the pinned version is installed and reports itself
    1  FAIL   — the installer digest, its exit status, or the binary version did not check out
    2  USAGE  — bad arguments
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

INSTALLER_REPO = "d-o-hub/do-harness"
INSTALLER_REVISION = "b3e5b6923f4a825f86e1cf78a2acfdb1dc3799f7"
INSTALLER_PATH = "scripts/install.sh"
INSTALLER_SHA256 = "d9612f0f8a39c802a28c5b7b902a97ae321c31859175cf7e946765f92c05ebc2"
PINNED_VERSION = "v0.4.7"

BINARY_NAME = "do-harness"
DOWNLOAD_TIMEOUT_SECONDS = 60
DOWNLOAD_ATTEMPTS = 4
DOWNLOAD_BACKOFF_SECONDS = 1.0
RETRYABLE_HTTP_STATUS = frozenset({429, 500, 502, 503, 504})
VERSION_NUMBER = re.compile(r"\b(\d+\.\d+\.\d+)\b")


class InstallError(Exception):
    """A pin, a download or the installed binary failed the contract."""


def installer_url(revision: str = INSTALLER_REVISION) -> str:
    return (
        f"https://raw.githubusercontent.com/{INSTALLER_REPO}/"
        f"{revision}/{INSTALLER_PATH}"
    )


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_installer(path: Path, expected: str | None = None) -> None:
    """Refuse an installer whose bytes are not the reviewed ones.

    Called before anything is executed: a mismatch is a FAIL with no installer
    process started, which is the whole point of the digest. `expected` defaults
    to the recorded pin, read at call time rather than bound as a default.
    """
    expected = INSTALLER_SHA256 if expected is None else expected
    actual = sha256_of(path)
    if actual != expected:
        raise InstallError(
            f"installer digest mismatch for {path}: expected {expected}, got {actual} "
            f"— refusing to execute it"
        )


def _is_transient(exc: BaseException) -> bool:
    """True for failures worth another attempt; a 404 is not one of them."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in RETRYABLE_HTTP_STATUS
    return isinstance(exc, (urllib.error.URLError, OSError))


def download(url: str, dest: Path, attempts: int = DOWNLOAD_ATTEMPTS) -> Path:
    """Fetch `url` to `dest`, retrying transient failures with short backoff.

    `raw.githubusercontent.com` answered HTTP 503 ("Backend.max_conn reached")
    to PR #143 run 51926252067 and main run 52083512365 while they fetched the
    pinned installer. A short retry turns that into a slow install instead of a
    red verify job; a 404 or a bad host still fails on the first attempt. The
    commit and SHA-256 pins are checked by the caller after the download.
    """
    last: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
                dest.write_bytes(response.read())
            return dest
        except (urllib.error.URLError, OSError) as exc:
            last = exc
            if not _is_transient(exc) or attempt == attempts:
                break
            time.sleep(DOWNLOAD_BACKOFF_SECONDS * attempt)
    raise InstallError(f"could not download {url}: {last}") from last


def run_installer(installer: Path, version: str, bin_dir: Path) -> None:
    result = subprocess.run(
        ["sh", str(installer), "--version", version, "--bin-dir", str(bin_dir)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip() or "no output"
        raise InstallError(
            f"installer exited {result.returncode} for {version}: {detail}"
        )


def binary_at(bin_dir: Path) -> Path:
    override = os.environ.get("DO_HARNESS_BIN")
    if override:
        return Path(override)
    installed = bin_dir / BINARY_NAME
    if installed.exists():
        return installed
    found = shutil.which(BINARY_NAME)
    if found:
        return Path(found)
    raise InstallError(
        f"{BINARY_NAME} is neither in {bin_dir} nor on PATH — the installer "
        "reported success without installing it"
    )


def reported_version(binary: Path) -> str:
    try:
        result = subprocess.run(
            [str(binary), "version"], capture_output=True, text=True
        )
    except OSError as exc:
        raise InstallError(f"could not run {binary} version: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip() or "no output"
        raise InstallError(f"{binary} version exited {result.returncode}: {detail}")
    match = VERSION_NUMBER.search(result.stdout)
    if match is None:
        raise InstallError(
            f"{binary} version printed no version number: {result.stdout.strip()!r}"
        )
    return match.group(1)


def verify_binary(binary: Path, expected: str = PINNED_VERSION) -> str:
    """The installed binary must be the pinned one, not merely *a* binary."""
    wanted = expected.lstrip("v")
    actual = reported_version(binary)
    if actual != wanted:
        raise InstallError(
            f"{binary} reports {actual}, but this repository pins {expected} "
            "— re-run with a matching pin rather than verifying against the wrong binary"
        )
    return actual


def default_bin_dir() -> Path:
    return Path(os.environ.get("DO_HARNESS_INSTALL_DIR") or (Path.home() / ".local" / "bin"))


def install(installer: Path | None, bin_dir: Path) -> str:
    if installer is None:
        with tempfile.TemporaryDirectory(prefix="do-harness-install-") as tmp:
            path = download(installer_url(), Path(tmp) / "install.sh")
            return _install_verified(path, bin_dir)
    if not installer.is_file():
        raise InstallError(f"{installer}: no such installer file")
    return _install_verified(installer, bin_dir)


def _install_verified(installer: Path, bin_dir: Path) -> str:
    verify_installer(installer, INSTALLER_SHA256)
    run_installer(installer, PINNED_VERSION, bin_dir)
    return verify_binary(binary_at(bin_dir))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Install the pinned do-harness binary from a reviewed installer revision.",
    )
    parser.add_argument(
        "--bin-dir",
        default=None,
        help="Install directory. Default: $DO_HARNESS_INSTALL_DIR or $HOME/.local/bin.",
    )
    parser.add_argument(
        "--installer",
        default=None,
        help=(
            "Verify and run an already-downloaded scripts/install.sh instead of "
            "fetching the pinned one. The digest is checked exactly the same way."
        ),
    )
    args = parser.parse_args(argv)

    bin_dir = Path(args.bin_dir) if args.bin_dir else default_bin_dir()
    installer = Path(args.installer) if args.installer else None
    try:
        version = install(installer, bin_dir)
    except InstallError as exc:
        print(f"FAIL: install_harness: {exc}", file=sys.stderr)
        sys.exit(1)

    binary = binary_at(bin_dir)
    print(f"OK: install_harness: do-harness {PINNED_VERSION} (reports {version}) at {binary}")
    sys.exit(0)


if __name__ == "__main__":
    main()
