"""Offline tests for the pinned Scrim installer."""
from __future__ import annotations

import io
import json
import tarfile
from pathlib import Path

import pytest

import scripts.install_scrim as installer


def test_pin_is_a_commit_and_a_semver_archive():
    assert len(installer.SCRIM_REVISION) == 40
    assert all(ch in "0123456789abcdef" for ch in installer.SCRIM_REVISION)
    assert installer.SCRIM_VERSION == "0.3.0"
    assert installer.archive_url().endswith(installer.SCRIM_REVISION)
    assert len(installer.SCRIM_ARCHIVE_SHA256) == 64


def test_verify_archive_refuses_a_different_digest(tmp_path):
    archive = tmp_path / "scrim.tar.gz"
    archive.write_bytes(b"not the reviewed bytes")
    with pytest.raises(installer.InstallError, match="digest mismatch"):
        installer.verify_archive(archive, "0" * 64)


def test_extract_rejects_path_traversal(tmp_path):
    archive = tmp_path / "bad.tar.gz"
    with tarfile.open(archive, "w:gz") as handle:
        info = tarfile.TarInfo("../outside")
        data = b"x"
        info.size = len(data)
        handle.addfile(info, io.BytesIO(data))
    with pytest.raises(installer.InstallError, match="unsafe archive member"):
        installer.extract_archive(archive, tmp_path / "out")


def test_extract_requires_the_scrim_manifest(tmp_path):
    archive = tmp_path / "empty.tar.gz"
    with tarfile.open(archive, "w:gz") as handle:
        info = tarfile.TarInfo("scrim-abc/README.md")
        data = b"hello"
        info.size = len(data)
        handle.addfile(info, io.BytesIO(data))
    with pytest.raises(installer.InstallError, match="scrim/Cargo.toml"):
        installer.extract_archive(archive, tmp_path / "out")


def test_reported_version_reads_the_binary_output(tmp_path):
    binary = tmp_path / "scrim"
    binary.write_text("#!/bin/sh\nprintf 'scrim 0.3.0\\n'\n", encoding="utf-8")
    binary.chmod(0o755)
    assert installer.reported_version(binary) == "0.3.0"


def test_reported_version_rejects_a_non_scrim_binary(tmp_path):
    binary = tmp_path / "scrim"
    binary.write_text("#!/bin/sh\nprintf 'not scrim\\n'\n", encoding="utf-8")
    binary.chmod(0o755)
    with pytest.raises(installer.InstallError, match="no version"):
        installer.reported_version(binary)


def test_existing_wrong_version_is_an_error_not_a_silent_upgrade(tmp_path):
    binary = installer.binary_at(tmp_path)
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/bin/sh\nprintf 'scrim 9.9.9\\n'\n", encoding="utf-8")
    binary.chmod(0o755)
    with pytest.raises(installer.InstallError, match="pins 0.3.0"):
        installer.install(tmp_path)
