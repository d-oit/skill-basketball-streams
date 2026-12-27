"""Pytest suite for scripts/install_harness.py — the harness acquisition path.

Three properties, one per acceptance contract:

* a changed installer digest stops the run *before* the installer executes;
* the installed binary must report the configured version, and the documented
  command is the one CI runs;
* the pin is a commit and a digest, not a branch or a tag.

The success path is exercised with a stub installer whose digest is patched to
the stub's own, so no test needs the network or a real do-harness release.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import sys
import urllib.error
from pathlib import Path

import pytest

import scripts.install_harness as install_harness
from scripts.install_harness import (
    INSTALLER_REVISION,
    INSTALLER_SHA256,
    PINNED_VERSION,
    InstallError,
    binary_at,
    download,
    install,
    installer_url,
    reported_version,
    sha256_of,
    verify_binary,
    verify_installer,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "install_harness.py"
VERIFY_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "verify.yml"
DOCUMENTS = (REPO_ROOT / "AGENTS.md", REPO_ROOT / "docs" / "do-harness.md")

# An installer that installs whatever version it is asked for. Its own bytes are
# what the digest check reads, so it never needs to match the real one.
STUB_INSTALLER = """\
#!/bin/sh
set -eu
bin_dir=""
version=""
while [ $# -gt 0 ]; do
  case "$1" in
    --bin-dir) bin_dir="$2"; shift 2 ;;
    --version) version="$2"; shift 2 ;;
    *) shift ;;
  esac
done
mkdir -p "$bin_dir"
printf '#!/bin/sh\\necho "do-harness %s (b3e5b69 2026-11-15)"\\n' "${version#v}" \\
  > "$bin_dir/do-harness"
chmod +x "$bin_dir/do-harness"
"""

MARKER_INSTALLER = """\
#!/bin/sh
touch "$MARKER"
"""


def _write_stub(path: Path, body: str = STUB_INSTALLER) -> Path:
    path.write_text(body, encoding="utf-8")
    return path


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run_cli(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        env=env,
    )


@pytest.fixture(autouse=True)
def _no_ambient_binary(monkeypatch):
    """`DO_HARNESS_BIN` would make `binary_at` ignore the directory under test."""
    monkeypatch.delenv("DO_HARNESS_BIN", raising=False)
    monkeypatch.delenv("DO_HARNESS_INSTALL_DIR", raising=False)


class TestThePin:
    def test_the_installer_is_read_from_a_commit_not_a_branch(self):
        assert re.fullmatch(r"[0-9a-f]{40}", INSTALLER_REVISION), (
            "INSTALLER_REVISION must be a full 40-hex commit: a branch, a tag "
            "and `latest` are all mutable, so none of them pins the bytes"
        )
        url = installer_url()
        assert INSTALLER_REVISION in url
        assert not re.search(r"/(main|master|HEAD|latest)/", url)

    def test_the_digest_is_a_sha256(self):
        assert re.fullmatch(r"[0-9a-f]{64}", INSTALLER_SHA256)

    def test_the_binary_version_is_a_concrete_pin(self):
        assert re.fullmatch(r"v\d+\.\d+\.\d+", PINNED_VERSION), (
            "the release pin must be a literal vX.Y.Z; `latest` would let a "
            "harness release change the gate silently"
        )

    def test_the_url_names_both_the_revision_and_the_script(self):
        assert installer_url() == (
            "https://raw.githubusercontent.com/d-o-hub/do-harness/"
            f"{INSTALLER_REVISION}/scripts/install.sh"
        )


class TestVerifyInstaller:
    def test_matching_bytes_are_accepted(self, tmp_path):
        installer = _write_stub(tmp_path / "install.sh")
        verify_installer(installer, _digest(installer))

    def test_a_changed_installer_is_refused_before_it_runs(self, tmp_path):
        installer = _write_stub(tmp_path / "install.sh")
        reviewed = _digest(installer)
        installer.write_text(STUB_INSTALLER + "# one byte more\n", encoding="utf-8")
        with pytest.raises(InstallError) as excinfo:
            verify_installer(installer, reviewed)
        assert "digest mismatch" in str(excinfo.value)
        assert "refusing to execute" in str(excinfo.value)

    def test_the_shipped_digest_is_validated_against_the_download(self, tmp_path):
        """The recorded digest is compared, not merely printed."""
        installer = _write_stub(tmp_path / "install.sh")
        assert sha256_of(installer) != INSTALLER_SHA256
        with pytest.raises(InstallError):
            verify_installer(installer)


class TestInstallStopsOnAMismatch:
    def test_the_installer_is_never_started(self, tmp_path, monkeypatch):
        calls: list[tuple] = []
        monkeypatch.setattr(
            install_harness, "run_installer", lambda *a, **k: calls.append((a, k))
        )
        installer = _write_stub(tmp_path / "install.sh")
        with pytest.raises(InstallError):
            install(installer, tmp_path / "bin")
        assert calls == [], (
            "the digest must be compared before the installer runs; a started "
            "installer is already too late"
        )

    def test_the_cli_fails_and_leaves_the_installer_unexecuted(self, tmp_path):
        """End to end through the real subprocess path, with a marker as witness."""
        marker = tmp_path / "ran"
        installer = _write_stub(
            tmp_path / "install.sh",
            MARKER_INSTALLER.replace("$MARKER", str(marker)),
        )
        result = _run_cli("--installer", str(installer), "--bin-dir", str(tmp_path / "bin"))
        assert result.returncode == 1
        assert "digest mismatch" in result.stderr
        assert not marker.exists(), (
            "the installer ran despite a digest mismatch — the check is after "
            "the execution it is supposed to prevent"
        )


class TestInstallSuccess:
    def test_it_installs_and_reports_the_pinned_version(self, tmp_path, monkeypatch):
        installer = _write_stub(tmp_path / "install.sh")
        monkeypatch.setattr(install_harness, "INSTALLER_SHA256", _digest(installer))
        version = install(installer, tmp_path / "bin")
        assert version == PINNED_VERSION.lstrip("v")
        binary = tmp_path / "bin" / "do-harness"
        assert binary.exists()

    def test_the_cli_prints_the_version_a_clean_runner_would_report(
        self, tmp_path, monkeypatch, capsys
    ):
        installer = _write_stub(tmp_path / "install.sh")
        monkeypatch.setattr(install_harness, "INSTALLER_SHA256", _digest(installer))
        with pytest.raises(SystemExit) as excinfo:
            install_harness.main(
                ["--installer", str(installer), "--bin-dir", str(tmp_path / "bin")]
            )
        assert excinfo.value.code == 0
        out = capsys.readouterr().out
        assert f"OK: install_harness: do-harness {PINNED_VERSION}" in out

    def test_a_missing_installer_file_is_a_failure_not_a_crash(self, tmp_path):
        result = _run_cli(
            "--installer", str(tmp_path / "absent.sh"), "--bin-dir", str(tmp_path / "bin")
        )
        assert result.returncode == 1
        assert "no such installer file" in result.stderr


class TestVerifyBinary:
    def _binary(self, tmp_path: Path, body: str) -> Path:
        binary = tmp_path / "do-harness"
        binary.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        binary.chmod(0o755)
        return binary

    def test_the_reported_version_is_parsed_not_trusted(self, tmp_path):
        binary = self._binary(
            tmp_path, 'echo "do-harness 0.4.7 (b3e5b69 2026-11-15)"\n'
        )
        assert reported_version(binary) == "0.4.7"
        assert verify_binary(binary) == "0.4.7"

    def test_a_different_installed_version_fails(self, tmp_path):
        binary = self._binary(tmp_path, 'echo "do-harness 0.11.0 (abc1234 2026-12-11)"\n')
        with pytest.raises(InstallError) as excinfo:
            verify_binary(binary)
        assert "reports 0.11.0" in str(excinfo.value)
        assert PINNED_VERSION in str(excinfo.value)

    def test_output_without_a_version_number_fails(self, tmp_path):
        binary = self._binary(tmp_path, 'echo "do-harness unknown"\n')
        with pytest.raises(InstallError):
            verify_binary(binary)

    def test_a_failing_binary_fails(self, tmp_path):
        binary = self._binary(tmp_path, 'echo "boom" >&2\nexit 3\n')
        with pytest.raises(InstallError) as excinfo:
            verify_binary(binary)
        assert "exited 3" in str(excinfo.value)

    def test_a_missing_binary_fails_instead_of_passing(self, tmp_path, monkeypatch):
        monkeypatch.setenv("PATH", "")
        with pytest.raises(InstallError):
            binary_at(tmp_path / "bin")


class TestTheDocumentedPathIsTheOneCiRuns:
    """Acceptance: "The documented command follows the same path"."""

    def test_the_workflow_installs_through_the_script(self):
        workflow = VERIFY_WORKFLOW.read_text(encoding="utf-8")
        code = "\n".join(
            line for line in workflow.splitlines() if not line.lstrip().startswith("#")
        )
        assert "python3 scripts/install_harness.py" in code
        assert "| sh" not in code, (
            "verify.yml must not pipe a remote installer into a shell"
        )
        assert "raw.githubusercontent.com" not in code

    def test_both_documents_name_the_same_command(self):
        for document in DOCUMENTS:
            text = document.read_text(encoding="utf-8")
            assert "python3 scripts/install_harness.py" in text, (
                f"{document.relative_to(REPO_ROOT)} does not document the install "
                "path CI runs, so a maintainer installs something else"
            )
            assert "| sh -s" not in text

    def test_the_documents_name_the_pinned_version(self):
        for document in DOCUMENTS:
            assert PINNED_VERSION in document.read_text(encoding="utf-8")


class TestTransientDownloadFailures:
    """HTTP 503 from raw.githubusercontent.com must not fail the verify gate."""

    class _Response:
        def __init__(self, body: bytes):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return self.body

    def _fail_then_succeed(self, monkeypatch, failures: list[Exception]):
        calls: list[str] = []
        sleeps: list[float] = []

        def fake_urlopen(url, timeout=None):
            calls.append(url)
            if failures:
                raise failures.pop(0)
            return self._Response(b"#!/bin/sh\n")

        monkeypatch.setattr(install_harness.urllib.request, "urlopen", fake_urlopen)
        monkeypatch.setattr(install_harness.time, "sleep", sleeps.append)
        return calls, sleeps

    def test_a_503_is_retried_until_the_download_succeeds(self, tmp_path, monkeypatch):
        url = "https://example.invalid/install.sh"
        calls, sleeps = self._fail_then_succeed(
            monkeypatch,
            [
                urllib.error.HTTPError(url, 503, "Backend.max_conn reached", None, None),
                urllib.error.HTTPError(url, 503, "Backend.max_conn reached", None, None),
            ],
        )
        dest = tmp_path / "install.sh"
        assert download(url, dest) == dest
        assert dest.read_bytes() == b"#!/bin/sh\n"
        assert len(calls) == 3
        assert sleeps == [1.0, 2.0]

    def test_a_missing_url_fails_at_once(self, tmp_path, monkeypatch):
        url = "https://example.invalid/install.sh"
        calls, sleeps = self._fail_then_succeed(
            monkeypatch,
            [urllib.error.HTTPError(url, 404, "Not Found", None, None)],
        )
        with pytest.raises(InstallError) as excinfo:
            download(url, tmp_path / "install.sh")
        assert len(calls) == 1
        assert sleeps == []
        assert "404" in str(excinfo.value)

    def test_every_failed_attempt_is_reported(self, tmp_path, monkeypatch):
        url = "https://example.invalid/install.sh"
        failure = urllib.error.URLError("connection reset")
        calls, sleeps = self._fail_then_succeed(monkeypatch, [failure] * 10)
        with pytest.raises(InstallError) as excinfo:
            download(url, tmp_path / "install.sh")
        assert len(calls) == 4
        assert sleeps == [1.0, 2.0, 3.0]
        assert "connection reset" in str(excinfo.value)
